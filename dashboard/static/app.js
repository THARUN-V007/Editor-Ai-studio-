/* Tharun AI Studio — Phase 4.11 Final Dashboard Client
 * - Zero unnecessary video.src resets
 * - requestAnimationFrame playhead during playback
 * - Coalesced pointer-drag timeline scrubbing
 * - Stale async response protection (loadToken)
 * - Bounded job polling (stops automatically when idle)
 * - Safe DOM/data-attribute event binding (zero inline quote injection)
 */

let activeProjectId = null;
let projectData = null;
let mediaMode = "v5b_active";
let loadedMediaKey = null;
let loadToken = 0;
let rafId = null;
let pollTimer = null;
let isScrubbing = false;
let wasPlayingBeforeScrub = false;
let scrubRect = null;
let scrubRaf = null;
let visualTime = 0;
let requestedSeekTime = null;
let scrubTargetTime = null;
let lastSeekDispatchMs = 0;
let pendingSeekTime = null;
let lastPromptJobId = null;
let tlZoom = 1.0;
const SEEK_THROTTLE_MS = 45;

const $ = (id) => document.getElementById(id);

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function toast(msg, ms = 2800) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => t.classList.add("hidden"), ms);
}

const EXPECTED_APP_VERSION = "5B.4";

function showApiError(msg) {
  const bar = $("apiErrorBanner");
  const txt = $("apiErrorText");
  if (bar && txt) {
    txt.textContent = msg;
    bar.classList.remove("hidden");
  }
}

function clearApiError() {
  $("apiErrorBanner")?.classList.add("hidden");
}

async function api(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const r = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const detail = data.error || r.statusText || `HTTP ${r.status}`;
    const errMsg = `${method} ${url} → HTTP ${r.status}: ${detail}`;
    if (r.status >= 400 && !url.includes("/api/build")) showApiError(errMsg);
    throw new Error(errMsg);
  }
  return data;
}

function fmt(sec) {
  const s = Math.max(0, Number.isFinite(sec) ? sec : 0);
  const m = Math.floor(s / 60);
  const rem = (s - m * 60).toFixed(3).padStart(6, "0");
  return `${String(m).padStart(2, "0")}:${rem}`;
}

/* ---------- Navigation ---------- */
async function loadAssetRegistry() {
  try {
    const res = await api("/api/assets");
    const prov = res.providers || {};
    $("providerStatusHint").textContent = `Providers — Wikimedia Commons: Ready (no key needed) · Pexels: ${prov.pexels_configured ? "Configured" : "API key not configured (use Search Link / Paste URL / Upload)"} · Pixabay: ${prov.pixabay_configured ? "Configured" : "API key not configured"}`;
    const grid = $("registryAssetGrid");
    if (!res.assets?.length) {
      grid.innerHTML = `<div class="card"><p class="hint">No reusable assets saved yet. Search online, paste a direct URL, or upload a file above.</p></div>`;
      return;
    }
    grid.innerHTML = res.assets
      .map((a) => `
        <div class="card">
          <div class="row between"><strong>${esc(a.description || a.asset_id)}</strong><span class="badge subtle">${esc(a.media_kind || a.asset_type)}</span></div>
          <div class="hint mono">${esc(a.classification)} · ${esc(a.permission_status || a.approval_status)} · ${esc(a.resolution || "audio")}</div>
          <div class="hint" style="margin-top:4px">Source: ${esc(a.source_provider || "local")}${a.source_url ? ` · <a href="${esc(a.source_url)}" target="_blank" rel="noopener" style="color:#9dbdff">Link</a>` : ""}</div>
        </div>`)
      .join("");
  } catch {}
}

$("assetSearchBtn")?.addEventListener("click", async () => {
  const query = $("assetSearchQuery").value.trim();
  if (!query) return toast("Enter search terms first.");
  const status = $("assetActionStatus");
  const out = $("assetSearchResults");
  status.textContent = "Searching permitted sources...";
  out.innerHTML = "";
  try {
    const res = await api("/api/assets/search", {
      method: "POST",
      body: JSON.stringify({ query, classification: $("assetSearchClass").value }),
    });
    const parts = [];
    for (const r of (res.results || [])) {
      if (r.ok && r.candidates?.length) {
        parts.push(`<div class="item"><strong>${esc(r.provider)}</strong> (${r.candidates.length} result(s))` +
          r.candidates.map((c) => `
            <div class="row between" style="margin-top:5px;padding-top:5px;border-top:1px solid var(--border)">
              <span class="hint">${esc(c.title || c.creator || "Asset")} · ${esc(c.license_type || "check license")}</span>
              ${c.url ? `<button class="btn sm ok" data-use-url="${esc(c.url)}" data-use-title="${esc(c.title || query)}">Import</button>` : `<a class="btn sm ghost" href="${esc(c.source_url || c.description_url || "#")}" target="_blank" rel="noopener">Open Page</a>`}
            </div>`).join("") + `</div>`);
      } else {
        parts.push(`<div class="item"><div class="hint"><strong>${esc(r.provider)}:</strong> ${esc(r.error || "No results")}</div></div>`);
      }
    }
    const pages = res.guidance?.candidate_search_pages || {};
    const links = Object.entries(pages).map(([k, u]) => `<a class="btn sm ghost" href="${esc(u)}" target="_blank" rel="noopener">Open ${esc(k)}</a>`).join(" ");
    if (links) parts.push(`<div class="row gap" style="flex-wrap:wrap"><span class="hint">Manual search:</span>${links}</div>`);
    out.innerHTML = parts.join("");
    status.textContent = "Search complete.";
  } catch (err) {
    status.textContent = err.message;
  }
});

$("assetSearchResults")?.addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-use-url]");
  if (!b) return;
  $("assetUrlInput").value = b.dataset.useUrl;
  $("assetUrlImportBtn").click();
});

$("assetUrlImportBtn")?.addEventListener("click", async () => {
  const url = $("assetUrlInput").value.trim();
  if (!url) return toast("Paste a URL first.");
  const status = $("assetActionStatus");
  status.textContent = "Validating and importing URL...";
  try {
    const res = await api("/api/assets/import-url", {
      method: "POST",
      body: JSON.stringify({
        url,
        asset_type: $("assetUrlType").value,
        classification: $("assetUrlType").value === "factual_asset" ? "factual" : "illustrative",
        project_id: activeProjectId,
      }),
    });
    status.textContent = `Imported: ${res.asset.asset_id} (${res.asset.resolution || res.asset.media_kind}) — permission verification required.`;
    toast(`Imported ${res.asset.asset_id}`);
    $("assetUrlInput").value = "";
    loadAssetRegistry();
  } catch (err) {
    status.textContent = err.message;
    toast(err.message, 4500);
  }
});

$("assetUploadBtn")?.addEventListener("click", async () => {
  const fi = $("assetFileInput");
  const file = fi?.files?.[0];
  if (!file) return toast("Choose a local image, video, or audio file first.");
  const status = $("assetActionStatus");
  status.textContent = `Uploading ${file.name}...`;
  try {
    const b64 = await new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(fr.result);
      fr.onerror = () => reject(new Error("Failed to read file."));
      fr.readAsDataURL(file);
    });
    const res = await api("/api/assets/upload", {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        content_base64: b64,
        asset_type: $("assetUrlType").value,
        classification: $("assetUrlType").value === "factual_asset" ? "factual" : "illustrative",
        project_id: activeProjectId,
      }),
    });
    status.textContent = `Uploaded: ${res.asset.asset_id} (${res.asset.resolution || res.asset.media_kind})`;
    toast(`Uploaded ${file.name}`);
    fi.value = "";
    loadAssetRegistry();
  } catch (err) {
    status.textContent = err.message;
    toast(err.message, 4500);
  }
});

/* ---------- Phase 5B: Publishing Wizard, Revision Switcher, Inspector & References ---------- */
function populateRevisionSwitcher() {
  const sel = $("revSwitcher");
  if (!sel) return;
  const revs = projectData?.revisions || [];
  sel.innerHTML = revs.map((r) => `<option value="${esc(r.revision_id)}"${r.is_active ? " selected" : ""}>${r.is_active ? "[ACTIVE] " : "[HIST] "}${esc(r.revision_id)} (${Number(r.duration_seconds || 0).toFixed(2)}s)</option>`).join("");
}

$("restoreRevBtn").addEventListener("click", async () => {
  const revId = $("revSwitcher").value;
  if (!revId) return;
  try {
    await api(`/api/projects/${activeProjectId}/timeline/select-revision`, { method: "POST", body: JSON.stringify({ revision_id: revId }) });
    toast(`Restored revision ${revId}`);
    await loadProject(activeProjectId, { preserveVideo: false });
  } catch (err) { toast(err.message); }
});

function populatePublishingForm() {
  const pub = projectData?.publishing || {};
  $("pubActiveProjName").textContent = activeProjectId || "—";
  $("pubConfigHashBadge").textContent = pub.config_hash ? `config: ${pub.config_hash.slice(0, 8)}` : "config: unset";
  $("inspectorPubSummary").textContent = pub.configured
    ? `${pub.publishing_destination} · ${pub.aspect_ratio} · ${pub.composition_mode} · ${pub.editing_intensity}`
    : "Not configured — open Projects tab.";
  if (!pub.configured) return;
  $("pubDest").value = pub.publishing_destination || "youtube_shorts";
  $("pubAspect").value = pub.aspect_ratio || "9:16";
  $("pubFps").value = String(pub.fps || "auto");
  $("pubCompMode").value = pub.composition_mode || "preserve_original";
  $("pubAnchorX").value = pub.default_anchor_x ?? 0.5;
  $("pubAnchorY").value = pub.default_anchor_y ?? 0.38;
  $("pubGenre").value = pub.content_type || "narrative";
  $("pubIntensity").value = pub.editing_intensity || "adaptive";
  $("pubCustomNotes").value = pub.custom_instructions || "";
  $("pubCompatWarnings").textContent = (pub.compatibility_warnings || []).join(" ");
}

async function savePublishingConfig() {
  const body = {
    content_type: $("pubGenre").value,
    publishing_destination: $("pubDest").value,
    aspect_ratio: $("pubAspect").value,
    fps: $("pubFps").value === "auto" ? "auto" : Number($("pubFps").value),
    composition_mode: $("pubCompMode").value,
    default_anchor_x: Number($("pubAnchorX").value || 0.5),
    default_anchor_y: Number($("pubAnchorY").value || 0.38),
    editing_intensity: $("pubIntensity").value,
    custom_instructions: $("pubCustomNotes").value.trim(),
  };
  const saved = await api(`/api/projects/${activeProjectId}/publishing`, { method: "POST", body: JSON.stringify(body) });
  toast(`Saved publishing config (${saved.publishing.config_hash.slice(0, 8)})`);
  await loadProject(activeProjectId, { preserveVideo: true });
}
$("savePubConfigBtn").addEventListener("click", () => savePublishingConfig().catch((e) => toast(e.message)));
$("wizardGenPlanBtn").addEventListener("click", async () => {
  try {
    await savePublishingConfig();
    const res = await api(`/api/projects/${activeProjectId}/generate-ai-plan`, { method: "POST", body: JSON.stringify({}) });
    toast(`Queued live ACP Edit Plan (${res.job.job_id})`);
    ensureJobPolling();
  } catch (e) { toast(e.message); }
});

$("generateAiPlanBtn").addEventListener("click", async () => {
  try {
    const res = await api(`/api/projects/${activeProjectId}/generate-ai-plan`, { method: "POST", body: JSON.stringify({}) });
    toast(`Queued live ACP Edit Plan (${res.job.job_id})`);
    await loadProject(activeProjectId, { preserveVideo: true });
    ensureJobPolling();
  } catch (e) { toast(e.message); }
});

let cachedBuildInfo = null;
let lastHistPreviewUrl = "";
let mutationInFlight = new Set();

$("apiErrorDismissBtn")?.addEventListener("click", clearApiError);

async function loadBuildInfo() {
  const badge = $("buildBadge");
  const mismatchBar = $("backendMismatchBanner");
  const mismatchTxt = $("backendMismatchText");
  try {
    const info = await api("/api/build");
    cachedBuildInfo = info;
    if (badge) {
      badge.textContent = `${info.app_version} · ${info.build_id.slice(0, 6)}`;
      badge.title = `Build ${info.build_id} · Assets ${info.asset_hash} · Started ${info.started_at}`;
    }
    const verMismatch = info.app_version !== EXPECTED_APP_VERSION;
    if (mismatchBar && mismatchTxt) {
      if (verMismatch) {
        mismatchTxt.textContent = `BACKEND VERSION MISMATCH: server is ${info.app_version}, frontend expects ${EXPECTED_APP_VERSION}. Restart scripts/launch_dashboard.py.`;
        mismatchBar.classList.remove("hidden");
      } else {
        mismatchBar.classList.add("hidden");
      }
    }
    const sum = $("buildInfoSummary");
    if (sum) {
      const ints = info.integrations || {};
      sum.innerHTML = `
        <div class="mono"><strong>Version:</strong> ${esc(info.app_version)} · <strong>Build ID:</strong> ${esc(info.build_id)} · <strong>Assets:</strong> ${esc(info.asset_hash)}</div>
        <div class="hint mono">Started: ${esc(info.started_at)} · Python ${esc(info.python_version)} · Starlette ${esc(info.starlette_version)} · Uvicorn ${esc(info.uvicorn_version)}</div>
        <div class="hint">Integrations — agy CLI: <b>${ints.agy_cli ? "Available" : "Missing"}</b> · Wikimedia: <b>Ready</b> · Pexels: <b>${ints.pexels_configured ? "Configured" : "Unset"}</b> · Pixabay: <b>${ints.pixabay_configured ? "Configured" : "Unset"}</b></div>`;
    }
  } catch (err) {
    if (badge) badge.textContent = "MISMATCH";
    if (mismatchBar && mismatchTxt) {
      mismatchTxt.textContent = `STALE OR OFFLINE BACKEND (/api/build unavailable: ${err.message}). Stop the old server on port 8765 and restart scripts/launch_dashboard.py.`;
      mismatchBar.classList.remove("hidden");
    }
  }
}

function showReceipt(receipt, renderInfo = null) {
  const box = $("execReceiptBox");
  if (!box || !receipt) return;
  const applied = receipt.applied_ids || [];
  const skipped = receipt.skipped_ids || [];
  const blocked = receipt.blocked_ids || [];
  const waiting = receipt.waiting_for_assets || [];
  box.classList.remove("hidden", "noop");
  if (!applied.length && !renderInfo) box.classList.add("noop");
  const lines = [
    `<strong>${esc(receipt.message || `Receipt ${receipt.request_id || ""}`)}</strong>`,
    `Revision: <code>${esc(receipt.source_revision_id || "")}</code> → <code>${esc(receipt.resulting_revision_id || "")}</code> (${Number(receipt.previous_duration_seconds || 0).toFixed(2)}s → ${Number(receipt.resulting_duration_seconds || 0).toFixed(2)}s)`,
    `Applied: <b>${applied.length}</b> · Skipped: <b>${skipped.length}</b> · Waiting for assets: <b>${waiting.length}</b> · Blocked: <b>${blocked.length}</b>`,
  ];
  if (renderInfo) {
    lines.push(renderInfo.deduplicated ? `Preview render already running: <code>${esc(renderInfo.job?.job_id || "")}</code> (deduplicated).` : `Preview update queued: <code>${esc(renderInfo.job?.job_id || "")}</code>`);
  }
  box.innerHTML = lines.join("<br/>");
}

$("executeVisualPlanBtn").addEventListener("click", async () => {
  try {
    const res = await api(`/api/projects/${activeProjectId}/execute-visual-plan`, { method: "POST", body: JSON.stringify({}) });
    if (res.deduplicated) {
      toast(`Already rendering this exact revision/config (${res.job.job_id})`);
    } else {
      toast(`Queued render ${res.output_dims.join("x")} (${res.revision_id})`);
    }
    await loadProject(activeProjectId, { preserveVideo: true });
    ensureJobPolling();
  } catch (e) { toast(e.message); }
});

$("applyApprovedBtn").addEventListener("click", async () => {
  const btn = $("applyApprovedBtn");
  btn.disabled = true;
  clearApiError();
  try {
    const expRev = projectData?.current_revision?.revision_id || undefined;
    const receipt = await api(`/api/projects/${activeProjectId}/apply-approved`, {
      method: "POST",
      body: JSON.stringify({ expected_revision_id: expRev }),
    });
    showReceipt(receipt);
    toast(receipt.applied_ids.length ? `Applied ${receipt.applied_ids.length} edit(s) → ${receipt.resulting_revision_id}` : "No new unapplied approved edits.");
    await loadProject(activeProjectId, { preserveVideo: true });
  } catch (e) {
    toast(e.message, 4500);
  } finally {
    btn.disabled = false;
  }
});

$("applyAndRenderBtn").addEventListener("click", async () => {
  const btn = $("applyAndRenderBtn");
  btn.disabled = true;
  clearApiError();
  try {
    const expRev = projectData?.current_revision?.revision_id || undefined;
    const res = await api(`/api/projects/${activeProjectId}/apply-and-render`, {
      method: "POST",
      body: JSON.stringify({ expected_revision_id: expRev }),
    });
    showReceipt(res.receipt, res);
    toast(res.deduplicated ? "Applied check done; active preview render already running." : "Applied approved edits & queued preview render.");
    await loadProject(activeProjectId, { preserveVideo: true });
    ensureJobPolling();
  } catch (e) {
    toast(e.message, 4500);
  } finally {
    btn.disabled = false;
  }
});

let cachedVisualOps = [];
async function populateVisualInspector() {
  try {
    const res = await api(`/api/projects/${activeProjectId}/visual-plan`);
    cachedVisualOps = res?.visual_plan?.operations || [];
    const sel = $("inspOpSelect");
    if (!cachedVisualOps.length) {
      sel.innerHTML = `<option value="">No visual operations yet</option>`;
      return;
    }
    sel.innerHTML = cachedVisualOps.map((o) => `<option value="${esc(o.proposal_id)}">${esc(o.proposal_id)} · ${esc(o.operation_type)} (${o.edited_start_seconds}–${o.edited_end_seconds}s)</option>`).join("");
    fillInspectorFields(cachedVisualOps[0]);
  } catch {}
}
function fillInspectorFields(op) {
  if (!op) return;
  $("inspZoom").value = op.zoom_factor ?? op.zoom_to ?? 1.08;
  $("inspAnchorX").value = op.anchor_x ?? 0.5;
  $("inspAnchorY").value = op.anchor_y ?? 0.38;
  $("inspStart").value = op.edited_start_seconds ?? 0;
  $("inspEnd").value = op.edited_end_seconds ?? 0;
  $("inspEnabled").value = String(op.enabled !== false);
}
$("inspOpSelect").addEventListener("change", (e) => fillInspectorFields(cachedVisualOps.find((o) => o.proposal_id === e.target.value)));
$("inspSaveBtn").addEventListener("click", async () => {
  const oid = $("inspOpSelect").value;
  if (!oid) return;
  try {
    await api(`/api/projects/${activeProjectId}/visual-ops/${encodeURIComponent(oid)}`, {
      method: "POST",
      body: JSON.stringify({
        zoom_factor: Number($("inspZoom").value),
        zoom_to: Number($("inspZoom").value),
        anchor_x: Number($("inspAnchorX").value),
        anchor_y: Number($("inspAnchorY").value),
        edited_start_seconds: Number($("inspStart").value),
        edited_end_seconds: Number($("inspEnd").value),
        enabled: $("inspEnabled").value === "true",
      }),
    });
    $("inspStatus").textContent = `Saved local override for ${oid} (0 AI tokens).`;
    toast(`Updated ${oid} locally`);
  } catch (e) { toast(e.message); }
});
$("inspFaceSafeBtn").addEventListener("click", async () => {
  const res = await api("/api/visual/face-safe-check", { method: "POST", body: JSON.stringify({ requested_position: "center" }) });
  $("inspStatus").textContent = `${res.reason} (${res.face_localization_mode})`;
});

async function loadReferences() {
  const lib = await api("/api/references");
  const grid = $("referenceProfilesList");
  grid.innerHTML = Object.entries(lib.profiles || {}).map(([k, p]) => `
    <div class="card">
      <div class="row between"><strong>${esc(p.creator)}</strong><span class="badge ${p.verification_status === "frame_verified" ? "ok" : "warn"}">${esc(p.verification_status)}</span></div>
      <div class="hint mono">${esc(k)} · ${esc(p.profile_id || "")}</div>
      ${p.reference_url ? `<div class="hint" style="margin-top:4px">${esc(p.reference_url)}</div>` : ""}
      <div class="hint" style="margin-top:4px">${(p.patterns || []).length} documented pattern(s)</div>
    </div>`).join("");
}
$("refGenPromptBtn").addEventListener("click", async () => {
  const res = await api("/api/references/prompt", {
    method: "POST",
    body: JSON.stringify({ reference_name: $("refNameInput").value || "Creator", genre: $("refGenreInput").value, reference_url: $("refUrlInput").value }),
  });
  const box = $("refPromptBox");
  box.textContent = res.prompt_text;
  box.classList.remove("hidden");
  navigator.clipboard?.writeText(res.prompt_text);
  toast("Reference prompt generated & copied!");
});
$("refImportBtn").addEventListener("click", async () => {
  try {
    const res = await api("/api/references/import", {
      method: "POST",
      body: JSON.stringify({ profile_key: ($("refNameInput").value || "custom").toLowerCase().replace(/[^a-z0-9_]+/g, "_"), reference_url: $("refUrlInput").value, response_text: $("refJsonInput").value }),
    });
    toast(`Saved reference profile: ${res.profile_key}`);
    $("refJsonInput").value = "";
    loadReferences();
  } catch (e) { toast(e.message); }
});

document.querySelectorAll(".nav-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    const tab = btn.dataset.tab;
    document.querySelectorAll(".nav-tab").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `tab-${tab}`));
    if (tab === "settings") {
      loadBuildInfo();
      loadProviders();
      loadStorage(false);
      loadQuota(false);
    } else if (tab === "projects") {
      renderAllProjectsList();
      populatePublishingForm();
    } else if (tab === "assets") {
      loadAssetRegistry();
    } else if (tab === "references") {
      loadReferences();
    } else if (tab === "agents") {
      loadAgentKeys().catch((e) => toast(e.message));
      loadAgentEdits().catch((e) => toast(e.message));
    }
  });
});

document.querySelectorAll(".side-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    const side = btn.dataset.side;
    document.querySelectorAll(".side-tab").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".side-pane").forEach((p) => p.classList.toggle("active", p.id === `side-${side}`));
  });
});

/* ---------- Project Loading (with stale guard) ---------- */
async function loadProjects(selectId = null) {
  const { projects } = await api("/api/projects");
  const sel = $("projectSelect");
  sel.innerHTML = projects
    .map((p) => `<option value="${esc(p.project_id)}">${esc(p.name)} (${esc(p.genre)})</option>`)
    .join("");
  window._projectsList = projects;
  if (!projects.length) return;
  const target = selectId || (projects.find((p) => p.project_id === "phase4_real_test") || projects[0]).project_id;
  sel.value = target;
  await loadProject(target);
}

async function loadProject(pid, { preserveVideo = true } = {}) {
  const myToken = ++loadToken;
  activeProjectId = pid;
  const data = await api(`/api/projects/${encodeURIComponent(pid)}`);
  if (myToken !== loadToken) return; // stale response discarded

  projectData = data;
  updateHeaderBadges();
  populateRevisionSwitcher();
  populateHistoricalPreviews();
  populatePublishingForm();
  populateVisualInspector();
  updateVideoSource({ force: !preserveVideo });
  renderTimeline();
  renderProposals();
  renderPromptHistory();
  renderJobs();
  renderActivity();
  renderGeminiWorkspace();
  renderAssetsWorkspace();
  renderSources();
  renderAllProjectsList();
  ensureJobPolling();
}

function updateHeaderBadges() {
  const rev = projectData?.current_revision;
  $("revBadge").textContent = rev ? `${rev.revision_id} (${rev.revision_index + 1}/${rev.total_revisions})` : "rev: none";
  const st = projectData?.timeline_state || "none";
  const sb = $("stateBadge");
  sb.textContent = st;
  sb.className = `badge ${st === "committed" ? "ok" : st === "draft" ? "warn" : "muted"}`;

  $("undoBtn").disabled = !(rev && rev.can_undo);
  $("redoBtn").disabled = !(rev && rev.can_redo);

  const prev = projectData?.preview;
  const mismatch = prev?.available && projectData?.edited_timeline && prev.matches_current_revision === false;
  $("previewMismatchBanner").classList.toggle("hidden", !mismatch);
}

/* ---------- Video Playback (stable element, zero unnecessary resets) ---------- */
function populateHistoricalPreviews() {
  const sel = $("histPrevSelect");
  if (!sel) return;
  const list = projectData?.historical_previews || [];
  sel.innerHTML = `<option value="">Historical Previews (${list.length})</option>` +
    list.map((h) => {
      const meta = [h.resolution, h.duration_seconds != null ? `${Number(h.duration_seconds).toFixed(2)}s` : "", `${h.size_mb} MB`].filter(Boolean).join(" · ");
      return `<option value="${esc(h.url)}">${esc(h.label)} (${meta})</option>`;
    }).join("");
  if (mediaMode === "historical" && lastHistPreviewUrl) sel.value = lastHistPreviewUrl;
}

function getActiveMediaUrl() {
  if (mediaMode === "historical" && lastHistPreviewUrl) return lastHistPreviewUrl;
  if (mediaMode === "v5b_active") {
    // NEVER return an unavailable URL (prevents HTTP 404 black video player!)
    if (projectData?.v5b_preview?.available && projectData?.v5b_preview?.url) {
      return projectData.v5b_preview.url;
    }
    return null;
  }
  const prevUrl = projectData?.preview?.url;
  const hasPrev = Boolean(projectData?.preview?.available && prevUrl);
  const hasSrc = Boolean(projectData?.source_inventory?.sources?.length);
  if (mediaMode === "source" && hasSrc) return `/api/projects/${activeProjectId}/media/source`;
  if (hasPrev) return prevUrl;
  if (hasSrc) return `/api/projects/${activeProjectId}/media/source`;
  return null;
}

function getActiveFps() {
  if (mediaMode === "source") {
    const s = projectData?.source_inventory?.sources?.[0];
    if (s?.fps && Number(s.fps) > 0) return Number(s.fps);
  }
  const pf = projectData?.preview?.metadata?.target_fps;
  if (pf && Number(pf) > 0) return Number(pf);
  const mf = projectData?.meta?.output_fps;
  if (mf && Number(mf) > 0) return Number(mf);
  return 30;
}

function updateVideoSource({ force = false } = {}) {
  const v = $("videoPlayer");
  const empty = $("videoEmpty");
  const url = getActiveMediaUrl();
  const artifactKey = mediaMode === "source"
    ? (projectData?.source_inventory?.sources?.[0]?.source_sha256 || "src")
    : (projectData?.preview?.cache_key || projectData?.current_revision?.revision_id || "prev");
  const key = url ? `${activeProjectId}::${mediaMode}::${artifactKey}` : null;

  if (!url) {
    if (loadedMediaKey !== null) {
      v.removeAttribute("src");
      v.load();
      loadedMediaKey = null;
    }
    v.classList.add("hidden");
    empty.classList.remove("hidden");
    const et = $("videoEmptyTitle");
    const em = $("videoEmptyMsg");
    if (mediaMode === "v5b_active" && et && em) {
      et.textContent = "Current Edit preview needs an update";
      em.textContent = `No unified preview exists yet for ${projectData?.current_revision?.revision_id || "this edit"}. Click Update Preview to render Cuts + Zooms + Assets together.`;
    }
    $("timeDisplay").textContent = "00:00.000 / 00:00.000";
    $("previewMetaTag").textContent = mediaMode === "v5b_active" ? "Preview outdated / not rendered yet" : "";
    return;
  }

  v.classList.remove("hidden");
  empty.classList.add("hidden");
  if (force || loadedMediaKey !== key) {
    loadedMediaKey = key;
    v.src = url;
    v.load();
  }

  const prevMeta = projectData?.preview?.metadata;
  const fps = getActiveFps();
  $("fpsBadge").textContent = `${Number.isInteger(fps) ? fps : fps.toFixed(2)} fps`;
  const src0 = projectData?.source_inventory?.sources?.[0];
  if (mediaMode === "source" && src0) {
    const vfr = src0.is_vfr_indicator ? "VFR" : "CFR";
    $("previewMetaTag").textContent = `Source: ${src0.resolution} · ${src0.fps}fps (${vfr})`;
  } else if (mediaMode === "v5b_active") {
    const vm = projectData?.v5b_preview?.metadata;
    $("previewMetaTag").textContent = vm ? `Visual Preview: ${vm.output_resolution || "480p"} · ${vm.composition_mode || ""}` : "Visual Preview (not rendered for active rev/config)";
  } else if (mediaMode === "historical") {
    $("previewMetaTag").textContent = "Historical Preview (read-only)";
  } else if (prevMeta) {
    const srcNote = src0 ? ` (from ${src0.resolution} ${src0.is_vfr_indicator ? "VFR" : "CFR"})` : "";
    $("previewMetaTag").textContent = `Preview: ${prevMeta.target_resolution || "480p"} · ${prevMeta.expected_duration_seconds?.toFixed(2) || "?"}s${srcNote}`;
  } else {
    $("previewMetaTag").textContent = "";
  }

  const off = projectData?.source_inventory?.sources?.[0]?.audio_minus_video_start_seconds;
  $("syncInfo").textContent = off != null ? `A/V offset: ${Number(off).toFixed(6)}s` : "";
}

function getTimelineDuration() {
  if (mediaMode === "source") {
    return Math.max(0.1, Number(projectData?.source_inventory?.sources?.[0]?.duration_seconds || 0.1));
  }
  const ed = projectData?.edited_timeline;
  if (ed?.total_duration_seconds) return Math.max(0.1, Number(ed.total_duration_seconds));
  const v = $("videoPlayer");
  return Math.max(0.1, Number(v.duration || 0.1));
}

function renderPlayheadVisual(timeSec) {
  const tlDur = getTimelineDuration();
  const clamped = Math.max(0, Math.min(tlDur, Number(timeSec) || 0));
  const pct = tlDur > 0 ? (clamped / tlDur) * 100 : 0;
  $("playhead").style.left = `${pct}%`;
  const vDur = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : tlDur;
  $("timeDisplay").textContent = `${fmt(clamped)} / ${fmt(vDur)}`;
}

function syncPlayheadAndTime() {
  const v = $("videoPlayer");
  if (isScrubbing) {
    renderPlayheadVisual(visualTime);
    $("playPauseBtn").textContent = "Pause";
    return;
  }
  const cur = Number.isFinite(v.currentTime) ? v.currentTime : 0;
  visualTime = cur;
  renderPlayheadVisual(cur);
  $("playPauseBtn").textContent = v.paused ? "Play" : "Pause";
}

function startRaf() {
  if (rafId !== null) return;
  const tick = () => {
    const v = $("videoPlayer");
    if (!isScrubbing) syncPlayheadAndTime();
    if (!v.paused && !v.ended) {
      rafId = requestAnimationFrame(tick);
    } else {
      rafId = null;
    }
  };
  rafId = requestAnimationFrame(tick);
}

function stopRaf() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
}

const videoEl = $("videoPlayer");
videoEl.addEventListener("loadedmetadata", syncPlayheadAndTime);
videoEl.addEventListener("durationchange", syncPlayheadAndTime);
videoEl.addEventListener("seeked", () => {
  if (!isScrubbing) syncPlayheadAndTime();
  if (pendingSeekTime !== null) {
    const t = pendingSeekTime;
    pendingSeekTime = null;
    lastSeekDispatchMs = performance.now();
    const maxV = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : t;
    videoEl.currentTime = Math.max(0, Math.min(maxV, t));
  }
});
videoEl.addEventListener("timeupdate", () => {
  if (rafId === null && !isScrubbing) syncPlayheadAndTime();
});
videoEl.addEventListener("play", startRaf);
videoEl.addEventListener("pause", () => { stopRaf(); syncPlayheadAndTime(); });
videoEl.addEventListener("ended", () => { stopRaf(); syncPlayheadAndTime(); });

function requestSeek(timeSec, { immediate = false } = {}) {
  const tlDur = getTimelineDuration();
  const clampedVisual = Math.max(0, Math.min(tlDur, Number(timeSec) || 0));
  visualTime = clampedVisual;
  requestedSeekTime = clampedVisual;
  // Immediate visual playhead update — NEVER waits for video.seeking
  renderPlayheadVisual(clampedVisual);

  const vDur = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : tlDur;
  const mediaTarget = Math.max(0, Math.min(vDur, clampedVisual));
  const now = performance.now();
  if (immediate) {
    lastSeekDispatchMs = now;
    if (videoEl.seeking) {
      pendingSeekTime = mediaTarget;
    } else {
      pendingSeekTime = null;
    }
    videoEl.currentTime = mediaTarget;
    return;
  }
  if (videoEl.seeking || (now - lastSeekDispatchMs) < SEEK_THROTTLE_MS) {
    pendingSeekTime = mediaTarget;
    return;
  }
  pendingSeekTime = null;
  lastSeekDispatchMs = now;
  videoEl.currentTime = mediaTarget;
}

/* ---------- Timeline Rendering, Zoom & Drag Scrubbing ---------- */
function applyTimelineZoom(newZoom, anchorClientX = null) {
  const scrollEl = $("timelineScroll");
  const inner = $("timelineInner");
  const prevZoom = tlZoom;
  tlZoom = Math.max(1.0, Math.min(8.0, Number(newZoom) || 1.0));
  $("tlZoom").value = String(tlZoom);
  $("tlZoomVal").textContent = `${tlZoom.toFixed(1)}x`;

  const dur = getTimelineDuration();
  const viewW = Math.max(320, scrollEl.clientWidth || 640);
  const oldW = Math.max(viewW, Math.round(viewW * prevZoom));
  let anchorRatio = dur > 0 ? Math.max(0, Math.min(1, visualTime / dur)) : 0;
  let anchorViewportX = viewW * 0.5;
  if (anchorClientX !== null) {
    const sRect = scrollEl.getBoundingClientRect();
    anchorViewportX = Math.max(0, Math.min(viewW, anchorClientX - sRect.left));
    anchorRatio = oldW > 0 ? Math.max(0, Math.min(1, (scrollEl.scrollLeft + anchorViewportX) / oldW)) : 0;
  }

  const targetW = Math.max(viewW, Math.round(viewW * tlZoom));
  inner.style.width = `${targetW}px`;
  renderTimelineRuler(dur);

  if (tlZoom > 1.0) {
    scrollEl.scrollLeft = Math.max(0, anchorRatio * targetW - anchorViewportX);
  } else {
    scrollEl.scrollLeft = 0;
  }
  syncPlayheadAndTime();
}

function renderTimelineRuler(total) {
  const ruler = $("timelineRuler");
  const desiredTicks = Math.max(4, Math.min(24, Math.round(6 * tlZoom)));
  const rawStep = total / desiredTicks;
  const step = rawStep >= 10 ? 10 : rawStep >= 5 ? 5 : rawStep >= 2 ? 2 : rawStep >= 1 ? 1 : 0.5;
  const ticks = [];
  for (let t = 0; t < total; t += step) {
    // Prevent penultimate tick from colliding with final duration tick
    if (total - t > step * 0.55) ticks.push(t);
  }
  ticks.push(total);

  ruler.innerHTML = ticks
    .map((t, i) => {
      const pct = total > 0 ? (Math.min(t, total) / total) * 100 : 0;
      const cls = i === 0 ? "tl-tick first" : i === ticks.length - 1 ? "tl-tick last" : "tl-tick";
      const label = i === ticks.length - 1 ? `${t.toFixed(1)}s` : (step < 1 ? `${t.toFixed(1)}s` : `${Math.round(t)}s`);
      return `<span class="${cls}" style="left:${pct}%">${label}</span>`;
    })
    .join("");
}

function renderTimeline() {
  const total = getTimelineDuration();
  const scrollEl = $("timelineScroll");
  const inner = $("timelineInner");
  const viewW = Math.max(320, scrollEl.clientWidth || 640);
  inner.style.width = `${Math.max(viewW, Math.round(viewW * tlZoom))}px`;

  $("tlTitle").textContent = mediaMode === "source" ? "Original Source Timeline" : "Edited Timeline";
  $("tlDurationBadge").textContent = `${total.toFixed(2)}s`;
  const srcDur = projectData?.source_inventory?.sources?.[0]?.duration_seconds;
  $("tlSourceDurationNote").textContent = (mediaMode !== "source" && srcDur) ? `Source: ${Number(srcDur).toFixed(2)}s` : "";

  renderTimelineRuler(total);

  // Segments
  const segWrap = $("timelineSegments");
  const protWrap = $("timelineProtected");
  const markWrap = $("timelineMarkers");
  segWrap.innerHTML = "";
  protWrap.innerHTML = "";
  if (markWrap) markWrap.innerHTML = "";

  if (mediaMode === "source") {
    const s = projectData?.source_inventory?.sources?.[0];
    if (s) {
      const d = document.createElement("div");
      d.className = "tl-seg";
      d.style.left = "0%";
      d.style.width = "100%";
      d.textContent = `${s.source_id} · 0.0–${Number(s.duration_seconds).toFixed(2)}s`;
      segWrap.appendChild(d);
    }
  } else {
    const ed = projectData?.edited_timeline;
    if (ed) {
      for (const s of ed.segments || []) {
        const d = document.createElement("div");
        d.className = `tl-seg ${s.kind === "gap" ? "gap" : s.audio_muted ? "muted" : ""}`;
        d.style.left = `${(s.edited_start_seconds / total) * 100}%`;
        d.style.width = `${Math.max(0.8, ((s.edited_end_seconds - s.edited_start_seconds) / total) * 100)}%`;
        const edLabel = `${Number(s.edited_start_seconds).toFixed(1)}–${Number(s.edited_end_seconds).toFixed(1)}s`;
        const srcLabel = s.kind === "gap" ? "" : ` (src ${Number(s.source_in_seconds).toFixed(1)}–${Number(s.source_out_seconds).toFixed(1)}s)`;
        d.textContent = s.kind === "gap" ? `GAP ${edLabel}` : `${edLabel}${srcLabel}`;
        d.title = `Edited ${edLabel}${srcLabel}`;
        segWrap.appendChild(d);
      }
      for (const p of ed.protected_intervals || []) {
        const start = Number(p.edited_start_seconds ?? p.source_start_seconds ?? 0);
        const end = Number(p.edited_end_seconds ?? p.source_end_seconds ?? start);
        if (end <= start) continue;
        const bar = document.createElement("div");
        bar.className = "tl-prot";
        bar.style.left = `${(start / total) * 100}%`;
        bar.style.width = `${Math.max(0.6, ((end - start) / total) * 100)}%`;
        bar.title = `Protected: ${p.reason || "locked"} (${start.toFixed(2)}–${end.toFixed(2)}s)`;
        protWrap.appendChild(bar);
      }
    }
  }
  if (markWrap) {
    for (const p of (projectData?.proposals || [])) {
      const s = Number(p.start_seconds ?? 0);
      const e = Number(p.end_seconds ?? s + 0.5);
      if (e < 0 || s > total) continue;
      const ds = p.derived_execution_state || "pending_approval";
      if (ds === "rejected" || ds === "deferred") continue;
      const mCls = ds === "applied" ? "applied" : ds === "approved_awaiting_execution" ? "approved" : ds === "advisory" ? "advisory" : "pending";
      const mk = document.createElement("div");
      mk.className = `tl-marker ${mCls}`;
      mk.style.left = `${(Math.max(0, s) / total) * 100}%`;
      mk.style.width = `${Math.max(1.2, ((Math.min(total, e) - Math.max(0, s)) / total) * 100)}%`;
      mk.title = `${p.proposal_id} · ${p.operation_type} (${p.derived_execution_label || ds})`;
      mk.addEventListener("pointerdown", (ev) => {
        ev.stopPropagation();
        requestSeek(s, { immediate: true });
      });
      markWrap.appendChild(mk);
    }
  }
  updateSelectionOverlay();
  syncPlayheadAndTime();
}

function updateSelectionOverlay() {
  const s = Number($("manStart").value);
  const e = Number($("manEnd").value);
  const total = getTimelineDuration();
  const sel = $("timelineSelection");
  if (!Number.isFinite(s) || !Number.isFinite(e) || e <= s || total <= 0) {
    sel.classList.add("hidden");
    $("aiContextNote").textContent = "Context: no range selected";
    return;
  }
  sel.classList.remove("hidden");
  sel.style.left = `${Math.max(0, (s / total) * 100)}%`;
  sel.style.width = `${Math.min(100, ((e - s) / total) * 100)}%`;
  $("aiContextNote").textContent = `Context: ${s.toFixed(2)}–${e.toFixed(2)}s (${mediaMode})`;
}

$("manStart").addEventListener("input", updateSelectionOverlay);
$("manEnd").addEventListener("input", updateSelectionOverlay);
$("tlZoom").addEventListener("input", (e) => applyTimelineZoom(e.target.value));
$("tlZoomInBtn").addEventListener("click", () => applyTimelineZoom(tlZoom * 1.5));
$("tlZoomOutBtn").addEventListener("click", () => applyTimelineZoom(tlZoom / 1.5));
$("tlFitBtn").addEventListener("click", () => applyTimelineZoom(1.0));
$("timelineScroll").addEventListener("wheel", (e) => {
  if (!e.ctrlKey && !e.metaKey) return;
  e.preventDefault();
  const factor = e.deltaY < 0 ? 1.25 : 0.8;
  applyTimelineZoom(tlZoom * factor, e.clientX);
}, { passive: false });
window.addEventListener("resize", () => {
  if (projectData) applyTimelineZoom(tlZoom);
});

const trackEl = $("timelineTrack");
const rulerEl = $("timelineRuler");
const scrollContainer = $("timelineScroll");
function timeFromPointerEvent(e) {
  const rect = scrubRect || trackEl.getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
  return ratio * getTimelineDuration();
}
function autoScrollDuringDrag(clientX) {
  if (tlZoom <= 1.0) return;
  const sRect = scrollContainer.getBoundingClientRect();
  const edge = 36;
  if (clientX < sRect.left + edge) {
    scrollContainer.scrollLeft = Math.max(0, scrollContainer.scrollLeft - 14);
    scrubRect = trackEl.getBoundingClientRect();
  } else if (clientX > sRect.right - edge) {
    scrollContainer.scrollLeft += 14;
    scrubRect = trackEl.getBoundingClientRect();
  }
}
let activeScrubTarget = null;
let activeScrubPointerId = null;
function startScrub(e, targetEl) {
  if (e.button !== 0) return; // left mouse button only
  e.preventDefault();
  isScrubbing = true;
  activeScrubTarget = targetEl;
  activeScrubPointerId = e.pointerId;
  document.body.classList.add("is-scrubbing");
  wasPlayingBeforeScrub = !videoEl.paused;
  if (wasPlayingBeforeScrub) videoEl.pause();
  scrubRect = trackEl.getBoundingClientRect();
  try { targetEl.setPointerCapture(e.pointerId); } catch {}
  scrubTargetTime = timeFromPointerEvent(e);
  requestSeek(scrubTargetTime, { immediate: false });
}
function moveScrub(e) {
  if (!isScrubbing) return;
  if (activeScrubPointerId !== null && e.pointerId !== undefined && e.pointerId !== activeScrubPointerId) return;
  autoScrollDuringDrag(e.clientX);
  scrubTargetTime = timeFromPointerEvent(e);
  if (scrubRaf === null) {
    scrubRaf = requestAnimationFrame(() => {
      scrubRaf = null;
      if (scrubTargetTime !== null) requestSeek(scrubTargetTime, { immediate: false });
    });
  }
}
function endScrub(e) {
  if (!isScrubbing) return;
  if (activeScrubPointerId !== null && e.pointerId !== undefined && e.pointerId !== activeScrubPointerId) return;
  isScrubbing = false;
  document.body.classList.remove("is-scrubbing");
  if (scrubRaf !== null) {
    cancelAnimationFrame(scrubRaf);
    scrubRaf = null;
  }
  if (activeScrubTarget && activeScrubPointerId !== null) {
    try { activeScrubTarget.releasePointerCapture(activeScrubPointerId); } catch {}
  }
  const finalT = timeFromPointerEvent(e);
  activeScrubTarget = null;
  activeScrubPointerId = null;
  scrubRect = null;
  scrubTargetTime = null;
  requestSeek(finalT, { immediate: true });
  if (wasPlayingBeforeScrub) {
    wasPlayingBeforeScrub = false;
    videoEl.play().catch(() => {});
  }
}
const playheadEl = $("playhead");
playheadEl.addEventListener("pointerdown", (e) => {
  e.stopPropagation();
  startScrub(e, playheadEl);
});
trackEl.addEventListener("pointerdown", (e) => startScrub(e, trackEl));
rulerEl.addEventListener("pointerdown", (e) => startScrub(e, rulerEl));
window.addEventListener("pointermove", moveScrub);
window.addEventListener("pointerup", endScrub);
window.addEventListener("pointercancel", endScrub);

/* ---------- Proposals (User-Friendly Lifecycle — Single Source of Truth) ---------- */
function computeProposalCounts(proposals) {
  const c = {
    review: 0,
    ready: 0,
    applied: 0,
    assets: 0,
    later: 0,
    dup: 0,
    other: 0,
  };
  for (const p of proposals) {
    const ds = p.derived_execution_state || "pending_approval";
    if (ds === "pending_approval") c.review += 1;
    else if (ds === "approved_awaiting_execution") c.ready += 1;
    else if (ds === "applied" || ds === "included_in_preview") c.applied += 1;
    else if (ds === "waiting_for_footage" || ds === "waiting_for_image") c.assets += 1;
    else if (ds === "planned_later") c.later += 1;
    else if (ds === "already_suggested") c.dup += 1;
    else c.other += 1;
  }
  return c;
}

function renderProposals() {
  const list = $("proposalList");
  const all = projectData?.proposals || [];
  const filter = $("propFilter").value;
  $("propCount").textContent = all.length;

  const counts = computeProposalCounts(all);
  const activeJobs = (projectData?.jobs || []).filter((j) => j.state === "waiting" || j.state === "running").length;
  if ($("sumPending")) $("sumPending").textContent = counts.review;
  if ($("sumApproved")) $("sumApproved").textContent = counts.ready;
  if ($("sumApplied")) $("sumApplied").textContent = counts.applied;
  if ($("sumAssets")) $("sumAssets").textContent = counts.assets;
  if ($("sumLater")) $("sumLater").textContent = counts.later;
  if ($("sumDup")) $("sumDup").textContent = counts.dup;
  if ($("sumOther")) $("sumOther").textContent = counts.other;
  if ($("sumJobs")) $("sumJobs").textContent = activeJobs;

  const filtered = all.filter((p) => {
    const ds = p.derived_execution_state || "pending_approval";
    if (filter === "all") return ds !== "already_suggested";
    if (filter === "all_with_dups") return true;
    if (filter === "applied") return ds === "applied" || ds === "included_in_preview";
    if (filter === "waiting_asset") return ds === "waiting_for_footage" || ds === "waiting_for_image";
    return ds === filter;
  });

  if (!filtered.length) {
    list.innerHTML = `<p class="hint">No matching suggestions.</p>`;
    return;
  }

  list.innerHTML = filtered
    .map((p) => {
      const ds = p.derived_execution_state || "pending_approval";
      const label = p.derived_execution_label || ds;
      const friendlyTitle = p.display_name || p.operation_type;
      const hashAttr = esc(p.content_hash || "");
      const pidEsc = esc(p.proposal_id);
      const isBusy = mutationInFlight.has(p.proposal_id) ? "disabled" : "";
      const badgeCls =
        ds === "applied" || ds === "included_in_preview" ? "exec-ok"
        : ds === "approved_awaiting_execution" ? "exec-wait"
        : ds === "waiting_for_footage" || ds === "waiting_for_image" ? "exec-asset"
        : ds === "planned_later" ? "exec-later"
        : ds === "already_suggested" ? "exec-dup"
        : ds === "already_satisfied" ? "exec-sat"
        : ds === "advisory" ? "exec-adv"
        : ds === "rejected" ? "err"
        : ds === "deferred" ? "muted"
        : "warn";

      let actionsHtml = "";
      if (ds === "pending_approval") {
        actionsHtml = `
          <button class="btn sm ok" ${isBusy} data-action="decide" data-pid="${pidEsc}" data-dec="approved" data-hash="${hashAttr}">Approve</button>
          <button class="btn sm danger" ${isBusy} data-action="decide" data-pid="${pidEsc}" data-dec="rejected" data-hash="${hashAttr}">Skip</button>
          <button class="btn sm ghost" ${isBusy} data-action="decide" data-pid="${pidEsc}" data-dec="deferred" data-hash="${hashAttr}">Later</button>`;
      } else if (ds === "approved_awaiting_execution") {
        actionsHtml = `
          <button class="btn sm ok" ${isBusy} data-action="apply-one" data-pid="${pidEsc}">Apply Edit</button>
          <button class="btn sm ghost" ${isBusy} data-action="decide" data-pid="${pidEsc}" data-dec="pending" data-hash="${hashAttr}">Undo Approval</button>`;
      } else if (ds === "waiting_for_footage" || ds === "waiting_for_image") {
        const q = p.asset_guidance?.query || "";
        actionsHtml = `
          <button class="btn sm ghost" data-action="copy-search" data-query="${esc(q)}">Copy Search Terms</button>
          <button class="btn sm ghost" data-action="open-assets">Paste URL / Upload</button>
          <button class="btn sm danger" ${isBusy} data-action="decide" data-pid="${pidEsc}" data-dec="deferred" data-hash="${hashAttr}">Skip Optional Visual</button>`;
      } else if (ds === "applied" || ds === "included_in_preview") {
        actionsHtml = `<button class="btn sm ghost" data-action="seek" data-seek="${Number(p.start_seconds || 0)}">Jump to Moment</button>`;
      } else if (ds === "rejected" || ds === "deferred") {
        actionsHtml = `<button class="btn sm ghost" ${isBusy} data-action="decide" data-pid="${pidEsc}" data-dec="pending" data-hash="${hashAttr}">Bring Back</button>`;
      } else if (ds === "advisory") {
        actionsHtml = `<button class="btn sm ghost" data-action="seek" data-seek="${Number(p.start_seconds || 0)}">Jump to Moment</button>`;
      }

      const dupNote = p.duplicate_of ? `<div class="hint" style="color:#c4b5e0">Already suggested (${esc(p.duplicate_kind || "duplicate")} of ${esc(p.duplicate_of)})</div>` : "";
      const noteLine = p.status_note && !p.duplicate_of ? `<div class="hint" style="color:#ffd280">${esc(p.status_note)}</div>` : "";

      return `
        <div class="item" data-seek="${Number(p.start_seconds || 0)}">
          <div class="meta">
            <strong>${esc(friendlyTitle)}</strong>
            <span class="badge ${badgeCls}">${esc(label)}</span>
          </div>
          <div class="hint mono">${Number(p.start_seconds).toFixed(2)}–${Number(p.end_seconds).toFixed(2)}s</div>
          <div class="prop-summary">${esc(p.creative_reason)}</div>
          ${dupNote}${noteLine}
          <div class="actions">${actionsHtml}</div>
          <details class="prop-details">
            <summary>Advanced Details</summary>
            <div>ID: <code>${pidEsc}</code> · Type: <code>${esc(p.operation_type)}</code> · Phase: <code>${esc(p.op_phase || "—")}</code></div>
            <div>Source clip: <code>${esc(p.source_clip_id || "—")}</code></div>
            <div>Parameters: <code>${esc(JSON.stringify(p.parameters || {}))}</code></div>
          </details>
        </div>`;
    })
    .join("");
}

$("propFilter").addEventListener("change", renderProposals);
$("proposalList").addEventListener("click", async (e) => {
  const copyBtn = e.target.closest("button[data-action='copy-search']");
  if (copyBtn) {
    e.stopPropagation();
    await navigator.clipboard?.writeText(copyBtn.dataset.query || "");
    toast("Search terms copied!");
    return;
  }
  const openAssets = e.target.closest("button[data-action='open-assets']");
  if (openAssets) {
    e.stopPropagation();
    document.querySelector(".nav-tab[data-tab='assets']")?.click();
    return;
  }
  const seekBtn = e.target.closest("button[data-action='seek']");
  if (seekBtn) {
    e.stopPropagation();
    requestSeek(Number(seekBtn.dataset.seek), { immediate: true });
    return;
  }
  const applyBtn = e.target.closest("button[data-action='apply-one']");
  if (applyBtn) {
    e.stopPropagation();
    const pid = applyBtn.dataset.pid;
    mutationInFlight.add(pid);
    renderProposals();
    try {
      const receipt = await api(`/api/projects/${activeProjectId}/apply-approved`, {
        method: "POST",
        body: JSON.stringify({ proposal_ids: [pid], expected_revision_id: projectData?.current_revision?.revision_id || undefined }),
      });
      showReceipt(receipt);
      toast(receipt.applied_ids.length ? `Applied ${pid} → ${receipt.resulting_revision_id}` : `Skipped/blocked ${pid}`);
      await loadProject(activeProjectId, { preserveVideo: true });
    } catch (err) {
      toast(`Error: ${err.message}`);
    } finally {
      mutationInFlight.delete(pid);
      renderProposals();
    }
    return;
  }
  const btn = e.target.closest("button[data-action='decide']");
  if (btn) {
    e.stopPropagation();
    const pid = btn.dataset.pid;
    mutationInFlight.add(pid);
    renderProposals();
    try {
      await api(`/api/projects/${activeProjectId}/proposals/${encodeURIComponent(pid)}/decision`, {
        method: "POST",
        body: JSON.stringify({ decision: btn.dataset.dec, expected_hash: btn.dataset.hash || undefined }),
      });
      toast(`${pid} -> ${btn.dataset.dec}`);
      await loadProject(activeProjectId, { preserveVideo: true });
    } catch (err) {
      toast(`Error: ${err.message}`);
    } finally {
      mutationInFlight.delete(pid);
      renderProposals();
    }
    return;
  }
  const item = e.target.closest(".item[data-seek]");
  if (item && !e.target.closest("details")) {
    requestSeek(Number(item.dataset.seek));
  }
});

/* ---------- AI Director Prompt & History ---------- */
function renderPromptHistory() {
  const list = $("promptHistoryList");
  const entries = (projectData?.prompt_history || []).slice().reverse();
  if (!entries.length) {
    list.innerHTML = `<p class="hint">No ACP prompts submitted yet.</p>`;
    return;
  }
  list.innerHTML = entries
    .map((en) => {
      const ok = Boolean(en.valid);
      return `
        <div class="item">
          <div class="meta">
            <strong>${esc(en.routed_to || "acp")}</strong>
            <span class="badge ${ok ? "ok" : "err"}">${ok ? `${(en.accepted_proposal_ids || []).length} proposal(s)` : "error"}</span>
          </div>
          <div class="prop-summary">${esc(en.prompt)}</div>
          <div class="hint">${esc(en.created_at || "")}${en.reused_session ? " · session reused" : ""}</div>
          ${en.error ? `<div class="err-box" style="margin-top:6px">${esc(en.error)}</div>` : ""}
          ${(en.validation_errors || []).length ? `<div class="err-box" style="margin-top:6px">${esc(en.validation_errors.join("\n"))}</div>` : ""}
        </div>`;
    })
    .join("");
}

$("sendPromptBtn").addEventListener("click", async () => {
  const text = $("promptInput").value.trim();
  if (!text) return;
  const s = Number($("manStart").value);
  const e = Number($("manEnd").value);
  const selected_context = (Number.isFinite(s) && Number.isFinite(e) && e > s)
    ? { start_seconds: s, end_seconds: e, media_mode: mediaMode }
    : { current_time: Number(videoEl.currentTime || 0), media_mode: mediaMode };

  const statusBox = $("promptReply");
  statusBox.classList.remove("hidden");
  statusBox.textContent = "Routing request...";
  $("sendPromptBtn").disabled = true;
  try {
    const res = await api(`/api/projects/${activeProjectId}/prompt`, {
      method: "POST",
      body: JSON.stringify({ prompt: text, selected_context }),
    });
    statusBox.textContent = `[${res.routed_to}] ${res.reply}`;
    if (res.job?.job_id) {
      lastPromptJobId = res.job.job_id;
      $("cancelActiveJobBtn").classList.remove("hidden");
      ensureJobPolling();
    } else if (res.routed_to === "deterministic_local") {
      await loadProject(activeProjectId, { preserveVideo: true });
    }
  } catch (err) {
    statusBox.textContent = `Error: ${err.message}`;
  } finally {
    $("sendPromptBtn").disabled = false;
  }
});

$("cancelActiveJobBtn").addEventListener("click", async () => {
  if (!lastPromptJobId) return;
  try {
    await api(`/api/jobs/${lastPromptJobId}/cancel`, { method: "POST" });
    toast("Cancellation requested.");
  } catch (err) {
    toast(err.message);
  }
});

/* ---------- Background Jobs (bounded polling) ---------- */
function renderActivity() {
  const el = $("activityList");
  if (!el) return;
  const entries = projectData?.activity || [];
  if (!entries.length) {
    el.innerHTML = `<p class="hint">No mutation activity recorded yet.</p>`;
    return;
  }
  el.innerHTML = entries.map((en) => `
    <div class="activity-item">
      <div class="row between"><strong>${esc(en.action)}</strong><span class="hint mono">${esc(en.result)}</span></div>
      <div class="hint mono">${esc(en.entity_id || "")}${en.revision_id ? ` · ${esc(en.revision_id)}` : ""}</div>
      ${en.detail ? `<div class="hint">${esc(en.detail)}</div>` : ""}
    </div>`).join("");
}

let activeLiveJobId = null;
function renderJobs() {
  const jobs = projectData?.jobs || [];
  const activeJobs = jobs.filter((j) => j.state === "waiting" || j.state === "running");
  const activeCount = activeJobs.length;
  $("jobBadge").textContent = activeCount > 0 ? `${activeCount} active` : `${jobs.length}`;
  if ($("sumJobs")) $("sumJobs").textContent = activeCount;
  $("cancelActiveJobBtn").classList.toggle("hidden", !jobs.some((j) => j.job_id === lastPromptJobId && (j.state === "waiting" || j.state === "running")));

  const bar = $("liveJobBar");
  if (bar) {
    if (activeJobs.length) {
      const top = activeJobs[0];
      activeLiveJobId = top.job_id;
      $("liveJobStage").textContent = top.stage || top.state;
      $("liveJobText").textContent = `${top.description}${top.message ? " — " + top.message : ""}`;
      bar.classList.remove("hidden");
    } else {
      activeLiveJobId = null;
      bar.classList.add("hidden");
    }
  }

  const el = $("jobList");
  if (!jobs.length) {
    el.innerHTML = `<p class="hint">No background jobs yet.</p>`;
    return;
  }
  el.innerHTML = jobs
    .slice(0, 12)
    .map((j) => {
      const cls = j.state === "completed" ? "ok" : j.state === "failed" ? "err" : j.state === "cancelled" ? "muted" : "warn";
      const pct = j.progress_pct != null ? ` (${Math.round(j.progress_pct)}%)` : "";
      const cancelBtn = (j.state === "waiting" || j.state === "running")
        ? `<button class="btn sm ghost" data-cancel-job="${esc(j.job_id)}">Cancel</button>`
        : "";
      return `
        <div class="item">
          <div class="meta"><strong>${esc(j.job_type)}</strong><span class="badge ${cls}">${esc(j.state)}${pct}</span></div>
          <div class="hint">${esc(j.description)}</div>
          <div class="hint">${esc(j.message || "")}</div>
          ${j.error ? `<div class="err-box" style="margin-top:4px">${esc(j.error)}</div>` : ""}
          ${cancelBtn ? `<div class="actions">${cancelBtn}</div>` : ""}
        </div>`;
    })
    .join("");
}

$("jobList").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-cancel-job]");
  if (!b) return;
  try {
    await api(`/api/jobs/${b.dataset.cancelJob}/cancel`, { method: "POST" });
    toast("Job cancellation requested.");
  } catch (err) {
    toast(err.message);
  }
});

function ensureJobPolling() {
  const hasActive = (projectData?.jobs || []).some((j) => j.state === "waiting" || j.state === "running");
  if (!hasActive) {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    return;
  }
  if (pollTimer) return;
  pollTimer = setInterval(async () => {
    if (!activeProjectId) return;
    try {
      const { jobs } = await api(`/api/jobs?project_id=${encodeURIComponent(activeProjectId)}`);
      if (!projectData) return;
      const prevActive = (projectData.jobs || []).some((j) => j.state === "waiting" || j.state === "running");
      projectData.jobs = jobs;
      renderJobs();
      const nowActive = jobs.some((j) => j.state === "waiting" || j.state === "running");
      if (prevActive && !nowActive) {
        clearInterval(pollTimer);
        pollTimer = null;
        await loadProject(activeProjectId, { preserveVideo: true });
        toast("Background job finished.");
      }
    } catch {
      /* ignore transient poll error */
    }
  }, 1500);
}

/* ---------- Transcription Workspace (safe event binding, collapsible prompt) ---------- */
function renderGeminiWorkspace() {
  const el = $("geminiWorkspace");
  const g = projectData?.gemini;
  if (!g?.prepared) {
    el.innerHTML = `<div class="card"><p class="hint">No Gemini batch manifest prepared for <strong>${esc(activeProjectId)}</strong> yet. Run <code>scripts/segment_audio.py</code> and <code>scripts/prepare_gemini_batches.py</code> to generate batches.</p></div>`;
    return;
  }
  el.innerHTML = g.batches
    .map(
      (b) => `
      <section class="batch-card" data-batch="${esc(b.batch_id)}">
        <div class="row between">
          <div>
            <strong>${esc(b.batch_id)}</strong>
            <span class="hint"> · ${b.segment_count} segment(s) · ${b.duration_seconds}s · <code>${esc(b.audio_filename)}</code></span>
          </div>
          <span class="badge ${b.response_present ? "ok" : "warn"}">${b.response_present ? "Imported" : "Awaiting Response"}</span>
        </div>
        <div class="row gap">
          <button class="btn sm ghost" data-copy-wav="${esc(b.batch_id)}">Copy WAV Path</button>
          <button class="btn sm ghost" data-copy-prompt="${esc(b.batch_id)}">Copy Gemini Prompt</button>
          <a class="btn sm ghost" href="${esc(g.gemini_web_url)}" target="_blank" rel="noopener">Open Gemini Web</a>
        </div>
        <details>
          <summary class="hint" style="cursor:pointer;color:#b7ccff">View prepared Gemini prompt</summary>
          <div class="batch-prompt">${esc(b.prompt_text)}</div>
        </details>
        <textarea class="batch-response" id="gemIn_${esc(b.batch_id)}" placeholder="Paste Gemini JSON response here (Markdown code fences are handled automatically)..."></textarea>
        <div id="gemErr_${esc(b.batch_id)}" class="err-box hidden"></div>
        <div class="row between">
          <span class="hint">Audio file: <code>${esc(b.audio_abs_path)}</code></span>
          <button class="btn sm" data-import-batch="${esc(b.batch_id)}">Validate &amp; Import JSON</button>
        </div>
      </section>`
    )
    .join("");
}

$("geminiWorkspace").addEventListener("click", async (e) => {
  const g = projectData?.gemini;
  if (!g?.batches) return;

  const wavBtn = e.target.closest("button[data-copy-wav]");
  if (wavBtn) {
    const b = g.batches.find((x) => x.batch_id === wavBtn.dataset.copyWav);
    if (b) {
      await navigator.clipboard?.writeText(b.audio_abs_path);
      toast(`Copied WAV path for ${b.batch_id}`);
    }
    return;
  }
  const prBtn = e.target.closest("button[data-copy-prompt]");
  if (prBtn) {
    const b = g.batches.find((x) => x.batch_id === prBtn.dataset.copyPrompt);
    if (b) {
      await navigator.clipboard?.writeText(b.prompt_text);
      toast(`Copied Gemini prompt for ${b.batch_id}`);
    }
    return;
  }
  const impBtn = e.target.closest("button[data-import-batch]");
  if (impBtn) {
    const bid = impBtn.dataset.importBatch;
    const val = $(`gemIn_${bid}`).value;
    const errBox = $(`gemErr_${bid}`);
    errBox.classList.add("hidden");
    try {
      const res = await api(`/api/projects/${activeProjectId}/gemini/${encodeURIComponent(bid)}/import`, {
        method: "POST",
        body: JSON.stringify({ response_text: val }),
      });
      toast(`Imported ${res.segment_count} segment(s) into ${bid}!`);
      loadProject(activeProjectId, { preserveVideo: true });
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
      toast(`Import rejected: ${err.message}`);
    }
  }
});

/* ---------- Assets Workspace ---------- */
function renderAssetsWorkspace() {
  const missEl = $("missingAssetRequests");
  if (missEl) {
    const waiting = (projectData?.proposals || []).filter((p) => p.derived_execution_state === "waiting_for_footage" || p.derived_execution_state === "waiting_for_image");
    if (!waiting.length) {
      missEl.innerHTML = `<div class="card"><p class="hint">No missing assets blocking this edit.</p></div>`;
    } else {
      missEl.innerHTML = waiting.map((p) => {
        const g = p.asset_guidance || {};
        const q = g.query || "";
        const srcLinks = Object.entries(g.candidate_search_pages || {}).map(([k, u]) => `<a class="btn sm ghost" href="${esc(u)}" target="_blank" rel="noopener">Open ${esc(k)}</a>`).join(" ");
        return `
          <div class="card">
            <div class="row between"><strong>${esc(p.display_name || p.operation_type)}</strong><span class="badge exec-asset">${esc(p.derived_execution_label)}</span></div>
            <div class="hint mono">${Number(p.start_seconds).toFixed(2)}–${Number(p.end_seconds).toFixed(2)}s (${(Number(p.end_seconds) - Number(p.start_seconds)).toFixed(1)}s)</div>
            <p class="prop-summary" style="margin:6px 0">${esc(p.creative_reason)}</p>
            <div class="hint">Search: <code>${esc(q)}</code></div>
            <div class="hint" style="margin-top:4px">${esc(g.licensing_note || "Verify reuse permission before approving.")}</div>
            <div class="row gap" style="margin-top:8px;flex-wrap:wrap">
              <button class="btn sm ghost" data-copy-q="${esc(q)}">Copy Search Terms</button>
              ${srcLinks}
            </div>
          </div>`;
      }).join("");
      missEl.querySelectorAll("button[data-copy-q]").forEach((b) => b.addEventListener("click", async () => {
        await navigator.clipboard?.writeText(b.dataset.copyQ || "");
        toast("Search terms copied!");
      }));
    }
  }

  const el = $("assetWorkspace");
  const assets = projectData?.asset_requirements?.assets || [];
  if (!assets.length) {
    el.innerHTML = `<div class="card"><p class="hint">No supporting asset requirements generated for this project yet.</p></div>`;
    return;
  }
  el.innerHTML = assets
    .map(
      (a) => `
      <div class="card">
        <div class="row between" style="margin-bottom:6px">
          <strong>${esc(a.asset_request_id)}</strong>
          <span class="badge muted">${esc(a.asset_category)}</span>
        </div>
        <div class="hint mono">${a.start_seconds}–${a.end_seconds}s · priority: ${esc(a.priority || "normal")}</div>
        <p style="margin:6px 0;font-size:12.5px">${esc(a.description || a.creative_reason || "")}</p>
        ${a.search_keywords ? `<div class="hint">Keywords: <code>${esc(Array.isArray(a.search_keywords) ? a.search_keywords.join(", ") : a.search_keywords)}</code></div>` : ""}
        <div class="hint" style="margin-top:4px">Status: <strong>${esc(a.approval_status || "missing_placeholder")}</strong></div>
      </div>`
    )
    .join("");
}

/* ---------- Projects Workspace ---------- */
function renderSources() {
  const el = $("sourceList");
  const sources = projectData?.source_inventory?.sources || [];
  if (!sources.length) {
    el.innerHTML = `<p class="hint">No source media imported for this project yet.</p>`;
    return;
  }
  el.innerHTML = sources
    .map(
      (s) => `
      <div class="item">
        <div class="meta"><strong>${esc(s.source_id)}</strong><span class="badge subtle">${esc(s.resolution)} · ${s.is_vfr_indicator ? "VFR" : "CFR"}</span></div>
        <div class="hint mono">${esc(s.source_file_path)} · ${s.duration_seconds}s · ${s.fps}fps · ${esc(s.orientation)} · ${s.has_audio ? "audio" : "no audio"}</div>
      </div>`
    )
    .join("");
}

function renderAllProjectsList() {
  const el = $("allProjectsList");
  const list = window._projectsList || [];
  if (!list.length) {
    el.innerHTML = `<p class="hint">No projects found.</p>`;
    return;
  }
  el.innerHTML = list
    .map(
      (p) => `
      <div class="item">
        <div class="row between">
          <div>
            <strong>${esc(p.name)}</strong> <span class="hint">(${esc(p.genre)})</span>
            <div class="hint mono">${esc(p.status)} · ${p.revision_id || "no rev"}${p.duration_seconds != null ? ` · ${Number(p.duration_seconds).toFixed(2)}s` : ""}</div>
          </div>
          <button class="btn sm ghost" data-open-proj="${esc(p.project_id)}">Open</button>
        </div>
      </div>`
    )
    .join("");
}

$("allProjectsList").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-open-proj]");
  if (!b) return;
  $("projectSelect").value = b.dataset.openProj;
  loadProject(b.dataset.openProj, { preserveVideo: false });
  document.querySelector(".nav-tab[data-tab='editor']").click();
});

$("createProjectBtn").addEventListener("click", async () => {
  try {
    const id = $("newProjectId").value.trim();
    const res = await api("/api/projects", {
      method: "POST",
      body: JSON.stringify({ project_id: id, name: id, genre: $("newProjectGenre").value }),
    });
    toast(`Created project ${res.project.project_id}`);
    $("newProjectId").value = "";
    await loadProjects(res.project.project_id);
  } catch (err) {
    toast(err.message);
  }
});

$("importMediaBtn").addEventListener("click", async () => {
  try {
    const rel = $("importMediaPath").value.trim();
    const res = await api(`/api/projects/${activeProjectId}/import-media`, {
      method: "POST",
      body: JSON.stringify({ source_path: rel }),
    });
    toast(`Media ${res.status}: ${res.source.source_id}`);
    $("importMediaPath").value = "";
    await loadProject(activeProjectId, { preserveVideo: false });
  } catch (err) {
    toast(err.message);
  }
});

/* ---------- Settings & Storage Workspace ---------- */
async function loadProviders() {
  const el = $("providersList");
  if (!el) return;
  try {
    const res = await api("/api/providers");
    el.innerHTML = (res.providers || []).map((p) => {
      const bCls = p.status === "ready" || p.status === "configured" ? "ok" : "warn";
      const keyInput = p.requires_key
        ? `<div class="row gap" style="margin-top:6px"><input type="password" id="provKey_${esc(p.provider)}" placeholder="Enter ${esc(p.provider)} API key (kept server-side)" style="flex:1" /><button class="btn sm ok" data-prov-save="${esc(p.provider)}">Save</button><button class="btn sm ghost" data-prov-test="${esc(p.provider)}">Test</button></div>`
        : `<div class="row gap" style="margin-top:6px"><button class="btn sm ghost" data-prov-test="${esc(p.provider)}">Test Connection</button></div>`;
      return `
        <div class="item">
          <div class="row between"><strong>${esc(p.display_name)}</strong><span class="badge ${bCls}">${esc(p.status)}</span></div>
          <div class="hint">${esc(p.note)} · <a href="${esc(p.docs_url)}" target="_blank" rel="noopener" style="color:#9dbdff">Docs</a></div>
          ${keyInput}
          <div id="provMsg_${esc(p.provider)}" class="hint" style="margin-top:4px"></div>
        </div>`;
    }).join("");
    el.querySelectorAll("button[data-prov-save]").forEach((btn) => btn.addEventListener("click", async () => {
      const prov = btn.dataset.provSave;
      const val = $(`provKey_${prov}`).value.trim();
      const msg = $(`provMsg_${prov}`);
      try {
        await api(`/api/providers/${encodeURIComponent(prov)}/key`, { method: "POST", body: JSON.stringify({ api_key: val }) });
        $(`provKey_${prov}`).value = "";
        msg.textContent = "Saved securely on server.";
        toast(`Saved ${prov} configuration.`);
        loadProviders();
      } catch (e) { msg.textContent = e.message; }
    }));
    el.querySelectorAll("button[data-prov-test]").forEach((btn) => btn.addEventListener("click", async () => {
      const prov = btn.dataset.provTest;
      const msg = $(`provMsg_${prov}`);
      msg.textContent = "Testing connection...";
      try {
        const tr = await api(`/api/providers/${encodeURIComponent(prov)}/test`, { method: "POST", body: JSON.stringify({}) });
        msg.textContent = `Connected${tr.rate_limit_remaining ? ` (rate remaining: ${tr.rate_limit_remaining})` : ""}.`;
      } catch (e) { msg.textContent = e.message; }
    }));
  } catch (err) {
    el.innerHTML = `<p class="hint">${esc(err.message)}</p>`;
  }
}

async function loadStorage(refresh = false) {
  const st = await api(`/api/storage${refresh ? "?refresh=1" : ""}`);
  $("archiveDestInput").value = st.settings.archive_destination || "";
  $("storageSummary").innerHTML = `
    <div><strong>Local Used:</strong> ${st.total_mb} MB / ${st.allocation_gb} GB (${st.used_pct}%) ${st.warning ? '<span class="badge warn">Warning</span>' : '<span class="badge ok">OK</span>'}</div>
    <div class="hint">${esc(st.settings.cloud_available_note)} · Sync: <code>${esc(st.settings.remote_sync_status)}</code></div>
    <div class="hint mono">${Object.entries(st.buckets_mb).map(([k, v]) => `${k}: ${v} MB`).join(" · ")}</div>`;
}

async function loadQuota(refresh = false) {
  const { quota } = await api(`/api/quota${refresh ? "?refresh=1" : ""}`);
  const buckets = (quota.buckets || [])
    .map((b) => `<div class="hint mono">${esc(b.group)} / ${esc(b.window || b.id)}: ${b.remaining_fraction != null ? (b.remaining_fraction * 100).toFixed(1) + "%" : "n/a"}</div>`)
    .join("");
  $("quotaSummary").innerHTML = `
    <div><strong>Quota State:</strong> <span class="badge ${quota.quota_state === "NORMAL" ? "ok" : quota.quota_state === "EXHAUSTED" ? "err" : "muted"}">${esc(quota.quota_state || "UNKNOWN")}</span></div>
    ${buckets || '<p class="hint">No cached quota snapshot yet. Click "Refresh Quota".</p>'}`;
}

$("refreshStorageBtn").addEventListener("click", () => loadStorage(true));
$("refreshQuotaBtn").addEventListener("click", () => loadQuota(true));
$("saveStorageBtn").addEventListener("click", async () => {
  await api("/api/storage/settings", {
    method: "POST",
    body: JSON.stringify({ archive_destination: $("archiveDestInput").value.trim() }),
  });
  toast("Storage settings saved.");
  loadStorage(false);
});
$("cleanupDryRunBtn").addEventListener("click", async () => {
  const res = await api("/api/storage/cleanup-plan", { method: "POST", body: JSON.stringify({}) });
  const box = $("cleanupOutput");
  box.textContent = JSON.stringify(res, null, 2);
  box.classList.remove("hidden");
});

/* ---------- Manual Timeline & Control Wiring ---------- */
async function manualOp(operation, extra = {}) {
  try {
    await api(`/api/projects/${activeProjectId}/timeline/manual`, {
      method: "POST",
      body: JSON.stringify({
        operation,
        start_seconds: Number($("manStart").value || 0),
        end_seconds: Number($("manEnd").value || 0),
        ...extra,
      }),
    });
    toast(`Timeline ${operation} applied.`);
    await loadProject(activeProjectId, { preserveVideo: true });
  } catch (err) {
    toast(err.message);
  }
}

$("projectSelect").addEventListener("change", (e) => loadProject(e.target.value, { preserveVideo: false }));
$("liveJobCancelBtn")?.addEventListener("click", async () => {
  if (!activeLiveJobId) return;
  try {
    await api(`/api/jobs/${activeLiveJobId}/cancel`, { method: "POST" });
    toast("Job cancellation requested.");
  } catch (err) { toast(err.message); }
});

function setMediaMode(mode, activeBtnId) {
  mediaMode = mode;
  ["modeDraftBtn", "modeSourceBtn", "modeV5bBtn"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.classList.toggle("active", id === activeBtnId);
    el.classList.toggle("ghost", id !== activeBtnId);
  });
  if (mode !== "historical" && $("histPrevSelect")) $("histPrevSelect").value = "";
  updateVideoSource({ force: false });
  renderTimeline();
}
$("modeDraftBtn").addEventListener("click", () => setMediaMode("draft_preview", "modeDraftBtn"));
$("modeSourceBtn").addEventListener("click", () => setMediaMode("source", "modeSourceBtn"));
$("modeV5bBtn").addEventListener("click", () => setMediaMode("v5b_active", "modeV5bBtn"));
$("histPrevSelect")?.addEventListener("change", (e) => {
  const url = e.target.value;
  if (!url) {
    setMediaMode("draft_preview", "modeDraftBtn");
    return;
  }
  lastHistPreviewUrl = url;
  setMediaMode("historical", null);
});
$("playPauseBtn").addEventListener("click", () => {
  if (videoEl.paused) videoEl.play().catch(() => {});
  else videoEl.pause();
});
function stepByFrames(count) {
  const fps = getActiveFps();
  const base = Number.isFinite(videoEl.currentTime) ? videoEl.currentTime : visualTime;
  requestSeek(base + (count / fps), { immediate: true });
}
$("stepBackBtn").addEventListener("click", () => stepByFrames(-1));
$("stepFwdBtn").addEventListener("click", () => stepByFrames(1));
$("setInBtn").addEventListener("click", () => {
  $("manStart").value = Number(visualTime || videoEl.currentTime || 0).toFixed(3);
  updateSelectionOverlay();
});
$("setOutBtn").addEventListener("click", () => {
  $("manEnd").value = Number(visualTime || videoEl.currentTime || 0).toFixed(3);
  updateSelectionOverlay();
});
$("undoBtn").addEventListener("click", () => manualOp("undo"));
$("redoBtn").addEventListener("click", () => manualOp("redo"));
$("manCutRippleBtn").addEventListener("click", () => manualOp("remove", { ripple: true }));
$("manCutGapBtn").addEventListener("click", () => manualOp("remove", { ripple: false }));
$("manMuteBtn").addEventListener("click", () => manualOp("mute", { muted: true }));
$("manProtectBtn").addEventListener("click", () => manualOp("protect"));
$("refreshJobsBtn").addEventListener("click", () => loadProject(activeProjectId, { preserveVideo: true }));

async function triggerPreview() {
  try {
    await api(`/api/projects/${activeProjectId}/preview`, { method: "POST" });
    toast("480p preview render queued.");
    await loadProject(activeProjectId, { preserveVideo: true });
    ensureJobPolling();
  } catch (err) {
    toast(err.message);
  }
}
$("renderPreviewBtn").addEventListener("click", () => $("executeVisualPlanBtn").click());
$("videoEmptyRenderBtn")?.addEventListener("click", () => $("executeVisualPlanBtn").click());
$("bannerRenderBtn").addEventListener("click", triggerPreview);

$("approveAllPendingBtn").addEventListener("click", async () => {
  const res = await api(`/api/projects/${activeProjectId}/proposals/group-decision`, {
    method: "POST",
    body: JSON.stringify({ category: "all_pending", decision: "approved" }),
  });
  toast(`Approved ${res.count} (${res.executable_count ?? 0} executable, ${res.deferred_engine_count ?? 0} deferred engine).`);
  loadProject(activeProjectId, { preserveVideo: true });
});
$("rejectAllPendingBtn").addEventListener("click", async () => {
  const res = await api(`/api/projects/${activeProjectId}/proposals/group-decision`, {
    method: "POST",
    body: JSON.stringify({ category: "all_pending", decision: "rejected" }),
  });
  toast(`Rejected ${res.count} pending proposal(s).`);
  loadProject(activeProjectId, { preserveVideo: true });
});

/* ---------- AI Access: API keys and connection details for external AIs ---------- */
let agentRoot = "";

function showAgentConnect(key) {
  const shown = key || "YOUR_KEY";
  const mcpUrl = `${location.origin}/mcp`;
  const root = agentRoot.replace(/\\/g, "/");
  $("agentConnect").innerHTML = `
    ${key ? `<p><strong>Copy this key now. It will not be shown again.</strong></p>
    <div class="row gap"><input id="agentNewKey" readonly aria-label="New API key" value="${esc(key)}" /><button id="agentCopyKey" class="btn sm" type="button">Copy</button></div>` : ""}
    <p class="hint">MCP over HTTP, e.g. Claude Code (this dashboard must be running):</p>
    <pre class="codebox">claude mcp add --transport http ai-studio ${esc(mcpUrl)} --header "Authorization: Bearer ${esc(shown)}"</pre>
    <p class="hint">MCP for an app on this computer (no key and no dashboard needed):</p>
    <pre class="codebox">${esc(JSON.stringify({ mcpServers: { "ai-studio": { command: `${root}/.venv/Scripts/python.exe`, args: [`${root}/scripts/agent_mcp.py`] } } }, null, 2))}</pre>
    <p class="hint">REST, for any other AI or script. Full description: <a style="color:inherit" href="/agent/v1/openapi.json" target="_blank" rel="noopener">openapi.json</a></p>
    <pre class="codebox">curl -X POST ${esc(location.origin)}/agent/v1/tools/list_projects -H "Authorization: Bearer ${esc(shown)}" -H "Content-Type: application/json" -d "{}"</pre>`;
  $("agentCopyKey")?.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(key); toast("Key copied."); } catch { $("agentNewKey").select(); }
  });
}

async function loadAgentKeys(newKey = null) {
  const data = await api("/api/agent-keys");
  agentRoot = data.studio_root;
  if (!$("agentKeyScopes").children.length) {
    $("agentKeyScopes").innerHTML = Object.entries(data.scopes).map(([k, v]) =>
      `<label class="hint"><input type="checkbox" style="width:auto" value="${esc(k)}"${data.default_scopes.includes(k) ? " checked" : ""}> <strong>${esc(k)}</strong>: ${esc(v)}</label>`).join("");
  }
  $("agentKeyList").innerHTML = data.keys.length ? data.keys.map((k) => `
    <div class="row between">
      <span>${esc(k.name)} <code>…${esc(k.hint)}</code> <span class="hint">${esc(k.scopes.join(", "))}${k.projects ? ` · only ${esc(k.projects.join(", "))}` : ""} · ${k.last_used_at ? `last used ${esc(new Date(k.last_used_at).toLocaleString())}` : "never used"}${k.expires_at ? ` · expires ${esc(new Date(k.expires_at).toLocaleDateString())}` : ""}</span></span>
      ${k.revoked ? `<span class="badge muted">Revoked</span>` : `<button class="btn sm ghost" type="button" data-revoke="${esc(k.id)}">Revoke</button>`}
    </div>`).join("") : `<p class="hint">No keys yet.</p>`;
  showAgentConnect(newKey);
}

$("agentKeyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const projects = $("agentKeyProjects").value.split(",").map((x) => x.trim()).filter(Boolean);
  try {
    const res = await api("/api/agent-keys", { method: "POST", body: JSON.stringify({
      name: $("agentKeyName").value,
      scopes: [...document.querySelectorAll("#agentKeyScopes input:checked")].map((x) => x.value),
      projects: projects.length ? projects : null,
      days: $("agentKeyDays").value ? Number($("agentKeyDays").value) : null,
    }) });
    e.target.reset();
    await loadAgentKeys(res.api_key);
  } catch (err) { toast(err.message); }
});

$("agentKeyList").addEventListener("click", async (e) => {
  const id = e.target.dataset?.revoke;
  if (!id) return;
  try {
    await api(`/api/agent-keys/${id}/revoke`, { method: "POST" });
    toast("Key revoked.");
    await loadAgentKeys();
  } catch (err) { toast(err.message); }
});

async function loadAgentEdits() {
  const { edits } = await api("/api/agent-edits");
  $("agentEditList").innerHTML = edits.length ? edits.map((e) => `
    <div class="stack">
      <span><strong>${esc(e.project_id)}</strong> <span class="hint">${esc(e.revision)} · ${Number(e.duration).toFixed(1)}s · ${esc(e.summary)} (${esc(e.author)})</span></span>
      ${e.files.length ? `<div class="row gap" style="flex-wrap:wrap">${e.files.map((f) => `<button class="btn sm ghost" type="button" title="${esc(f.name)}" data-watch="/api/agent-edits/${encodeURIComponent(e.project_id)}/${f.kind}/${encodeURIComponent(f.name)}">Watch ${f.kind === "exports" ? "export" : "current preview"}</button>`).join("")}</div>` : `<span class="hint">Nothing rendered for the current revision yet.</span>`}
    </div>`).join("") : `<p class="hint">No AI has edited anything yet.</p>`;
}

$("agentEditsRefresh").addEventListener("click", () => loadAgentEdits().catch((e) => toast(e.message)));
$("agentEditList").addEventListener("click", (e) => {
  const src = e.target.dataset?.watch;
  if (!src) return;
  $("agentEditPlayer").src = src;
  $("agentEditPlayer").play().catch(() => {});
});

/* Keyboard shortcuts (ignored while typing in form fields or contenteditable) */
document.addEventListener("keydown", (e) => {
  const tag = (e.target.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select" || e.target.isContentEditable) return;
  if (e.code === "Space") {
    e.preventDefault();
    if (videoEl.paused) videoEl.play().catch(() => {});
    else videoEl.pause();
  } else if (e.code === "ArrowLeft") {
    e.preventDefault();
    if (e.shiftKey) requestSeek((videoEl.currentTime || visualTime) - 1.0, { immediate: true });
    else stepByFrames(-1);
  } else if (e.code === "ArrowRight") {
    e.preventDefault();
    if (e.shiftKey) requestSeek((videoEl.currentTime || visualTime) + 1.0, { immediate: true });
    else stepByFrames(1);
  } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
    e.preventDefault();
    manualOp(e.shiftKey ? "redo" : "undo");
  }
});

loadBuildInfo();
loadProjects();
