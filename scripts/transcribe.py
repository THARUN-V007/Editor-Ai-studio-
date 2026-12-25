"""Local audio transcription using faster-whisper with CUDA/CPU support.

Transcribes audio locally with original timestamps preserved, no audio cuts,
no network/API calls, and UTF-8 JSON + plain text output preserving Tamil text.
"""

from __future__ import annotations

import argparse
import gc
import io
import json
import os
import sys
import sysconfig
import time
from pathlib import Path
from typing import Any

# Retain os.add_dll_directory handles for the entire process lifetime on Windows.
_NVIDIA_DLL_HANDLES: list[Any] = []


def configure_nvidia_dll_directories() -> list[str]:
    """Discover and register NVIDIA DLL dirs from the active venv before CUDA imports.

    Updates only the current process DLL search path and process PATH; never
    modifies the permanent Windows system PATH.
    """
    candidates: set[Path] = set()
    sysconfig_paths = sysconfig.get_paths()
    for key in ("platlib", "purelib"):
        site_dir = sysconfig_paths.get(key)
        if site_dir:
            nvidia_root = Path(site_dir) / "nvidia"
            if nvidia_root.is_dir():
                for dll_file in nvidia_root.rglob("*.dll"):
                    candidates.add(dll_file.parent.resolve())

    fallback_nvidia = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    if fallback_nvidia.is_dir():
        for dll_file in fallback_nvidia.rglob("*.dll"):
            candidates.add(dll_file.parent.resolve())

    discovered = sorted(candidates, key=lambda p: str(p).lower())
    if not discovered:
        return []

    current_path = os.environ.get("PATH", "")
    path_entries = [entry for entry in current_path.split(os.pathsep) if entry]
    normalized_existing = {os.path.normcase(os.path.normpath(e)) for e in path_entries}
    new_path_entries: list[str] = []
    configured: list[str] = []

    for dll_dir in discovered:
        dll_dir_str = str(dll_dir)
        configured.append(dll_dir_str)
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            try:
                _NVIDIA_DLL_HANDLES.append(os.add_dll_directory(dll_dir_str))
            except OSError:
                pass
        normalized = os.path.normcase(os.path.normpath(dll_dir_str))
        if normalized not in normalized_existing:
            new_path_entries.append(dll_dir_str)
            normalized_existing.add(normalized)

    if new_path_entries:
        os.environ["PATH"] = os.pathsep.join(new_path_entries + path_entries)

    return configured


CONFIGURED_NVIDIA_DLL_DIRS = configure_nvidia_dll_directories()

import av
import ctranslate2
import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.audio import _group_frames, _ignore_invalid_frames, _resample_frames

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODELS_DIR = REPO_ROOT / "models"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "cache" / "transcripts"
MODEL_CHOICES = ("small", "medium", "turbo", "large-v3")
DEVICE_CHOICES = ("auto", "cuda", "cpu")
COMPUTE_TYPES = {
    "cuda": "int8_float16",
    "cpu": "int8",
}
DEFAULT_MODEL_NAME = "small"
DEFAULT_DEVICE = "auto"
DEFAULT_CPU_THREADS = 6
DEFAULT_BEAM_SIZE = 5
NUM_WORKERS = 1
TASK = "transcribe"

_NON_GPU_ERROR_MARKERS = (
    "local_files_only",
    "localentrynotfound",
    "cannot find the requested files",
    "not found in the local cache",
    "snapshot_download",
    "no such file",
)
_GPU_ERROR_MARKERS = (
    "cuda",
    "cudnn",
    "cublas",
    "curand",
    "cufft",
    "nvrtc",
    "libcuda",
    "gpu",
    "out of memory",
    "oom",
    "compute capability",
    "no kernel image",
    "driver",
    "int8_float16",
    "float16",
    "dll",
    "device",
)


def configure_console_utf8() -> None:
    """Ensure stdout/stderr can print Tamil UTF-8 characters on Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Transcribe an audio file locally using faster-whisper "
            "(CUDA int8_float16 / CPU int8) and save UTF-8 JSON and plain-text transcripts."
        )
    )
    parser.add_argument(
        "audio_path",
        type=Path,
        help="Path to the input audio file (e.g., cache/audio/phase4_test.wav).",
    )
    parser.add_argument(
        "--device",
        choices=DEVICE_CHOICES,
        default=DEFAULT_DEVICE,
        help="Execution device: 'auto' (default, prefer CUDA with CPU fallback), 'cuda', or 'cpu'.",
    )
    parser.add_argument(
        "--model",
        choices=MODEL_CHOICES,
        default=DEFAULT_MODEL_NAME,
        help=f"Local Whisper model size (default: '{DEFAULT_MODEL_NAME}').",
    )
    parser.add_argument(
        "--beam-size",
        type=int,
        default=DEFAULT_BEAM_SIZE,
        help=f"Beam size for decoding (default: {DEFAULT_BEAM_SIZE}).",
    )
    parser.add_argument(
        "--cpu-threads",
        type=int,
        default=DEFAULT_CPU_THREADS,
        help=f"CPU thread count for CTranslate2 when running on CPU (default: {DEFAULT_CPU_THREADS}).",
    )
    parser.add_argument(
        "--language",
        default="ta",
        help=(
            "Language code for transcription (default: 'ta' for Tamil). "
            "Use 'auto' for automatic language detection, or pass another "
            "Whisper language code (e.g., 'en') when needed."
        ),
    )
    parser.add_argument(
        "--multilingual",
        action="store_true",
        help=(
            "Enable per-segment multilingual detection in faster-whisper, "
            "useful for Tamil-English mixed speech."
        ),
    )
    parser.add_argument(
        "--initial-prompt",
        default=None,
        help="Optional initial prompt hint (e.g., for Tamil-English terminology).",
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=DEFAULT_MODELS_DIR,
        help=f"Directory containing local Whisper models (default: {DEFAULT_MODELS_DIR}).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Directory for transcript outputs (default: {DEFAULT_OUTPUT_DIR}).",
    )
    return parser.parse_args()


def resolve_language(raw_language: str) -> str | None:
    normalized = raw_language.strip().lower()
    if normalized in ("auto", "none", ""):
        return None
    return normalized


def decode_audio_local(audio_path: Path, sampling_rate: int = 16000) -> np.ndarray:
    """Decode audio to mono 16 kHz float32 without PyAV's removed metadata_errors arg.

    Workaround for faster-whisper 1.2.1 with PyAV >=16 (av 19.1.0 installed here),
    preserving the entire audio timeline with no cuts.
    """
    resampler = av.audio.resampler.AudioResampler(
        format="s16",
        layout="mono",
        rate=sampling_rate,
    )
    raw_buffer = io.BytesIO()
    dtype = None

    with av.open(str(audio_path), mode="r") as container:
        if not container.streams.audio:
            raise ValueError(f"No audio stream found in: {audio_path}")
        frames = container.decode(audio=0)
        frames = _ignore_invalid_frames(frames)
        frames = _group_frames(frames, 500000)
        frames = _resample_frames(frames, resampler)

        for frame in frames:
            array = frame.to_ndarray()
            dtype = array.dtype
            raw_buffer.write(array)

    del resampler
    gc.collect()

    if dtype is None or raw_buffer.tell() == 0:
        raise ValueError(f"No decodable audio samples found in: {audio_path}")

    return np.frombuffer(raw_buffer.getbuffer(), dtype=dtype).astype(np.float32) / 32768.0


def format_timestamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS.mmm without modifying the underlying value."""
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def serialize_segments(raw_segments: list[Any]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for seg in raw_segments:
        words_data: list[dict[str, Any]] = []
        for word in seg.words or []:
            words_data.append(
                {
                    "word": word.word,
                    "start": round(float(word.start), 3),
                    "end": round(float(word.end), 3),
                    "probability": round(float(word.probability), 6),
                }
            )

        serialized.append(
            {
                "id": seg.id,
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": seg.text.strip(),
                "avg_logprob": round(float(seg.avg_logprob), 6),
                "no_speech_prob": round(float(seg.no_speech_prob), 6),
                "compression_ratio": round(float(seg.compression_ratio), 6),
                "temperature": float(seg.temperature),
                "words": words_data,
            }
        )
    return serialized


def build_plain_text(segments: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for seg in segments:
        start_ts = format_timestamp(seg["start"])
        end_ts = format_timestamp(seg["end"])
        lines.append(f"[{start_ts} --> {end_ts}] {seg['text']}")
    return "\n".join(lines) + "\n"


def is_gpu_related_error(exc: Exception) -> bool:
    """Return True if an exception looks like a CUDA/GPU/cuDNN failure."""
    msg = f"{type(exc).__name__}: {exc}".lower()
    if any(marker in msg for marker in _NON_GPU_ERROR_MARKERS):
        return False
    return any(marker in msg for marker in _GPU_ERROR_MARKERS)


def probe_cuda_support() -> tuple[bool, str | None]:
    """Check whether CTranslate2 detects a CUDA device supporting int8_float16."""
    required_type = COMPUTE_TYPES["cuda"]
    try:
        device_count = ctranslate2.get_cuda_device_count()
        if device_count < 1:
            return False, "No CUDA devices detected by CTranslate2."
        supported = ctranslate2.get_supported_compute_types("cuda")
        if required_type not in supported:
            return (
                False,
                f"CUDA device does not support required compute_type '{required_type}' "
                f"(supported: {sorted(supported)}).",
            )
        return True, None
    except Exception as exc:
        return False, f"CUDA probe failed ({type(exc).__name__}: {exc})."


def run_transcription_on_device(
    device: str,
    model_name: str,
    models_dir: Path,
    audio_samples: np.ndarray,
    selected_language: str | None,
    beam_size: int,
    cpu_threads: int,
    multilingual: bool,
    initial_prompt: str | None,
) -> tuple[list[Any], Any, float, float, str]:
    """Load local model and run full transcription on the requested device."""
    compute_type = COMPUTE_TYPES[device]
    load_start = time.perf_counter()
    model = WhisperModel(
        model_name,
        device=device,
        compute_type=compute_type,
        cpu_threads=cpu_threads,
        num_workers=NUM_WORKERS,
        download_root=str(models_dir),
        local_files_only=True,
    )
    load_time = time.perf_counter() - load_start

    transcribe_start = time.perf_counter()
    segments_iter, info = model.transcribe(
        audio_samples,
        language=selected_language,
        task=TASK,
        beam_size=beam_size,
        word_timestamps=True,
        vad_filter=True,
        multilingual=multilingual,
        initial_prompt=initial_prompt,
    )
    raw_segments = list(segments_iter)
    transcribe_time = time.perf_counter() - transcribe_start
    return raw_segments, info, load_time, transcribe_time, compute_type


def main() -> int:
    configure_console_utf8()
    args = parse_args()

    if args.beam_size < 1:
        print(f"Error: --beam-size must be >= 1 (got {args.beam_size}).", file=sys.stderr)
        return 1
    if args.cpu_threads < 1:
        print(f"Error: --cpu-threads must be >= 1 (got {args.cpu_threads}).", file=sys.stderr)
        return 1

    audio_path = args.audio_path.resolve()
    if not audio_path.exists():
        print(f"Error: Input audio file not found: {audio_path}", file=sys.stderr)
        return 1
    if not audio_path.is_file():
        print(f"Error: Input path is not a file: {audio_path}", file=sys.stderr)
        return 1

    models_dir = args.models_dir.resolve()
    if not models_dir.exists() or not models_dir.is_dir():
        print(f"Error: Local models directory not found: {models_dir}", file=sys.stderr)
        return 1

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    selected_language = resolve_language(args.language)
    total_start = time.perf_counter()

    print(f"Model: '{args.model}' (local_files_only=True) from: {models_dir}")
    print(
        f"Config: requested_device={args.device}, "
        f"cpu_threads={args.cpu_threads}, num_workers={NUM_WORKERS}, "
        f"task={TASK}, language={selected_language or 'auto'}, "
        f"multilingual={args.multilingual}, beam_size={args.beam_size}, "
        f"vad_filter=True, word_timestamps=True"
    )
    if CONFIGURED_NVIDIA_DLL_DIRS:
        print(f"Registered NVIDIA DLL directories: {len(CONFIGURED_NVIDIA_DLL_DIRS)}")

    try:
        audio_samples = decode_audio_local(audio_path, sampling_rate=16000)
    except Exception as exc:
        print(f"Error: Failed to decode audio {audio_path}: {exc}", file=sys.stderr)
        return 1

    actual_device = args.device
    cpu_fallback_reason: str | None = None
    raw_segments: list[Any]
    info: Any
    load_time: float
    transcribe_time: float
    actual_compute_type: str

    if args.device == "auto":
        cuda_ok, probe_reason = probe_cuda_support()
        if cuda_ok:
            try:
                (
                    raw_segments,
                    info,
                    load_time,
                    transcribe_time,
                    actual_compute_type,
                ) = run_transcription_on_device(
                    device="cuda",
                    model_name=args.model,
                    models_dir=models_dir,
                    audio_samples=audio_samples,
                    selected_language=selected_language,
                    beam_size=args.beam_size,
                    cpu_threads=args.cpu_threads,
                    multilingual=args.multilingual,
                    initial_prompt=args.initial_prompt,
                )
                actual_device = "cuda"
            except Exception as exc:
                if not is_gpu_related_error(exc):
                    print(
                        f"Error: Transcription failed for {audio_path} "
                        f"(model='{args.model}', device=cuda): {exc}",
                        file=sys.stderr,
                    )
                    return 1
                cpu_fallback_reason = f"{type(exc).__name__}: {exc}"
                print(
                    f"Warning: CUDA failed in auto mode ({cpu_fallback_reason}). "
                    f"Falling back to CPU ({COMPUTE_TYPES['cpu']}).",
                    file=sys.stderr,
                )
                actual_device = "cpu"
        else:
            cpu_fallback_reason = probe_reason or "CUDA unavailable."
            print(
                f"Warning: CUDA unavailable in auto mode ({cpu_fallback_reason}). "
                f"Falling back to CPU ({COMPUTE_TYPES['cpu']}).",
                file=sys.stderr,
            )
            actual_device = "cpu"

    if args.device == "cuda":
        cuda_ok, probe_reason = probe_cuda_support()
        if not cuda_ok:
            print(f"Error: Explicit CUDA mode failed: {probe_reason}", file=sys.stderr)
            return 1
        try:
            (
                raw_segments,
                info,
                load_time,
                transcribe_time,
                actual_compute_type,
            ) = run_transcription_on_device(
                device="cuda",
                model_name=args.model,
                models_dir=models_dir,
                audio_samples=audio_samples,
                selected_language=selected_language,
                beam_size=args.beam_size,
                cpu_threads=args.cpu_threads,
                multilingual=args.multilingual,
                initial_prompt=args.initial_prompt,
            )
            actual_device = "cuda"
        except Exception as exc:
            print(
                f"Error: Explicit CUDA mode failed for {audio_path} "
                f"(model='{args.model}', compute_type='{COMPUTE_TYPES['cuda']}'): {exc}",
                file=sys.stderr,
            )
            return 1
    elif actual_device == "cpu":
        try:
            (
                raw_segments,
                info,
                load_time,
                transcribe_time,
                actual_compute_type,
            ) = run_transcription_on_device(
                device="cpu",
                model_name=args.model,
                models_dir=models_dir,
                audio_samples=audio_samples,
                selected_language=selected_language,
                beam_size=args.beam_size,
                cpu_threads=args.cpu_threads,
                multilingual=args.multilingual,
                initial_prompt=args.initial_prompt,
            )
        except Exception as exc:
            print(
                f"Error: Transcription failed for {audio_path} "
                f"(model='{args.model}', device=cpu): {exc}",
                file=sys.stderr,
            )
            return 1

    segments = serialize_segments(raw_segments)
    if not segments or not any(seg["text"] for seg in segments):
        print(
            f"Error: Transcription returned empty results for: {audio_path}",
            file=sys.stderr,
        )
        return 1

    total_time = time.perf_counter() - total_start

    all_language_probs = None
    if info.all_language_probs is not None:
        all_language_probs = [
            {"language": lang, "probability": round(float(prob), 6)}
            for lang, prob in info.all_language_probs
        ]

    payload: dict[str, Any] = {
        "input_file": str(audio_path),
        "model": args.model,
        "requested_device": args.device,
        "device": actual_device,
        "compute_type": actual_compute_type,
        "cpu_fallback_reason": cpu_fallback_reason,
        "cpu_threads": args.cpu_threads,
        "num_workers": NUM_WORKERS,
        "task": TASK,
        "requested_language": selected_language if selected_language is not None else "auto",
        "detected_language": info.language,
        "language_probability": (
            round(float(info.language_probability), 6)
            if info.language_probability is not None
            else None
        ),
        "multilingual": args.multilingual,
        "beam_size": args.beam_size,
        "vad_filter": True,
        "word_timestamps": True,
        "audio_duration_seconds": round(float(info.duration), 3),
        "duration_after_vad_seconds": (
            round(float(info.duration_after_vad), 3)
            if info.duration_after_vad is not None
            else None
        ),
        "all_language_probs": all_language_probs,
        "model_load_time_seconds": round(load_time, 3),
        "transcription_time_seconds": round(transcribe_time, 3),
        "total_processing_time_seconds": round(total_time, 3),
        "segment_count": len(segments),
        "full_text": " ".join(seg["text"] for seg in segments if seg["text"]),
        "segments": segments,
    }

    stem = audio_path.stem
    json_path = output_dir / f"{stem}.json"
    txt_path = output_dir / f"{stem}.txt"

    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    txt_path.write_text(build_plain_text(segments), encoding="utf-8")

    print(
        f"Executed on: device={actual_device}, compute_type={actual_compute_type}, "
        f"model={args.model}"
    )
    if cpu_fallback_reason:
        print(f"CPU fallback reason: {cpu_fallback_reason}")
    print(f"Detected language: {info.language} (probability: {info.language_probability:.4f})")
    print(f"Audio duration: {info.duration:.3f}s (after VAD: {info.duration_after_vad:.3f}s)")
    print(f"Segments extracted: {len(segments)}")
    print(
        f"Processing time: model_load={load_time:.2f}s, "
        f"transcribe={transcribe_time:.2f}s, total={total_time:.2f}s"
    )
    print(f"JSON transcript: {json_path}")
    print(f"Text transcript: {txt_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
