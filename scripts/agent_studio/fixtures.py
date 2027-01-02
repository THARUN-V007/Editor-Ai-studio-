"""Small synthetic media for tests, so they run on a clean clone without private footage."""

from __future__ import annotations

from pathlib import Path

from .media import run_ffmpeg

COLORS = ("red", "green", "blue", "yellow", "white")
RGB = {"red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0), "white": (255, 255, 255)}


def make_media(folder: Path) -> None:
    """talk.mp4: 10s, a new colour every 2s, a tone as 'speech' that pauses from 4s to 6s. Plus music, logo, green screen, LUT."""
    folder.mkdir(parents=True, exist_ok=True)
    src = "".join(f"color={c}:s=640x360:r=30:d=2[c{i}];" for i, c in enumerate(COLORS))
    run_ffmpeg(["-filter_complex", src + "".join(f"[c{i}]" for i in range(5)) + "concat=n=5,format=yuv420p[v];"
                "sine=f=440:r=48000:d=10,volume=0.5,volume=0:enable='between(t,4,6)'[a]", "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(folder / "talk.mp4")])
    run_ffmpeg(["-f", "lavfi", "-i", "sine=f=3000:r=44100:d=3", "-c:a", "pcm_s16le", str(folder / "music.wav")])
    run_ffmpeg(["-f", "lavfi", "-i", "color=magenta:s=200x200", "-frames:v", "1", str(folder / "logo.png")])
    run_ffmpeg(["-f", "lavfi", "-i", "color=0x00FF00:s=320x180:r=30:d=3", "-vf", "drawbox=x=120:y=50:w=80:h=80:color=red:t=fill",
                "-c:v", "libx264", "-preset", "ultrafast", str(folder / "green.mp4")])
    cube = [f"{1 - r} {1 - g} {1 - b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)]
    (folder / "invert.cube").write_text("LUT_3D_SIZE 2\n" + "\n".join(cube) + "\n")
