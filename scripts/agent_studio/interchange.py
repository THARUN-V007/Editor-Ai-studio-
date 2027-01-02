"""Hand an edit to another program: CMX3600 EDL, Final Cut Pro 7 XML (Premiere Pro, DaVinci Resolve) and OpenTimelineIO.

These carry the cut, not the finish: source ranges, positions, speed, levels, dissolves and markers. Grades, titles,
masks and keyframes do not translate between programs, so export_project lists what was left behind.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable
from xml.etree import ElementTree as ET

from .document import fps_fraction, layout


def timecode(frame: int, fps: float) -> str:
    base = round(fps)
    return f"{frame // (3600 * base):02d}:{frame // (60 * base) % 60:02d}:{frame // base % 60:02d}:{frame % base:02d}"


def left_behind(doc: dict[str, Any]) -> list[str]:
    clips = doc["clips"]
    found = {
        "titles": doc["texts"], "captions (send the .srt instead)": doc["captions"],
        "colour grades": [c for c in clips + doc["overlays"] + doc.get("adjustments", []) if c.get("color")],
        "zooms and keyframes": [c for c in clips + doc["overlays"] if c.get("zoom") or c.get("keys") or c.get("volume_keys")],
        "effects, blurs and masks": [c for c in clips + doc["overlays"] if c.get("effects") or c.get("blur_regions") or c.get("mask") or c.get("blend")],
        "sound shaping and ducking": [c for c in clips + doc["audio"] if c.get("shape") or c.get("duck") or c.get("audio_lead") or c.get("audio_lag")],
        "reversed clips (they play forwards)": [c for c in clips if c["reverse"]],
        "transitions other than dissolves": [c for c in clips if c.get("transition") and c["transition"]["type"] not in ("fade", "dissolve")],
        "freeze frames (written as gaps)": [c for c in clips if c["kind"] == "freeze"],
    }
    return [f"{len(v)} x {k}" for k, v in found.items() if v]


def edl(doc: dict[str, Any], title: str) -> str:
    fps = float(fps_fraction(doc["output"]["fps"]))
    hour = 3600 * round(fps)
    lines, event = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""], 0
    for r in layout(doc):
        c = r["clip"]
        event += 1
        name = doc["media"][c["media_id"]]["path"].rsplit("/", 1)[-1] if c.get("media_id") else "BLACK"
        real = c["kind"] == "media"
        reel = "AX" if real else "BL"
        a = round(c["in"] * fps) if real else 0
        b = a + round(r["frames"] * (c["speed"] if real else 1))
        start, end = hour + r["start_frame"], hour + r["start_frame"] + r["frames"]
        kind = f"D    {r['overlap']:03d}" if r["overlap"] else "C       "
        lines.append(f"{event:03d}  {reel:<8} {'AA/V' if real and not c['muted'] else 'V   '}  {kind} {timecode(a, fps)} {timecode(b, fps)} {timecode(start, fps)} {timecode(end, fps)}")
        if real and abs(c["speed"] - 1) > 1e-6:
            lines.append(f"M2   {reel:<8} {fps * c['speed']:07.1f} {timecode(a, fps)}")
        lines.append(f"* FROM CLIP NAME: {name}")
    for m in doc["markers"]:
        lines.append(f"* LOC: {timecode(hour + round(m['start'] * fps), fps)} RED     {(m['label'] or m['kind']).replace(chr(10), ' ')}")
    return "\n".join(lines) + "\n"


def _el(parent: ET.Element, tag: str, text: Any = None, **attrs: str) -> ET.Element:
    e = ET.SubElement(parent, tag, attrs)
    if text is not None:
        e.text = str(text)
    return e


def premiere_xml(doc: dict[str, Any], title: str, resolve: Callable[[str], Path]) -> str:
    fps = float(fps_fraction(doc["output"]["fps"]))
    rows = layout(doc)
    total = rows[-1]["start_frame"] + rows[-1]["frames"]
    root = ET.Element("xmeml", version="5")
    seq = _el(root, "sequence", id="sequence-1")
    _el(seq, "name", title)
    _el(seq, "duration", total)

    def rate(parent: ET.Element) -> None:
        r = _el(parent, "rate")
        _el(r, "timebase", round(fps))
        _el(r, "ntsc", "TRUE" if abs(fps - round(fps)) > 1e-3 else "FALSE")

    rate(seq)
    media = _el(seq, "media")
    video, audio = _el(media, "video"), None
    ch = _el(_el(video, "format"), "samplecharacteristics")
    _el(ch, "width", doc["output"]["width"])
    _el(ch, "height", doc["output"]["height"])
    rate(ch)
    written: set[str] = set()
    count = 0

    def item(track: ET.Element, mid: str, start: int, frames: int, src: float, speed: float, kind: str, db: float = 0.0) -> ET.Element:
        nonlocal count
        count += 1
        m = doc["media"][mid]
        length = round(m["duration"] * fps) or frames
        it = _el(track, "clipitem", id=f"clipitem-{count}")
        _el(it, "name", m["path"].rsplit("/", 1)[-1])
        _el(it, "duration", round(length / speed))
        rate(it)
        a = round(src * fps / speed)
        for tag, v in (("start", start), ("end", start + frames), ("in", a), ("out", a + frames)):
            _el(it, tag, v)
        f = _el(it, "file", id=f"file-{mid}")
        if mid not in written:  # described once, referred to afterwards
            written.add(mid)
            _el(f, "name", m["path"].rsplit("/", 1)[-1])
            _el(f, "pathurl", resolve(mid).as_uri().replace("file:///", "file://localhost/"))
            rate(f)
            _el(f, "duration", length)
            fm = _el(f, "media")
            if m["kind"] != "audio":
                sc = _el(_el(fm, "video"), "samplecharacteristics")
                _el(sc, "width", m["width"])
                _el(sc, "height", m["height"])
            if m["has_audio"]:
                _el(_el(fm, "audio"), "channelcount", 2)
        _el(_el(it, "sourcetrack"), "mediatype", kind)
        if abs(speed - 1) > 1e-6:
            e = _el(_el(it, "filter"), "effect")
            for tag, v in (("name", "Time Remap"), ("effectid", "timeremap"), ("effectcategory", "motion"), ("effecttype", "motion"), ("mediatype", "video")):
                _el(e, tag, v)
            q = _el(e, "parameter")
            _el(q, "parameterid", "speed")
            _el(q, "value", round(speed * 100, 3))
        if kind == "audio" and db:
            e = _el(_el(it, "filter"), "effect")
            for tag, v in (("name", "Audio Levels"), ("effectid", "audiolevels"), ("effectcategory", "audiolevels"), ("effecttype", "audiolevels"), ("mediatype", "audio")):
                _el(e, tag, v)
            q = _el(e, "parameter")
            _el(q, "parameterid", "level")
            _el(q, "value", round(10 ** (db / 20), 4))
        return it

    main = _el(video, "track")
    for r in rows:
        c = r["clip"]
        if r["overlap"]:
            t = _el(main, "transitionitem")
            _el(t, "start", r["start_frame"])
            _el(t, "end", r["start_frame"] + r["overlap"])
            _el(t, "alignment", "center")
            rate(t)
            e = _el(t, "effect")
            for tag, v in (("name", "Cross Dissolve"), ("effectid", "Cross Dissolve"), ("effectcategory", "Dissolve"), ("effecttype", "transition"), ("mediatype", "video")):
                _el(e, tag, v)
        if c["kind"] in ("media", "image"):
            item(main, c["media_id"], r["start_frame"], r["frames"], c["in"], c["speed"], "video")
    for o in sorted(doc["overlays"], key=lambda o: o["layer"]):
        item(_el(video, "track"), o["media_id"], round(o["start"] * fps), max(1, round(o["duration"] * fps)), o["in"], o["speed"], "video")
    audio = _el(media, "audio")
    voice = _el(audio, "track")
    for r in rows:
        c = r["clip"]
        if c["kind"] == "media" and not c["muted"]:
            other = c.get("audio_from")
            mid, shift = (other["media_id"], other["offset"]) if other else (c["media_id"], 0.0)
            if doc["media"][mid]["has_audio"]:
                item(voice, mid, r["start_frame"], r["frames"], max(0.0, c["in"] + shift), c["speed"], "audio", c["volume_db"])
    end = total / fps
    for s in doc["audio"]:
        track, t = _el(audio, "track"), s["start"]
        stop = min(end, s["end"] or end)
        piece = (s.get("loop_out") or doc["media"][s["media_id"]]["duration"]) - s["in"]
        while t < stop - 0.02:  # loops are written out as repeats
            span = min(piece, stop - t)
            item(track, s["media_id"], round(t * fps), max(1, round(span * fps)), s["in"], 1.0, "audio", s["volume_db"])
            t += span
            if not s["loop"]:
                break
    for m in doc["markers"]:
        k = _el(seq, "marker")
        _el(k, "name", m["label"] or m["kind"])
        _el(k, "comment", m["kind"])
        _el(k, "in", round(m["start"] * fps))
        _el(k, "out", -1)
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(root, encoding="unicode") + "\n"


def otio(doc: dict[str, Any], title: str, resolve: Callable[[str], Path]) -> str:
    fps = float(fps_fraction(doc["output"]["fps"]))

    def time(frames: float) -> dict[str, Any]:
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": float(round(frames))}

    def span(start: float, frames: float) -> dict[str, Any]:
        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": time(start), "duration": time(frames)}

    def gap(frames: int) -> dict[str, Any]:
        return {"OTIO_SCHEMA": "Gap.1", "name": "", "metadata": {}, "source_range": span(0, frames), "effects": [], "markers": [], "enabled": True}

    def clip(mid: str, src: float, frames: int, speed: float) -> dict[str, Any]:
        m = doc["media"][mid]
        effects = [{"OTIO_SCHEMA": "LinearTimeWarp.1", "name": "", "effect_name": "LinearTimeWarp", "metadata": {}, "time_scalar": speed}] if abs(speed - 1) > 1e-6 else []
        return {"OTIO_SCHEMA": "Clip.2", "name": m["path"].rsplit("/", 1)[-1], "metadata": {}, "source_range": span(src * fps, frames), "effects": effects, "markers": [], "enabled": True,
                "active_media_reference_key": "DEFAULT_MEDIA", "media_references": {"DEFAULT_MEDIA": {
                    "OTIO_SCHEMA": "ExternalReference.1", "name": "", "metadata": {}, "available_image_bounds": None, "target_url": resolve(mid).as_uri(),
                    "available_range": span(0, m["duration"] * fps) if m["duration"] else None}}}

    def track(name: str, kind: str, children: list[dict[str, Any]]) -> dict[str, Any]:
        return {"OTIO_SCHEMA": "Track.1", "name": name, "kind": kind, "children": children, "metadata": {}, "source_range": None, "effects": [], "markers": [], "enabled": True}

    picture, voice = [], []
    rows = layout(doc)
    for k, r in enumerate(rows):
        c, overlap = r["clip"], r["overlap"]
        after = rows[k + 1]["overlap"] if k + 1 < len(rows) else 0
        # An OTIO dissolve straddles a cut, so each side gives up half of the overlap.
        skip = overlap - overlap // 2
        if overlap:
            picture.append({"OTIO_SCHEMA": "Transition.1", "name": "", "transition_type": "SMPTE_Dissolve", "metadata": {}, "in_offset": time(overlap // 2), "out_offset": time(overlap - overlap // 2)})
        frames = r["frames"] - skip - (after // 2)
        real = c["kind"] in ("media", "image")
        src = c["in"] + skip / fps * c["speed"]
        picture.append(clip(c["media_id"], src, frames, c["speed"]) if real else gap(frames))
        other = c.get("audio_from")
        mid, shift = (other["media_id"], other["offset"]) if other else (c.get("media_id"), 0.0)
        voice.append(clip(mid, max(0.0, src + shift), frames, c["speed"]) if c["kind"] == "media" and not c["muted"] and doc["media"][mid]["has_audio"] else gap(frames))
    tracks = [track("V1", "Video", picture)]
    total = rows[-1]["start_frame"] + rows[-1]["frames"]
    for k, o in enumerate(sorted(doc["overlays"], key=lambda o: o["layer"])):
        tracks.append(track(f"V{k + 2}", "Video", [gap(round(o["start"] * fps)), clip(o["media_id"], o["in"], max(1, round(o["duration"] * fps)), o["speed"])]))
    tracks.append(track("A1", "Audio", voice))
    for k, s in enumerate(doc["audio"]):
        start = round(s["start"] * fps)
        stop = min(total, round(s["end"] * fps) if s["end"] else total)
        piece = max(1, round(((s.get("loop_out") or doc["media"][s["media_id"]]["duration"]) - s["in"]) * fps))
        parts = [gap(start)] if start else []
        while start < stop:
            parts.append(clip(s["media_id"], s["in"], min(piece, stop - start), 1.0))
            start += piece
            if not s["loop"]:
                break
        tracks.append(track(f"A{k + 2}", "Audio", parts))
    markers = [{"OTIO_SCHEMA": "Marker.2", "name": m["label"] or m["kind"], "metadata": {}, "comment": m["kind"], "color": "RED", "marked_range": span(m["start"] * fps, 1)} for m in doc["markers"]]
    return json.dumps({"OTIO_SCHEMA": "Timeline.1", "name": title, "metadata": {}, "global_start_time": None, "tracks": {
        "OTIO_SCHEMA": "Stack.1", "name": "tracks", "metadata": {}, "source_range": None, "effects": [], "markers": markers, "enabled": True, "children": tracks}}, indent=1, ensure_ascii=False)


def chapters(doc: dict[str, Any]) -> str:
    """YouTube chapter list from chapter markers."""
    marks = sorted((m for m in doc["markers"] if m["kind"] == "chapter"), key=lambda m: m["start"])
    return "".join(f"{int(m['start']) // 60}:{int(m['start']) % 60:02d} {m['label'] or 'Chapter'}\n" for m in marks)
