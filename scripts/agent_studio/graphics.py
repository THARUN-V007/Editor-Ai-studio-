"""Animated graphics drawn frame by frame: charts, counters, chats, typed code, lower thirds, confetti. See-through video, ready to overlay."""

from __future__ import annotations

import math
import subprocess
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .media import Cancelled, MediaError, ffmpeg_path

GRAPHICS = {
    "counter": "a number counting up or down: value, from_value, prefix, suffix, decimals, title",
    "bar_chart": "bars growing in turn: items [{label, value}], title, suffix",
    "line_chart": "a line drawing itself: items [{label, value}], title, suffix",
    "donut_chart": "a ring of shares: items [{label, value}], title",
    "progress_bar": "a bar filling to value (0-100), title",
    "progress_ring": "a ring filling to value (0-100), title",
    "countdown": "counts whole seconds down to 1 over its duration",
    "checklist": "lines ticked off one by one: items [{label}], title",
    "chat": "message bubbles arriving: items [{label: text, me: true or false}]",
    "code": "code or a terminal being typed: text, title",
    "lower_third": "name and role with a moving bar: title, text",
    "quote": "a quotation appearing word by word: text, title (who said it)",
    "button": "a button that is clicked: text",
    "confetti": "paper falling over the whole picture",
    "sparks": "embers rising over the whole picture",
    "snow": "snow falling over the whole picture",
}
FIELDS = {  # what the Studio screen asks for; "pairs" are items with a number, "lines" items without
    "counter": ("title", "value"), "bar_chart": ("title", "pairs"), "line_chart": ("title", "pairs"), "donut_chart": ("title", "pairs"), "progress_bar": ("title", "value"), "progress_ring": ("title", "value"),
    "checklist": ("title", "lines"), "chat": ("messages",), "code": ("title", "text"), "lower_third": ("title", "text"), "quote": ("title", "text"), "button": ("text",),
}
SIZES = {  # share of the frame's width and height on a wide picture
    "counter": (0.4, 0.3), "bar_chart": (0.6, 0.6), "line_chart": (0.6, 0.55), "donut_chart": (0.55, 0.55), "progress_bar": (0.5, 0.16), "progress_ring": (0.25, 0.45),
    "countdown": (0.25, 0.45), "checklist": (0.45, 0.55), "chat": (0.36, 0.75), "code": (0.6, 0.6), "lower_third": (0.42, 0.17), "quote": (0.65, 0.45), "button": (0.26, 0.13),
    "confetti": (1, 1), "sparks": (1, 1), "snow": (1, 1),
}
PALETTE = ("#FFD84D", "#4DA3FF", "#FF6B6B", "#4DD599", "#B98CFF", "#FF9F43", "#5CE1E6", "#F78FB3")
FONTS = {"black": ("seguibl.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"), "bold": ("seguisb.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"),
         "plain": ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"), "code": ("consola.ttf", "cour.ttf", "DejaVuSansMono.ttf")}
SCALE = 2  # drawn larger and shrunk, for smooth edges


@lru_cache(maxsize=400)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for name in FONTS[kind]:
        try:
            return ImageFont.truetype(name, max(8, size))
        except OSError:
            continue
    return ImageFont.load_default(max(8, size))


def unsupported(text: str) -> bool:
    """Scripts whose letters join or reorder (Tamil, Hindi, Arabic) would be drawn wrongly here, and these fonts have no Chinese or emoji."""
    return any(ord(ch) > 0x058F and not 0x1E00 <= ord(ch) <= 0x22FF and unicodedata.category(ch)[0] in "LMS" for ch in text)


def _out(p: float) -> float:
    return 1 - (1 - min(1.0, max(0.0, p))) ** 3


def _over(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 1 + 2.2 * (p - 1) ** 3 + 1.2 * (p - 1) ** 2


def _rgba(color: str, a: float = 1.0) -> tuple[int, int, int, int]:
    return (*(int(color[i:i + 2], 16) for i in (1, 3, 5)), round(255 * max(0.0, min(1.0, a))))


def _fit(text: str, kind: str, size: int, width: float) -> ImageFont.FreeTypeFont:
    f = font(kind, size)
    while size > 8 and max(f.getlength(line) for line in text.split("\n")) > width:
        size = max(8, int(size * 0.93))
        f = font(kind, size)
    return f


def _wrap(text: str, f: ImageFont.FreeTypeFont, width: float) -> list[str]:
    lines = []
    for raw in text.split("\n"):
        line = ""
        for w in raw.split(" "):
            if line and f.getlength(f"{line} {w}") > width:
                lines.append(line)
                line = w
            else:
                line = f"{line} {w}" if line else w
        lines.append(line)
    return lines


def _number(v: float, decimals: int) -> str:
    return f"{v:,.{decimals}f}"


class Graphic:
    """Draws one kind of graphic. draw(t) returns the picture at t seconds."""

    def __init__(self, kind: str, w: int, h: int, length: float, *, title: str = "", text: str = "", value: float = 100, from_value: float = 0, prefix: str = "", suffix: str = "",
                 decimals: int = 0, items: list[dict[str, Any]] | None = None, color: str = "#FFD84D", text_color: str = "#FFFFFF", panel: str | None = "#14181F", panel_opacity: float = 0.86) -> None:
        self.kind, self.w, self.h, self.length = kind, w * SCALE, h * SCALE, length
        self.title, self.text, self.value, self.start = title, text, value, from_value
        self.prefix, self.suffix, self.decimals, self.items = prefix, suffix, decimals, items or []
        self.color, self.ink, self.panel, self.glass = color, text_color, panel, panel_opacity
        self.u = min(self.w, self.h)
        self.colors = [color, *[c for c in PALETTE if c.lower() != color.lower()]]
        self.pace = min(1.0, length / 2.5)  # short graphics move faster
        self.rng = np.random.default_rng(7)
        if kind in ("confetti", "sparks", "snow"):
            self.bits = self.rng.random((min(260, 90 + w // 8), 8))

    def draw(self, t: float) -> Image.Image:
        self.img = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)
        getattr(self, f"_{self.kind}")(t / self.pace)
        return self.img.reduce(SCALE)  # a plain average: as smooth as a fancy filter at exactly half size, and far quicker

    def moving(self, t: float) -> bool:
        """False once nothing will change any more, so the last picture can be reused."""
        steady = {"counter": 1.8, "bar_chart": 1.3 + 0.12 * len(self.items), "line_chart": 2.0, "donut_chart": 1.8, "progress_bar": 1.8, "progress_ring": 1.8, "lower_third": 1.2, "button": 1.9}
        return self.kind not in steady or t / self.pace < steady[self.kind]

    # ---- pieces
    def _panel(self, p: float = 1.0) -> None:
        if self.panel:
            e, r = _out(p), self.u * 0.07
            dy = (1 - e) * self.h * 0.08
            self.d.rounded_rectangle([0, dy, self.w - 1, self.h - 1], r, fill=_rgba(self.panel, self.glass * e))

    def _write(self, xy: tuple[float, float], text: str, f: Any, color: str | None = None, a: float = 1.0, anchor: str = "la") -> None:
        if a <= 0 or not text:
            return
        if a >= 1:
            self.d.text(xy, text, _rgba(color or self.ink), f, anchor)
            return
        layer = Image.new("RGBA", self.img.size, (0, 0, 0, 0))  # see-through text has to be blended, not drawn
        ImageDraw.Draw(layer).text(xy, text, _rgba(color or self.ink, a), f, anchor)
        self.img.alpha_composite(layer)

    def _head(self, t: float) -> float:
        """Title row of a panel; returns where the content may start."""
        pad = self.u * 0.08
        if not self.title:
            return pad
        f = _fit(self.title, "bold", round(self.h * 0.085), self.w - 2 * pad)
        self._write((pad, pad), self.title, f, a=_out(t / 0.4))
        return pad + f.size * 1.55

    # ---- kinds
    def _counter(self, t):
        self._panel(t / 0.3)
        v = self.start + (self.value - self.start) * _out(t / 1.7)
        show = lambda x: f"{self.prefix}{_number(x, self.decimals)}{self.suffix}"  # noqa: E731
        widest = max(show(self.value), show(self.start), key=len)
        f = _fit(widest, "black", round(self.h * (0.5 if self.title else 0.66)), self.w * 0.88)
        self._write((self.w / 2, self.h * (0.42 if self.title else 0.5)), show(self.value if t >= 1.75 else v), f, self.color, anchor="mm")
        if self.title:
            self._write((self.w / 2, self.h * 0.8), self.title, _fit(self.title, "bold", round(self.h * 0.14), self.w * 0.88), a=_out(t / 0.5), anchor="mm")

    def _bar_chart(self, t):
        self._panel(t / 0.3)
        top, pad, count = self._head(t), self.u * 0.08, len(self.items)
        room = (self.h - top - pad) / count
        size = round(min(room * 0.42, self.h * 0.07))
        names = min(self.w * 0.34, max(font("bold", size).getlength(str(i["label"])) for i in self.items) + pad * 0.5)
        most = max(abs(i["value"]) for i in self.items) or 1
        ends = max(font("black", size).getlength(_number(i["value"], self.decimals) + self.suffix) for i in self.items) + pad * 0.4
        for k, it in enumerate(self.items):
            p, y = _out((t - 0.2 - 0.12 * k) / 0.9), top + room * (k + 0.5)
            self._write((pad, y), str(it["label"]), _fit(str(it["label"]), "bold", size, names - pad * 0.3), a=min(1, p * 2), anchor="lm")
            x0, full = pad + names, self.w - 2 * pad - names - ends
            length = max(2, full * abs(it["value"]) / most * p)
            if p > 0:
                self.d.rounded_rectangle([x0, y - room * 0.28, x0 + length, y + room * 0.28], min(room * 0.14, length / 2), fill=_rgba(it.get("color") or self.colors[k % len(self.colors)]))
                self._write((x0 + length + pad * 0.2, y), _number(it["value"] * (1 if p > 0.999 else p), self.decimals) + self.suffix, font("black", size), anchor="lm")

    def _line_chart(self, t):
        self._panel(t / 0.3)
        top, pad = self._head(t), self.u * 0.1
        small = round(self.h * 0.055)
        x0, x1, y0, y1 = pad * 1.3, self.w - pad * 1.3, top + small * 1.8, self.h - pad - small * 1.5
        vals = [i["value"] for i in self.items]
        low, high = min(0, *vals), max(vals)
        pts = [(x0 + (x1 - x0) * k / (len(vals) - 1), y1 - (y1 - y0) * (v - low) / ((high - low) or 1)) for k, v in enumerate(vals)]
        for g in range(4):
            y = y1 - (y1 - y0) * g / 3
            self.d.line([x0, y, x1, y], _rgba("#8A93A6", 0.35), max(1, SCALE))
        p = _out((t - 0.2) / 1.5) * (len(pts) - 1)
        whole = min(int(p), len(pts) - 1)
        path = pts[:whole + 1]
        if whole < len(pts) - 1:
            a, b, q = pts[whole], pts[whole + 1], p - whole
            path = [*path, (a[0] + (b[0] - a[0]) * q, a[1] + (b[1] - a[1]) * q)]
        thick = max(4, round(self.u * 0.016))
        if len(path) > 1:
            shade = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
            ImageDraw.Draw(shade).polygon([*path, (path[-1][0], y1), (path[0][0], y1)], _rgba(self.color, 0.18))
            self.img.alpha_composite(shade)
            self.d.line(path, _rgba(self.color), thick, "curve")
        every = max(1, math.ceil(len(pts) / 8))
        for k, (x, y) in enumerate(pts[:whole + 1]):
            r = thick * 1.25
            self.d.ellipse([x - r, y - r, x + r, y + r], _rgba(self.color))
            if k % every == 0 or k == len(pts) - 1:
                self._write((x, y1 + small * 0.5), str(self.items[k]["label"]), _fit(str(self.items[k]["label"]), "plain", small, (x1 - x0) / min(len(pts), 8)), anchor="ma")
            if vals[k] == high or k == len(pts) - 1:
                self._write((x, y - small * 0.7), _number(vals[k], self.decimals) + self.suffix, font("black", small), anchor="ms")

    def _donut_chart(self, t):
        self._panel(t / 0.3)
        top, pad = self._head(t), self.u * 0.08
        r = min(self.h - top - pad, self.w * 0.48) / 2
        cx, cy = pad + r, top + r
        total, a = sum(max(0, i["value"]) for i in self.items) or 1, -90.0
        sweep = 360 * _out((t - 0.15) / 1.4)
        room = (self.h - top - pad) / len(self.items)
        size = round(min(room * 0.5, self.h * 0.07))
        for k, it in enumerate(self.items):
            share, c = max(0, it["value"]) / total, it.get("color") or self.colors[k % len(self.colors)]
            b = min(a + 360 * share, -90 + sweep)
            if b > a:
                self.d.arc([cx - r, cy - r, cx + r, cy + r], a, b, _rgba(c), round(r * 0.36))
            a += 360 * share
            p, y, x = _out((t - 0.3 - 0.12 * k) / 0.5), top + room * (k + 0.5), pad * 2 + 2 * r
            if p > 0:
                self.d.rounded_rectangle([x, y - size * 0.35, x + size * 0.7, y + size * 0.35], size * 0.15, _rgba(c, p))
                line = f"{it['label']}  {share:.0%}"
                self._write((x + size, y), line, _fit(line, "bold", size, self.w - x - size - pad * 0.5), a=p, anchor="lm")

    def _progress_bar(self, t):
        self._panel(t / 0.3)
        pad, p = self.h * 0.2, _out((t - 0.1) / 1.6)
        f = _fit(self.title or "0", "bold", round(self.h * 0.26), self.w * 0.68)
        self._write((pad, pad * 0.8), self.title, f)
        self._write((self.w - pad, pad * 0.8), f"{self.value * p:.0f}%", font("black", round(self.h * 0.26)), self.color, anchor="ra")
        y0, y1 = self.h * 0.6, self.h * 0.82
        r, full = (y1 - y0) / 2, self.w - 2 * pad
        self.d.rounded_rectangle([pad, y0, self.w - pad, y1], r, _rgba("#8A93A6", 0.35))
        self.d.rounded_rectangle([pad, y0, pad + max(2 * r, full * self.value / 100 * p), y1], r, _rgba(self.color))

    def _progress_ring(self, t):
        p, r = _out((t - 0.1) / 1.6), self.u * 0.46
        cx, cy, thick = self.w / 2, self.h / 2, round(self.u * 0.09)
        box = [cx - r, cy - r, cx + r, cy + r]
        if self.panel:
            self.d.ellipse(box, _rgba(self.panel, self.glass * _out(t / 0.3)))
        self.d.arc(box, 0, 360, _rgba("#8A93A6", 0.35), thick)
        self.d.arc(box, -90, -90 + 360 * self.value / 100 * p, _rgba(self.color), thick)
        self._write((cx, cy - (r * 0.1 if self.title else 0)), f"{self.value * p:.0f}%", font("black", round(r * 0.55)), anchor="mm")
        self._write((cx, cy + r * 0.36), self.title, _fit(self.title or " ", "bold", round(r * 0.2), r * 1.3), anchor="mm")

    def _countdown(self, t):
        t *= self.pace
        left = self.length - t
        number, part, r = max(1, math.ceil(left - 1e-6)), (self.length - left) % 1 if float(self.length).is_integer() else 1 - (left % 1), self.u * 0.46
        cx, cy = self.w / 2, self.h / 2
        if self.panel:
            self.d.ellipse([cx - r, cy - r, cx + r, cy + r], _rgba(self.panel, self.glass))
        self.d.arc([cx - r, cy - r, cx + r, cy + r], -90, -90 + 360 * (1 - part), _rgba(self.color), round(self.u * 0.06))
        size = round(r * 1.05 * (1.35 - 0.35 * _out(part / 0.3)) * (0.75 if number > 9 else 1))
        self._write((cx, cy), str(number), font("black", size), anchor="mm")

    def _checklist(self, t):
        self._panel(t / 0.3)
        top, pad, count = self._head(t), self.u * 0.08, len(self.items)
        room = (self.h - top - pad) / count
        size = round(min(room * 0.5, self.h * 0.08))
        gap = max(0.25, min(0.9, (self.length / self.pace - 1.2) / count))
        for k, it in enumerate(self.items):
            a, y = _out((t - 0.15 - 0.08 * k) / 0.35), top + room * (k + 0.5)
            r, x, done = size * 0.55, pad + size * 0.55, _over((t - 0.6 - gap * k) / 0.35)
            if a <= 0:
                continue
            self.d.ellipse([x - r, y - r, x + r, y + r], outline=_rgba(self.color, a), width=max(2, round(size * 0.08)))
            if done > 0.02:
                q = r * done
                self.d.ellipse([x - q, y - q, x + q, y + q], _rgba(self.color))
                self.d.line([(x - q * 0.45, y), (x - q * 0.1, y + q * 0.38), (x + q * 0.5, y - q * 0.35)], _rgba(self.panel or "#14181F"), max(3, round(size * 0.13)), "curve")
            self._write((pad + size * 1.7, y), str(it["label"]), _fit(str(it["label"]), "bold", size, self.w - pad * 2 - size * 1.7), a=a, anchor="lm")

    def _chat(self, t):
        t *= self.pace
        size, pad = round(min(self.w * 0.052, self.h * 0.05)), self.w * 0.03
        f, gap = font("plain", size), max(0.35, min(1.6, (self.length - 0.8) / len(self.items)))
        y, rows = 0.0, []
        for k, it in enumerate(self.items):
            age = t - 0.15 - gap * k
            if age < 0:
                break
            lines = _wrap(str(it["label"]), f, self.w * 0.68)
            bw, bh = max(f.getlength(x) for x in lines) + size * 1.5, len(lines) * size * 1.35 + size * 0.95
            rows.append((y, bw, bh, lines, bool(it.get("me")), age))
            y += (bh + size * 0.55) * _out(age / 0.25)
        lift = max(0.0, y - self.h)  # older messages scroll away
        for top, bw, bh, lines, me, age in rows:
            p = _over(age / 0.3)
            x0 = self.w - pad - bw if me else pad
            layer = Image.new("RGBA", (round(bw) + 2, round(bh) + 2), (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            d.rounded_rectangle([0, 0, bw, bh], size * 0.75, _rgba(self.color if me else (self.panel or "#2A303C"), 1 if me else max(0.92, self.glass)))
            dark = sum(c * k for c, k in zip(_rgba(self.color), (0.3, 0.59, 0.11, 0))) > 140
            for j, line in enumerate(lines):
                d.text((size * 0.75, size * 0.4 + j * size * 1.35), line, _rgba("#101418" if me and dark else "#FFFFFF" if me else self.ink), f)
            if p < 0.999:
                layer = layer.resize((max(1, round(layer.width * max(0.05, p))), max(1, round(layer.height * max(0.05, p)))), Image.BILINEAR)
            at = (round(x0 + (bw - layer.width if me else 0)), round(top - lift + (bh - layer.height)))
            if at[1] + layer.height > 0:
                self.img.alpha_composite(layer, (max(0, at[0]), max(0, at[1])), (max(0, -at[0]), max(0, -at[1])))

    def _code(self, t):
        t *= self.pace
        self._panel(t / 0.25)
        pad = self.u * 0.07
        for k, c in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
            r = pad * 0.17
            self.d.ellipse([pad + k * r * 3.4, pad * 0.55, pad + k * r * 3.4 + 2 * r, pad * 0.55 + 2 * r], _rgba(c))
        self._write((self.w / 2, pad * 0.72), self.title, font("plain", round(pad * 0.5)), "#9AA4B8", anchor="mm")
        rows = self.text.split("\n")
        size = round(min((self.h - pad * 2.6) / max(4, len(rows)) / 1.4, self.h * 0.075))
        f = _fit(max(rows, key=len) or " ", "code", size, self.w - 2 * pad)
        shown = round(len(self.text) * min(1.0, max(0.0, (t - 0.25) / max(0.4, min(self.length * 0.75, len(self.text) * 0.045)))))
        y, left = pad * 1.6, shown
        for row in rows:
            part = row[:max(0, left)]
            mute = part.lstrip().startswith(("#", "//"))
            x = pad
            for j, piece in enumerate(part.split(" ")):
                colour = "#7F8AA3" if mute else self.color if (j == 0 and part[:1].strip()) or piece[:1] in "\"'$>" and piece else self.ink
                self._write((x, y), piece, f, colour)
                x += f.getlength(piece + " ")
            if 0 <= left <= len(row) and t % 0.9 < 0.55:
                self.d.rectangle([pad + f.getlength(part), y + f.size * 0.1, pad + f.getlength(part) + f.size * 0.5, y + f.size * 1.15], _rgba(self.color))
            left -= len(row) + 1
            if left < 0:
                break
            y += f.size * 1.4

    def _lower_third(self, t):
        bar, p, q = self.h * 0.07, _out(t / 0.45), _out((t - 0.18) / 0.6)
        pad = self.h * 0.16
        name = _fit(self.title, "black", round(self.h * 0.4), self.w - bar - 2 * pad)
        role = _fit(self.text or " ", "bold", round(self.h * 0.22), self.w - bar - 2 * pad)
        need = min(self.w, bar + 2 * pad + max(name.getlength(self.title), role.getlength(self.text)))
        if self.panel and q > 0:
            self.d.rectangle([bar, 0, bar + (need - bar) * q, self.h - 1], _rgba(self.panel, self.glass))
        words = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(words)
        d.text((bar + pad - (1 - q) * self.w * 0.1, self.h * (0.36 if self.text else 0.5)), self.title, _rgba(self.ink), name, "lm")
        d.text((bar + pad - (1 - _out((t - 0.35) / 0.6)) * self.w * 0.1, self.h * 0.75), self.text, _rgba(self.color), role, "lm")
        shown = Image.new("RGBA", self.img.size, (0, 0, 0, 0))  # the words slide out from behind the bar
        edge = round(bar + (need - bar) * q)
        shown.paste(words.crop((round(bar), 0, max(round(bar) + 1, edge), self.h)), (round(bar), 0))
        self.img.alpha_composite(shown)
        self.d.rectangle([0, self.h * (1 - p) / 2, bar, self.h * (1 + p) / 2], _rgba(self.color))

    def _quote(self, t):
        t *= self.pace
        self._panel(t / 0.3)
        pad = self.u * 0.1
        size = round(self.h * 0.15)
        foot = self.h * 0.16 if self.title else 0
        while True:
            f = font("bold", size)
            lines = _wrap(self.text, f, self.w - 2 * pad)
            if size <= 10 or (len(lines) * size * 1.3 <= self.h - 2.6 * pad - foot and max(f.getlength(x) for x in lines) <= self.w - 2 * pad):
                break
            size = int(size * 0.93)
        self._write((pad * 0.8, pad * 0.1), "\u201c", font("black", round(self.h * 0.34)), self.color, _out(t / 0.3))
        words = len(self.text.split())
        each, k, y = min(0.16, self.length * 0.5 / max(1, words)), 0, pad * 1.9
        for line in lines:
            x = pad
            for w in line.split():
                self._write((x, y), w, f, a=_out((t - 0.25 - each * k) / 0.3))
                x += f.getlength(w + " ")
                k += 1
            y += size * 1.3
        if self.title:
            self._write((pad, self.h - pad), self.title, _fit(self.title, "bold", round(self.h * 0.075), self.w - 2 * pad), self.color, _out((t - 0.3 - each * words) / 0.4), "ls")

    def _button(self, t):
        hit, p = 1.25, _over(t / 0.4)
        press = 1 - 0.07 * max(0.0, 1 - abs(t - hit) / 0.12)
        hw, hh = self.w * 0.44 * max(0.02, p) * press, self.h * 0.36 * max(0.02, p) * press
        cx, cy = self.w / 2, self.h / 2
        after = t > hit
        dark = sum(c * k for c, k in zip(_rgba(self.color), (0.3, 0.59, 0.11, 0))) > 140
        self.d.rounded_rectangle([cx - hw, cy - hh, cx + hw, cy + hh], hh * 0.9, _rgba(self.color if not after else "#4DD599"))
        if p > 0.5:
            self._write((cx, cy), self.text, _fit(self.text, "black", max(8, round(hh * 0.95)), hw * 1.6), "#101418" if dark or after else "#FFFFFF", anchor="mm")
        q = _out((t - 0.5) / 0.6)
        if t > 0.5:
            x, y, s = cx + hw * 0.55 + (1 - q) * self.w * 0.3, cy + hh * 0.3 + (1 - q) * self.h * 0.5, self.h * 0.34
            arrow = [(0, 0), (0, 0.9), (0.2, 0.72), (0.33, 1.02), (0.47, 0.96), (0.34, 0.66), (0.62, 0.64)]
            self.d.polygon([(x + a * s, y + b * s) for a, b in arrow], _rgba("#FFFFFF"), _rgba("#101418"), max(2, round(s * 0.06)))

    def _fall(self, t, speed, sway):
        for b in self.bits:
            y = (b[1] * 1.3 + t * speed * (0.6 + 0.8 * b[2])) % 1.3 - 0.15
            yield (b[0] + sway * math.sin(t * (1 + 2 * b[3]) + b[4] * 6.3)) * self.w, y * self.h, b

    def _confetti(self, t):
        t *= self.pace
        for b in self.bits:  # everything starts above the picture and falls out of it
            y = -0.08 - 0.5 * b[1] + t * (0.45 + 0.45 * b[2])
            if -0.1 < y < 1.1:
                x, s = (b[0] + 0.03 * math.sin(t * (2 + 3 * b[3]) + b[4] * 6)) * self.w, self.u * (0.008 + 0.01 * b[5])
                a, thin = t * (2 + 5 * b[6]) + b[4] * 6, abs(math.cos(t * (3 + 4 * b[7]) + b[3] * 6)) * 0.85 + 0.15
                dx, dy = (math.cos(a) * s, math.sin(a) * s), (-math.sin(a) * s * 0.6 * thin, math.cos(a) * s * 0.6 * thin)
                y *= self.h
                self.d.polygon([(x + i * dx[0] + j * dy[0], y + i * dx[1] + j * dy[1]) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))], _rgba(self.colors[int(b[4] * len(self.colors)) % len(self.colors)]))

    def _snow(self, t):
        for x, y, b in self._fall(t * self.pace, 0.13, 0.02):
            r = self.u * (0.002 + 0.006 * b[5])
            self.d.ellipse([x - r, y - r, x + r, y + r], _rgba("#FFFFFF", 0.45 + 0.5 * b[6]))

    def _sparks(self, t):
        for x, y, b in self._fall(t * self.pace, 0.22, 0.03):
            r, y = self.u * (0.0015 + 0.0035 * b[5]), self.h - y
            self.d.ellipse([x - 3 * r, y - 3 * r, x + 3 * r, y + 3 * r], _rgba(self.color, 0.16))
            self.d.ellipse([x - r, y - r, x + r, y + r], _rgba(self.color, 0.55 + 0.45 * math.sin(t * 9 * b[6] + b[7] * 6)))


def save(graphic: Graphic, fps: float, out: Path, cancel: threading.Event | None = None, progress: Callable[[str, float | None], None] = lambda m, p: None) -> None:
    """Draw every frame into a lossless video that keeps its transparency."""
    count, w, h = max(1, round(graphic.length * fps)), graphic.w // SCALE, graphic.h // SCALE
    proc = subprocess.Popen([ffmpeg_path(), "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", f"{fps:g}", "-i", "pipe:0", "-c:v", "qtrle", "-pix_fmt", "argb", "-f", "mov", str(out)],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = b""
    try:
        for k in range(count):
            if cancel is not None and cancel.is_set():
                raise Cancelled("Cancelled.")
            if not data or graphic.moving((k - 1) / fps):
                data = graphic.draw(k / fps).tobytes()
            proc.stdin.write(data)
            if k % 10 == 0:
                progress("Drawing", 100 * k / count)
        proc.stdin.close()
        if proc.wait(120):
            raise MediaError("The graphic could not be saved.")
    except OSError:
        raise MediaError("The graphic could not be saved.") from None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
