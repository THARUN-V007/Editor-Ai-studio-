/* Studio: a timeline editor for the same projects AIs edit. It calls the same tools they do, so the human and the AI
   always see one timeline, one history and the same rules. Uses $, esc and toast from app.js. */
(() => {
  const root = $("tab-studio");
  const CLIP = { clips: "#31558f", overlays: "#7a4b93", texts: "#a3552f", captions: "#8a7325", audio: "#2f7d5b", adjustments: "#39707c" };
  const TRACK_NAMES = { clips: "Video", overlays: "Overlay", texts: "Titles", captions: "Captions", audio: "Sound", adjustments: "Adjustment" };
  const MARKS = { note: "#8f98ad", chapter: "#5b8cff", beat: "#2ecc71", setup: "#f1c40f", payoff: "#e67e22", reaction: "#e056c1", music: "#1abc9c" };
  const S = { pid: null, d: null, sel: null, t: 0, px: 60, tool: "select", snap: true, left: "media", right: "edit", source: null, words: null, cut: null, waves: {}, rendering: false, job: null, shown: null, scope: null, check: null, seen: null, also: new Set(), copied: null, secs: new Set(["Style for the whole edit", "Music"]), plans: null, review: null, judge: "" };
  const video = $("stVideo"), srcVideo = $("stSource");
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const r3 = (v) => Math.round(v * 1000) / 1000;
  const file = (p) => p.split("/").pop();
  // Edits without a note are saved as their operation names: show "Set effects", not set_effects.
  const plain = (text) => (/^[a-z_]+(, [a-z_]+)*$/.test(text) ? (text[0].toUpperCase() + text.slice(1)).replaceAll("_", " ") : text);

  // ---------------------------------------------------------------- talking to the studio
  async function get(what, q = {}) {
    const r = await fetch(`/api/studio/${S.pid}/${what}?${new URLSearchParams(q)}`);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || "The studio did not answer.");
    return data;
  }
  async function call(tool, args = {}) {
    const r = await fetch(`/api/studio/tools/${tool}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(args) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || "The studio did not answer.");
    return data;
  }
  async function wait(tool, args, label) {
    // Long work: keep asking until it is done, and show how far it is.
    const pid = args.project_id;
    try {
      let res = await call(tool, { ...args, wait_seconds: 1 });
      while (res.job_id && res.state !== "completed") {
        if (res.state === "cancelled") throw new Error("Cancelled.");
        busy(`${label} ${Math.round(res.progress_pct || 0)}%`);
        res = await call("get_job", { project_id: pid, job_id: res.job_id, wait_seconds: 1 });
      }
      return res;
    } finally { busy(""); }
  }
  const busy = (text) => { $("stBusy").textContent = text; };
  const thumb = (mid, t) => `/api/studio/${S.pid}/thumb?media_id=${encodeURIComponent(mid)}&t=${Math.round(t * 2) / 2}`;

  async function refresh(mine) {
    const pid = S.pid;
    if (!pid) return draw();
    const d = await get("screen");
    if (pid !== S.pid) return;
    const before = S.d;
    S.d = d;
    if (!before || before.revision !== d.revision) {
      S.words = null; S.cut = null; S.check = null; S.review = null;
      const old = before && before.project_id === d.project_id ? new Map(everything(before).map((i) => [i.id, JSON.stringify(i)])) : null;
      S.fresh = new Set(old ? everything(d).filter((i) => old.get(i.id) !== JSON.stringify(i)).map((i) => i.id) : []);
      if (!mine && before && d.last && d.last.author !== "You (Studio)") toast(`${d.last.author}: ${plain(d.last.summary)}`, 4500);
      if (S.sel && !find(S.sel)) S.sel = null;
      S.also = new Set([...S.also].filter((id) => id !== S.sel && find(id)));
      if (S.left === "script") loadWords();
    }
    S.t = clamp(S.t, 0, d.duration);
    showPreview();
    draw();
  }
  const everything = (d) => [...d.clips.map(({ start, end, index, ...c }) => c), ...d.overlays, ...d.audio, ...d.texts, ...d.captions, ...d.adjustments];

  let queue = Promise.resolve(), renderTimer = 0;
  function edit(ops, summary) {
    // One edit at a time, each on top of the last, so quick clicks cannot collide.
    queue = queue.then(async () => {
      const pid = S.pid;
      try {
        const res = await call("apply_edits", { project_id: pid, operations: Array.isArray(ops) ? ops : [ops], base_revision: S.d.revision, ...(summary ? { summary } : {}) });
        if (res.warnings && res.warnings.length) toast(res.warnings[0], 4500);
      } catch (e) { toast(e.message, 6000); }
      if (pid === S.pid) { await refresh(true); autoRender(); }
    }).catch((e) => toast(e.message));
    return queue;
  }
  async function step(tool) {
    try { await call(tool, { project_id: S.pid }); } catch (e) { toast(e.message); }
    await refresh(true); autoRender();
  }
  async function own(label, tool, args, say) {
    // Something a tool makes: wait for it, show it, say what came of it.
    const r = await wait(tool, { project_id: S.pid, ...args }, label);
    await refresh(true); if (say) toast(say(r), 5000); autoRender();
    return r;
  }
  function autoRender() {
    clearTimeout(renderTimer);
    if ($("stAuto").checked && S.d && S.d.clips.length && !S.d.preview) renderTimer = setTimeout(render, 900);
  }
  async function render() {
    if (S.rendering || !S.d || !S.d.clips.length) return;
    S.rendering = true;
    const pid = S.pid;
    try { await wait("render_preview", { project_id: pid }, "Updating picture"); }
    catch (e) { toast(e.message, 6000); S.rendering = false; return; }
    S.rendering = false;
    if (pid === S.pid) { await refresh(true); autoRender(); }
  }

  // ---------------------------------------------------------------- finding things
  function find(id) {
    for (const track of Object.keys(CLIP)) {
      const item = S.d[track].find((i) => i.id === id);
      if (item) return { track, item };
    }
    return null;
  }
  const hitTrack = () => find(S.sel).track;
  const clipAt = (t) => S.d.clips.find((c) => t >= c.start && t < c.end) || S.d.clips[S.d.clips.length - 1];
  function span(track, i) {
    if (track === "clips") return [i.start, i.end];
    if (track === "overlays") return [i.start, i.start + i.duration];
    if (track !== "audio") return [i.start, i.end];
    const m = S.d.media[i.media_id];
    return [i.start, i.end ?? (i.loop || i.loop_out ? S.d.duration : Math.min(S.d.duration, i.start + m.duration - (i.in || 0)))];
  }
  const picked = () => (S.sel ? [S.sel, ...S.also] : []);
  const name = (track, i) => i.text || (track === "adjustments" ? i.label || "Adjustment" : "") || (i.media_id ? file(S.d.media[i.media_id].path) : i.kind === "solid" ? "Colour" : "Freeze");
  function tc(t) {
    const fps = Math.round(S.d ? S.d.output.fps : 30), f = Math.round(t * fps);
    const p = (v) => String(v).padStart(2, "0");
    return `${p(Math.floor(f / fps / 3600))}:${p(Math.floor(f / fps / 60) % 60)}:${p(Math.floor(f / fps) % 60)}:${p(f % fps)}`;
  }
  const short = (t) => `${Math.floor(t / 60)}:${(t % 60).toFixed(1).padStart(4, "0")}`;

  // ---------------------------------------------------------------- player
  function showPreview() {
    const d = S.d, name = d.preview;
    if (name && S.shown !== `${S.pid}/${name}`) {
      S.shown = `${S.pid}/${name}`;
      const playing = !video.paused;
      video.src = `/api/agent-edits/${S.pid}/previews/${name}`;
      video.onloadedmetadata = () => { video.currentTime = Math.min(S.t, video.duration || S.t); if (playing) video.play().catch(() => {}); };
    } else if (!name && S.shown && !S.shown.startsWith(`${S.pid}/`)) { S.shown = null; video.removeAttribute("src"); video.load(); }
    const src = !!S.source;
    video.classList.toggle("hidden", src || !S.shown);
    srcVideo.classList.toggle("hidden", !src);
    $("stEmpty").classList.toggle("hidden", src || !!S.shown);
    $("stEmpty").textContent = d.clips.length ? "No picture yet. Press Update picture." : "Empty timeline. Add footage from the left, or let your AI build a first cut.";
    $("stNote").textContent = src ? `Source: ${file(d.media[S.source.mid].path)}  in ${short(S.source.a)}  out ${short(S.source.b)}` : "This picture is from before your last change";
    $("stNote").classList.toggle("hidden", !(src || (S.shown && !name)));
    $("stSourceBar").classList.toggle("hidden", !src);
  }
  const player = () => (S.source ? srcVideo : video);
  function seek(t) {
    if (S.source) { srcVideo.currentTime = clamp(t, 0, srcVideo.duration || 0); return tick(); }
    S.t = clamp(t, 0, S.d ? S.d.duration : 0);
    if (video.src) video.currentTime = Math.min(S.t, video.duration || S.t);
    tick(true);
  }
  function play(rate = 1) {
    const v = player();
    if (!v.src) return;
    v.playbackRate = rate;
    if (v.paused) v.play().catch(() => {}); else if (rate === 1) v.pause();
  }
  function tick(still) {
    if (!S.d) return;
    if (!S.source && !still && !video.paused) S.t = Math.min(video.currentTime, S.d.duration);
    const t = S.source ? srcVideo.currentTime : S.t;
    $("stTime").textContent = `${tc(t)} / ${tc(S.source ? srcVideo.duration || 0 : S.d.duration)}`;
    $("stPlay").textContent = player().paused ? "Play" : "Pause";
    const head = root.querySelector(".st-play");
    if (head) head.style.left = `${S.t * S.px}px`;
    if (!video.paused && !S.source) {
      const sc = $("stScroll"), x = S.t * S.px;
      if (x > sc.scrollLeft + sc.clientWidth - 40 || x < sc.scrollLeft) sc.scrollLeft = x - 60;
    }
    if (S.left === "script" && S.words) root.querySelectorAll(".st-script span").forEach((el) => {
      const w = S.words.words[+el.dataset.w]; el.classList.toggle("now", S.t >= w.start && S.t < w.end);
    });
  }
  for (const v of [video, srcVideo]) for (const e of ["play", "pause", "seeked", "ended"]) v.addEventListener(e, () => tick(e === "seeked"));
  (function loop() { if (root.classList.contains("active") && !player().paused) tick(); requestAnimationFrame(loop); })();

  function openSource(mid, a = 0, b = null) {
    const m = S.d.media[mid];
    if (m.kind === "image" || m.kind === "lut") return;
    video.pause();
    S.source = { mid, a, b: b ?? m.duration };
    srcVideo.src = `/api/studio/${S.pid}/source?media_id=${encodeURIComponent(mid)}`;
    srcVideo.onloadedmetadata = () => { srcVideo.currentTime = a; };
    showPreview(); tick();
  }
  function closeSource() { if (!S.source) return; srcVideo.pause(); srcVideo.removeAttribute("src"); srcVideo.load(); S.source = null; showPreview(); tick(); }

  // ---------------------------------------------------------------- adding footage
  function addMedia(mid, how, at = S.t, a = null, b = null) {
    const m = S.d.media[mid], part = a === null ? {} : { in: r3(a), out: r3(b) };
    if (m.kind === "audio" && how !== "music") how = "sound";
    if (how === "end") return edit({ op: "add_clip", media_id: mid, ...part, ...(m.kind === "image" ? { duration: 4 } : {}) });
    if (how === "insert") {
      const c = S.d.clips.length ? clipAt(at) : null;
      const index = c ? c.index + (at - c.start > (c.end - c.start) / 2 ? 1 : 0) : 0;
      return edit({ op: "add_clip", media_id: mid, index, ...part, ...(m.kind === "image" ? { duration: 4 } : {}) });
    }
    if (!S.d.clips.length) return toast("Add a main clip first.");
    if (how === "overlay") {
      const len = Math.min(a === null ? (m.kind === "image" ? 4 : m.duration) : b - a, Math.max(0.5, S.d.duration - at));
      return edit({ op: "add_overlay", media_id: mid, start: r3(at), duration: r3(len), ...(a === null ? {} : { in: r3(a) }), ...(m.kind === "video" ? { muted: true } : {}) });
    }
    return edit({ op: "add_audio", media_id: mid, role: how === "music" ? "bgm" : "sfx", start: how === "music" ? 0 : r3(at), ...(how === "music" ? { loop: true, duck: true, volume_db: -12, fade_out: 2 } : {}) });
  }

  // ---------------------------------------------------------------- left: media, script, history
  function drawLeft() {
    root.querySelectorAll("[data-left]").forEach((b) => b.classList.toggle("on", b.dataset.left === S.left));
    const box = $("stLeft"), d = S.d;
    if (!d) { box.innerHTML = ""; return; }
    if (S.left === "media") {
      const q = $("stFind") ? $("stFind").value.toLowerCase() : "", bins = {};
      for (const [mid, m] of Object.entries(d.media)) {
        const info = m.info || {};
        if (q && !`${m.path} ${(info.tags || []).join(" ")} ${info.bin || ""} ${info.note || ""}`.toLowerCase().includes(q)) continue;
        (bins[info.bin || ""] ||= []).push([mid, m]);
      }
      const card = ([mid, m]) => `<div class="st-media ${S.picked === mid ? "on" : ""}" draggable="true" tabindex="0" data-mid="${esc(mid)}" title="${esc(m.path)}">
        ${m.kind === "video" || m.kind === "image" ? `<img class="pic" loading="lazy" alt="" src="${esc(thumb(mid, Math.min(1, m.duration || 0)))}">` : `<span class="pic">${m.kind === "audio" ? "♪" : "LUT"}</span>`}
        <div><b>${esc(file(m.path))}</b><span class="hint">${m.missing ? "File missing" : m.kind === "image" ? "Image" : m.duration ? short(m.duration) : ""}${m.proxy ? ", light copy" : ""}${m.info && m.info.tags ? ", " + esc(m.info.tags.join(", ")) : ""}</span></div>
        <div class="acts">${m.kind === "lut" ? "" : m.kind === "audio" ? `<button class="btn sm ghost" data-add="music">Add as music</button><button class="btn sm ghost" data-add="sound">Add at playhead</button>` : `<button class="btn sm ghost" data-add="end">Add to end</button><button class="btn sm ghost" data-add="insert">Insert</button><button class="btn sm ghost" data-add="overlay">Overlay</button>`}
        ${m.kind === "video" || m.kind === "audio" ? `<button class="btn sm ghost" data-add="source">Open</button>` : ""}</div></div>`;
      const list = Object.keys(bins).sort().map((b) => (b ? `<div class="st-bin">${esc(b)}</div>` : "") + bins[b].map(card).join("")).join("");
      const keep = document.activeElement && document.activeElement.id === "stFind" ? $("stFind").selectionStart : null;
      box.innerHTML = `<input id="stFind" type="search" placeholder="Search names, tags, or press Enter for speech" value="${esc(q)}" aria-label="Search footage"><div id="stHits" class="stack"></div>${list || `<p class="hint">${q ? "Nothing matches." : "No footage in this project yet."}</p>`}
        <div class="row gap" style="flex-wrap:wrap"><button class="btn sm ghost" id="stUpload">Add files</button><button class="btn sm ghost" id="stFromFolder">From raw folder</button><button class="btn sm ghost" id="stProxies" title="Small copies for quick previews. Exports use the originals.">Make light copies</button>${Object.values(d.media).some((m) => m.missing) ? `<button class="btn sm" id="stRelink">Find missing files</button>` : ""}</div><div id="stFolder" class="stack"></div>`;
      if (keep !== null) { $("stFind").focus(); $("stFind").setSelectionRange(keep, keep); }
    } else if (S.left === "script") {
      if (!S.words) { box.innerHTML = `<p class="hint">${S.noWords ? esc(S.noWords) : "Loading the script…"}</p>`; return; }
      const w = S.words.words, [a, b] = S.cut || [1, 0];
      box.innerHTML = w.length ? `<p class="hint">Click a word, then shift-click another to select. Delete cuts the picture and sound with the words.</p>
        <div class="st-script">${w.map((x, k) => `<span data-w="${k}" class="${k >= a && k <= b ? "on" : ""}">${esc(x.text)}</span>${w[k + 1] && w[k + 1].start - x.end > 0.6 ? `<i title="Pause">${(w[k + 1].start - x.end).toFixed(1)}s</i>` : " "}`).join("")}</div>
        <button class="btn sm" id="stCutWords" ${S.cut ? "" : "disabled"}>Cut selected words</button>` : `<p class="hint">Nothing has been transcribed yet.</p><button class="btn sm" id="stTranscribe">Transcribe footage</button>`;
    } else if (S.left === "create") {
      const text = $("stSay") ? $("stSay").value : "", kept = (id, other = "") => ($(id) ? $(id).value : other);
      const list = (id, label, map, val) => `<select id="${id}" aria-label="${label}">${Object.entries(map).map(([k, about]) => `<option value="${esc(k)}" title="${esc(about)}" ${k === val ? "selected" : ""}>${esc(id === "stRefFrom" ? about : word(k))}</option>`).join("")}</select>`;
      const kind = kept("stGraphic", "counter"), g = C.graphics[kind] || { about: "", fields: [] };
      const rowsHint = { pairs: "One per line: name, number", lines: "One per line", messages: "One message per line. Start yours with >" }[g.fields.find((f) => ["pairs", "lines", "messages"].includes(f))];
      const sec = (title) => `<details class="st-sec" data-sec="${title}" ${S.secs.has(title) ? "open" : ""}><summary>${title}</summary><div class="stack">`;
      const vids = Object.entries(d.media).filter(([, m]) => m.kind === "video" && !m.missing), vids2 = Object.fromEntries(vids.map(([mid, m]) => [mid, file(m.path)])), refs = (S.plans || {}).reference_styles || {};
      if (!S.plans) loadPlans();
      box.innerHTML = `${sec("Style for the whole edit")}<div class="row gap">${list("stStyle", "Style", C.styles, kept("stStyle", "clean"))}<button class="btn sm" id="stApplyStyle">Apply</button><button class="btn sm ghost" id="stNoStyle">Take off</button></div><p class="hint" id="stStyleAbout">${esc(C.styles[kept("stStyle", "clean")] || "")}</p>
        </div></details>${sec("Learn from a video")}<p class="hint">Add a finished video you admire to this project. Its pace, colours, captions, music and sound are measured; nothing of the video itself is used.</p>
          ${vids.length ? `<div class="row gap">${list("stRefFrom", "Video to learn from", vids2, kept("stRefFrom"))}<button class="btn sm" id="stStudy">Study it</button></div>` : ""}<div id="stLearned">${S.learned || ""}</div>
          ${Object.keys(refs).length ? `<div class="row gap">${list("stRefStyle", "Learned style", refs, kept("stRefStyle"))}<button class="btn sm" id="stMatchRef">Edit like it</button></div>` : ""}
        </div></details>${sec("Music")}<div class="row gap">${list("stMood", "Mood", C.moods, kept("stMood", "calm"))}<button class="btn sm" id="stCompose">Compose</button><button class="btn sm ghost" id="stBeat" title="Move cuts onto the nearest beat">Cuts to beat</button></div><p class="hint">Made here to the exact length, free to use.</p>
        </div></details>${sec("Sound effect")}<div class="row gap">${list("stFxSound", "Sound effect", C.sounds, kept("stFxSound", "whoosh"))}<button class="btn sm" id="stAddSound">Add at playhead</button></div>
        </div></details>${sec("Animated graphic")}<div class="stack"><div class="row gap">${list("stGraphic", "Graphic", Object.fromEntries(Object.entries(C.graphics).map(([k, v]) => [k, v.about])), kind)}<button class="btn sm" id="stAddGraphic">Add at playhead</button></div><p class="hint">${esc(g.about)}</p>
          ${g.fields.includes("title") ? `<input id="stGTitle" aria-label="Title" placeholder="Title" value="${esc(kept("stGTitle"))}">` : ""}${g.fields.includes("value") ? `<input id="stGValue" type="number" aria-label="Number" placeholder="Number" value="${esc(kept("stGValue", "100"))}">` : ""}
          ${g.fields.includes("text") ? `<textarea id="stGText" rows="3" aria-label="Text" placeholder="Text">${esc(kept("stGText"))}</textarea>` : ""}${rowsHint ? `<textarea id="stGItems" rows="4" aria-label="Rows" placeholder="${rowsHint}">${esc(kept("stGItems"))}</textarea>` : ""}</div>
        </div></details>${sec("Find online")}<div class="row gap">${list("stWebKind", "What to look for", { meme: "Blank meme templates", image: "Openly licensed pictures", music: "Openly licensed music", sound: "Openly licensed sounds", video: "Openly licensed clips" }, kept("stWebKind", "meme"))}<input id="stWebQ" type="search" aria-label="Words to search for" placeholder="surprised, hard choice, cat" value="${esc(kept("stWebQ"))}"><button class="btn sm" id="stWebGo">Search</button></div>
          <input id="stMemeTop" aria-label="Words on top of the meme" placeholder="Words on top (memes)" value="${esc(kept("stMemeTop"))}"><input id="stMemeBottom" aria-label="Words at the bottom of the meme" placeholder="Words at the bottom (memes)" value="${esc(kept("stMemeBottom"))}"><div id="stWebHits" class="stack">${S.web || ""}</div><p class="hint">Your words are sent to Imgflip, Openverse, Wikimedia, NASA and the Internet Archive, and to Pixabay if you added its key.</p>
        </div></details>${sec("Joke")}<div class="row gap">${list("stGag", "Joke", C.gags, kept("stGag", "dramatic_zoom"))}<button class="btn sm" id="stAddGag">Add at playhead</button></div><p class="hint" id="stGagAbout">${esc(C.gags[kept("stGag", "dramatic_zoom")] || "")}</p><input id="stGagText" aria-label="Words for the joke" placeholder="Words for the joke, if it needs any" value="${esc(kept("stGagText"))}">
        </div></details>${sec("Designed title")}<input id="stTitleText" aria-label="Title text" placeholder="Title text" value="${esc(kept("stTitleText"))}"><div class="row gap">${list("stTitleLook", "Title style", C.titles, kept("stTitleLook", "gradient"))}<button class="btn sm" id="stAddTitle">Add at playhead</button></div>
        </div></details>${sec("Moving background")}<div class="row gap">${list("stBack", "Background", C.backgrounds, kept("stBack", "mesh"))}<button class="btn sm" id="stAddBack">Add to end</button></div>
        </div></details>${sec("Special effect on this clip")}<div class="row gap">${list("stCodeFx", "Special effect", C.code_effects, kept("stCodeFx", "dream"))}<button class="btn sm" id="stAddCodeFx">Apply</button></div>
        </div></details>${sec("To share")}<div class="row gap"><button class="btn sm ghost" id="stThumb">Thumbnail from this frame</button><button class="btn sm ghost" id="stShorts">Find Shorts</button></div><div id="stIdeas" class="stack"></div>
        </div></details>${sec("Show the sound")}<div class="row gap">${list("stViz", "Look", { bars: "Bars", wave: "A wave", ring: "A ring" }, kept("stViz", "bars"))}<button class="btn sm" id="stAddViz">Add at playhead</button></div><p class="hint">Follows the selected sound or clip, or the first voice or music.</p>
        </div></details>${sec("Progress bar")}<button class="btn sm" id="stBar">Add a progress bar</button><p class="hint">Runs along the bottom. Add it when the length is final.</p>
        </div></details>${sec("Shapes")}<div class="st-shapes">${C.shapes.map((k) => `<button class="btn sm ghost" data-shape="${k}">${esc(word(k))}</button>`).join("")}</div>
        <div class="row gap"><label class="hint" for="stInk">Colour</label><input id="stInk" type="color" value="${esc(S.ink || "#ffd84d")}"></div><p class="hint">Placed at the playhead for three seconds.</p>
        </div></details>${sec("Voice-over")}<textarea id="stSay" rows="4" aria-label="Voice-over text" placeholder="Type what the voice should say">${esc(text)}</textarea><button class="btn sm" id="stSpeak">Speak it at the playhead</button><p class="hint">Uses the voice built into Windows. Nothing is uploaded.</p></div></details>`;
    } else {
      box.innerHTML = [...d.history].reverse().map((h) => `<button class="st-rev ${h.revision === d.revision ? "on" : ""}" data-rev="${esc(h.revision)}">${esc(plain(h.summary))}<small>${esc(h.author)}, ${esc(new Date(h.at).toLocaleString([], { dateStyle: "short", timeStyle: "short" }))}, ${esc(h.revision)}</small></button>`).join("") || `<p class="hint">No edits yet.</p>`;
    }
  }
  async function loadPlans() {
    S.plans = { kinds: {}, reference_styles: {} };
    try { S.plans = await call("plan_video"); } catch (e) { return toast(e.message); }
    if (S.left === "create") drawLeft();
    if (S.right === "check") drawRight();
  }
  async function loadWords() {
    const pid = S.pid;
    S.noWords = "";
    try { const w = await get("words"); if (pid === S.pid) S.words = w; } catch (e) { S.noWords = e.message; }
    drawLeft();
  }
  async function cutWords() {
    if (!S.cut || !S.words) return;
    try { await call("cut_words", { project_id: S.pid, ranges: [S.cut], base_revision: S.words.revision }); } catch (e) { toast(e.message, 6000); }
    await refresh(true); autoRender();
  }
  $("stLeft").addEventListener("click", async (e) => {
    const t = e.target, card = t.closest(".st-media"), rev = t.closest("[data-rev]");
    try {
      if (t.dataset.add) return t.dataset.add === "source" ? openSource(card.dataset.mid) : addMedia(card.dataset.mid, t.dataset.add);
      if (card) { S.picked = card.dataset.mid; return drawLeft(); }
      if (t.dataset.hit) { const [mid, a, b] = JSON.parse(t.dataset.hit); return openSource(mid, a, b); }
      if (t.dataset.import) { await call("import_media", { project_id: S.pid, path: t.dataset.import }); return refresh(true); }
      if (t.dataset.w !== undefined) {
        const k = +t.dataset.w;
        if (e.shiftKey && S.cut) S.cut = [Math.min(S.cut[0], k), Math.max(S.cut[1], k)]; else { S.cut = [k, k]; seek(S.words.words[k].start); }
        return drawLeft();
      }
      if (rev && rev.dataset.rev !== S.d.revision) {
        if (!confirm(`Go back to "${rev.firstChild.textContent}"? The newer edits stay in the history.`)) return;
        await call("restore_revision", { project_id: S.pid, revision: rev.dataset.rev });
        await refresh(true); return autoRender();
      }
      if (t.id === "stCutWords") return cutWords();
      if (t.id === "stTranscribe") {
        for (const mid of new Set(S.d.clips.map((c) => c.media_id).filter((m) => m && S.d.media[m].has_audio))) await wait("transcribe_media", { project_id: S.pid, media_id: mid }, "Transcribing");
        return loadWords();
      }
      if (t.dataset.shape) { S.ink = $("stInk").value; await call("add_shape", { project_id: S.pid, shape: t.dataset.shape, color: S.ink, start: r3(S.t), duration: r3(clamp(S.d.duration - S.t, 0.1, 3)) }); await refresh(true); return autoRender(); }
      if (t.id === "stApplyStyle" || t.id === "stNoStyle") return await own("Styling", "apply_style", { style: t.id === "stNoStyle" ? "none" : $("stStyle").value }, (r) => (t.id === "stNoStyle" ? "Style taken off." : `Style applied: ${r.camera_moves} camera moves, ${r.transitions} transitions.`));
      if (t.id === "stCompose") return await own("Composing", "make_music", { mood: $("stMood").value });
      if (t.id === "stStudy") {
        const from = $("stRefFrom").value, style = (file(S.d.media[from].path).replace(/\.[^.]*$/, "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "style").slice(0, 40);
        const args = { media_id: from, name: style, replace: true }; let r = await own("Studying", "study_reference", args);
        if (!r.image_base64) r = await call("study_reference", { project_id: S.pid, ...args });
        S.learned = `${r.image_base64 ? `<img src="data:image/jpeg;base64,${r.image_base64}" alt="Moments of the reference" style="width:100%">` : ""}<ul class="hint" style="margin:4px 0;padding-left:16px">${r.in_words.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
        return await loadPlans();
      }
      if (t.id === "stMatchRef") { const r = await own("Matching the style", "match_reference", { style: $("stRefStyle").value }); S.review = null; S.right = "check"; drawRight(); return toast(r.left_to_you ? r.left_to_you[0] : r.note, 7000); }
      if (t.id === "stBar") return await own("Adding the bar", "add_progress_bar", {});
      if (t.id === "stAddViz") {
        const hit = S.sel && find(S.sel), has = (q) => q && q.media_id && S.d.media[q.media_id].has_audio, from = hit && has(hit.item) ? hit.item : S.d.audio.find((q) => q.role === "voiceover") || S.d.audio.find((q) => q.role === "bgm") || S.d.clips.find(has);
        if (!from) return toast("There is no sound to show yet.");
        const at = Math.max(S.t, from.start), left = (from.end ?? S.d.duration) - at;
        if (left < 0.5) return toast("Put the playhead where that sound is heard.");
        return await own("Drawing the sound", "make_visualizer", { media_id: from.media_id, start: r3(at), source_in: r3((from.in || 0) + (at - from.start) * (from.speed || 1)), duration: r3(Math.min(600, left)), kind: $("stViz").value });
      }
      if (t.id === "stBeat") return await own("Finding the beat", "sync_to_beat", {}, (r) => `Moved ${r.cuts_moved} cuts onto the beat, left ${r.cuts_left}.`);
      if (t.id === "stAddSound") { await call("make_sound", { project_id: S.pid, kind: $("stFxSound").value, start: r3(S.t) }); await refresh(true); return autoRender(); }
      if (t.id === "stAddGraphic") {
        const kind = $("stGraphic").value, rows = $("stGItems") ? $("stGItems").value.split("\n").filter((x) => x.trim()) : [], hasValue = C.graphics[kind].fields.includes("pairs");
        const items = rows.map((x) => { const at = x.lastIndexOf(","); return kind === "chat" ? { label: x.replace(/^\s*>\s*/, ""), me: /^\s*>/.test(x) } : hasValue && at > 0 && x.slice(at + 1).trim() && !isNaN(+x.slice(at + 1)) ? { label: x.slice(0, at).trim(), value: +x.slice(at + 1) } : { label: x.trim() }; });
        return await own("Drawing", "make_graphic", { kind, start: r3(S.t), duration: r3(clamp(S.d.duration - S.t, 1, 4)), ...($("stGTitle") ? { title: $("stGTitle").value } : {}), ...($("stGText") ? { text: $("stGText").value } : {}), ...($("stGValue") && $("stGValue").value !== "" ? { value: +$("stGValue").value } : {}), ...(items.length ? { items } : {}) });
      }
      if (t.id === "stWebGo") {
        const query = $("stWebQ").value.trim(); if (!query) return toast("Type what to look for.");
        busy("Searching"); let r; try { r = await call("find_media", { query, kind: $("stWebKind").value }); } finally { busy(""); }
        S.web = (r.image_base64 ? `<img src="data:image/jpeg;base64,${r.image_base64}" alt="Pictures found, labelled with their ids" style="width:100%">` : "") + (r.results.map((q) => `<button class="st-rev" data-web="${esc(q.result_id)}" data-webkind="${esc(q.kind)}">${esc(q.title || "Untitled")}<small>${esc(q.result_id)}. ${q.licence ? esc(q.licence) + (q.must_credit ? ", must be credited" : "") : "Rights not cleared"}. Click to add at the playhead.</small></button>`).join("") || `<p class="hint">${esc(r.hint)}</p>`) + r.notes.map((n) => `<p class="hint">${esc(n)}</p>`).join("");
        $("stWebHits").innerHTML = S.web; return;
      }
      const web = t.closest("[data-web]");
      if (web) {
        const top = $("stMemeTop").value.trim(), bottom = $("stMemeBottom").value.trim(), meme = web.dataset.webkind === "meme" && (top || bottom), at = { result_id: web.dataset.web, start: r3(S.t) };
        return await own("Fetching", meme ? "make_meme" : "grab_media", meme ? { ...at, top, bottom } : { ...at, place: "overlay" }, (r) => r.must_credit ? `Added. Credit: ${r.must_credit}` : r.tell_the_human ? `Added. ${r.tell_the_human}` : "Added.");
      }
      if (t.id === "stAddGag") { const text = $("stGagText").value.trim(); return await own("Setting the joke", "add_gag", { gag: $("stGag").value, time: r3(S.t), ...(text ? { text } : {}) }); }
      if (t.id === "stAddTitle") { const text = $("stTitleText").value.trim(); if (!text) return toast("Type the title first."); return await own("Drawing the title", "make_title", { text, style: $("stTitleLook").value, start: r3(S.t), duration: r3(clamp(S.d.duration - S.t, 1, 4)) }); }
      if (t.id === "stAddBack") return await own("Painting", "make_background", { kind: $("stBack").value, duration: 5 });
      if (t.id === "stAddCodeFx") return await own("Applying", "code_effect", { preset: $("stCodeFx").value, time: r3(Math.min(S.t, S.d.duration - 0.05)), amount: 0.8 });
      if (t.id === "stThumb") { busy("Making the thumbnail"); let r; try { r = await call("make_thumbnail", { project_id: S.pid, time: r3(Math.min(S.t, S.d.duration - 0.05)) }); } finally { busy(""); } toast(`Saved ${r.file}`, 6000); return refresh(true); }
      if (t.id === "stShorts") {
        const r = await call("make_shorts", { project_id: S.pid });
        $("stIdeas").innerHTML = r.suggestions.map((q) => `<button class="st-rev" data-short="${esc(JSON.stringify([q.start, q.end]))}">${esc(q.text)}<small>${short(q.start)} to ${short(q.end)}. Click to make this Short.</small></button>`).join("") || `<p class="hint">${esc(r.next)}</p>`;
        return;
      }
      const idea = t.closest("[data-short]");
      if (idea) { const [start, end] = JSON.parse(idea.dataset.short), r = await wait("make_shorts", { project_id: S.pid, ranges: [{ start, end }] }, "Making the Short"); return toast(`Made ${r.shorts[0].project_id}. Open it from the project list.`, 6000); }
      if (t.id === "stSpeak") {
        const text = $("stSay").value.trim(); if (!text) return toast("Type something first.");
        busy("Speaking"); let v; try { v = await call("make_voiceover", { project_id: S.pid, text }); } finally { busy(""); }
        await refresh(true); return edit({ op: "add_audio", media_id: v.media_id, role: "voiceover", start: r3(S.t) });
      }
      if (t.id === "stUpload") return $("stFiles").click();
      if (t.id === "stProxies") { const r = await wait("make_proxies", { project_id: S.pid }, "Light copies"); toast(r.made.length ? `Made ${r.made.length} light copies.` : "All footage is already light."); return refresh(true); }
      if (t.id === "stRelink") { const r = await call("relink_media", { project_id: S.pid }); toast(`Found ${Object.keys(r.relinked).length}, still missing ${(r.still_missing || []).length}.`); return refresh(true); }
      if (t.id === "stFromFolder") {
        const have = new Set(Object.values(S.d.media).map((m) => m.path)), r = await call("list_available_files", { project_id: S.pid });
        $("stFolder").innerHTML = r.files.filter((f) => !have.has(f.path)).slice(0, 60).map((f) => `<button class="st-rev" data-import="${esc(f.path)}">${esc(f.path)}</button>`).join("") || `<p class="hint">No other files found.</p>`;
      }
    } catch (err) { toast(err.message, 6000); }
  });
  $("stLeft").addEventListener("toggle", (e) => { const k = e.target.dataset.sec; if (k) S.secs[e.target.open ? "add" : "delete"](k); }, true);
  $("stLeft").addEventListener("dblclick", (e) => { const c = e.target.closest(".st-media"); if (c) openSource(c.dataset.mid); });
  $("stLeft").addEventListener("change", (e) => { if (["stStyle", "stGraphic"].includes(e.target.id)) drawLeft(); });
  $("stLeft").addEventListener("input", (e) => { if (e.target.id === "stFind") drawLeft(); });
  $("stLeft").addEventListener("keydown", async (e) => {
    if (e.target.id !== "stFind" || e.key !== "Enter" || !e.target.value.trim()) return;
    try {
      const r = await call("search_media", { project_id: S.pid, query: e.target.value.trim() });
      $("stHits").innerHTML = r.results.filter((h) => h.match === "speech").slice(0, 20).map((h) => `<button class="st-rev" data-hit="${esc(JSON.stringify([h.media_id, h.start, h.end]))}">${esc(h.text)}<small>${esc(file(S.d.media[h.media_id].path))} at ${short(h.start)}</small></button>`).join("") || `<p class="hint">Nobody says that.</p>`;
    } catch (err) { toast(err.message); }
  });
  $("stLeft").addEventListener("dragstart", (e) => { const c = e.target.closest(".st-media"); if (c) e.dataTransfer.setData("text/media", c.dataset.mid); });
  async function upload(files) {
    const ids = [];
    for (const f of files) {
      busy(`Adding ${f.name}`);
      try {
        const r = await fetch(`/api/studio/${S.pid}/upload/${encodeURIComponent(f.name)}`, { method: "PUT", body: f }), data = await r.json().catch(() => ({}));
        if (r.ok) ids.push(data.media_id); else toast(data.error || "That file could not be added.", 6000);
      } catch { toast(`${f.name} could not be sent.`, 6000); }
    }
    busy(""); await refresh(true);
    return ids;
  }
  $("stFiles").addEventListener("change", async (e) => { const files = [...e.target.files]; e.target.value = ""; await upload(files); });
  $("stSrt").addEventListener("change", async (e) => {
    const f = e.target.files[0]; e.target.value = ""; if (!f) return;
    try { const r = await call("import_captions", { project_id: S.pid, text: await f.text() }); await refresh(true); toast(`Brought in ${r.captions} captions.`); autoRender(); } catch (err) { toast(err.message, 6000); }
  });
  // Files dragged in from the computer: onto the timeline to use them there, anywhere else just to have them.
  const filesIn = (e) => S.d && e.dataTransfer && e.dataTransfer.types.includes("Files");
  root.addEventListener("dragover", (e) => { if (filesIn(e)) { e.preventDefault(); root.classList.add("dropping"); } });
  root.addEventListener("dragleave", (e) => { if (!root.contains(e.relatedTarget)) root.classList.remove("dropping"); });
  root.addEventListener("drop", async (e) => {
    root.classList.remove("dropping"); if (!filesIn(e)) return;
    e.preventDefault();
    const files = [...e.dataTransfer.files], lane = e.target.closest("[data-track]"), at = e.target.closest("#stLanes") ? dropAt(e, lane) : null;
    for (const mid of await upload(files)) if (at && mid && S.d.media[mid].kind !== "lut") await addMedia(mid, at.how, Math.min(at.t, S.d.duration));
  });

  // ---------------------------------------------------------------- right: inspector, colour, check
  const range = (key, label, min, max, stepBy, val) => `<label>${label}</label><input type="range" data-k="${key}" aria-label="${label}" min="${min}" max="${max}" step="${stepBy}" value="${val}"><input type="number" data-k="${key}" aria-label="${label} value" min="${min}" max="${max}" step="${stepBy}" value="${val}">`;
  const pick = (key, label, options, val) => `<label>${label}</label><select class="wide" data-k="${key}" aria-label="${label}">${options.map((o) => { const [v, n] = Array.isArray(o) ? o : [o, o]; return `<option value="${esc(v)}" ${String(v) === String(val) ? "selected" : ""}>${esc(n)}</option>`; }).join("")}</select>`;
  const tick2 = (key, label, val) => `<label>${label}</label><input class="wide" type="checkbox" data-k="${key}" aria-label="${label}" ${val ? "checked" : ""}>`;
  const field = (key, label, type, val) => `<label>${label}</label><input class="wide" type="${type}" data-k="${key}" aria-label="${label}" value="${esc(val)}">`;
  const part = (title, group, inner, open) => `<details ${open ? "open" : ""} data-part="${group}"><summary>${title}</summary><div class="st-form" data-group="${group}">${inner}</div></details>`;
  let C = { fx: {}, enter: ["none"], loops: ["none"], blends: ["normal"], transitions: ["fade"], animations: ["none"], shapes: [], styles: {}, moods: {}, sounds: {}, graphics: {}, caption_looks: [] };
  const word = (k) => { if (["vhs", "crt", "ascii"].includes(k)) return k.toUpperCase(); const t = String(k).replaceAll("_", " "); return t[0].toUpperCase() + t.slice(1); };
  const named = (list) => list.map((k) => [k, word(k)]);
  const LOOKS = ["none", "natural", "warm", "cool", "cinematic", "vivid", "moody"];
  const COLOR = [["exposure", "Exposure", -2, 2, 0.05, 0], ["contrast", "Contrast", 0.5, 1.8, 0.01, 1], ["saturation", "Saturation", 0, 2, 0.01, 1], ["temperature", "Warmth (K)", 3000, 11000, 50, 6500], ["shadows", "Shadows", -0.3, 0.3, 0.01, 0], ["highlights", "Highlights", -0.3, 0.3, 0.01, 0]];
  const EQ = [["low", "Low", "low_shelf", 120], ["mid", "Mid", "bell", 1000], ["high", "High", "high_shelf", 6000]];

  function fxForm(i) {
    return (i.fx || []).map((f) => `<div class="all row between"><span title="${esc(C.fx[f.name] || "")}">${esc(word(f.name))} ${Math.round(f.amount * 100)}%${f.start != null || f.end != null ? `, ${short(f.start || 0)} to ${f.end != null ? short(f.end) : "end"}` : ""}</span><button class="btn sm ghost" data-do="unfx" data-fx="${f.name}">Remove</button></div>`).join("")
      + `<label for="stFx">Add</label><select id="stFx" class="wide">${Object.entries(C.fx).map(([k, d]) => `<option value="${k}" title="${esc(d)}">${esc(word(k))}</option>`).join("")}</select><label for="stFxAmount">Strength</label><input id="stFxAmount" class="wide" type="range" min="0.05" max="1" step="0.05" value="0.5"><button class="btn sm ghost all" data-do="fx">Add effect</button><button class="btn sm ghost all" data-do="fxhit" title="Starts at the playhead and lasts half a second">Add as a short hit at the playhead</button>`;
  }
  const motionForm = () => `<label for="stEnter">Comes in</label><select id="stEnter" class="wide">${named(C.enter).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select><label for="stLoop">Meanwhile</label><select id="stLoop" class="wide">${named(C.loops).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select><label for="stLeave">Goes out</label><select id="stLeave" class="wide">${named(C.enter).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select><button class="btn sm ghost all" data-do="animate">Apply motion</button>`;
  function wheels(color) {
    return `<div class="st-wheels all">${[["lift", "Shadows"], ["gamma", "Mids"], ["gain", "Lights"]].map(([k, label]) => {
      const v = color[k === "gamma" ? "gamma_wheel" : k] || [0, 0, 0], m = (v[0] + v[1] + v[2]) / 3;
      let x = 0, y = 0;
      v.forEach((q, i) => { const a = (i * 2 * Math.PI) / 3; x += (2 / 3) * (q - m) * Math.cos(a); y += (2 / 3) * (q - m) * Math.sin(a); });
      return `<div><div class="st-wheel" data-wheel="${k}" data-v="${v.join()}" title="Drag to tint. Double-click to reset."><i style="left:${50 + x * 100}%;top:${50 - y * 100}%"></i></div>${label}<input type="range" data-lum="${k}" aria-label="${label} brightness" min="-0.5" max="0.5" step="0.01" value="${m}"></div>`;
    }).join("")}</div>`;
  }
  function soundForm(i) {
    const shape = i.shape || {}, eq = shape.eq || [];
    return EQ.map(([k, label, type, freq]) => range(`eq_${k}`, label, -12, 12, 0.5, (eq.find((b) => b.type === type && b.freq === freq) || {}).gain || 0)).join("") + range("compress", "Even out", 0, 1, 0.05, shape.compress || 0) + range("pan", "Left / right", -1, 1, 0.05, shape.pan || 0) + range("pitch", "Pitch", -12, 12, 1, shape.pitch || 0);
  }
  function drawRight() {
    root.querySelectorAll("[data-right]").forEach((b) => b.classList.toggle("on", b.dataset.right === S.right));
    const box = $("stRight"), d = S.d;
    if (!d) { box.innerHTML = ""; return; }
    const open = new Set([...box.querySelectorAll("details[open]")].map((x) => x.dataset.part)), first = !box.querySelector("details");
    const isOpen = (k, dflt) => (first || S.formFor !== (S.sel || "project") ? dflt : open.has(k));
    if (S.right === "scopes") {
      const s = S.scope;
      box.innerHTML = `<button class="btn sm" id="stScopes">Read scopes at playhead</button>${s ? `<img class="st-scope" alt="Picture, RGB parade, waveform and vectorscope" src="data:image/jpeg;base64,${s.image_base64}"><pre class="codebox" style="max-height:none">${esc(Object.entries(s).filter(([k]) => !k.startsWith("image")).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join("\n"))}</pre>` : `<p class="hint">Shows the picture, the red, green and blue levels, brightness and colour spread. The skin-tone line should run through faces.</p>`}`;
      return;
    }
    if (S.right === "check") {
      const c = S.check;
      const r = S.review, p = S.plans || { kinds: {}, reference_styles: {} };
      if (!S.plans) loadPlans();
      const group = (label, kind, names) => (names.length ? `<optgroup label="${label}">${names.map((k) => `<option value="${kind}:${esc(k)}" ${S.judge === `${kind}:${k}` ? "selected" : ""}>${esc(word(k))}</option>`).join("")}</optgroup>` : "");
      box.innerHTML = `<strong>Is it boring?</strong><div class="row gap"><select id="stJudgeBy" aria-label="Compare with"><option value="">Any video</option>${group("Kind of video", "kind", Object.keys(p.kinds))}${group("Learned style", "style", Object.keys(p.reference_styles))}</select><button class="btn sm" id="stJudge">Judge the cut</button></div>`
        + (r ? r.fix_first.map((q) => `<button class="st-issue" ${q.at == null ? "" : `data-at="${q.at}"`}>${q.at == null ? "" : `${short(q.at)} · `}${esc(q.what)}<small>${esc(q.do)}</small></button>`).join("") + r.good.map((q) => `<p class="hint">${esc(q)}</p>`).join("") : `<p class="hint">Looks at the opening, still stretches, pace, music, captions and ending. Click a remark to go there.</p>`)
        + `<strong>Is anything broken?</strong><button class="btn sm" id="stCheck">Check this edit</button>${c ? (c.issues || []).map((i) => `<div class="st-issue">${esc(typeof i === "string" ? i : i.message || i.issue || JSON.stringify(i))}</div>`).join("") + (c.story_notes || []).map((i) => `<div class="st-issue note">${esc(i)}</div>`).join("") + (!(c.issues || []).length && !(c.story_notes || []).length ? `<p class="hint">No problems found.</p>` : "") + (c.note ? `<p class="hint">${esc(c.note)}</p>` : "") : `<p class="hint">Looks for flash frames, unreadable text, black or silent stretches, loudness, and story problems such as a setup that lost its payoff.</p>`}`;
      return;
    }
    const hit = S.sel && find(S.sel);
    let html = "";
    if (S.also.size && hit) {
      S.formFor = "many";
      box.innerHTML = `<strong>${S.also.size + 1} selected</strong><p class="hint">Drag one to move the titles, overlays and sounds among them together.</p>${["clips", "overlays"].includes(hit.track) ? `<button class="btn sm" data-do="samelook">Give all the look of ${esc(name(hit.track, hit.item))}</button>` : ""}<button class="btn sm danger" data-do="delete">Delete all</button>`;
      return;
    }
    if (!hit) {
      const o = d.output, buses = d.master.buses || {};
      html = part("Format", "output", pick("size", "Shape", [["", `${o.width} x ${o.height}`], ["1920x1080", "Wide 16:9"], ["1080x1920", "Vertical 9:16"], ["1080x1080", "Square"], ["1080x1350", "Portrait 4:5"], ["3840x2160", "4K wide"]], "") + pick("fps", "Frame rate", [...new Set([24, 25, 30, 50, 60, o.fps])], o.fps) + field("background", "Background", "color", o.background), isOpen("output", true))
        + part("Mix", "master", pick("target_lufs", "Loudness", [[-14, "YouTube, -14"], [-16, "Podcast, -16"], [-23, "Broadcast, -23"], ...([-14, -16, -23].includes(d.master.target_lufs) ? [] : [[d.master.target_lufs, d.master.target_lufs]])], d.master.target_lufs) + range("duck_db", "Duck music", 0, 30, 1, d.master.duck_db)
          + [["speech", "Speech"], ["music", "Music"], ["effects", "Effects"]].map(([k, n]) => range(`bus:${k}`, n, -30, 12, 0.5, (buses[k] || {}).volume_db || 0)).join(""), isOpen("master", true))
        + part("Caption style", "captions", pick("preset", "Look", [["", "Choose a look"], ...named(C.caption_looks)], "") + field("size", "Size", "number", d.caption_style.size) + field("color", "Colour", "color", d.caption_style.color) + field("highlight", "Spoken word", "color", d.caption_style.highlight || "#ffd84d") + range("y", "Height", 0.05, 0.95, 0.01, d.caption_style.y) + pick("animation", "Animation", named(["none", "fade", "pop", "slide_up", "slide_left"]), d.caption_style.animation) + tick2("uppercase", "Capitals", d.caption_style.uppercase) + tick2("box", "Box", d.caption_style.box) + `<button class="btn sm ghost all" data-do="captions">Make captions from speech</button><button class="btn sm ghost all" data-do="srt">Bring in an SRT file</button>`, isOpen("captions", false))
        + `<p class="hint">Select something on the timeline to change it.</p>`;
    } else {
      const { track, item: i } = hit, m = i.media_id ? d.media[i.media_id] : null;
      html = `<div><strong>${esc(name(track, i))}</strong><p class="hint">${TRACK_NAMES[track]}, ${short(span(track, i)[0])} to ${short(span(track, i)[1])}</p></div>`;
      if (track === "clips") {
        const tr = i.transition || {}, c = i.color || {}, fx = i.effects || {};
        html += part("Clip", "clip", (m && m.kind === "video" ? range("speed", "Speed", 0.25, 4, 0.05, i.speed || 1) + tick2("reverse", "Reverse", i.reverse) + tick2("stabilize", "Stabilise", i.stabilize) : "") + (m ? pick("fit", "Fit", [["cover", "Fill the frame"], ["contain", "Show all"], ["blur", "Show all, blurred sides"]], i.fit) + range("focus_x", "Look left/right", 0, 1, 0.01, i.focus_x ?? 0.5) + range("focus_y", "Look up/down", 0, 1, 0.01, i.focus_y ?? 0.5) : ""), isOpen("clip", true))
          + (i.index ? part("Transition in", "transition", pick("type", "Style", [["cut", "Hard cut"], ...named(C.transitions)], tr.type || "cut") + range("duration", "Seconds", 0.1, 2, 0.05, tr.duration || 0.5), isOpen("transition", false)) : "")
          + (m ? part("Colour", "color", pick("preset", "Look", [["", "Choose a look"], ...LOOKS], "") + COLOR.map(([k, l, a, b, s, v]) => range(k, l, a, b, s, c[k] ?? v)).join("") + wheels(c) + `<button class="btn sm ghost all" data-do="match">Match to the previous clip</button><button class="btn sm ghost all" data-do="ungrade">Remove grade</button>`, isOpen("color", true)) : "")
          + (m && m.has_audio ? part("Sound", "clipsound", tick2("muted", "Mute", i.muted) + range("volume_db", "Volume dB", -40, 12, 0.5, i.volume_db || 0) + tick2("clean_voice", "Clean voice", i.clean_voice) + range("lead", "Hear it early", 0, 3, 0.1, i.audio_lead || 0) + range("lag", "Hear it longer", 0, 3, 0.1, i.audio_lag || 0), isOpen("clipsound", true)) + part("Equaliser", "shape", soundForm(i), isOpen("shape", false)) : "")
          + part("Creative effects", "fx", fxForm(i), isOpen("fx", false))
          + part("Picture touches", "effects", range("blur", "Blur", 0, 50, 1, fx.blur || 0) + range("grain", "Grain", 0, 50, 1, fx.grain || 0) + range("sharpen", "Sharpen", 0, 2, 0.1, fx.sharpen || 0) + range("rgb_split", "Colour split", 0, 40, 1, fx.rgb_split || 0) + tick2("vignette", "Vignette", fx.vignette) + tick2("grayscale", "Black & white", fx.grayscale) + tick2("flip_h", "Mirror", fx.flip_h), isOpen("effects", false));
      } else if (track === "overlays") {
        const mask = i.mask || {};
        html += part("Place", "item", (i.keys && i.keys.length ? `<p class="hint all">Animated with ${i.keys.length} keyframes. <button class="btn sm ghost" data-do="unkey">Remove animation</button></p>` : range("x", "Across", 0, 1, 0.01, i.x) + range("y", "Down", 0, 1, 0.01, i.y) + range("opacity", "Opacity", 0, 1, 0.01, i.opacity) + range("rotation", "Rotation", -180, 180, 1, i.rotation)) + range("width", "Size", 0.02, 1.5, 0.01, i.width) + tick2("fullscreen", "Full screen", i.fullscreen) + range("fade_in", "Fade in", 0, 3, 0.1, i.fade_in) + range("fade_out", "Fade out", 0, 3, 0.1, i.fade_out) + range("layer", "Layer", 0, 10, 1, i.layer), isOpen("item", true))
          + part("Shape and blend", "look", pick("mask", "Mask", ["none", "rectangle", "rounded", "ellipse", ...(mask.shape === "polygon" || mask.type === "polygon" ? ["polygon"] : [])], mask.shape || mask.type || "none") + range("feather", "Soft edge", 0, 0.5, 0.01, mask.feather || 0) + pick("blend", "Blend", named(C.blends), i.blend || "normal"), isOpen("look", false)) + part("Motion", "motion", motionForm(), isOpen("motion", false)) + part("Creative effects", "fx", fxForm(i), isOpen("fx", false))
          + (m && m.has_audio ? part("Sound", "itemsound", tick2("muted", "Mute", i.muted) + range("volume_db", "Volume dB", -40, 12, 0.5, i.volume_db), isOpen("itemsound", false)) : "");
      } else if (track === "texts") {
        html += part("Title", "item", `<label>Text</label><textarea class="wide" rows="2" data-k="text" aria-label="Text">${esc(i.text)}</textarea>` + field("font", "Font", "text", i.font) + range("size", "Size", 0.02, 0.3, 0.005, i.size) + field("color", "Colour", "color", i.color) + field("stroke", "Outline", "color", i.stroke || "#000000") + tick2("box", "Box", i.box) + (i.keys && i.keys.length ? `<p class="hint all">Animated with ${i.keys.length} keyframes. <button class="btn sm ghost" data-do="unkey">Remove animation</button></p>` : range("x", "Across", 0, 1, 0.01, i.x) + range("y", "Down", 0, 1, 0.01, i.y)) + pick("animation", "Animation", named(C.animations), i.animation), isOpen("item", true)) + part("Motion", "motion", motionForm(), isOpen("motion", false));
      } else if (track === "adjustments") {
        const c = i.color || {};
        html += part("Adjustment", "adjust", field("label", "Name", "text", i.label) + range("fade", "Fade", 0, 5, 0.1, i.fade) + pick("preset", "Look", [["", "Choose a look"], ...LOOKS], "") + COLOR.map(([k, l, a, b, s, v]) => range(k, l, a, b, s, c[k] ?? v)).join("") + pick("fx", "Effect", [["", "None"], ...named(Object.keys(C.fx))], (i.fx[0] || {}).name || "") + (i.fx[0] ? range("amount", "Strength", 0, 1, 0.05, i.fx[0].amount ?? 0.5) : ""), true) + `<p class="hint">Changes everything under it, across cuts. Titles and captions stay as they are.</p>`;
      } else if (track === "captions") {
        html += part("Caption", "item", `<label>Text</label><textarea class="wide" rows="2" data-k="text" aria-label="Text">${esc(i.text)}</textarea>`, true);
      } else {
        html += part("Sound", "item", range("volume_db", "Volume dB", -40, 12, 0.5, i.volume_db) + range("fade_in", "Fade in", 0, 10, 0.1, i.fade_in) + range("fade_out", "Fade out", 0, 10, 0.1, i.fade_out) + (i.loop_out ? "" : tick2("loop", "Loop", i.loop)) + tick2("duck", "Lower under speech", i.duck), isOpen("item", true)) + part("Equaliser", "shape", soundForm(i), isOpen("shape", false));
      }
      html += `<button class="btn sm danger" data-do="delete">Delete</button>`;
    }
    const top = S.formFor === (S.sel || "project") ? box.scrollTop : 0;
    S.formFor = S.sel || "project";
    box.innerHTML = html;
    box.scrollTop = top;
  }
  function setFrom(el) {
    const group = el.closest("[data-group]").dataset.group, key = el.dataset.k, hit = S.sel && find(S.sel), i = hit && hit.item;
    const v = el.type === "checkbox" ? el.checked : el.type === "range" || el.type === "number" ? clamp(Number(el.value), el.min === "" ? -1e9 : +el.min, el.max === "" ? 1e9 : +el.max) : el.value;
    const one = { [key]: v };
    if (group === "output") { if (key === "size") { const [w, h] = v.split("x").map(Number); return w && edit({ op: "set_output", width: w, height: h }); } return edit({ op: "set_output", [key]: key === "fps" ? +v : v }); }
    if (group === "master") { if (key.startsWith("bus:")) { const was = ((S.d.master.buses || {})[key.slice(4)]) || {}; return edit({ op: "set_audio", target_id: key, ...was, volume_db: v }); } return edit({ op: "set_master", [key]: +v }); }
    if (group === "captions" && key === "preset" && !v) return;
    if (group === "captions") return edit({ op: "set_caption_style", [key]: key === "size" ? +v : v });
    if (group === "item" || group === "itemsound") return edit({ op: "update_item", item_id: i.id, ...one });
    if (group === "look") {
      if (key === "blend") return edit({ op: "set_overlay_look", item_id: i.id, blend: v });
      const shape = group && el.closest("[data-group]").querySelector("[data-k=mask]").value;
      if (key === "feather" && shape === "none") return toast("Choose a mask first.");
      const { x = 0, y = 0, w = 1, h = 1, points, feather = 0, invert = false } = i.mask || {};
      return edit({ op: "set_overlay_look", item_id: i.id, mask: shape, x, y, w, h, ...(points ? { points } : {}), feather: key === "feather" ? v : feather, invert });
    }
    if (group === "clip") return edit({ op: "set_clip", clip_id: i.id, ...one });
    if (group === "clipsound") return key === "lead" || key === "lag" ? edit({ op: "split_edit", clip_id: i.id, lead: i.audio_lead || 0, lag: i.audio_lag || 0, ...one }) : edit({ op: "set_clip", clip_id: i.id, ...one });
    if (group === "transition") {
      const now = i.transition || { type: "fade", duration: 0.5 }, type = key === "type" ? v : now.type;
      return edit({ op: "set_transition", clip_id: i.id, type: type === "cut" ? "fade" : type, duration: type === "cut" ? 0 : key === "duration" ? v : now.duration });
    }
    if (group === "effects") { const { blur, grain, sharpen, rgb_split, vignette, grayscale, flip_h } = i.effects || {}; const all = { blur, grain, sharpen, rgb_split, vignette, grayscale, flip_h, ...one }; return edit({ op: "set_effects", clip_id: i.id, ...Object.fromEntries(Object.entries(all).filter(([, q]) => q)) }); }
    if (group === "shape") {
      const was = { ...(i.shape || {}) }, f = el.closest("[data-group]"), val = (k) => +f.querySelector(`[data-k=${k}]`).value;
      if (key.startsWith("eq_")) { f.querySelectorAll(`[data-k=${key}]`).forEach((q) => { q.value = v; }); const mine = EQ.map(([k, , type, freq]) => ({ type, freq, gain: val(`eq_${k}`) })); was.eq = [...(was.eq || []).filter((b) => !EQ.some(([, , type, freq]) => b.type === type && b.freq === freq)), ...mine.filter((b) => b.gain)]; } else was[key] = v;
      return edit({ op: "set_audio", target_id: i.id, ...was });
    }
    if (group === "adjust") {
      // A layer is replaced as a whole, in one step.
      const layer = { start: i.start, end: i.end, fade: i.fade, label: i.label, color: { ...i.color }, fx: i.fx.map((q) => ({ ...q })) };
      if (key === "fade" || key === "label") layer[key] = v;
      else if (key === "preset") { if (!v) return; layer.color = { preset: v }; }
      else if (key === "fx") layer.fx = v ? [{ name: v, amount: 0.5 }] : [];
      else if (key === "amount") layer.fx[0].amount = v;
      else layer.color[key] = v;
      if (!Object.keys(layer.color).length) delete layer.color;
      if (!layer.color && !layer.fx.length) layer.color = { exposure: 0 };
      const was = new Set(S.d.adjustments.map((q) => q.id));
      return edit([{ op: "delete_item", item_id: i.id }, { op: "add_adjustment", ...layer }], "Changed an adjustment").then(() => { const now = S.d.adjustments.find((q) => !was.has(q.id)); if (now) { S.sel = now.id; draw(); } });
    }
    if (group === "color") {
      const keep = {};
      for (const [k] of [...COLOR, ["brightness"], ["gamma"], ["lut_media_id"]]) if (i.color && i.color[k] != null) keep[k] = i.color[k];
      if (key === "preset") return v && edit([{ op: "set_color", clip_id: i.id, preset: v, ...(keep.lut_media_id ? { lut_media_id: keep.lut_media_id } : {}) }, ...regrade(i)]);
      return edit([{ op: "set_color", clip_id: i.id, ...keep, [key]: v }, ...regrade(i)]);
    }
  }
  // set_color starts afresh, so the wheels, curves and isolation made elsewhere are put back after it.
  function regrade(i) {
    const c = i.color || {}, g = {};
    for (const k of ["lift", "gain", "curves", "isolate", "vibrance"]) if (c[k] != null) g[k] = c[k];
    if (c.gamma_wheel) g.gamma = c.gamma_wheel;
    return Object.keys(g).length ? [{ op: "set_grade", target_id: i.id, ...g }] : [];
  }
  $("stRight").addEventListener("input", (e) => {
    const el = e.target;
    if (el.type === "range" && el.dataset.k) { const n = el.nextElementSibling; if (n && n.dataset.k === el.dataset.k) n.value = el.value; }
  });
  $("stRight").addEventListener("change", (e) => {
    if (e.target.id === "stJudgeBy") { S.judge = e.target.value; return; }
    const el = e.target;
    if (el.dataset.lum) {
      const w = $("stRight").querySelector(`[data-wheel=${el.dataset.lum}]`), v = w.dataset.v.split(",").map(Number), m = (v[0] + v[1] + v[2]) / 3;
      return edit({ op: "set_grade", target_id: S.sel, [el.dataset.lum]: v.map((q) => r3(clamp(q - m + +el.value, -1, 1))) });
    }
    if (el.dataset.k) setFrom(el);
  });
  $("stRight").addEventListener("pointerdown", (e) => {
    const w = e.target.closest("[data-wheel]");
    if (!w) return;
    const box = w.getBoundingClientRect(), puck = w.firstChild, v = w.dataset.v.split(",").map(Number), m = (v[0] + v[1] + v[2]) / 3;
    let out = null;
    const move = (ev) => {
      let x = (ev.clientX - box.left) / box.width - 0.5, y = 0.5 - (ev.clientY - box.top) / box.height;
      const far = Math.hypot(x, y); if (far > 0.46) { x *= 0.46 / far; y *= 0.46 / far; }
      puck.style.left = `${50 + x * 100}%`; puck.style.top = `${50 - y * 100}%`;
      out = [0, 1, 2].map((i) => { const a = (i * 2 * Math.PI) / 3; return r3(clamp(m + x * Math.cos(a) + y * Math.sin(a), -1, 1)); });
    };
    w.setPointerCapture(e.pointerId); w.onpointermove = move;
    w.onpointerup = () => { w.onpointermove = w.onpointerup = null; if (out) edit({ op: "set_grade", target_id: S.sel, [w.dataset.wheel]: out }); };
  });
  $("stRight").addEventListener("dblclick", (e) => { const w = e.target.closest("[data-wheel]"); if (w) edit({ op: "set_grade", target_id: S.sel, [w.dataset.wheel]: [0, 0, 0] }); });
  $("stRight").addEventListener("click", async (e) => {
    const t = e.target, what = t.dataset.do;
    try {
      if (what === "delete") return remove(true);
      if (what === "samelook") return edit({ op: "copy_look", from_id: S.sel, to: [...S.also] });
      if (what === "unkey") return edit({ op: "set_keyframes", item_id: S.sel, keyframes: [] });
      if (what === "fx" || what === "fxhit") {
        const a = span(hitTrack(), find(S.sel).item)[0], at = r3(Math.max(0, S.t - a));
        return edit({ op: "add_fx", target_id: S.sel, name: $("stFx").value, amount: +$("stFxAmount").value, ...(what === "fxhit" ? { start: at, end: r3(at + 0.5) } : {}) });
      }
      if (what === "unfx") return edit({ op: "remove_fx", target_id: S.sel, name: t.dataset.fx });
      if (what === "animate") return edit({ op: "animate_item", item_id: S.sel, enter: $("stEnter").value, loop: $("stLoop").value, leave: $("stLeave").value });
      if (what === "captions") return edit({ op: "generate_captions" });
      if (what === "ungrade") return edit([{ op: "set_color", clip_id: S.sel, preset: "none" }, { op: "set_grade", target_id: S.sel, reset: true }]);
      if (what === "match") {
        const k = S.d.clips.findIndex((c) => c.id === S.sel);
        if (k < 1) return toast("There is no clip before this one.");
        const r = await wait("match_color", { project_id: S.pid, reference_clip_id: S.d.clips[k - 1].id, clip_ids: [S.sel] }, "Matching");
        toast(`Difference went from ${r.matched[0].difference_before} to ${r.matched[0].difference_after}.`);
        await refresh(true); return autoRender();
      }
      if (t.id === "stScopes") { S.scope = await call("view_scopes", { project_id: S.pid, time: r3(S.t) }); return drawRight(); }
      const issue = t.closest("[data-at]"); if (issue) return seek(+issue.dataset.at);
      if (t.id === "stJudge") { const [k, v] = S.judge.split(":"); S.review = await wait("review_edit", { project_id: S.pid, ...(v ? { [k]: v } : {}) }, "Watching the cut"); return drawRight(); }
      if (what === "srt") return $("stSrt").click();
      if (t.id === "stCheck") { busy("Checking"); try { S.check = await call("check_edit", { project_id: S.pid }); } finally { busy(""); } return drawRight(); }
    } catch (err) { toast(err.message, 6000); }
  });

  // ---------------------------------------------------------------- timeline
  function lanes() {
    const d = S.d, out = [];
    const pack = (track, items, label, h) => {
      // Items that overlap in time go on their own rows, like tracks.
      const rows = [];
      for (const i of [...items].sort((a, b) => a.start - b.start)) {
        const [a, b] = span(track, i);
        let row = rows.find((r) => r.end <= a + 0.001);
        if (!row) rows.push(row = { end: 0, items: [] });
        row.items.push(i); row.end = b;
      }
      rows.forEach((r, k) => out.push({ track, items: r.items, label: k ? "" : label, h }));
    };
    pack("texts", d.texts, "Titles", 24);
    pack("adjustments", d.adjustments, "Adjustment", 22);
    if (d.captions.length) out.push({ track: "captions", items: d.captions, label: "Captions", h: 24 });
    for (const layer of [...new Set(d.overlays.map((o) => o.layer || 0))].sort((a, b) => b - a)) pack("overlays", d.overlays.filter((o) => (o.layer || 0) === layer), `Overlay ${layer + 1}`, 38);
    out.push({ track: "clips", items: d.clips, label: "Video", h: 70 });
    for (const [role, label] of [["voiceover", "Voice"], ["bgm", "Music"], ["sfx", "Effects"], ["room_tone", "Room tone"]]) pack("audio", d.audio.filter((a) => a.role === role), label, 32);
    return out;
  }
  function drawTimeline() {
    const d = S.d, box = $("stLanes"), heads = $("stHeads");
    if (!d) { box.innerHTML = heads.innerHTML = ""; return; }
    const width = Math.max($("stScroll").clientWidth - 2, (d.duration + 4) * S.px), rows = lanes(), shut = new Set(d.locks.filter((l) => l.start == null && l.end == null).flatMap((l) => l.tracks));
    heads.innerHTML = `<div class="st-head" style="height:27px"></div>` + rows.map((r) => `<div class="st-head" style="height:${r.h + 1}px"><span>${r.label}</span>${r.label && ["texts", "captions", "overlays"].includes(r.track) ? `<button data-show="${r.track}" class="${d.hidden_tracks.includes(r.track) ? "on" : ""}" title="Show or hide this track in the picture">${d.hidden_tracks.includes(r.track) ? "Hidden" : "Hide"}</button>` : ""}${r.label && r.track !== "adjustments" ? `<button data-lock="${r.track}" class="${shut.has(r.track) ? "on" : ""}" title="${shut.has(r.track) ? "Locked: no one, including an AI, can change it. Click to unlock." : "Lock this track, also against AIs"}">${shut.has(r.track) ? "Locked" : "Lock"}</button>` : ""}</div>`).join("");
    const stepBy = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find((s) => s * S.px >= 70) || 1200;
    let html = `<div class="st-ruler" id="stRuler">`;
    for (let t = 0; t * S.px < width; t += stepBy) html += `<span style="left:${t * S.px}px">${stepBy < 1 ? short(t) : `${Math.floor(t / 60)}:${String(Math.round(t % 60)).padStart(2, "0")}`}</span>`;
    html += d.markers.map((m) => `<button class="st-mark" data-marker="${m.id}" style="left:${m.start * S.px}px;--mk:${MARKS[m.kind] || MARKS.note}" title="${esc(`${m.kind}: ${m.label || ""} at ${short(m.start)}`)}" aria-label="${esc(`Marker ${m.label || m.kind}`)}"></button>`).join("") + "</div>";
    for (const r of rows) {
      html += `<div class="st-lane" data-track="${r.track}" style="height:${r.h + 1}px">`;
      for (const i of r.items) {
        const [a, b] = span(r.track, i), w = Math.max(2, (b - a) * S.px - 1), m = i.media_id ? d.media[i.media_id] : null;
        let inner = "";
        if (w > 60 && m && r.track !== "audio" && (m.kind === "video" || m.kind === "image")) {
          const n = Math.min(60, Math.ceil(w / 72)), src = (k) => { const s = (k * 72 / S.px) * (i.speed || 1); return i.kind === "freeze" ? i.at : r.track === "overlays" ? (i.in || 0) + s : i.reverse ? i.out - s : i.in + s; };
          inner += `<div class="film" ${r.track === "overlays" ? 'style="bottom:0"' : ""}>${Array.from({ length: n }, (_, k) => `<img loading="lazy" alt="" draggable="false" src="${esc(thumb(i.media_id, m.kind === "image" ? 0 : clamp(src(k), 0, m.duration)))}">`).join("")}</div>`;
        }
        if (m && m.has_audio && (r.track === "audio" || r.track === "clips") && w > 12) inner += `<canvas data-wave="${i.id}" height="${r.track === "audio" ? 28 : 20}" style="height:${r.track === "audio" ? "100%" : "20px"}"></canvas>`;
        if (r.track === "clips" && i.transition) inner += `<div class="tr" style="width:${i.transition.duration * S.px}px"></div>`;
        for (const k of i.keys || i.volume_keys || i.zoom || []) inner += `<span class="kf" style="left:${k.t * S.px}px"></span>`;
        const tags = [i.speed && i.speed !== 1 ? `${i.speed}x` : "", i.reverse ? "reversed" : "", i.audio_lead || i.audio_lag ? "J/L" : "", i.color && typeof i.color === "object" && Object.keys(i.color).length ? "graded" : ""].filter(Boolean).join(" ");
        html += `<div class="st-item ${i.id === S.sel ? "on" : ""} ${S.also.has(i.id) ? "also" : ""} ${r.track === "adjustments" ? "adj" : ""} ${S.fresh && S.fresh.has(i.id) ? "fresh" : ""} ${(i.muted && r.track === "audio") || d.hidden_tracks.includes(r.track) ? "dim" : ""}" tabindex="0" data-id="${i.id}" style="left:${a * S.px}px;width:${w}px;--c:${CLIP[r.track]}" title="${esc(name(r.track, i))}">${inner}${w > 26 ? `<span class="lbl">${esc(name(r.track, i))}${tags ? ` · ${tags}` : ""}</span>` : ""}${r.track === "captions" ? "" : '<div class="grip" style="left:0" data-edge="in"></div><div class="grip" style="right:0" data-edge="out"></div>'}</div>`;
      }
      html += d.locks.filter((l) => l.tracks.includes(r.track)).map((l) => `<div class="st-lockzone" style="left:${(l.start || 0) * S.px}px;width:${((l.end ?? d.duration) - (l.start || 0)) * S.px}px"></div>`).join("") + "</div>";
    }
    S.fresh = null;
    box.style.width = `${width}px`;
    box.innerHTML = html + `<div class="st-play" style="left:${S.t * S.px}px"></div>`;
    box.querySelectorAll("canvas").forEach(drawWave);
  }
  function drawWave(cv) {
    const { item: i, track } = find(cv.dataset.wave), from = i.audio_from || { media_id: i.media_id, offset: 0 }, mid = from.media_id, m = S.d.media[mid];
    const key = `${S.pid}/${mid}`;
    if (!S.waves[key]) { S.waves[key] = get("waveform", { media_id: mid }).then((r) => { S.waves[key] = r.peaks; root.querySelectorAll("canvas").forEach((c) => { const q = find(c.dataset.wave); if (q && (q.item.audio_from || q.item).media_id === mid) drawWave(c); }); }).catch(() => { S.waves[key] = []; }); return; }
    if (!Array.isArray(S.waves[key]) || !S.waves[key].length) return;
    const peaks = S.waves[key], w = Math.min(6000, Math.max(1, Math.round(cv.parentElement.clientWidth))), h = cv.height, g = cv.getContext("2d");
    cv.width = w;
    const [a, b] = span(track, i), len = (b - a) * (i.speed || 1), start = (i.in || 0) + (from.offset || 0), gain = Math.pow(10, clamp(i.volume_db || 0, -40, 12) / 20);
    g.fillStyle = i.muted ? "rgba(255,255,255,.15)" : "rgba(255,255,255,.6)";
    for (let x = 0; x < w; x += 2) {
      let t = start + (i.reverse ? 1 - x / w : x / w) * len;
      if (i.loop) t %= m.duration;
      const p = clamp(((peaks[Math.floor((t / m.duration) * peaks.length)] || 0) / 100) * gain, 0, 1) * h;
      g.fillRect(x, track === "audio" ? (h - p) / 2 : h - p, 1.4, Math.max(p, 0.6));
    }
  }

  const edges = (skip) => { const out = [0, S.t, ...S.d.markers.map((m) => m.start)]; for (const track of Object.keys(CLIP)) for (const i of S.d[track]) if (i.id !== skip) out.push(...span(track, i)); return out; };
  function snapTo(t, points) {
    if (!S.snap) return [t, null];
    const best = points.reduce((p, q) => (Math.abs(q - t) < Math.abs(p - t) ? q : p), Infinity);
    return Math.abs(best - t) * S.px < 8 ? [best, best] : [t, null];
  }
  function tip(e, text) {
    let el = document.querySelector(".st-tip");
    if (text === null) { if (el) el.remove(); root.querySelectorAll(".st-snap").forEach((x) => x.remove()); return; }
    if (!el) { el = document.createElement("div"); el.className = "st-tip"; document.body.append(el); }
    el.textContent = text; el.style.left = `${e.clientX + 12}px`; el.style.top = `${e.clientY - 28}px`;
  }
  function snapLine(t) {
    root.querySelectorAll(".st-snap").forEach((x) => x.remove());
    if (t === null) return;
    const el = document.createElement("div"); el.className = "st-snap"; el.style.left = `${t * S.px}px`; $("stLanes").append(el);
  }
  const atX = (e) => clamp((e.clientX - $("stLanes").getBoundingClientRect().left) / S.px, 0, S.d.duration);

  $("stLanes").addEventListener("pointerdown", (e) => {
    if (e.button || !S.d) return;
    const mark = e.target.closest("[data-marker]"), el = e.target.closest(".st-item");
    if (mark) { const m = S.d.markers.find((x) => x.id === mark.dataset.marker); closeSource(); seek(m.start); S.sel = null; draw(); $("stMarker").classList.remove("hidden"); $("stMarker").dataset.id = m.id; $("stMarkerText").textContent = `${m.kind}${m.label ? `: ${m.label}` : ""}`; return; }
    $("stMarker").classList.add("hidden");
    closeSource();
    if (!el) {
      // Ruler and empty space: move the playhead.
      if (!e.target.closest(".st-ruler")) { S.sel = null; S.also.clear(); draw(); }
      seek(atX(e));
      const move = (ev) => seek(snapTo(atX(ev), edges().filter((t) => t !== S.t))[0]), up = () => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); };
      addEventListener("pointermove", move); addEventListener("pointerup", up);
      return;
    }
    const id = el.dataset.id, { track, item } = find(id), edge = e.target.dataset.edge;
    if (e.shiftKey || e.ctrlKey || e.metaKey) {
      if (!S.sel) S.sel = id;
      else if (S.sel === id) { S.sel = [...S.also][0] || null; S.also.delete(S.sel); }
      else if (!S.also.delete(id)) S.also.add(id);
      S.right = "edit"; drawRight(); return drawTimeline();
    }
    if (!S.also.has(id) && S.sel !== id && S.also.size) { S.also.clear(); root.querySelectorAll(".st-item.also").forEach((x) => x.classList.remove("also")); }
    if (!S.also.has(id) && S.sel !== id) { S.sel = id; root.querySelectorAll(".st-item.on").forEach((x) => x.classList.remove("on")); el.classList.add("on"); S.right = "edit"; drawRight(); }
    if (track === "captions") return seek(item.start);
    drag(e, el, track, item, edge);
  });
  function drag(e, el, track, item, edge) {
    const x0 = e.clientX, [a, b] = span(track, item), points = edges(item.id), speed = item.speed || 1, clip = track === "clips";
    let dt = 0, moved = false;
    const tool = clip ? S.tool : "select";
    const move = (ev) => {
      if (!moved && Math.abs(ev.clientX - x0) < 4) return;
      moved = true;
      let raw = (ev.clientX - x0) / S.px, at = null;
      if (tool !== "slip" && (!clip || edge || tool !== "select")) {
        const base = edge === "out" || (clip && tool === "roll" && edge !== "in") ? b : a;
        let t; [t, at] = snapTo(base + raw, points); raw = t - base;
        if (!edge && at === null && !clip) { [t, at] = snapTo(b + (ev.clientX - x0) / S.px, points); if (at !== null) raw = t - b; }
      }
      dt = raw; snapLine(at);
      if (edge === "in" && tool === "select") { dt = Math.min(dt, b - a - 0.1); el.style.left = `${(a + dt) * S.px}px`; el.style.width = `${(b - a - dt) * S.px}px`; }
      else if (edge === "out" && tool === "select") { dt = Math.max(dt, 0.1 - (b - a)); el.style.width = `${(b - a + dt) * S.px}px`; }
      else if (tool !== "slip" && tool !== "roll") { el.style.left = `${(a + dt) * S.px}px`; el.style.zIndex = 5; el.style.opacity = 0.8; }
      tip(ev, `${tool === "select" ? (edge ? "Trim" : "Move") : tool[0].toUpperCase() + tool.slice(1)} ${dt >= 0 ? "+" : ""}${dt.toFixed(2)}s`);
    };
    const up = (ev) => {
      removeEventListener("pointermove", move); removeEventListener("pointerup", up); tip(ev, null);
      if (!moved) return;
      dt = r3(dt);
      if (!dt || ev.type === "pointercancel") return drawTimeline();
      if (!clip) {
        const others = picked().length > 1 && picked().includes(item.id) ? picked().filter((q) => q !== item.id).map(find).filter((q) => !["clips", "captions"].includes(q.track)) : [];
        if (!edge && others.length) {
          const all = [{ track, item }, ...others], by = Math.max(dt, -Math.min(...all.map((q) => q.item.start)));
          return edit(all.map((q) => ({ op: "update_item", item_id: q.item.id, start: r3(q.item.start + by), ...(q.item.end != null ? { end: r3(q.item.end + by) } : {}) })), `Moved ${all.length} items`);
        }
        if (!edge) return edit({ op: "update_item", item_id: item.id, start: r3(Math.max(0, a + dt)), ...(track === "texts" || track === "adjustments" || (track === "audio" && item.end != null) ? { end: r3(b + Math.max(dt, -a)) } : {}) });
        if (track === "texts" || track === "adjustments") return edit({ op: "update_item", item_id: item.id, [edge === "in" ? "start" : "end"]: r3(edge === "in" ? Math.max(0, a + dt) : b + dt) });
        const inMove = { start: r3(a + dt), ...(S.d.media[item.media_id].kind === "image" ? {} : { in: r3(Math.max(0, (item.in || 0) + dt * speed)) }) };
        if (track === "overlays") return edit({ op: "update_item", item_id: item.id, ...(edge === "in" ? { ...inMove, duration: r3(b - a - dt) } : { duration: r3(b - a + dt) }) });
        return edit({ op: "update_item", item_id: item.id, ...(edge === "in" ? { ...inMove, end: r3(b) } : { end: r3(b + dt) }) });
      }
      if (tool === "roll") {
        const right = edge === "in" || (!edge && e.clientX - el.getBoundingClientRect().left < (b - a) * S.px / 2) ? item : S.d.clips[item.index + 1];
        return right ? edit({ op: "roll_edit", clip_id: right.id, delta: dt }) : drawTimeline();
      }
      if (tool === "slip") return edit({ op: "slip_clip", clip_id: item.id, delta: r3(-dt * speed) });
      if (tool === "slide") return edit({ op: "slide_clip", clip_id: item.id, delta: dt });
      if (edge) {
        if (item.kind !== "media") return edit({ op: "trim_clip", clip_id: item.id, out: r3(item.out + (edge === "in" ? -dt : dt)) });
        const first = (edge === "in") !== !!item.reverse, by = (item.reverse ? -dt : dt) * speed;
        return edit({ op: "trim_clip", clip_id: item.id, ...(first ? { in: r3(Math.max(0, item.in + by)) } : { out: r3(Math.min(S.d.media[item.media_id].duration || 1e9, item.out + by)) }) });
      }
      const mid = (a + b) / 2 + dt, index = S.d.clips.filter((c) => c.id !== item.id && (c.start + c.end) / 2 < mid).length;
      return index === item.index ? drawTimeline() : edit({ op: "move_clip", clip_id: item.id, index });
    };
    addEventListener("pointermove", move); addEventListener("pointerup", up);
  }
  $("stLanes").addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("text/media")) e.preventDefault(); });
  $("stLanes").addEventListener("drop", (e) => {
    const mid = e.dataTransfer.getData("text/media"); if (!mid) return;
    e.preventDefault();
    const at = dropAt(e, e.target.closest("[data-track]"));
    addMedia(mid, at.how, Math.min(at.t, S.d.duration));
  });
  function dropAt(e, lane) {
    const track = lane ? lane.dataset.track : "clips", t = Math.max(0, (e.clientX - $("stLanes").getBoundingClientRect().left) / S.px);
    return { t, how: track === "overlays" || track === "texts" || track === "adjustments" ? "overlay" : track === "audio" ? "sound" : t >= S.d.duration ? "end" : "insert" };
  }
  $("stHeads").addEventListener("click", (e) => {
    const show = e.target.dataset.show; if (show) return edit({ op: "show_track", track: show, visible: S.d.hidden_tracks.includes(show) });
    const track = e.target.dataset.lock; if (!track) return;
    const on = S.d.locks.filter((l) => l.start == null && l.end == null && l.tracks.includes(track));
    if (!on.length) return edit({ op: "lock", tracks: [track] }, `Locked ${TRACK_NAMES[track].toLowerCase()}`);
    // A lock can cover several tracks: open only this one.
    edit(on.flatMap((l) => [{ op: "unlock", lock_id: l.id }, ...(l.tracks.length > 1 ? [{ op: "lock", tracks: l.tracks.filter((x) => x !== track), reason: l.reason || "" }] : [])]), `Unlocked ${TRACK_NAMES[track].toLowerCase()}`);
  });
  $("stScroll").addEventListener("wheel", (e) => {
    if (!e.ctrlKey || !S.d) return;
    e.preventDefault(); zoom(S.px * (e.deltaY < 0 ? 1.2 : 1 / 1.2), atX(e));
  }, { passive: false });
  function zoom(px, about = S.t) {
    const sc = $("stScroll"), keep = about * S.px - sc.scrollLeft;
    S.px = clamp(px, 2, 400); $("stZoom").value = Math.log2(S.px);
    drawTimeline(); sc.scrollLeft = about * S.px - keep;
  }
  const fitAll = () => S.d && S.d.duration && zoom(($("stScroll").clientWidth - 40) / S.d.duration, 0);

  // ---------------------------------------------------------------- commands
  function remove(ripple) {
    if (S.left === "script" && S.cut && !S.sel) return cutWords();
    const hit = S.sel && find(S.sel); if (!hit) return;
    // Things lying over the film go first: cutting a clip out can take them along.
    const gone = picked().map((id) => [id, find(id).track]).sort((a, b) => (a[1] === "clips") - (b[1] === "clips"));
    if (S.also.size && gone.filter((q) => q[1] === "clips").length === S.d.clips.length) return toast("That would delete every clip. Leave at least one.");
    edit(gone.map(([id, track]) => (track === "clips" ? { op: "delete_clip", clip_id: id, ripple } : { op: "delete_item", item_id: id })), gone.length > 1 ? `Deleted ${gone.length} items` : undefined);
  }
  const over = () => (S.sel && ["clips", "overlays"].includes(hitTrack()) ? S.sel : S.d.clips.length ? clipAt(S.t).id : null);
  function paste() {
    if (!S.copied || !find(S.copied)) return toast("Copy something on the timeline first.");
    const was = new Set(everything(S.d).map((q) => q.id));
    return edit({ op: "duplicate", item_id: S.copied, start: r3(S.t) }, "Pasted").then(() => { const now = everything(S.d).find((q) => !was.has(q.id)); if (now) { S.sel = now.id; S.also.clear(); draw(); } });
  }
  function pasteLook() {
    const from = S.copied && find(S.copied);
    if (!from || !["clips", "overlays"].includes(from.track)) return toast("Copy a clip or overlay first.");
    const to = picked().filter((id) => id !== S.copied && ["clips", "overlays"].includes(find(id).track));
    return to.length ? edit({ op: "copy_look", from_id: S.copied, to }, "Pasted the look") : toast("Select where the look should go.");
  }
  const layer = () => edit({ op: "add_adjustment", start: r3(Math.min(S.t, S.d.duration - 0.1)), end: r3(Math.min(S.d.duration, S.t + 4)), color: { preset: "cinematic" }, fade: 0.3 }).then(() => { const now = S.d.adjustments.at(-1); if (now) { S.sel = now.id; S.also.clear(); S.right = "edit"; draw(); } });

  // Everything by name: commands, and every look and sound the studio knows.
  function commands() {
    const tool = (label, name, args, say) => () => own(label, name, args, say).catch((e) => toast(e.message, 6000)), out = [];
    const add = (group, label, run) => out.push({ group, label, run });
    for (const [k, label] of Object.entries({ split: "Split at playhead", left: "Trim left of playhead", right: "Trim right of playhead", delete: "Delete selection", gap: "Delete and leave a gap", copy: "Copy", paste: "Paste at playhead", look: "Paste look", layer: "Add adjustment layer", title: "Add title", marker: "Add marker", undo: "Undo", redo: "Redo", render: "Update picture", fit: "Show the whole edit", export: "Export", help: "Keyboard shortcuts" })) add("Command", label, DO[k]);
    add("Command", "Make captions from speech", () => edit({ op: "generate_captions" }));
    add("Command", "Bring in captions (SRT)", () => $("stSrt").click());
    add("Command", "Judge the cut", () => { S.right = "check"; drawRight(); $("stJudge").click(); });
    add("Command", "Add progress bar", tool("Adding the bar", "add_progress_bar", {}));
    add("Command", "Close gaps", () => edit({ op: "close_gaps" }));
    for (const title of root.querySelectorAll(".st-sec").length ? [...root.querySelectorAll(".st-sec")].map((x) => x.dataset.sec) : []) add("Create panel", title, () => { S.left = "create"; S.secs.add(title); drawLeft(); });
    const target = (fn) => () => { const id = over(); return id ? fn(id) : toast("Add a clip first."); };
    for (const k of Object.keys(C.fx)) add("Effect", word(k), target((id) => edit({ op: "add_fx", target_id: id, name: k, amount: 0.5 })));
    for (const k of Object.keys(C.code_effects || {})) add("Special effect", word(k), tool("Applying", "code_effect", { preset: k, time: r3(Math.max(0, Math.min(S.t, S.d.duration - 0.05))), amount: 0.8 }));
    for (const k of C.transitions) add("Transition into this clip", word(k), () => { const c = S.d.clips.length ? clipAt(S.t) : null; return c && c.index ? edit({ op: "set_transition", clip_id: c.id, type: k, duration: 0.5 }) : toast("Put the playhead in a later clip."); });
    for (const k of LOOKS.slice(1)) add("Colour look", word(k), target((id) => (find(id).track === "clips" ? edit({ op: "set_color", clip_id: id, preset: k }) : toast("Colour looks go on clips."))));
    for (const k of C.caption_looks) add("Caption look", word(k), () => edit({ op: "set_caption_style", preset: k }));
    for (const k of Object.keys(C.styles)) add("Style for the whole edit", word(k), tool("Styling", "apply_style", { style: k }));
    for (const k of Object.keys(C.moods)) add("Compose music", word(k), tool("Composing", "make_music", { mood: k }));
    for (const k of Object.keys(C.sounds)) add("Sound effect", word(k), tool("Making the sound", "make_sound", { kind: k, start: r3(S.t) }));
    for (const k of Object.keys(C.gags || {})) add("Joke", word(k), tool("Setting the joke", "add_gag", { gag: k, time: r3(S.t) }));
    for (const k of Object.keys((S.plans || {}).reference_styles || {})) add("Edit like", word(k), tool("Matching the style", "match_reference", { style: k }));
    return out;
  }
  let found = [], at = 0;
  function drawFound() {
    const q = $("stFindText").value.toLowerCase().split(/\s+/).filter(Boolean), score = (c) => (c.label.toLowerCase().startsWith(q[0] || "") ? 0 : 1);
    found = S.commands.filter((c) => q.every((w) => `${c.label} ${c.group}`.toLowerCase().includes(w))).sort((a, b) => (q.length ? score(a) - score(b) : 0)).slice(0, 60);
    at = clamp(at, 0, Math.max(0, found.length - 1));
    $("stFindList").innerHTML = found.map((c, k) => `<button role="option" tabindex="-1" aria-selected="${k === at}" data-k="${k}" class="${k === at ? "on" : ""}"><span>${esc(c.label)}</span><small>${esc(c.group)}</small></button>`).join("") || `<p class="hint">Nothing by that name.</p>`;
    const on = $("stFindList").querySelector(".on"); if (on) on.scrollIntoView({ block: "nearest" });
  }
  function choose(k) { const c = found[k]; $("stFindAll").close(); if (c) c.run(); }
  $("stFindText").addEventListener("input", () => { at = 0; drawFound(); });
  $("stFindAll").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { at += e.key === "ArrowDown" ? 1 : -1; drawFound(); } else if (e.key === "Enter") choose(at); else return;
    e.preventDefault();
  });
  $("stFindList").addEventListener("click", (e) => { const b = e.target.closest("[data-k]"); if (b) choose(+b.dataset.k); });
  for (const id of ["stFindAll", "stHelp"]) $(id).addEventListener("click", (e) => { if (e.target === $(id)) $(id).close(); });
  $("stHelpClose").addEventListener("click", () => $("stHelp").close());
  const HELP = [["Space", "Play or pause"], ["J K L", "Back, pause, faster"], ["← →", "One frame; with Shift one second"], ["↑ ↓", "Previous or next cut"], ["S", "Split"], ["Q W", "Trim left or right of the playhead"], ["Delete", "Delete and close the gap"], ["Shift Delete", "Delete and leave a gap"], ["Shift click", "Select several"], ["Ctrl A", "Select every clip"], ["Ctrl C, V", "Copy, paste at the playhead"], ["Ctrl Shift V", "Paste only the look"], ["Ctrl D", "Duplicate"], ["Ctrl Z, Y", "Undo, redo"], ["Ctrl K", "Find any command"], ["V R Y U", "Select, roll, slip, slide"], ["T", "Title"], ["A", "Adjustment layer"], ["M", "Marker"], ["N", "Snapping"], ["+ − \\", "Zoom in, out, show all"], ["I O", "Mark in and out in an opened source"]];

  // Right click on the timeline
  function closeMenu() { const m = document.querySelector(".st-menu"); if (m) m.remove(); }
  $("stLanes").addEventListener("contextmenu", (e) => {
    if (!S.d) return;
    e.preventDefault(); closeMenu();
    const el = e.target.closest(".st-item"), r = el && el.getBoundingClientRect(), x = e.clientX || (r ? r.left + 20 : 0), y = e.clientY || (r ? r.bottom : 0);
    if (el && !picked().includes(el.dataset.id)) { S.sel = el.dataset.id; S.also.clear(); S.right = "edit"; draw(); }
    if (!el) { S.sel = null; S.also.clear(); seek(atX(e)); draw(); }
    const hit = S.sel && find(S.sel), clip = hit && hit.track === "clips", look = hit && ["clips", "overlays"].includes(hit.track), from = S.copied && find(S.copied);
    const rows = el ? [["Copy", "Ctrl C", DO.copy, hit.track === "captions"], ["Duplicate", "Ctrl D", DO.twice, hit.track === "captions"], ["Paste look", "Ctrl Shift V", pasteLook, !look || !from || S.copied === S.sel], null,
      ...(clip ? [["Split at playhead", "S", DO.split], ["Freeze the picture at the playhead", "", () => edit([{ op: "split_clip", at: r3(S.t) }, { op: "add_freeze_frame", media_id: hit.item.media_id, at: r3(hit.item.reverse ? hit.item.out - (S.t - hit.item.start) * hit.item.speed : hit.item.in + (S.t - hit.item.start) * hit.item.speed), duration: 1.5, index: hit.item.index + 1 }], "Froze the picture"), hit.item.kind !== "media" || S.t < hit.item.start + 0.1 || S.t > hit.item.end - 0.1], [hit.item.muted ? "Unmute" : "Mute", "", () => edit({ op: "set_clip", clip_id: S.sel, muted: !hit.item.muted }), !hit.item.media_id || !S.d.media[hit.item.media_id].has_audio], ["Look of this clip on every clip", "", () => edit({ op: "copy_look", from_id: S.sel, to: ["all"] }), S.d.clips.length < 2], null] : []),
      ["Delete", "Delete", DO.delete], ...(clip ? [["Delete and leave a gap", "Shift Delete", DO.gap]] : [])]
      : [["Paste here", "Ctrl V", paste, !from], ["Split here", "S", DO.split, !S.d.clips.length], ["Add title here", "T", DO.title, !S.d.clips.length], ["Add adjustment layer here", "A", layer, !S.d.clips.length], ["Add marker here", "M", marker], null, ["Close gaps", "", () => edit({ op: "close_gaps" }), !S.d.clips.length]];
    const m = document.createElement("div"); m.className = "st-menu"; m.setAttribute("role", "menu");
    m.innerHTML = rows.map((q, k) => (q ? `<button role="menuitem" data-k="${k}" ${q[3] ? "disabled" : ""}><span>${esc(q[0])}</span><kbd>${esc(q[1])}</kbd></button>` : "<hr>")).join("");
    root.append(m);
    m.style.left = `${Math.max(4, Math.min(x, innerWidth - m.offsetWidth - 6))}px`; m.style.top = `${Math.max(4, Math.min(y, innerHeight - m.offsetHeight - 6))}px`;
    m.addEventListener("click", (ev) => { const b = ev.target.closest("[data-k]"); if (!b || b.disabled) return; closeMenu(); rows[+b.dataset.k][2](); });
    m.addEventListener("keydown", (ev) => {
      const all = [...m.querySelectorAll("button:not(:disabled)")], k = all.indexOf(document.activeElement);
      if (ev.key === "ArrowDown") all[(k + 1) % all.length].focus(); else if (ev.key === "ArrowUp") all[(k - 1 + all.length) % all.length].focus(); else if (ev.key === "Escape") closeMenu(); else return;
      ev.preventDefault(); ev.stopPropagation();
    });
    const one = m.querySelector("button:not(:disabled)"); if (one) one.focus();
  });
  addEventListener("pointerdown", (e) => { if (!e.target.closest(".st-menu")) closeMenu(); }, true);
  addEventListener("blur", closeMenu);
  function trimToPlayhead(side) {
    const c = clipAt(S.t); if (!c || S.t <= c.start + 0.02 || S.t >= c.end - 0.02) return toast("Put the playhead inside a clip.");
    if (c.kind !== "media") return toast("Drag the edge of a still to change its length.");
    const into = (S.t - c.start) * (c.speed || 1), src = r3(c.reverse ? c.out - into : c.in + into);
    const t = c.start;
    edit({ op: "trim_clip", clip_id: c.id, [(side === "left") !== !!c.reverse ? "in" : "out"]: src }).then(() => { if (side === "left") seek(t); });
  }
  const jump = (dir) => { const t = S.d.clips.flatMap((c) => [c.start, c.end]), eps = 0.02; const next = dir > 0 ? t.filter((x) => x > S.t + eps) : t.filter((x) => x < S.t - eps); if (next.length) seek(dir > 0 ? Math.min(...next) : Math.max(...next)); };
  async function marker() {
    const at = r3(S.t), label = prompt("Name this moment. Start with chapter:, setup:, payoff:, reaction: or beat: to say what it is.", "");
    if (label === null) return;
    const m = label.match(/^\s*(note|chapter|beat|setup|payoff|reaction|music)\s*:\s*(.*)$/i);
    edit({ op: "add_marker", t: at, label: m ? m[2] : label, ...(m ? { kind: m[1].toLowerCase() } : {}) });
  }
  const DO = {
    undo: () => step("undo"), redo: () => step("redo"), split: () => edit({ op: "split_clip", at: r3(S.t) }).then(() => { S.sel = clipAt(S.t).id; draw(); }), left: () => trimToPlayhead("left"), right: () => trimToPlayhead("right"),
    delete: () => remove(true), gap: () => remove(false), marker, title: () => edit({ op: "add_text", text: "Title", start: r3(S.t), end: r3(Math.min(S.d.duration, S.t + 3)), preset: "title", animation: "fade" }),
    snap: () => { S.snap = !S.snap; drawTools(); }, fit: fitAll, render, play: () => play(), prev: () => jump(-1), next: () => jump(1),
    unmark: () => { edit({ op: "delete_item", item_id: $("stMarker").dataset.id }); $("stMarker").classList.add("hidden"); },
    in: () => { S.source.a = Math.min(r3(srcVideo.currentTime), S.source.b - 0.1); showPreview(); }, out: () => { S.source.b = Math.max(r3(srcVideo.currentTime), S.source.a + 0.1); showPreview(); },
    srcinsert: () => { const s = S.source; closeSource(); addMedia(s.mid, "insert", S.t, s.a, s.b); }, srcoverlay: () => { const s = S.source; closeSource(); addMedia(s.mid, "overlay", S.t, s.a, s.b); }, srcclose: closeSource,
    export: () => $("stExport").showModal(), layer, paste, look: pasteLook,
    copy: () => { const hit = S.sel && find(S.sel); if (!hit) return toast("Select something first."); if (hit.track === "captions") return toast("Captions belong to the speech and cannot be copied."); S.copied = S.sel; toast(`Copied ${name(hit.track, hit.item)}`); },
    twice: () => { const hit = S.sel && find(S.sel); if (!hit || hit.track === "captions") return; const end = span(hit.track, hit.item)[1]; return edit({ op: "duplicate", item_id: S.sel, ...(hit.track !== "clips" && end >= S.d.duration - 0.05 ? { start: hit.item.start } : {}) }, "Duplicated"); },
    all: () => { S.sel = S.d.clips.length ? S.d.clips[0].id : null; S.also = new Set(S.d.clips.slice(1).map((c) => c.id)); S.right = "edit"; draw(); },
    find: () => { if (!S.plans) loadPlans(); S.commands = commands(); $("stFindText").value = ""; at = 0; $("stFindAll").showModal(); drawFound(); $("stFindText").focus(); },
    help: () => { $("stHelpList").innerHTML = HELP.map(([k, v]) => `<dt><kbd>${esc(k)}</kbd></dt><dd>${esc(v)}</dd>`).join(""); $("stHelp").showModal(); },
  };
  root.addEventListener("click", (e) => {
    const b = e.target.closest("[data-cmd],[data-tool],[data-left],[data-right]"); if (!b) return;
    if (b.dataset.left) { S.left = b.dataset.left; drawLeft(); if (S.left === "script" && !S.words) loadWords(); }
    else if (b.dataset.right) { S.right = b.dataset.right; drawRight(); }
    else if (b.dataset.tool) { S.tool = b.dataset.tool; drawTools(); }
    else if (S.d || b.dataset.cmd === "play") { b.blur(); DO[b.dataset.cmd](); }
  });
  function drawTools() {
    root.querySelectorAll("[data-tool]").forEach((b) => b.classList.toggle("active", b.dataset.tool === S.tool));
    root.querySelector("[data-cmd=snap]").classList.toggle("active", S.snap);
    root.querySelector("[data-cmd=undo]").disabled = !S.d || !S.d.can_undo;
    root.querySelector("[data-cmd=redo]").disabled = !S.d || !S.d.can_redo;
    root.querySelectorAll(".st-tools [data-cmd=split],.st-tools [data-cmd=left],.st-tools [data-cmd=right],.st-tools [data-cmd=title],.st-tools [data-cmd=layer],.st-tools [data-cmd=find],.st-tools [data-cmd=export]").forEach((b) => { b.disabled = !S.d || !S.d.clips.length; });
  }
  const KEYS = { s: "split", q: "left", w: "right", m: "marker", n: "snap", t: "title", a: "layer", "?": "help", delete: "delete", backspace: "delete" }, TOOLS = { v: "select", r: "roll", y: "slip", u: "slide" };
  window.addEventListener("keydown", (e) => {
    if (!root.classList.contains("active") || e.target.closest("input,textarea,select,dialog,[contenteditable],.st-menu") || !S.d) return;
    if (e.altKey) return;
    const k = e.key.toLowerCase(), ctrl = e.ctrlKey || e.metaKey, frame = 1 / S.d.output.fps, now = S.source ? srcVideo.currentTime : S.t;
    let hit = true;
    if (ctrl) { if (k === "z") DO[e.shiftKey ? "redo" : "undo"](); else if (k === "y") DO.redo(); else if (k === "k") DO.find(); else if (k === "c") DO.copy(); else if (k === "v") DO[e.shiftKey ? "look" : "paste"](); else if (k === "d") DO.twice(); else if (k === "a") DO.all(); else hit = false; }
    else if (S.source && k === "i") DO.in(); else if (S.source && k === "o") DO.out(); else if (S.source && k === "escape") closeSource();
    else if (k === " ") { if (e.target.closest("button")) e.target.blur(); play(); } else if (k === "k") player().pause();
    else if (k === "l") { const v = player(); play(v.paused ? 1.0001 : Math.min(4, Math.round(v.playbackRate) * 2)); } else if (k === "j") seek(now - 1);
    else if (k === "arrowleft") seek(now - (e.shiftKey ? 1 : frame)); else if (k === "arrowright") seek(now + (e.shiftKey ? 1 : frame));
    else if (k === "arrowup") jump(-1); else if (k === "arrowdown") jump(1); else if (k === "home") seek(0); else if (k === "end") seek(S.d.duration);
    else if (k === "+" || k === "=") zoom(S.px * 1.4); else if (k === "-") zoom(S.px / 1.4); else if (k === "\\") fitAll();
    else if (k === "escape") { S.sel = null; S.also.clear(); S.cut = null; draw(); }
    else if (k === "enter" && e.target.closest(".st-item")) { S.sel = e.target.closest(".st-item").dataset.id; draw(); }
    else if (k === "delete" && e.shiftKey) DO.gap(); else if (KEYS[k]) DO[KEYS[k]](); else if (TOOLS[k]) { S.tool = TOOLS[k]; drawTools(); } else hit = false;
    e.stopPropagation(); // the older Editor tab listens too and must not react
    if (hit) e.preventDefault();
  }, true);
  $("stZoom").addEventListener("input", (e) => zoom(2 ** +e.target.value));
  $("stAuto").addEventListener("change", autoRender);

  // ---------------------------------------------------------------- export
  $("stExportForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const what = $("stFormat").value, pid = S.pid, out = $("stExported"), rate = +$("stRate").value;
    const video = ["h264", "h265", "av1", "vp9", "prores", "dnxhr"].includes(what), go = $("stExportGo");
    go.disabled = true; out.textContent = "Working. You can keep editing.";
    try {
      const r = video ? await wait("export_video", { project_id: pid, codec: what, captions: $("stCaps").value, ...(rate && !["prores", "dnxhr"].includes(what) ? { bitrate_mbps: rate } : {}) }, "Exporting") : what.startsWith("audio:") ? await wait("export_audio", { project_id: pid, format: what.slice(6) }, "Exporting") : what === "bundle" ? await wait("export_bundle", { project_id: pid }, "Packing") : await wait("export_project", { project_id: pid, format: what }, "Writing");
      out.innerHTML = `Saved to <a href="/api/agent-edits/${esc(pid)}/exports/${esc(file(r.file))}" target="_blank" rel="noopener">${esc(r.file)}</a>${(r.not_carried_over || []).length ? `<br>That format cannot carry: ${esc(r.not_carried_over.join(", "))}` : ""}`;
    } catch (err) { out.textContent = err.message; }
    go.disabled = false;
  });
  $("stFormat").addEventListener("change", () => { const v = $("stFormat").value; $("stRateRow").classList.toggle("hidden", !["h264", "h265", "av1", "vp9"].includes(v)); $("stCapRow").classList.toggle("hidden", !["h264", "h265", "av1", "vp9", "prores", "dnxhr"].includes(v)); });
  $("stExportClose").addEventListener("click", () => $("stExport").close());

  // ---------------------------------------------------------------- opening
  function draw() { drawLeft(); drawRight(); drawTimeline(); drawTools(); tick(true); }
  async function open(pid) {
    closeSource();
    Object.assign(S, { pid, d: null, sel: null, also: new Set(), copied: null, review: null, learned: "", t: 0, words: null, cut: null, scope: null, check: null, waves: {}, picked: null });
    localStorage.setItem("studioProject", pid);
    if (!C.shapes.length) C = await get("catalog");
    await refresh(true); fitAll();
    if (S.left === "script") loadWords();
  }
  async function start(keep) {
    const { projects } = await call("list_projects"), box = $("stProject"), want = keep || S.pid || localStorage.getItem("studioProject");
    box.innerHTML = projects.map((p) => `<option value="${esc(p.project_id)}">${esc(p.name)}</option>`).join("") + `<option value="+">New project…</option>`;
    const first = projects.find((p) => p.project_id === want) || [...projects].sort((a, b) => b.duration - a.duration)[0];
    if (!first) { box.value = "+"; $("stEmpty").textContent = "No projects yet. Choose New project above the picture."; $("stEmpty").classList.remove("hidden"); box.selectedIndex = -1; return; }
    box.value = first.project_id;
    if (S.pid !== first.project_id) await open(first.project_id); else await refresh();
  }
  $("stProject").addEventListener("change", async (e) => {
    try {
      if (e.target.value !== "+") return await open(e.target.value);
      const id = prompt("Short name for the project (letters, digits, _ and -)");
      if (!id) { e.target.value = S.pid || ""; return; }
      await call("create_project", { project_id: id });
      await start(id);
    } catch (err) { toast(err.message, 6000); e.target.value = S.pid || ""; }
  });
  document.querySelector('.nav-tab[data-tab="studio"]').addEventListener("click", () => start().catch((e) => toast(e.message)));
  document.querySelectorAll('.nav-tab:not([data-tab="studio"])').forEach((b) => b.addEventListener("click", () => { video.pause(); srcVideo.pause(); }));
  window.addEventListener("resize", () => { if (root.classList.contains("active") && S.d) drawTimeline(); });
  // An AI may be editing the same project: look for its changes, but never while something is being dragged or typed.
  let down = false;
  addEventListener("pointerdown", () => { down = true; }, true); addEventListener("pointerup", () => { down = false; }, true); addEventListener("pointercancel", () => { down = false; }, true);
  let looking = false;
  setInterval(async () => {
    if (looking || down || !S.pid || !S.d || document.hidden || !root.classList.contains("active") || root.contains(document.activeElement) && document.activeElement.matches("textarea,input[type=text],input[type=number],select")) return;
    looking = true;
    try {
      const pid = S.pid, d = await get("screen");
      if (pid === S.pid && !down && (d.revision !== S.d.revision || d.preview !== S.d.preview)) await refresh(false);
    } catch { /* the next look will try again */ } finally { looking = false; }
  }, 2500);
})();
