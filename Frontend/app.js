const API_BASE = "http://localhost:8080";
const analysisModeEnabled = true;
const viewMeta = {
  dashboard: { eyebrow: "Content library", title: "Your clips" },
  create: { eyebrow: "YouTube workflow", title: "Create clips" },
  automation: { eyebrow: "Unattended workflow", title: "Automation" },
};

let activeJobId = localStorage.getItem("activeJobId") || null;
let lastEventId = Number(localStorage.getItem("lastEventId") || 0);
let pollHandle = null;
let clips = [];
let activeClip = null;
let searchTimer = null;

const byId = (id) => document.getElementById(id);
const sidebar = document.querySelector(".sidebar");
const viewTitle = byId("viewTitle");
const viewEyebrow = byId("viewEyebrow");
const clipsTableBody = byId("clipsTableBody");
const libraryState = byId("libraryState");
const clipSearch = byId("clipSearch");
const statusFilter = byId("statusFilter");
const creatorFilter = byId("creatorFilter");
const createForm = byId("createClipsForm");
const generateButton = byId("generateButton");
const cancelButton = byId("cancelButton");
const logViewer = byId("logViewer");
const logViewerBody = byId("logViewerBody");
const clipPreviewModal = byId("clipPreviewModal");
const clipPreviewVideo = byId("clipPreviewVideo");

async function apiRequest(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, options);
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json")
    ? await response.json()
    : null;
  if (!response.ok) {
    throw new Error(payload?.message || `Request failed (${response.status})`);
  }
  return payload;
}

function refreshIcons() {
  if (window.lucide) {
    window.lucide.createIcons({ attrs: { "stroke-width": 1.8 } });
  }
}

function showToast(message, type = "success") {
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  const icon = document.createElement("i");
  icon.setAttribute("data-lucide", type === "error" ? "circle-alert" : "circle-check");
  const text = document.createElement("span");
  text.textContent = message;
  toast.append(icon, text);
  byId("toastContainer").appendChild(toast);
  refreshIcons();
  setTimeout(() => toast.remove(), 4500);
}

function switchView(viewName) {
  if (analysisModeEnabled && viewName === "create") {
    viewName = "dashboard";
  }
  document.querySelectorAll(".view").forEach((view) => {
    view.classList.toggle("active", view.dataset.view === viewName);
  });
  document.querySelectorAll(".nav-item").forEach((item) => {
    item.classList.toggle("active", item.dataset.viewTarget === viewName);
  });
  const meta = viewMeta[viewName];
  viewTitle.textContent = meta.title;
  viewEyebrow.textContent = meta.eyebrow;
  sidebar.classList.remove("open");
  if (viewName === "dashboard") loadClips();
  if (viewName === "dashboard") loadSystemHealth();
  if (viewName === "automation") loadAutomationAnalysis();
  history.replaceState(null, "", `#${viewName}`);
}

function formatDuration(seconds) {
  const value = Math.max(0, Number(seconds) || 0);
  const minutes = Math.floor(value / 60);
  const remainder = Math.round(value % 60);
  return `${minutes}:${String(remainder).padStart(2, "0")}`;
}

function formatDate(value) {
  if (!value) return "Unknown";
  return new Intl.DateTimeFormat("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function statusLabel(status) {
  return {
    not_requested: "Ready",
    queued: "Queued",
    uploading: "Uploading",
    uploaded: "Uploaded",
    failed: "Failed",
  }[status] || "Ready";
}

function reviewLabel(status) {
  return {
    review_pending: "Review pending",
    approved: "Approved",
    rejected: "Rejected",
  }[status] || "Ready";
}

function analyticsSnapshotText(summary = {}) {
  const states = summary.snapshotStates || [];
  if (!states.length) return "";
  const pending = Number(summary.pendingCount || 0) + Number(summary.runningCount || 0);
  if (summary.failedCount) return `${summary.failedCount} analytics snapshot failed`;
  if (pending) return `${pending} analytics snapshot pending${summary.nextDueAt ? ` · next ${formatDate(summary.nextDueAt)}` : ""}`;
  if (summary.completedCount) return `${summary.completedCount} analytics snapshot completed`;
  return "";
}

function qaText(clip = {}) {
  const warnings = clip.qaWarnings || [];
  if (clip.qaStatus === "failed") return warnings[0] || "QA failed";
  if (warnings.length) return `${warnings.length} QA warning${warnings.length === 1 ? "" : "s"}`;
  if (clip.qaStatus === "passed") return "QA passed";
  return "";
}

function actionButton(icon, title, action, clipId, disabled = false) {
  return `
    <button class="icon-button" type="button" title="${title}"
      data-clip-action="${action}" data-clip-id="${clipId}" ${disabled ? "disabled" : ""}>
      <i data-lucide="${icon}"></i>
    </button>
  `;
}

function renderClips() {
  clipsTableBody.innerHTML = "";
  const tableWrap = document.querySelector(".table-wrap");
  tableWrap.classList.toggle("hidden", clips.length === 0);
  libraryState.classList.toggle("visible", clips.length === 0);

  clips.forEach((clip) => {
    const status = clip.uploadStatus || "not_requested";
    const isKids = clip.contentProfile === "kids";
    const reviewStatus = clip.reviewStatus || (isKids ? "review_pending" : "");
    const row = document.createElement("tr");
    const uploadDisabled = ["queued", "uploading", "uploaded"].includes(status) || reviewStatus === "rejected";
    const score = Number(clip.qualityScore);
    row.innerHTML = `
      <td>
        <div class="clip-cell">
          <img class="clip-thumb" src="${API_BASE}${clip.thumbnailUrl}" alt="" loading="lazy"
            onerror="this.style.visibility='hidden'" />
          <div class="clip-copy">
            <strong title="${escapeHtml(clip.title || "Untitled clip")}">${escapeHtml(clip.title || "Untitled clip")}</strong>
            <span>${isKids && Number.isFinite(score) ? `Rank ${clip.rank || clip.clipNumber || "-"} · Score ${score.toFixed(1)}` : `Clip ${clip.clipNumber || ""}`}</span>
            ${qaText(clip) ? `<span class="qa-warning">${escapeHtml(qaText(clip))}</span>` : ""}
          </div>
        </div>
      </td>
      <td>
        <strong>${escapeHtml(clip.sourceCreator || "Unknown creator")}</strong>
        <a class="source-link" href="${escapeAttribute(clip.sourceUrl || "#")}" target="_blank" rel="noreferrer">Open source</a>
      </td>
      <td class="cell-muted">${formatDuration(clip.durationSeconds)}</td>
      <td>
        <span class="status-badge ${isKids ? reviewStatus : status}">${isKids ? reviewLabel(reviewStatus) : statusLabel(status)}</span>
        ${isKids ? `<span class="selection-method">${escapeHtml((clip.selectionMethod || "unknown").replaceAll("_", " "))}</span>` : ""}
        ${analyticsSnapshotText(clip.analyticsSummary) ? `<span class="analytics-note">${escapeHtml(analyticsSnapshotText(clip.analyticsSummary))}</span>` : ""}
      </td>
      <td class="cell-muted">${formatDate(clip.createdAt)}</td>
      <td>
        <div class="row-actions">
          ${actionButton("play", "Preview and edit", "preview", clip.id)}
          ${actionButton("download", "Download", "download", clip.id)}
          ${status === "failed"
            ? actionButton("rotate-cw", "Retry upload", "upload", clip.id)
            : ""}
          ${clip.youtubeUrl ? actionButton("external-link", "Open on YouTube", "youtube", clip.id) : ""}
        </div>
      </td>
    `;
    clipsTableBody.appendChild(row);
  });
  refreshIcons();
}

function escapeHtml(value) {
  const node = document.createElement("div");
  node.textContent = String(value || "");
  return node.innerHTML;
}

function escapeAttribute(value) {
  return escapeHtml(value).replaceAll('"', "&quot;");
}

async function loadClips() {
  libraryState.classList.add("visible");
  libraryState.querySelector("strong").textContent = "Loading clips";
  libraryState.querySelector("span").textContent = "Reading the stored clip library.";
  const params = new URLSearchParams();
  if (clipSearch.value.trim()) params.set("search", clipSearch.value.trim());
  if (statusFilter.value) params.set("status", statusFilter.value);
  if (creatorFilter.value) params.set("creator", creatorFilter.value);

  try {
    const result = await apiRequest("/api/clips?" + params.toString(), {
      headers: { Accept: "application/json" },
    });
    clips = result.clips || [];
    const summary = result.summary || {};
    byId("metricTotal").textContent = summary.total || 0;
    byId("metricReady").textContent = summary.ready || 0;
    byId("metricUploaded").textContent = summary.uploaded || 0;
    byId("metricActive").textContent = summary.active || 0;
    byId("metricFailed").textContent = summary.failed || 0;
    updateCreatorOptions(clips);
    libraryState.querySelector("strong").textContent = "No clips found";
    libraryState.querySelector("span").textContent = "Try another filter or create new clips.";
    renderClips();
    renderAnalyticsSnapshotState();
  } catch (error) {
    clips = [];
    renderClips();
    renderAnalyticsSnapshotState();
    libraryState.querySelector("strong").textContent = "Could not load clips";
    libraryState.querySelector("span").textContent = error.message;
  }
}

function updateCreatorOptions(visibleClips) {
  const selected = creatorFilter.value;
  const creators = [...new Set(visibleClips.map((clip) => clip.sourceCreator).filter(Boolean))].sort();
  creators.forEach((creator) => {
    if (![...creatorFilter.options].some((option) => option.value === creator)) {
      const option = document.createElement("option");
      option.value = creator;
      option.textContent = creator;
      creatorFilter.appendChild(option);
    }
  });
  creatorFilter.value = selected;
}

async function uploadClip(clipId) {
  try {
    const result = await apiRequest(`/api/clips/${clipId}/upload`, { method: "POST" });
    showToast(result.message || "Public upload queued. Analytics snapshots will be scheduled after YouTube confirms the upload.");
    loadClips();
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function setReviewStatus(clipId, reviewStatus) {
  try {
    await apiRequest(`/api/clips/${clipId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ reviewStatus }),
    });
    showToast(reviewStatus === "rejected" ? "Candidate rejected." : "Candidate restored to review.");
    loadClips();
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function deleteClip(clipId) {
  const clip = clips.find((item) => item.id === clipId);
  if (!window.confirm(`Delete "${clip?.title || "this clip"}" from local storage?`)) return;
  try {
    await apiRequest(`/api/clips/${clipId}`, { method: "DELETE" });
    showToast("Clip deleted.");
    loadClips();
  } catch (error) {
    showToast(error.message, "error");
  }
}

function openClipModal(clipId) {
  activeClip = clips.find((clip) => clip.id === clipId);
  if (!activeClip) return;
  byId("modalTitle").textContent = activeClip.title || "Preview clip";
  byId("editClipTitle").value = activeClip.title || "";
  byId("editClipDescription").value = activeClip.description || "";
  byId("editClipTags").value = (activeClip.tags || []).join(", ");
  byId("editMadeForKids").checked = Boolean(activeClip.madeForKids);
  byId("editClipTitle").disabled = analysisModeEnabled;
  byId("editClipDescription").disabled = analysisModeEnabled;
  byId("editClipTags").disabled = analysisModeEnabled;
  byId("editMadeForKids").disabled = analysisModeEnabled;
  byId("clipEditForm").querySelector('button[type="submit"]').disabled = analysisModeEnabled;
  byId("modalDownloadButton").href = `${API_BASE}${activeClip.mediaUrl}`;
  const qaPanel = byId("clipQaPanel");
  const qaChecks = activeClip.qaChecks || [];
  qaPanel.classList.toggle("hidden", qaChecks.length === 0 && !(activeClip.qaWarnings || []).length);
  qaPanel.innerHTML = qaChecks.length ? qaChecks.map((check) => `
    <div class="preflight-check">
      <div>
        <strong>${escapeHtml(check.label || check.id)}</strong>
        <span>${escapeHtml(check.message || "")}</span>
      </div>
      <span class="status-badge ${escapeAttribute(check.status || "info")}">${escapeHtml(check.status || "info")}</span>
    </div>
  `).join("") : (activeClip.qaWarnings || []).map((warning) => `
    <div class="preflight-check">
      <div><strong>QA warning</strong><span>${escapeHtml(warning)}</span></div>
      <span class="status-badge warning">warning</span>
    </div>
  `).join("");
  clipPreviewVideo.src = `${API_BASE}${activeClip.mediaUrl}`;
  clipPreviewModal.classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function closeClipModal() {
  clipPreviewVideo.pause();
  clipPreviewVideo.removeAttribute("src");
  clipPreviewVideo.load();
  clipPreviewModal.classList.add("hidden");
  document.body.style.overflow = "";
  activeClip = null;
}

async function saveClipEdits(event) {
  event.preventDefault();
  if (analysisModeEnabled) {
    showToast("Dashboard is analysis-only. Use the CLI for operations.", "error");
    return;
  }
  if (!activeClip) return;
  const payload = {
    title: byId("editClipTitle").value.trim(),
    description: byId("editClipDescription").value.trim(),
    tags: byId("editClipTags").value.split(",").map((tag) => tag.trim()).filter(Boolean),
    madeForKids: byId("editMadeForKids").checked,
  };
  try {
    await apiRequest(`/api/clips/${activeClip.id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    });
    showToast("Clip details saved.");
    closeClipModal();
    loadClips();
  } catch (error) {
    showToast(error.message, "error");
  }
}

function formatMetric(value, suffix = "") {
  const number = Number(value);
  return Number.isFinite(number) ? `${new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 }).format(number)}${suffix}` : "-";
}

function renderPerformanceSummary(summary) {
  const totals = summary.totals || summary.summary || {};
  const metrics = [
    ["Measured clips", totals.clips ?? totals.measuredClips ?? 0],
    ["Views", totals.views ?? 0],
    ["Average viewed", formatMetric(totals.averageViewPercentage, "%")],
    ["Subscribers", (totals.subscribersGained ?? 0) - (totals.subscribersLost ?? 0)],
  ];
  byId("performanceMetrics").innerHTML = metrics.map(([label, value]) => `
    <div class="performance-metric"><span>${label}</span><strong>${value}</strong></div>
  `).join("");

  const groups = summary.groups || summary.medians || [];
  byId("performanceSummary").innerHTML = groups.length ? `
    <table class="performance-table">
      <thead><tr><th>Profile</th><th>Age</th><th>Duration</th><th>Views</th><th>Avg viewed</th></tr></thead>
      <tbody>${groups.map((group) => `
        <tr>
          <td>${escapeHtml(group.profileVersion || group.profile_version || "legacy")}</td>
          <td>${group.checkpointHours || group.checkpoint_hours || "-"}h</td>
          <td>${escapeHtml(group.durationBand || group.duration_band || "-")}</td>
          <td>${formatMetric(group.metrics?.views ?? group.viewsMedian ?? group.views)}</td>
          <td>${formatMetric(group.metrics?.averageViewPercentage ?? group.averageViewPercentageMedian ?? group.averageViewPercentage, "%")}</td>
        </tr>
      `).join("")}</tbody>
    </table>
  ` : '<div class="inline-empty">Performance appears after the first analytics checkpoint.</div>';
}

function renderRecommendations(items) {
  byId("recommendationsList").innerHTML = items.length ? items.map((item) => `
    <article class="recommendation-item">
      <div>
        <strong>${escapeHtml(item.title || `Kids profile ${item.profileVersion || item.profile_version || ""}`)}</strong>
        <p>${escapeHtml(item.reason || item.summary || "Tuning recommendation based on 72-hour medians.")}</p>
      </div>
      <button class="button secondary" type="button" data-recommendation-id="${item.id}">
        <i data-lucide="check"></i>
        Apply
      </button>
    </article>
  `).join("") : '<div class="inline-empty">No pending recommendations. At least 12 Kids clips need 72-hour snapshots.</div>';
  refreshIcons();
}

function renderCheckList(containerId, checks = []) {
  const container = byId(containerId);
  container.innerHTML = checks.length ? checks.map((check) => `
    <div class="preflight-check">
      <div>
        <strong>${escapeHtml(check.label || check.id)}</strong>
        <span>${escapeHtml(check.message || "")}</span>
      </div>
      <span class="status-badge ${escapeAttribute(check.status || "info")}">${escapeHtml(check.status || "info")}</span>
    </div>
  `).join("") : '<div class="inline-empty">No checks yet.</div>';
  refreshIcons();
}

function renderSystemHealth(health = {}) {
  const checks = Object.entries(health.checks || {}).map(([id, check]) => ({
    id,
    label: id.replace(/([A-Z])/g, " $1").replace(/^./, (letter) => letter.toUpperCase()),
    ...check,
  }));
  byId("systemHealthChecks").innerHTML = checks.length ? checks.map((check) => `
    <div class="health-check">
      <div>
        <strong>${escapeHtml(check.label)}</strong>
        <span>${escapeHtml(check.message || "")}</span>
      </div>
      <span class="status-badge ${escapeAttribute(check.status || "info")}">${escapeHtml(check.status || "info")}</span>
    </div>
  `).join("") : '<div class="inline-empty">Health checks unavailable.</div>';
  refreshIcons();
}

async function loadSystemHealth() {
  try {
    const result = await apiRequest("/api/system/health", { headers: { Accept: "application/json" } });
    renderSystemHealth(result.health || {});
  } catch (error) {
    byId("systemHealthChecks").innerHTML = `<div class="inline-empty">${escapeHtml(error.message)}</div>`;
  }
}

function renderAnalyticsSnapshotState() {
  const uploaded = clips.filter((clip) => clip.uploadStatus === "uploaded");
  byId("analyticsSnapshotList").innerHTML = uploaded.length ? uploaded.map((clip) => {
    const summary = clip.analyticsSummary || {};
    const states = summary.snapshotStates || [];
    const stateText = states.length
      ? states.map((state) => `${state.checkpointHours}h ${state.status}${state.attempts ? ` (${state.attempts})` : ""}`).join(" · ")
      : "No snapshots scheduled";
    return `
      <div class="snapshot-state-item">
        <div>
          <strong>${escapeHtml(clip.title || `Clip ${clip.clipNumber || clip.id}`)}</strong>
          <span>${escapeHtml(stateText)}${summary.lastError ? ` · ${escapeHtml(summary.lastError)}` : ""}</span>
        </div>
        ${clip.youtubeUrl ? `<a class="source-link" href="${escapeAttribute(clip.youtubeUrl)}" target="_blank" rel="noreferrer">YouTube</a>` : ""}
      </div>
    `;
  }).join("") : '<div class="inline-empty">Uploaded clips will show analytics snapshot state here.</div>';
}

async function loadAnalytics() {
  try {
    const status = await apiRequest("/api/analytics/status", { headers: { Accept: "application/json" } });
    byId("analyticsOauthStatus").textContent = status.connected ? "Connected" : "Consent required";
    byId("analyticsOauthStatus").classList.toggle("connected", Boolean(status.connected));
    byId("analyticsConnectButton").classList.toggle("hidden", Boolean(status.connected));
  } catch (error) {
    byId("analyticsOauthStatus").textContent = error.message;
  }

  try {
    const [summary, recommendations] = await Promise.all([
      apiRequest("/api/analytics/summary", { headers: { Accept: "application/json" } }),
      apiRequest("/api/optimization/recommendations", { headers: { Accept: "application/json" } }),
    ]);
    renderPerformanceSummary(summary);
    renderRecommendations(recommendations.recommendations || []);
    renderAnalyticsSnapshotState();
  } catch (error) {
    byId("performanceSummary").innerHTML = `<div class="inline-empty">${escapeHtml(error.message)}</div>`;
  }
}

async function connectAnalytics() {
  try {
    const result = await apiRequest("/api/youtube/oauth/authorize", { headers: { Accept: "application/json" } });
    window.open(result.authorizationUrl, "_blank", "noopener");
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function syncAnalytics() {
  const button = byId("analyticsSyncButton");
  button.disabled = true;
  try {
    const result = await apiRequest("/api/analytics/sync", { method: "POST" });
    showToast(result.message || `Analytics sync queued for ${result.queued || 0} snapshot(s).`);
    await loadAnalytics();
    await loadClips();
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

async function applyRecommendation(id) {
  try {
    await apiRequest(`/api/optimization/recommendations/${id}/apply`, { method: "POST" });
    showToast("Optimization profile activated.");
    loadAnalytics();
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function loadAutomationAnalysis() {
  try {
    const [sources, runs] = await Promise.all([
      apiRequest("/api/automation/sources", { headers: { Accept: "application/json" } }),
      apiRequest("/api/automation/runs", { headers: { Accept: "application/json" } }),
    ]);
    byId("automationSourcesList").innerHTML = (sources.sources || []).length ? (sources.sources || []).map((source) => `
      <div class="snapshot-state-item">
        <div>
          <strong>${escapeHtml(source.label || source.sourceUrl)}</strong>
          <span>${escapeHtml(source.sourceUrl || "")}${source.lastSourceVideoId ? ` · ${escapeHtml(source.lastSourceVideoId)}` : ""}${source.lastError ? ` · ${escapeHtml(source.lastError)}` : ""}</span>
        </div>
        <span class="status-badge ${escapeAttribute(source.enabled ? source.status || "ready" : "disabled")}">${source.enabled ? escapeHtml(source.status || "ready") : "disabled"}</span>
      </div>
    `).join("") : '<div class="inline-empty">Add sources through the CLI with sources add.</div>';
    byId("automationRunsList").innerHTML = (runs.runs || []).length ? (runs.runs || []).map((run) => `
      <div class="snapshot-state-item">
        <div>
          <strong>${escapeHtml(run.preset || "kids-auto")}</strong>
          <span>${escapeHtml(run.sourceUrl || "")}${run.generationJobId ? ` · ${escapeHtml(run.generationJobId)}` : ""}${run.selectedClipId ? ` · clip ${run.selectedClipId}` : ""}${run.youtubeUrl ? ` · ${escapeHtml(run.youtubeUrl)}` : ""}${run.error ? ` · ${escapeHtml(run.error)}` : ""}</span>
        </div>
        <span class="status-badge ${escapeAttribute(run.status || "queued")}">${escapeHtml(run.status || "queued")}</span>
      </div>
    `).join("") : '<div class="inline-empty">Codex CLI runs will appear here.</div>';
    refreshIcons();
  } catch (error) {
    byId("automationSourcesList").innerHTML = `<div class="inline-empty">${escapeHtml(error.message)}</div>`;
    byId("automationRunsList").innerHTML = `<div class="inline-empty">${escapeHtml(error.message)}</div>`;
  }
}

function formatTimestamp(timestamp) {
  return new Date((timestamp || Date.now() / 1000) * 1000).toLocaleTimeString("en-GB", {
    hour12: false,
  });
}

function appendLogEntry(event) {
  const row = document.createElement("div");
  row.className = "log-entry";
  row.innerHTML = `
    <span class="log-time">${formatTimestamp(event.timestamp)}</span>
    <span class="log-${event.level || "info"}">${escapeHtml(event.message)}</span>
  `;
  logViewerBody.appendChild(row);
  logViewerBody.scrollTop = logViewerBody.scrollHeight;
  updateActiveStage(event.message, event.payload);
}

function updateActiveStage(message, payload = null) {
  const stages = [...document.querySelectorAll(".stage")];
  if (payload?.stage) {
    stages.forEach((stage) => stage.classList.toggle("active", stage.dataset.stage === payload.stage));
    if (payload.progressPercent != null) {
      byId("jobStatusTitle").textContent = `${payload.stageLabel || "Working"} · ${Math.round(payload.progressPercent)}%`;
    }
    return;
  }
  let index = 0;
  const text = String(message).toLowerCase();
  if (text.includes("transcript") || text.includes("analyz")) index = 1;
  if (text.includes("rank") || text.includes("select")) index = 2;
  if (text.includes("render") || text.includes("clipping") || text.includes("crop")) index = 3;
  if (text.includes("subtitle") || text.includes("qa")) index = 4;
  if (text.includes("review") || text.includes("saved clip")) index = 5;
  if (text.includes("upload")) index = 6;
  if (text.includes("analytics") || text.includes("measure")) index = 7;
  stages.forEach((stage, stageIndex) => stage.classList.toggle("active", stageIndex === index));
}

function setJobState(state, message) {
  const active = ["queued", "running"].includes(state);
  generateButton.classList.toggle("hidden", active);
  cancelButton.classList.toggle("hidden", !active);
  byId("jobStatusTitle").textContent = message || (active ? "Creating clips" : "Ready to create");
  const badge = byId("jobStatusBadge");
  badge.textContent = state === "running" ? "Running" : state === "queued" ? "Queued" : state || "Idle";
  badge.className = `status-badge ${active ? "uploading" : state === "failed" ? "failed" : "ready"}`;
  logViewer.classList.toggle("active", Boolean(activeJobId));
}

async function pollJob() {
  if (!activeJobId) return;
  try {
    const eventsResult = await apiRequest(
      `/api/jobs/${activeJobId}/events?after=${lastEventId}`,
      { headers: { Accept: "application/json" } },
    );
    (eventsResult.events || []).forEach((event) => {
      appendLogEntry(event);
      lastEventId = Math.max(lastEventId, event.id || 0);
    });
    localStorage.setItem("lastEventId", String(lastEventId));

    const result = await apiRequest(`/api/jobs/${activeJobId}`, {
      headers: { Accept: "application/json" },
    });
    const state = result.job.state;
    setJobState(state);
    if (["completed", "failed", "cancelled"].includes(state)) {
      if (state === "completed") showToast("Clip job completed.");
      if (state === "failed") showToast(result.job.errorMessage || "Clip job failed.", "error");
      if (state === "cancelled") showToast("Clip job cancelled.", "error");
      stopJobPolling();
      localStorage.removeItem("activeJobId");
      localStorage.removeItem("lastEventId");
      activeJobId = null;
      setJobState(state);
      loadClips();
    }
  } catch {
    setJobState("queued", "Waiting for backend");
  }
}

function startJobPolling(jobId, reset = true) {
  if (pollHandle) clearInterval(pollHandle);
  activeJobId = jobId;
  if (reset) {
    lastEventId = 0;
    logViewerBody.innerHTML = "";
  }
  localStorage.setItem("activeJobId", jobId);
  localStorage.setItem("lastEventId", String(lastEventId));
  setJobState("queued", "Job queued");
  pollJob();
  pollHandle = setInterval(pollJob, 1200);
}

function stopJobPolling() {
  if (pollHandle) clearInterval(pollHandle);
  pollHandle = null;
}

async function uploadSongs() {
  const files = [...byId("songFiles").files].filter((file) =>
    file.name.toLowerCase().endsWith(".mp3"),
  );
  if (!files.length) return;
  const form = new FormData();
  files.forEach((file) => form.append("songs", file));
  await apiRequest("/api/upload-songs", { method: "POST", body: form });
}

async function runPreflight(payload) {
  const panel = byId("preflightPanel");
  panel.classList.remove("hidden");
  byId("preflightChecks").innerHTML = '<div class="inline-empty">Running preflight checks...</div>';
  const result = await apiRequest("/api/preflight/youtube", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload),
  });
  const preflight = result.preflight || {};
  renderCheckList("preflightChecks", preflight.checks || []);
  if (!preflight.ready) {
    const blockers = (preflight.blockers || []).join(", ") || "preflight blockers";
    throw new Error(`Preflight blocked this run: ${blockers}`);
  }
  if ((preflight.warnings || []).length) {
    showToast(`Preflight passed with ${preflight.warnings.length} warning(s).`, "warning");
  } else {
    showToast("Preflight passed.");
  }
  return preflight;
}

async function createClips(event) {
  event.preventDefault();
  const youtubeUrl = byId("youtubeSourceUrl").value.trim();
  const contentProfile = byId("contentProfileSelect").value;
  if (!youtubeUrl) return;
  generateButton.disabled = true;
  try {
    if (byId("useMusicToggle").checked) await uploadSongs();
    const payload = {
      mode: "youtube_repurpose",
      youtubeUrl,
      contentProfile,
      clipCount: Number(byId("clipCount").value),
      clipDuration: Number(byId("clipDuration").value),
      candidatePoolSize: Number(byId("candidatePoolSize").value),
      renderCount: Number(byId("renderCount").value),
      durationMin: Number(byId("durationMin").value),
      durationMax: Number(byId("durationMax").value),
      faceFraming: byId("faceFramingToggle").checked,
      captions: byId("captionsToggle").checked,
      useOriginalAudio: byId("originalAudioToggle").checked,
      useMusic: byId("useMusicToggle").checked,
      madeForKids: contentProfile === "kids" || byId("madeForKidsToggle").checked,
      automateYoutubeUpload: contentProfile === "legacy" && byId("autoUploadToggle").checked,
    };
    await runPreflight(payload);
    const result = await apiRequest("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    });
    startJobPolling(result.jobId);
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    generateButton.disabled = false;
  }
}

function updateProfileControls() {
  const isKids = byId("contentProfileSelect").value === "kids";
  byId("legacyClipSettings").classList.toggle("hidden", isKids);
  byId("kidsClipSettings").classList.toggle("hidden", !isKids);
  byId("madeForKidsToggle").checked = isKids || byId("madeForKidsToggle").checked;
  byId("madeForKidsToggle").disabled = isKids;
  byId("autoUploadToggle").checked = isKids ? false : byId("autoUploadToggle").checked;
  byId("autoUploadToggle").disabled = isKids;
}

async function cancelJob() {
  if (!activeJobId) return;
  try {
    await apiRequest(`/api/jobs/${activeJobId}/cancel`, { method: "POST" });
    showToast("Cancellation requested.");
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function checkConnection() {
  try {
    await apiRequest("/api/models", { headers: { Accept: "application/json" } });
    byId("connectionDot").classList.add("online");
    byId("connectionText").textContent = "Backend connected";
  } catch {
    byId("connectionDot").classList.remove("online");
    byId("connectionText").textContent = "Backend unavailable";
  }
}

document.addEventListener("click", (event) => {
  const viewButton = event.target.closest("[data-view-target]");
  if (viewButton) switchView(viewButton.dataset.viewTarget);

  const recommendation = event.target.closest("[data-recommendation-id]");
  if (recommendation) {
    applyRecommendation(Number(recommendation.dataset.recommendationId));
    return;
  }

  const action = event.target.closest("[data-clip-action]");
  if (!action || action.disabled) return;
  const clipId = Number(action.dataset.clipId);
  const clip = clips.find((item) => item.id === clipId);
  if (action.dataset.clipAction === "preview") openClipModal(clipId);
  if (action.dataset.clipAction === "download") {
    const anchor = document.createElement("a");
    anchor.href = `${API_BASE}${clip.mediaUrl}`;
    anchor.download = "";
    anchor.click();
  }
  if (action.dataset.clipAction === "upload") uploadClip(clipId);
  if (action.dataset.clipAction === "reject") setReviewStatus(clipId, "rejected");
  if (action.dataset.clipAction === "restore") setReviewStatus(clipId, "review_pending");
  if (action.dataset.clipAction === "youtube") window.open(clip.youtubeUrl, "_blank", "noopener");
  if (action.dataset.clipAction === "delete") deleteClip(clipId);

});

clipSearch.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadClips, 300);
});
statusFilter.addEventListener("change", loadClips);
creatorFilter.addEventListener("change", loadClips);
byId("refreshClipsButton").addEventListener("click", loadClips);
byId("mobileNavToggle").addEventListener("click", () => sidebar.classList.toggle("open"));
byId("closeClipModal").addEventListener("click", closeClipModal);
clipPreviewModal.addEventListener("click", (event) => {
  if (event.target === clipPreviewModal) closeClipModal();
});
byId("clipEditForm").addEventListener("submit", saveClipEdits);
createForm.addEventListener("submit", createClips);
cancelButton.addEventListener("click", cancelJob);
byId("logClearBtn").addEventListener("click", () => {
  logViewerBody.innerHTML = "";
});
byId("useMusicToggle").addEventListener("change", (event) => {
  byId("musicFolderField").classList.toggle("hidden", !event.target.checked);
});
byId("contentProfileSelect").addEventListener("change", updateProfileControls);
byId("libraryCandidatesTab").addEventListener("click", () => {
  byId("libraryCandidatesTab").classList.add("active");
  byId("libraryCandidatesTab").setAttribute("aria-selected", "true");
  byId("libraryPerformanceTab").classList.remove("active");
  byId("libraryPerformanceTab").setAttribute("aria-selected", "false");
  byId("candidateLibraryPanel").classList.remove("hidden");
  byId("performancePanel").classList.add("hidden");
});
byId("libraryPerformanceTab").addEventListener("click", () => {
  byId("libraryPerformanceTab").classList.add("active");
  byId("libraryPerformanceTab").setAttribute("aria-selected", "true");
  byId("libraryCandidatesTab").classList.remove("active");
  byId("libraryCandidatesTab").setAttribute("aria-selected", "false");
  byId("candidateLibraryPanel").classList.add("hidden");
  byId("performancePanel").classList.remove("hidden");
  loadAnalytics();
});
byId("analyticsConnectButton").addEventListener("click", connectAnalytics);
byId("analyticsSyncButton").addEventListener("click", syncAnalytics);
window.addEventListener("hashchange", () => {
  const viewName = location.hash.slice(1);
  if (viewName in viewMeta) switchView(viewName);
});

document.addEventListener("DOMContentLoaded", () => {
  refreshIcons();
  updateProfileControls();
  if (analysisModeEnabled) {
    document.querySelectorAll('[data-view-target="create"]').forEach((button) => {
      button.classList.add("hidden");
    });
    generateButton.disabled = true;
  }
  switchView(location.hash.slice(1) in viewMeta ? location.hash.slice(1) : "dashboard");
  checkConnection();
  if (activeJobId) startJobPolling(activeJobId, false);
});
