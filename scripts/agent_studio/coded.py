"""Filming code: an AI's HTML, CSS, JavaScript or GLSL drawn frame by frame in the browser already on this computer.

The code is untrusted. It runs inside the browser's own sandbox, in a throw-away profile, with no network (a dead proxy, loopback included, and a
content policy that forbids every connection), so it cannot reach the internet, this dashboard or any file. Time is ours: the page sees a clock that
moves one frame at a time, so the same code always gives the same film however slow the computer is.
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from .media import Cancelled, MediaError, ffmpeg_path

POLICY = "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; form-action 'none'; base-uri 'none'"
STEP_LIMIT = 20.0  # seconds one frame may take before the code counts as stuck
_busy = threading.Semaphore(2)

CLOCK = r"""
(() => {
  const real = { raf: requestAnimationFrame.bind(window), set: setTimeout.bind(window), D: Date };
  let now = 0, id = 1, seed = 20240501, rafs = [], timers = []; const first = new Map(), base = 1700000000000;
  Math.random = () => { seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  performance.now = () => now;
  window.Date = class extends real.D { constructor(...a) { a.length ? super(...a) : super(base + now); } static now() { return base + now; } };
  window.requestAnimationFrame = (f) => { rafs.push([id, f]); return id++; };
  window.cancelAnimationFrame = (i) => { rafs = rafs.filter((r) => r[0] !== i); };
  window.setTimeout = (f, ms = 0, ...a) => { timers.push({ i: id, at: now + Math.max(0, +ms || 0), f, a }); return id++; };
  window.setInterval = (f, ms = 0, ...a) => { const every = Math.max(1, +ms || 0); timers.push({ i: id, at: now + every, f, a, every }); return id++; };
  window.clearTimeout = window.clearInterval = (i) => { timers = timers.filter((t) => t.i !== i); };
  window.alert = window.confirm = window.prompt = window.print = window.open = () => null;
  const problems = []; window.__problems = problems;
  const note = (m) => { if (problems.length < 12) problems.push(String(m).slice(0, 300)); };
  addEventListener("error", (e) => note(e.message ? `${e.message} (line ${e.lineno - window.__offset})` : "An image or font could not be loaded."), true);
  addEventListener("unhandledrejection", (e) => note(e.reason && e.reason.message || e.reason));
  addEventListener("securitypolicyviolation", (e) => note(`Blocked: ${e.violatedDirective} ${String(e.blockedURI).slice(0, 80)}. Code here has no network; pass pictures with media_ids.`));
  const said = console.error; console.error = (...a) => { note(a.join(" ")); said.apply(console, a); };
  window.__seek = async (ms) => {
    for (let guard = 0; guard < 20000; guard++) {
      const due = timers.filter((t) => t.at <= ms).sort((a, b) => a.at - b.at || a.i - b.i)[0];
      if (!due) break;
      now = Math.max(now, due.at);
      if (due.every) due.at += due.every; else timers = timers.filter((t) => t !== due);
      try { typeof due.f === "function" ? due.f(...due.a) : (0, eval)(due.f); } catch (e) { note(e.message); }
    }
    now = ms;
    studio.time = ms / 1000; studio.progress = Math.min(1, studio.time / studio.duration);
    const run = rafs; rafs = [];
    for (const [, f] of run) { try { f(now); } catch (e) { note(e.message); } }
    if (typeof window.draw === "function") { try { await window.draw(studio.time, studio.progress); } catch (e) { note(e.message); } }
    for (const a of document.getAnimations()) { if (!first.has(a)) { first.set(a, now); } a.pause(); a.currentTime = now - first.get(a); }
    for (const s of document.querySelectorAll("svg")) { if (s.pauseAnimations) { s.pauseAnimations(); s.setCurrentTime(now / 1000); } }
    await new Promise((r) => real.set(r, 0));
  };
  window.__ready = async () => {
    if (document.fonts) await document.fonts.ready;
    await Promise.all([...document.images].map((i) => i.decode().catch(() => 0)));
    await new Promise((r) => real.set(r, 30));
    for (const q of document.getAnimations()) first.set(q, 0);  // what is there from the beginning starts at zero
  };
})();
"""

SHADER_PAGE = r"""<canvas id="c" style="display:block;width:100vw;height:100vh"></canvas><script>
const c = document.getElementById("c"); c.width = studio.width; c.height = studio.height;
const gl = c.getContext("webgl2", { preserveDrawingBuffer: true, premultipliedAlpha: false });
window.__fail = "";
const make = (kind, src) => { const s = gl.createShader(kind); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) window.__fail = gl.getShaderInfoLog(s) || "The shader does not compile."; return s; };
let prog, where = {};
if (!gl) window.__fail = "This browser cannot draw shaders."; else {
  prog = gl.createProgram();
  gl.attachShader(prog, make(gl.VERTEX_SHADER, "#version 300 es\nin vec2 p; void main(){ gl_Position = vec4(p,0.,1.); }"));
  gl.attachShader(prog, make(gl.FRAGMENT_SHADER, studio.shader));
  if (!window.__fail) { gl.linkProgram(prog); if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) window.__fail = gl.getProgramInfoLog(prog); }
  if (!window.__fail) {
    gl.useProgram(prog); gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1,3,-1,-1,3]), gl.STATIC_DRAW);
    const a = gl.getAttribLocation(prog, "p"); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture()); gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([0, 0, 0, 255]));
    for (const n of ["time", "progress", "duration", "resolution", "amount", "color1", "color2", "color3", "film"]) where[n] = gl.getUniformLocation(prog, n);
    gl.viewport(0, 0, c.width, c.height); gl.uniform2f(where.resolution, c.width, c.height); gl.uniform1f(where.duration, studio.duration); gl.uniform1f(where.amount, studio.params.amount ?? 0.5); gl.uniform1i(where.film, 0);
    ["color1", "color2", "color3"].forEach((n, i) => { const h = (studio.params.colors || [])[i] || "#000000"; gl.uniform3f(where[n], ...[1, 3, 5].map((k) => parseInt(h.slice(k, k + 2), 16) / 255)); });
  }
}
function draw(t, p) { if (window.__fail) return; gl.uniform1f(where.time, t); gl.uniform1f(where.progress, p); gl.drawArrays(gl.TRIANGLES, 0, 3); }
window.__film = async (frames, t0, fps) => { const out = []; for (let k = 0; k < frames.length; k++) { const i = new Image(); i.src = "data:image/jpeg;base64," + frames[k]; await i.decode(); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, i); const t = t0 + k / fps; draw(t, Math.min(1, t / studio.duration)); out.push(c.toDataURL("image/jpeg", 0.95).slice(23)); } return out; };
</script>"""
SHADER_HEAD = """#version 300 es
precision highp float;
uniform float time, progress, duration, amount;
uniform vec2 resolution;
uniform vec3 color1, color2, color3;
uniform sampler2D film;
out vec4 result;
float random(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) { vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f); return mix(mix(random(i), random(i + vec2(1, 0)), f.x), mix(random(i + vec2(0, 1)), random(i + vec2(1, 1)), f.x), f.y); }
float clouds(vec2 p) { float v = 0., a = .5; for (int i = 0; i < 5; i++) { v += a * noise(p); p = p * 2.03 + 17.; a *= .5; } return v; }
vec4 look(vec2 uv) { return texture(film, clamp(uv, 0., 1.)); }
vec3 blend3(float t) { t = clamp(t, 0., 1.); return t < .5 ? mix(color1, color2, t * 2.) : mix(color2, color3, t * 2. - 1.); }
#line 1
"""
SHADER_TAIL = "\nvoid main() { vec2 uv = gl_FragCoord.xy / resolution; result = vec4(effect(uv).rgb, 1.); }\n"


def browser_path() -> str:
    roots = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    for tail in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe", "Chromium/Application/chrome.exe"):
        for root in roots:
            if root and (Path(root) / tail).is_file():
                return str(Path(root) / tail)
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        if found := shutil.which(name):
            return found
    raise MediaError("Coded animations are drawn by Chrome or Edge, and neither is installed.")


class Slow(MediaError):
    """The page did not answer in time."""


class Page:
    """One sandboxed browser page of a fixed size. Use it in a with block; the browser is always closed."""

    def __init__(self, w: int, h: int, cancel: threading.Event | None = None) -> None:
        self.w, self.h, self.cancel, self.count, self.used = w, h, cancel, 0, False
        self.proc: subprocess.Popen | None = None
        self.link: Any = None

    def __enter__(self) -> "Page":
        from websockets.sync.client import connect

        exe = browser_path()
        while not _busy.acquire(timeout=0.5):
            if self.cancel is not None and self.cancel.is_set():
                raise Cancelled("Cancelled.")
        self.home = tempfile.mkdtemp(prefix="studio_page_")
        try:
            self.proc = subprocess.Popen([exe, "--headless=new", "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1", f"--user-data-dir={self.home}", f"--window-size={max(960, self.w)},{max(700, self.h + 160)}",  # a tiny window counts as hidden and is painted once a second
                                         
                                          "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=<-loopback>", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--webrtc-ip-handling-policy=disable_non_proxied_udp",
                                          "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-background-networking", "--disable-component-update", "--disable-default-apps",
                                          "--disable-domain-reliability", "--disable-breakpad", "--mute-audio", "--hide-scrollbars", "--force-device-scale-factor=1", "--force-color-profile=srgb",
                                          "--disable-gpu-compositing", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--disable-features=CalculateNativeWinOcclusion,PaintHolding,Translate,OptimizationHints,MediaRouter", "about:blank"],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            told, deadline = Path(self.home) / "DevToolsActivePort", time.monotonic() + 40
            while True:
                lines = told.read_text().split("\n") if told.is_file() else []
                if len(lines) >= 2 and lines[1]:
                    break
                if time.monotonic() > deadline or self.proc.poll() is not None:
                    raise MediaError("The browser that draws coded animations did not start.")
                time.sleep(0.05)
            self.door = connect(f"ws://127.0.0.1:{lines[0]}{lines[1]}", max_size=None, open_timeout=20, proxy=None)
            self.link = self.door.__enter__()
            self.session = None
            target = next(t for t in self.ask("Target.getTargets")["targetInfos"] if t["type"] == "page")
            self.session = self.ask("Target.attachToTarget", targetId=target["targetId"], flatten=True)["sessionId"]
            self.ask("Page.enable")
            self.ask("Emulation.setDeviceMetricsOverride", width=self.w, height=self.h, deviceScaleFactor=1, mobile=False)
            self.ask("Emulation.setDefaultBackgroundColorOverride", color={"r": 0, "g": 0, "b": 0, "a": 0})
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_: Any) -> None:
        try:
            if self.link is not None:
                self.session = None
                self.link.send(json.dumps({"id": 10**9, "method": "Browser.close"}))
                self.door.__exit__(None, None, None)
        except Exception:
            pass  # it is being shut down either way
        try:
            self._end()
        finally:
            _busy.release()  # whatever happened, the next animation must get its turn

    def _end(self) -> None:
        """Close only the browser started above, harder each time, then remove its profile."""
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for step in range(3) if self.proc is not None else ():
            try:
                self.proc.wait((4, 6, 10)[step])
                break
            except subprocess.TimeoutExpired:
                if step == 0 and os.name == "nt":
                    try:
                        subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True, timeout=15, creationflags=flags)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                else:
                    self.proc.kill()
        for _try in range(25):
            shutil.rmtree(self.home, ignore_errors=True)
            if not Path(self.home).exists():
                break
            time.sleep(0.2)

    def ask(self, method: str, limit: float = STEP_LIMIT, **params: Any) -> dict[str, Any]:
        self.count += 1
        self.link.send(json.dumps({"id": self.count, "method": method, "params": params, **({"sessionId": self.session} if self.session else {})}))
        deadline = time.monotonic() + limit
        while True:
            if self.cancel is not None and self.cancel.is_set():
                raise Cancelled("Cancelled.")
            try:
                msg = json.loads(self.link.recv(timeout=0.5))
            except TimeoutError:
                if time.monotonic() > deadline:
                    raise Slow(f"The code took more than {limit:.0f} seconds over one frame. Look for an endless loop, or draw less.") from None
                continue
            except Exception:
                raise MediaError("The code made the browser page crash. Use less memory or simpler drawing.") from None
            if msg.get("method") == "Inspector.targetCrashed":
                raise MediaError("The code made the browser page crash. Use less memory or simpler drawing.")
            if msg.get("id") == self.count:
                if "error" in msg:
                    raise MediaError(f"The browser refused: {msg['error'].get('message', '')[:200]}")
                return msg["result"]

    def js(self, code: str, limit: float = STEP_LIMIT) -> Any:
        res = self.ask("Runtime.evaluate", limit, expression=code, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in res:
            d = res["exceptionDetails"]
            raise MediaError(f"The code failed: {(d.get('exception') or {}).get('description', d.get('text', ''))[:400]}")
        return res["result"].get("value")

    def load(self, html: str, duration: float, fps: float, params: dict[str, Any] | None = None, media: dict[str, str] | None = None, shader: str | None = None) -> None:
        facts = {"width": self.w, "height": self.h, "duration": duration, "fps": fps, "time": 0, "progress": 0, "params": params or {}, "media": media or {}, **({"shader": shader} if shader else {})}
        told = json.dumps(facts).replace("</", "<\\/").replace("<!--", "<\\!--")
        head = (f'<!DOCTYPE html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{POLICY}"><script>window.studio = {told};{CLOCK}</script>'
                "<style>html,body{margin:0;width:100%;height:100%;overflow:hidden;background:transparent;font-family:'Segoe UI','Nirmala UI',sans-serif}</style>\n")
        if self.used:  # a new document would share the old one's window, and with it the stopped clock
            self.ask("Page.navigate", url="about:blank")
            deadline = time.monotonic() + 10
            while self.js("typeof window.studio") != "undefined" and time.monotonic() < deadline:
                time.sleep(0.02)
        self.used = True
        frame = self.ask("Page.getFrameTree")["frameTree"]["frame"]["id"]
        self.ask("Page.setDocumentContent", 40, frameId=frame, html=head + f"<script>window.__offset = {head.count(chr(10))};</script>" + html)
        self.js("window.__ready ? window.__ready() : Promise.reject(new Error('The page replaced itself. Do not use document.write or change location.'))", 40)

    def frame(self, t: float, see: bool = True) -> bytes:
        """Move the clock to t and, if wanted, take the picture as PNG."""
        self.js(f"window.__seek({t * 1000:.4f})")
        if not see:
            return b""
        for limit in (5, 15, 40):  # should the browser lose a picture, asking again works
            try:
                return base64.b64decode(self.ask("Page.captureScreenshot", limit, format="png", optimizeForSpeed=True)["data"])
            except Slow:
                if limit == 40:
                    raise
        return b""

    def problems(self) -> list[str]:
        return list(dict.fromkeys(self.js("window.__problems") or []))


def _film(out: Path, fps: float, clear: bool, feed: Iterator[bytes], kind: str = "png") -> None:
    codec = ["-c:v", "qtrle", "-pix_fmt", "argb", "-f", "mov"] if clear else ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-f", "mp4"]
    proc = subprocess.Popen([ffmpeg_path(), "-v", "error", "-nostdin", "-y", "-f", "image2pipe", "-c:v", kind, "-framerate", f"{fps:g}", "-i", "pipe:0", *codec, str(out)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for data in feed:
            proc.stdin.write(data)
        proc.stdin.close()
        if proc.wait(180):
            raise MediaError("The animation could not be saved.")
    except OSError:
        raise MediaError("The animation could not be saved.") from None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def film_page(html: str, out: Path, w: int, h: int, duration: float, fps: float, clear: bool, *, params: dict[str, Any] | None = None, media: dict[str, str] | None = None,
              cancel: threading.Event | None = None, progress: Callable[[str, float | None], None] = lambda m, p: None) -> list[str]:
    """Film a page into out. Returns what went wrong inside the code, if anything."""
    count = max(1, round(duration * fps))
    with Page(w, h, cancel) as page:
        page.load(html, duration, fps, params, media)

        def frames() -> Iterator[bytes]:
            for k in range(count):
                if k % 5 == 0:
                    progress("Filming the animation", 100 * k / count)
                yield page.frame(k / fps)
        _film(out, fps, clear, frames())
        return page.problems()


def try_page(html: str, w: int, h: int, duration: float, fps: float, times: list[float], *, params: dict[str, Any] | None = None, media: dict[str, str] | None = None, cancel: threading.Event | None = None) -> tuple[list[tuple[float, bytes]], list[str]]:
    """A few frames only. The frames between are run too, because most code counts on seeing every one."""
    want = {min(round(duration * fps) - 1, round(t * fps)) for t in times}
    with Page(w, h, cancel) as page:
        page.load(html, duration, fps, params, media)
        seen = [(k / fps, page.frame(k / fps)) if k in want else page.frame(k / fps, False) for k in range(max(want) + 1)]
        return [s for s in seen if s], page.problems()


def draw_svg(path: Path, out: Path) -> None:
    """An SVG as a see-through PNG. It is shown as a picture, where scripts and outside links never run."""
    if path.stat().st_size > 8 * 1024 * 1024:
        raise MediaError("The SVG is too large (8 MB at most).")
    data = "data:image/svg+xml;base64," + base64.b64encode(path.read_bytes()).decode()
    with Page(1600, 1600) as page:
        page.load('<img id="i" style="position:absolute;left:0;top:0"><script>i.src=studio.media.it</script>', 1, 30, None, {"it": data})
        size = page.js("i.decode().then(() => [i.naturalWidth, i.naturalHeight], () => null)")
        if not size or min(size) <= 0:
            raise MediaError(f"{path.name} is not a valid SVG.")
        k = 1600 / max(size)
        w, h = (max(2, round(v * k / 2) * 2) for v in size)
        page.js(f"i.style.width='{w}px';i.style.height='{h}px';1")
        from PIL import Image

        with Image.open(io.BytesIO(page.frame(0))) as img:
            img.crop((0, 0, w, h)).save(out)


def shader_source(code: str) -> str:
    if "effect" not in code:
        raise MediaError("The shader must define: vec4 effect(vec2 uv) { ... }")
    return SHADER_HEAD + code + SHADER_TAIL


def _shader_page(page: Page, code: str, duration: float, fps: float, params: dict[str, Any]) -> None:
    page.load(SHADER_PAGE, duration, fps, params, None, shader_source(code))
    if fail := page.js("window.__fail"):
        raise MediaError(f"The shader does not compile: {str(fail).strip()[:600]}")


def film_shader(code: str, out: Path, w: int, h: int, duration: float, fps: float, params: dict[str, Any], *, cancel: threading.Event | None = None, progress: Callable[[str, float | None], None] = lambda m, p: None) -> None:
    """A moving picture made by a shader alone."""
    count = max(1, round(duration * fps))
    with Page(w, h, cancel) as page:
        _shader_page(page, code, duration, fps, params)

        def frames() -> Iterator[bytes]:
            for a in range(0, count, 6):
                progress("Filming the shader", 100 * a / count)
                for data in page.js(f"(() => {{ const out = []; for (let k = {a}; k < {min(count, a + 6)}; k++) {{ const t = k / {fps}; draw(t, Math.min(1, t / {duration})); out.push(c.toDataURL('image/jpeg', 0.97).slice(23)); }} return out; }})()", 60):
                    yield base64.b64decode(data)
        _film(out, fps, False, frames(), "mjpeg")


def _jpegs(stream: Any) -> Iterator[bytes]:
    """Single pictures out of FFmpeg's mjpeg stream."""
    buf = b""
    while chunk := stream.read(1 << 18):
        buf += chunk
        while (end := buf.find(b"\xff\xd9")) >= 0:
            yield buf[:end + 2]
            buf = buf[end + 2:]


def shade_film(code: str, film: Path, out: Path, w: int, h: int, fps: float, frames: int, params: dict[str, Any], start: float, end: float, encode: list[str], *, cancel: threading.Event | None = None) -> None:
    """Run a shader over the pictures of a film between start and end; its sound and the other pictures stay as they are."""
    read = subprocess.Popen([ffmpeg_path(), "-v", "error", "-nostdin", "-i", str(film), "-map", "0:v:0", "-vf", "scale=in_color_matrix=bt709:in_range=tv:out_color_matrix=bt601:out_range=pc,format=yuvj444p", "-c:v", "mjpeg", "-q:v", "2", "-f", "image2pipe", "-"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    write = None
    try:
        with Page(w, h, cancel) as page:
            _shader_page(page, code, max(0.04, end - start), fps, params)
            write = subprocess.Popen([ffmpeg_path(), "-v", "error", "-nostdin", "-y", "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", f"{fps:.6f}", "-i", "pipe:0", "-i", str(film), "-map", "0:v", "-map", "1:a", "-c:a", "copy",
                                      "-vf", "scale=in_color_matrix=bt601:in_range=pc:out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709:chroma_location=left", "-frames:v", str(frames), *encode, str(out)],
                                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            batch: list[str] = []
            first = 0.0

            def flush() -> None:
                nonlocal batch
                if batch:
                    for data in page.js(f"window.__film({json.dumps(batch)}, {first}, {fps})", 90):
                        write.stdin.write(base64.b64decode(data))
                    batch = []
            for k, jpeg in enumerate(_jpegs(read.stdout)):
                t = k / fps
                if start - 1e-6 <= t < end - 1e-6:
                    if not batch:
                        first = t - start
                    batch.append(base64.b64encode(jpeg).decode())
                    if len(batch) >= 6:
                        flush()
                else:
                    flush()
                    write.stdin.write(jpeg)
            flush()
            write.stdin.close()
            if write.wait(180):
                raise MediaError("The shaded clip could not be saved.")
    except OSError:
        raise MediaError("The shaded clip could not be saved.") from None
    finally:
        for proc in (read, write):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
        read.stdout.close()
