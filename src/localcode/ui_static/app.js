/* LocalCode UI controller — external script for strict CSP (script-src 'self'). */

const state = {
  project: null,
  health: null,
  modules: [],
  selectedModuleId: null,
  draftModules: [],
  askHistory: [],
  logs: [],
  pendingGrantPath: null,
  pendingNewParent: null,
  validateTimer: null,
  pollTimer: null,
  errors: [],
};

function reportUiError(source, detail) {
  const panel = document.getElementById("ui-error-panel");
  const list = document.getElementById("ui-error-text");
  const msg = `[${source}] ${detail}`;
  state.errors.push(msg);
  if (state.errors.length > 8) state.errors.shift();
  if (panel && list) {
    list.textContent = state.errors.join(" | ");
    panel.classList.add("open");
  }
}

window.addEventListener("error", (ev) => {
  const loc = ev.filename ? ` (${ev.filename}:${ev.lineno || 0})` : "";
  reportUiError("JS Error", `${ev.message || "Unknown error"}${loc}`);
});

window.addEventListener("unhandledrejection", (ev) => {
  const reason = ev.reason && ev.reason.message ? ev.reason.message : String(ev.reason || "Unhandled rejection");
  reportUiError("Promise Rejection", reason);
});

function dismissWelcome() {
  const el = document.getElementById("welcome-card");
  if (el) el.classList.remove("open");
}

function setChatMode(mode) {
  const isPlan = mode === "plan";
  document.getElementById("chat-plan-pane").style.display = isPlan ? "flex" : "none";
  document.getElementById("chat-ask-pane").style.display = isPlan ? "none" : "flex";
  document.getElementById("mode-plan-btn").classList.toggle("primary", isPlan);
  document.getElementById("mode-ask-btn").classList.toggle("primary", !isPlan);
  if (!isPlan) refreshAskFileCheckboxes();
}

function getTauriInvoke() {
  if (window.__TAURI__ && window.__TAURI__.core && typeof window.__TAURI__.core.invoke === "function") {
    return window.__TAURI__.core.invoke;
  }
  if (window.__TAURI_INTERNALS__ && typeof window.__TAURI_INTERNALS__.invoke === "function") {
    return window.__TAURI_INTERNALS__.invoke;
  }
  return null;
}

async function api(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const invokeFn = getTauriInvoke();
  if (invokeFn) {
    let res;
    try {
      res = await invokeFn("backend_request", {
        method,
        path: url,
        body: opts.body || null,
      });
    } catch (err) {
      const msg = `${method} ${url} -> IPC error: ${String(err)}`;
      reportUiError("Backend IPC", msg);
      throw new Error(msg);
    }
    let data = {};
    try {
      data = res.body ? JSON.parse(res.body) : {};
    } catch (_e) {
      data = {};
    }
    if (res.status >= 400) {
      const msg = data.detail || `HTTP ${res.status}`;
      reportUiError(`HTTP ${res.status}`, `${method} ${url}: ${msg}`);
      throw new Error(msg);
    }
    return data;
  }

  let res;
  try {
    res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
  } catch (err) {
    const msg = `${method} ${url} -> Network error: ${err.message || err}`;
    reportUiError("Fetch", msg);
    throw new Error(msg);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data.detail || `HTTP ${res.status}`;
    reportUiError(`HTTP ${res.status}`, `${method} ${url}: ${msg}`);
    throw new Error(msg);
  }
  return data;
}

function switchTab(name) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === name);
  });
  document.querySelectorAll(".tab-pane").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${name}`);
  });
  if (name === "results" && (!state.project || !state.project.desktop_mode || state.project.granted)) loadResults();
  if (name === "run") pollJob();
}

async function loadProject() {
  const data = await api("/api/project");
  state.project = data;
  const isDesktop = Boolean(data.desktop_mode);
  const isGranted = Boolean(data.granted || !isDesktop);

  document.getElementById("browser-project-picker").style.display = isDesktop ? "none" : "flex";
  document.getElementById("btn-browse").style.display = isDesktop ? "none" : "inline-block";
  document.getElementById("desktop-project-picker").style.display = isDesktop ? "flex" : "none";
  document.getElementById("btn-revoke").style.display = isDesktop && isGranted ? "inline-block" : "none";
  document.getElementById("btn-sidebar-revoke").style.display = isDesktop && isGranted ? "inline-block" : "none";
  document.getElementById("desktop-grant-banner").classList.toggle("open", isDesktop && !isGranted);
  const initBanner = document.getElementById("desktop-init-banner");
  if (initBanner) initBanner.classList.toggle("open", isGranted && !data.initialized);
  const disBanner = document.getElementById("desktop-disabled-langs-banner");
  const disText = document.getElementById("desktop-disabled-langs-text");
  const disEntries = Object.entries(data.disabled_languages || {});
  if (disBanner && disText) {
    if (disEntries.length) {
      disText.textContent = "Disabled languages (missing tree-sitter): " + disEntries.map(([k, v]) => `${k} (${v})`).join(" | ");
      disBanner.classList.add("open");
    } else {
      disBanner.classList.remove("open");
    }
  }

  const desktopSandboxWarn = isDesktop && isGranted && data.sandbox !== "docker";
  document.getElementById("desktop-sandbox-banner").classList.toggle("open", desktopSandboxWarn);
  updateRunButtonsLock();

  if (isDesktop) {
    document.getElementById("desktop-granted-path").value = isGranted ? (data.project_root || "") : "";
  } else {
    document.getElementById("project-path-input").value = data.project_root || "";
  }

  document.getElementById("hdr-project").textContent = isGranted
    ? `project: ${data.project_root}`
    : "project: (no folder granted)";
  document.getElementById("hdr-branch").textContent = `branch: ${data.branch || "-"}`;
  const sbx = document.getElementById("hdr-sandbox");
  sbx.textContent = `sandbox: ${data.sandbox}`;
  sbx.className = "pill " + (data.sandbox === "docker" ? "pass" : "warn");
  const langPill = document.getElementById("hdr-language");
  if (langPill) {
    const langOpt = (data.language_options || []).find((o) => o.name === data.language);
    const isExp = Boolean(langOpt && langOpt.experimental);
    langPill.textContent = `lang: ${data.language || "python"}${isExp ? " (experimental)" : ""}`;
    langPill.className = "pill " + (isExp ? "warn" : "pass");
  }

  const warnEl = document.getElementById("run-sandbox-warning");
  if (data.run_blocked_reason) {
    warnEl.style.display = "block";
    warnEl.className = "alert err";
    warnEl.textContent = data.run_blocked_reason;
  } else if (data.sandbox === "none" && (data.non_throwaway || isDesktop)) {
    warnEl.style.display = "block";
    warnEl.className = "alert warn";
    warnEl.textContent = isDesktop
      ? "Docker sandbox is mandatory in desktop mode (sandbox: none is blocked)."
      : `WARNING: Running with sandbox: none on a non-throwaway project (${data.non_throwaway_reason}). Consider enabling sandbox: docker.`;
  } else {
    warnEl.style.display = "none";
  }
  updateRunButtonsLock();
  return data;
}

function updateRunButtonsLock() {
  const p = state.project;
  const h = state.health;
  const runOne = document.getElementById("btn-run-one");
  const runAll = document.getElementById("btn-run-all");
  if (!runOne || !runAll) return;
  const notReady = h ? !h.ready_for_run : false;
  const blocked = Boolean(
    (p && p.desktop_mode && (!p.granted || p.sandbox !== "docker" || !p.docker_ok || !p.docker_image_ok)) ||
    (p && p.desktop_mode && notReady)
  );
  runOne.disabled = blocked;
  runAll.disabled = blocked;
}

async function openNewProjectPrompt() {
  const dialogOpen = window.__TAURI__ && window.__TAURI__.dialog && window.__TAURI__.dialog.open;
  const invokeFn = getTauriInvoke();
  let parentPath = "";
  if (dialogOpen && invokeFn) {
    const picked = await dialogOpen({ directory: true, multiple: false, title: "Select Parent Folder for New Project" });
    if (!picked || typeof picked !== "string") return;
    try {
      parentPath = await invokeFn("validate_selected_folder", { path: picked });
    } catch (err) {
      reportUiError("Folder Validation", String(err));
      alert(String(err));
      return;
    }
  } else {
    parentPath = prompt("Enter allowed parent folder path (e.g. D:\\Projects):", document.getElementById("project-path-input").value || "") || "";
    if (!parentPath.trim()) return;
  }
  state.pendingNewParent = parentPath;
  document.getElementById("new-proj-parent").textContent = parentPath;
  document.getElementById("new-proj-name").value = "";
  document.getElementById("new-proj-err").style.display = "none";
  document.getElementById("new-project-modal").classList.add("open");
}

function closeNewProjectModal() {
  state.pendingNewParent = null;
  document.getElementById("new-project-modal").classList.remove("open");
}

async function confirmCreateNewProject() {
  const errEl = document.getElementById("new-proj-err");
  errEl.style.display = "none";
  const name = document.getElementById("new-proj-name").value.trim();
  try {
    await api("/api/project/new", {
      method: "POST",
      body: JSON.stringify({ parent_dir: state.pendingNewParent, name, confirmed: true }),
    });
    closeNewProjectModal();
    state.selectedModuleId = null;
    state.askHistory = [];
    await refreshAll();
  } catch (err) {
    errEl.style.display = "block";
    errEl.textContent = err.message;
  }
}

async function buildSandboxImage() {
  const btn = document.getElementById("btn-build-sandbox");
  btn.disabled = true;
  btn.textContent = "Building sandbox image...";
  try {
    await api("/api/sandbox/build", { method: "POST" });
    await refreshAll();
  } catch (err) {
    alert(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Build sandbox image";
  }
}

async function pickDesktopFolder() {
  const dialogOpen = window.__TAURI__ && window.__TAURI__.dialog && window.__TAURI__.dialog.open;
  const invokeFn = getTauriInvoke();
  if (!dialogOpen || !invokeFn) {
    alert("Native folder picker is only available inside the desktop window.");
    return;
  }
  const picked = await dialogOpen({ directory: true, multiple: false, title: "Select Project Folder" });
  if (!picked || typeof picked !== "string") return;

  document.getElementById("grant-modal-err").style.display = "none";
  try {
    const canonical = await invokeFn("validate_selected_folder", { path: picked });
    state.pendingGrantPath = canonical;
    document.getElementById("grant-modal-path").textContent = canonical;
    document.getElementById("grant-modal").classList.add("open");
  } catch (err) {
    reportUiError("Folder Validation", String(err));
    alert(String(err));
  }
}

function closeGrantModal() {
  state.pendingGrantPath = null;
  document.getElementById("grant-modal").classList.remove("open");
}

async function confirmGrantFolder() {
  if (!state.pendingGrantPath) return;
  const errBox = document.getElementById("grant-modal-err");
  errBox.style.display = "none";
  try {
    await api("/api/grant", {
      method: "POST",
      body: JSON.stringify({
        path: state.pendingGrantPath,
        confirmed: true,
        init_if_missing: false,
      }),
    });
    closeGrantModal();
    state.selectedModuleId = null;
    await refreshAll();
  } catch (err) {
    errBox.style.display = "block";
    errBox.textContent = err.message;
  }
}

async function revokeFolderGrant() {
  try {
    await api("/api/grant/revoke", { method: "POST" });
    state.modules = [];
    state.selectedModuleId = null;
    state.draftModules = [];
    state.askHistory = [];
    document.getElementById("ask-transcript").textContent = "(no questions asked yet)";
    document.getElementById("spec-id-input").value = "";
    document.getElementById("spec-editor-text").value = "";
    document.getElementById("spec-validation-status").className = "alert warn";
    document.getElementById("spec-validation-status").textContent = "Folder grant revoked. Pick a folder to continue.";
    document.getElementById("result-file-list").innerHTML = "";
    document.getElementById("result-file-content").textContent = "";
    document.getElementById("result-git-diff").textContent = "";
    document.getElementById("result-test-output").textContent = "";
    document.getElementById("result-activity").textContent = "(folder grant revoked)";
    renderSidebarModules();
    renderSpecCards();
    await refreshAll();
  } catch (err) {
    alert(err.message);
  }
}

async function selectProject(pathOverride) {
  const path = pathOverride || document.getElementById("project-path-input").value.trim();
  if (!path) return;
  try {
    await api("/api/project", {
      method: "POST",
      body: JSON.stringify({ path, init_if_missing: true }),
    });
    document.getElementById("browse-box").classList.remove("open");
    await refreshAll();
  } catch (err) {
    alert(err.message);
  }
}

async function toggleBrowser(dirPath = "") {
  const box = document.getElementById("browse-box");
  if (!dirPath && box.classList.contains("open")) {
    box.classList.remove("open");
    return;
  }
  const data = await api(`/api/project/browse?dir=${encodeURIComponent(dirPath || document.getElementById("project-path-input").value)}`);
  box.innerHTML = "";
  if (data.parent) {
    const up = document.createElement("button");
    up.className = "small";
    up.textContent = ".. (Parent)";
    up.addEventListener("click", () => toggleBrowser(data.parent));
    box.appendChild(up);
  }
  data.subdirs.forEach((d) => {
    const row = document.createElement("div");
    row.className = "row";
    const nav = document.createElement("button");
    nav.className = "small";
    nav.style.flex = "1";
    nav.style.textAlign = "left";
    nav.textContent = d.name;
    nav.addEventListener("click", () => toggleBrowser(d.path));
    const pick = document.createElement("button");
    pick.className = "small primary";
    pick.textContent = "Use";
    pick.addEventListener("click", () => selectProject(d.path));
    row.appendChild(nav);
    row.appendChild(pick);
    box.appendChild(row);
  });
  box.classList.add("open");
}

async function loadHealth(probe = false) {
  const data = await api(`/api/health?probe=${probe}`);
  state.health = data;
  const list = document.getElementById("health-list");
  list.innerHTML = "";
  let dockerStatus = "UNKNOWN";
  data.checks.forEach((c) => {
    const div = document.createElement("div");
    div.className = "health-row";
    const cls = c.status === "PASS" ? "pass" : (c.status === "WARNING" ? "warn" : "fail");
    const detailHtml = c.detail ? `<div class="muted" style="font-size:10px; margin-top:2px;">${escapeHtml(c.detail)}</div>` : "";
    const fixHtml = c.fix ? `<div class="muted" style="font-size:10px; margin-top:2px;">Fix: ${escapeHtml(c.fix)}</div>` : "";
    div.innerHTML = `<div style="flex:1;"><div>${escapeHtml(c.name)}</div>${detailHtml}${fixHtml}</div><span class="pill ${cls}">${c.status}</span>`;
    div.title = c.detail;
    list.appendChild(div);
    if (c.name === "Docker daemon") dockerStatus = c.status;
  });
  const readyBox = document.getElementById("ready-summary");
  if (readyBox) {
    if (data.ready_for_run) {
      readyBox.className = "alert ok";
      readyBox.textContent = "Ready to run (Ollama, model, Docker, and sandbox image all green).";
    } else {
      readyBox.className = "alert err";
      readyBox.textContent = (data.missing_requirements || []).join(" | ") || "Setup incomplete.";
    }
  }
  const gpuPill = document.getElementById("hdr-gpu");
  gpuPill.textContent = data.gpu_percent !== null ? `GPU: ${data.gpu_percent.toFixed(1)}%` : "GPU: idle";
  gpuPill.className = "pill " + (data.gpu_percent >= 70 ? "pass" : (data.gpu_percent !== null ? "warn" : ""));
  const docPill = document.getElementById("hdr-docker");
  docPill.textContent = `Docker: ${dockerStatus}`;
  docPill.className = "pill " + (dockerStatus === "PASS" ? "pass" : "fail");
  const ollamaBanner = document.getElementById("desktop-ollama-banner");
  if (ollamaBanner) ollamaBanner.classList.toggle("open", Boolean(data.ollama_exposed));
  if (state.project) {
    state.project.docker_ok = dockerStatus === "PASS";
    if (state.project.desktop_mode && state.project.granted) {
      if (state.project.sandbox !== "docker") {
        state.project.run_blocked_reason = "Docker sandbox is mandatory in desktop mode (set sandbox: docker in .agent/config.yaml).";
      } else if (!state.project.docker_ok) {
        state.project.run_blocked_reason = "Docker sandbox is mandatory in desktop mode, but Docker daemon is not running.";
      } else {
        state.project.run_blocked_reason = "";
      }
      const warnEl = document.getElementById("run-sandbox-warning");
      if (warnEl && state.project.run_blocked_reason) {
        warnEl.style.display = "block";
        warnEl.className = "alert err";
        warnEl.textContent = state.project.run_blocked_reason;
      }
    }
    updateRunButtonsLock();
  }
}

async function loadModules() {
  const data = await api("/api/modules");
  state.modules = data.modules || [];
  renderSidebarModules();
  renderSpecCards();
  if (!state.selectedModuleId && state.modules.length > 0) {
    selectModule(state.modules[0].module_id);
  } else if (state.selectedModuleId) {
    const match = state.modules.find((m) => m.module_id === state.selectedModuleId);
    if (match) {
      document.getElementById("spec-id-input").value = match.module_id;
      document.getElementById("spec-editor-text").value = match.markdown;
      validateCurrentSpec();
    }
  }
}

function renderSidebarModules() {
  const box = document.getElementById("sidebar-modules");
  box.innerHTML = "";
  if (!state.modules.length) {
    box.innerHTML = '<div class="muted">No specs in .agent/modules/ yet.</div>';
    return;
  }
  state.modules.forEach((m) => {
    const el = document.createElement("div");
    el.className = "mod-item" + (state.selectedModuleId === m.module_id ? " active" : "");
    el.addEventListener("click", () => selectModule(m.module_id));
    el.innerHTML = `
      <div class="mod-top">
        <strong>${escapeHtml(m.module_id)}</strong>
        <span class="badge ${m.status}">${m.status}</span>
      </div>
      <div class="muted" style="font-size:11px;">retries: ${m.retry_count}${m.depends_on.length ? " | deps: " + escapeHtml(m.depends_on.join(", ")) : ""}</div>
    `;
    box.appendChild(el);
  });
}

function renderSpecCards() {
  const grid = document.getElementById("spec-cards");
  grid.innerHTML = "";
  state.modules.forEach((m) => {
    const card = document.createElement("div");
    card.className = "mini-card" + (state.selectedModuleId === m.module_id ? " active" : "");
    card.addEventListener("click", () => selectModule(m.module_id));
    card.innerHTML = `<strong>${escapeHtml(m.module_id)}</strong> <span class="badge ${m.status}">${m.status}</span>`;
    grid.appendChild(card);
  });
}

function selectModule(moduleId) {
  state.selectedModuleId = moduleId;
  const m = state.modules.find((x) => x.module_id === moduleId);
  if (m) {
    document.getElementById("spec-id-input").value = m.module_id;
    document.getElementById("spec-editor-text").value = m.markdown;
    validateCurrentSpec();
  }
  renderSidebarModules();
  renderSpecCards();
}

function insertSpecTemplate() {
  if (state.project && state.project.spec_template) {
    document.getElementById("spec-editor-text").value = state.project.spec_template;
    validateCurrentSpec();
  }
}

function newBlankSpec() {
  const nextNum = String(state.modules.length + 1).padStart(2, "0");
  state.selectedModuleId = `${nextNum}_new_module`;
  document.getElementById("spec-id-input").value = state.selectedModuleId;
  insertSpecTemplate();
  renderSidebarModules();
  renderSpecCards();
  switchTab("spec");
}

function scheduleValidateSpec() {
  clearTimeout(state.validateTimer);
  state.validateTimer = setTimeout(validateCurrentSpec, 250);
}

async function validateCurrentSpec() {
  const moduleId = document.getElementById("spec-id-input").value.trim() || "draft";
  const markdown = document.getElementById("spec-editor-text").value;
  const box = document.getElementById("spec-validation-status");
  try {
    const res = await api("/api/specs/validate", {
      method: "POST",
      body: JSON.stringify({ module_id: moduleId, markdown }),
    });
    if (res.valid) {
      box.className = "alert ok";
      box.textContent = `Valid spec (${res.parsed.files.length} files, ${res.parsed.examples.length} examples).`;
    } else {
      box.className = "alert err";
      box.innerHTML = res.errors.map((e) => `<div>• ${escapeHtml(e)}</div>`).join("");
    }
  } catch (err) {
    box.className = "alert err";
    box.textContent = err.message;
  }
}

async function saveCurrentSpec() {
  const moduleId = document.getElementById("spec-id-input").value.trim();
  const markdown = document.getElementById("spec-editor-text").value;
  try {
    await api("/api/specs", {
      method: "POST",
      body: JSON.stringify({ module_id: moduleId, markdown }),
    });
    state.selectedModuleId = moduleId;
    await loadModules();
  } catch (err) {
    alert(err.message);
  }
}

async function deleteCurrentSpec() {
  const moduleId = document.getElementById("spec-id-input").value.trim();
  if (!moduleId || !confirm(`Delete spec ${moduleId}.md?`)) return;
  try {
    await api(`/api/specs/${encodeURIComponent(moduleId)}`, { method: "DELETE" });
    state.selectedModuleId = null;
    await loadModules();
  } catch (err) {
    alert(err.message);
  }
}

async function draftPlan() {
  const feature = document.getElementById("plan-feature-input").value.trim();
  if (!feature) return;
  const btn = document.getElementById("btn-draft-plan");
  const status = document.getElementById("plan-status");
  btn.disabled = true;
  status.innerHTML = '<div class="alert warn">Planning with local model (temperature 0)...</div>';
  try {
    const res = await api("/api/plan", {
      method: "POST",
      body: JSON.stringify({
        feature,
        yes_dirty: document.getElementById("plan-yes-dirty").checked,
      }),
    });
    state.draftModules = res.modules || [];
    status.innerHTML = `<div class="alert ok">Drafted ${state.draftModules.length} module(s). Review examples &amp; criteria before saving.</div>`;
    renderPlanCards();
  } catch (err) {
    status.innerHTML = `<div class="alert err">${escapeHtml(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

function syncDraftCard(idx) {
  const card = document.querySelector(`[data-draft-idx="${idx}"]`);
  if (!card) return;
  const mod = state.draftModules[idx];
  mod.id = card.querySelector(".d-id").value.trim();
  mod.name = card.querySelector(".d-name").value.trim();
  mod.goal = card.querySelector(".d-goal").value.trim();
  mod.files = card.querySelector(".d-files").value
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
    .map((l) => {
      const i = l.indexOf(":");
      return i > 0 ? { action: l.slice(0, i).trim(), path: l.slice(i + 1).trim() } : { action: "create", path: l };
    });
  mod.allowed_imports = card.querySelector(".d-imports").value.split(/[\r\n,]+/).map((s) => s.trim()).filter(Boolean);
  mod.interfaces = card.querySelector(".d-ifaces").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  mod.depends_on = card.querySelector(".d-deps").value.split(/[\r\n,]+/).map((s) => s.trim()).filter(Boolean);
  mod.acceptance_criteria = card.querySelector(".d-criteria").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  mod.examples = card.querySelector(".d-examples").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
}

function syncAllDrafts() {
  state.draftModules.forEach((_, idx) => syncDraftCard(idx));
}

function moveDraftCard(idx, delta) {
  syncAllDrafts();
  const target = idx + delta;
  if (target < 0 || target >= state.draftModules.length) return;
  const [item] = state.draftModules.splice(idx, 1);
  state.draftModules.splice(target, 0, item);
  renderPlanCards();
}

function deleteDraftCard(idx) {
  syncAllDrafts();
  state.draftModules.splice(idx, 1);
  renderPlanCards();
}

function renderPlanCards() {
  const container = document.getElementById("plan-cards");
  container.innerHTML = "";
  state.draftModules.forEach((mod, idx) => {
    const div = document.createElement("div");
    div.className = "card";
    div.dataset.draftIdx = idx;
    const filesTxt = (mod.files || []).map((f) => `${f.action}: ${f.path}`).join("\n");
    const depWarnList = mod.dependency_warnings || [];
    const depWarnHtml = depWarnList.length
      ? `<div class="alert warn" style="border-color:#d29922;"><strong>Missing Depends on warning:</strong> ${depWarnList.map((w) => escapeHtml(w)).join(" ")}</div>`
      : "";
    div.innerHTML = `
      <div class="alert warn"><strong>AI-drafted spec with UNVERIFIED examples. Review and fix the examples and acceptance criteria before running.</strong></div>
      ${depWarnHtml}
      <div class="row">
        <input class="d-id" value="${escapeAttr(mod.id)}" placeholder="Module ID" />
        <input class="d-name" value="${escapeAttr(mod.name)}" placeholder="Title" />
        <button class="small btn-draft-up" data-idx="${idx}">Up</button>
        <button class="small btn-draft-down" data-idx="${idx}">Down</button>
        <button class="small danger btn-draft-del" data-idx="${idx}">Delete</button>
      </div>
      <input class="d-goal" value="${escapeAttr(mod.goal)}" placeholder="Goal" />
      <div class="split">
        <div>
          <div class="muted">Files (action: path)</div>
          <textarea class="code d-files" rows="3">${escapeHtml(filesTxt)}</textarea>
          <div class="muted" style="margin-top:6px;">Allowed Imports</div>
          <input class="d-imports" value="${escapeAttr((mod.allowed_imports || []).join(", "))}" />
          <div class="muted" style="margin-top:6px;">Depends On</div>
          <input class="d-deps" value="${escapeAttr((mod.depends_on || []).join(", "))}" />
        </div>
        <div>
          <div class="muted">Interfaces</div>
          <textarea class="code d-ifaces" rows="2">${escapeHtml((mod.interfaces || []).join("\n"))}</textarea>
          <div class="muted" style="margin-top:6px;">Acceptance Criteria</div>
          <textarea class="code d-criteria" rows="3">${escapeHtml((mod.acceptance_criteria || []).join("\n"))}</textarea>
          <div class="muted" style="margin-top:6px;">Examples (3 to 5)</div>
          <textarea class="code d-examples" rows="3">${escapeHtml((mod.examples || []).join("\n"))}</textarea>
        </div>
      </div>
    `;
    div.querySelector(".btn-draft-up").addEventListener("click", () => moveDraftCard(idx, -1));
    div.querySelector(".btn-draft-down").addEventListener("click", () => moveDraftCard(idx, 1));
    div.querySelector(".btn-draft-del").addEventListener("click", () => deleteDraftCard(idx));
    container.appendChild(div);
  });
}

async function validatePlanDraft() {
  syncAllDrafts();
  const box = document.getElementById("plan-status");
  try {
    const res = await api("/api/plan/validate", {
      method: "POST",
      body: JSON.stringify({ modules: state.draftModules }),
    });
    const depWarns = res.dependency_warnings || {};
    state.draftModules.forEach((m) => {
      m.dependency_warnings = depWarns[m.id] || [];
    });
    renderPlanCards();
    const warnEntries = Object.entries(depWarns);
    if (res.valid && warnEntries.length === 0) {
      box.innerHTML = '<div class="alert ok">Plan passed deterministic validation.</div>';
    } else if (res.valid && warnEntries.length > 0) {
      const msgs = warnEntries.map(([id, ws]) => `<div>• <strong>${escapeHtml(id)}</strong>: ${ws.map((w) => escapeHtml(w)).join("; ")}</div>`).join("");
      box.innerHTML = `<div class="alert warn"><strong>Dependency warnings:</strong>${msgs}</div>`;
    } else {
      box.innerHTML = '<div class="alert err">' + res.errors.map((e) => `<div>• ${escapeHtml(e)}</div>`).join("") + '</div>';
    }
  } catch (err) {
    box.innerHTML = `<div class="alert err">${escapeHtml(err.message)}</div>`;
  }
}

async function approvePlanDraft() {
  syncAllDrafts();
  const box = document.getElementById("plan-status");
  try {
    const val = await api("/api/plan/validate", {
      method: "POST",
      body: JSON.stringify({ modules: state.draftModules }),
    });
    const depWarns = val.dependency_warnings || {};
    state.draftModules.forEach((m) => {
      m.dependency_warnings = depWarns[m.id] || [];
    });
    renderPlanCards();
    let confirmDep = false;
    const warnEntries = Object.entries(depWarns);
    if (val.valid && warnEntries.length > 0) {
      const summary = warnEntries.map(([id, ws]) => `${id}: ${ws.join("; ")}`).join("\n");
      if (!confirm(`Dependency warning(s):\n${summary}\n\nFix 'Depends On' or click OK to approve anyway.`)) {
        box.innerHTML = `<div class="alert warn">Approval blocked: ${escapeHtml(summary)}</div>`;
        return;
      }
      confirmDep = true;
    }
    const res = await api("/api/plan/approve", {
      method: "POST",
      body: JSON.stringify({ modules: state.draftModules, confirm_dependency_warnings: confirmDep }),
    });
    box.innerHTML = `<div class="alert ok">Wrote ${res.written.join(", ")}. Opening Spec Editor for final review before running.</div>`;
    await loadModules();
    if (state.draftModules.length > 0) {
      selectModule(state.draftModules[0].id);
    }
    switchTab("spec");
  } catch (err) {
    box.innerHTML = `<div class="alert err">${escapeHtml(err.message)}</div>`;
  }
}

async function startRun(runAll) {
  const url = runAll ? "/api/run/all" : "/api/run";
  const body = {
    module_id: runAll ? null : state.selectedModuleId,
    yes_dirty: document.getElementById("run-yes-dirty").checked,
    confirm_writes: document.getElementById("run-confirm-writes").checked,
  };
  try {
    await api(url, { method: "POST", body: JSON.stringify(body) });
    startJobPolling();
  } catch (err) {
    alert(err.message);
  }
}

async function stopRun() {
  await api("/api/run/stop", { method: "POST" });
  await pollJob();
}

async function undoLastRun() {
  const mod = state.selectedModuleId;
  if (!mod) return alert("Select a module first.");
  try {
    const preview = await api("/api/run/undo", {
      method: "POST",
      body: JSON.stringify({ module_id: mod, confirm: false }),
    });
    if (!confirm(`Undo last run for '${mod}' on ${preview.branch} back to snapshot ${preview.target_commit.slice(0, 7)}?`)) {
      return;
    }
    await api("/api/run/undo", {
      method: "POST",
      body: JSON.stringify({ module_id: mod, confirm: true }),
    });
    await refreshAll();
  } catch (err) {
    alert(err.message);
  }
}

async function resetSelectedModule() {
  const mod = state.selectedModuleId;
  if (!mod) return alert("Select a module first.");
  try {
    const preview = await api("/api/reset", {
      method: "POST",
      body: JSON.stringify({ module_id: mod, confirm: false }),
    });
    const dirtyNote = preview.dirty_paths.length ? `\nWill discard:\n${preview.dirty_paths.join("\n")}` : "";
    if (!confirm(`Reset '${mod}' on ${preview.branch} to ${preview.target_commit.slice(0, 7)}?${dirtyNote}`)) {
      return;
    }
    await api("/api/reset", {
      method: "POST",
      body: JSON.stringify({ module_id: mod, confirm: true }),
    });
    await refreshAll();
  } catch (err) {
    alert(err.message);
  }
}

function startJobPolling() {
  clearInterval(state.pollTimer);
  pollJob();
  state.pollTimer = setInterval(pollJob, 1200);
}

async function pollJob() {
  const job = await api("/api/job");
  const summary = document.getElementById("job-summary");
  summary.textContent = `Job ${job.job_id || "-"} | status: ${job.status} | module: ${job.current_module || "-"} | run: ${job.run_name || "-"}`;

  const bar = document.getElementById("steps-bar");
  const activeSteps = new Set((job.steps || []).map((s) => s.step));
  bar.innerHTML = ["coder", "tester", "tests", "fixer", "reviewer"].map((s) => {
    return `<span class="step-chip ${activeSteps.has(s) ? "active" : ""}">${s}</span>`;
  }).join("");

  const lines = [
    ...(job.events || []),
    "",
    ...(job.steps || []).map((s) => `[${s.module_id}] ${s.step}: ${s.file}`),
  ];
  if (job.error) lines.push("", `ERROR: ${job.error}`);
  document.getElementById("job-events").textContent = lines.join("\n") || "Idle.";

  if (!job.running && state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
    await loadModules();
    await loadProject();
  }
}

async function loadResults(fileOverride = null) {
  const q = fileOverride ? `?file=${encodeURIComponent(fileOverride)}` : "";
  const data = await api(`/api/results${q}`);
  const list = document.getElementById("result-file-list");
  list.innerHTML = "";
  (data.files || []).forEach((f) => {
    const el = document.createElement("div");
    el.className = "mod-item" + (data.selected_file === f ? " active" : "");
    el.textContent = f;
    el.addEventListener("click", () => loadResults(f));
    list.appendChild(el);
  });
  document.getElementById("result-file-name").textContent = data.selected_file || "-";
  document.getElementById("result-file-content").textContent = data.selected_content || "(no files generated yet)";
  document.getElementById("result-git-diff").textContent = data.git_diff || (data.git_dirty.length ? data.git_dirty.join("\n") : "(clean working tree)");
  document.getElementById("result-test-output").textContent = data.latest_test_output || "(no test runs logged yet)";

  state.logs = data.logs || [];
  const sel = document.getElementById("result-log-select");
  sel.innerHTML = state.logs.map((l, idx) => `<option value="${idx}">${escapeHtml(l.module_id)} / ${escapeHtml(l.step_file)}</option>`).join("");
  showSelectedLog();

  const activityEl = document.getElementById("result-activity");
  if (activityEl) {
    const evs = data.audit_events || [];
    activityEl.textContent = evs.length
      ? evs.slice().reverse().map((e) => JSON.stringify(e)).join("\n")
      : "(no activity logged yet)";
  }
  const lm = state.project && state.project.last_merge;
  const undoMergeBtn = document.getElementById("btn-undo-merge");
  if (undoMergeBtn) undoMergeBtn.style.display = lm && lm.safety_tag ? "inline-block" : "none";
}

function showSelectedLog() {
  const sel = document.getElementById("result-log-select");
  const idx = parseInt(sel.value || "0", 10);
  const entry = state.logs[idx];
  document.getElementById("result-log-content").textContent = entry ? entry.content : "(no logs yet)";
}

function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function escapeAttr(s) {
  return escapeHtml(s).replace(/"/g, "&quot;");
}

async function refreshAskFileCheckboxes() {
  const box = document.getElementById("ask-file-checks");
  if (!box) return;
  try {
    const data = await api("/api/results");
    const files = data.files || [];
    box.innerHTML = files.length
      ? files.map((f) => `<label class="mini-card row" style="gap:4px;"><input type="checkbox" class="ask-file-cb" value="${escapeAttr(f)}" style="width:auto;" /><span>${escapeHtml(f)}</span></label>`).join("")
      : '<span class="muted">No source/test files yet.</span>';
  } catch (_e) {
    box.innerHTML = '<span class="muted">Open a project first.</span>';
  }
}

function clearAskHistory() {
  state.askHistory = [];
  document.getElementById("ask-transcript").textContent = "(no questions asked yet)";
}

async function sendAskQuestion() {
  const input = document.getElementById("ask-question-input");
  const q = input.value.trim();
  if (!q) return;
  const files = Array.from(document.querySelectorAll(".ask-file-cb:checked")).map((el) => el.value);
  const btn = document.getElementById("btn-ask-send");
  btn.disabled = true;
  try {
    const res = await api("/api/chat/ask", {
      method: "POST",
      body: JSON.stringify({ question: q, files, history: state.askHistory }),
    });
    state.askHistory.push({ role: "user", content: q });
    state.askHistory.push({ role: "assistant", content: res.answer });
    input.value = "";
    document.getElementById("ask-transcript").textContent = state.askHistory
      .map((t) => `[${t.role.toUpperCase()}]\n${t.content}`)
      .join("\n\n---\n\n");
  } catch (err) {
    alert(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function openAcceptMergeModal() {
  document.getElementById("merge-modal-err").style.display = "none";
  try {
    const prev = await api("/api/merge/preview");
    document.getElementById("merge-preview-meta").textContent =
      `Merge local ${prev.agent_branch} -> ${prev.base_branch} (${(prev.commits || []).length} commit(s))`;
    document.getElementById("merge-preview-diff").textContent = prev.diff || "(no diff)";
    document.getElementById("merge-modal").classList.add("open");
  } catch (err) {
    alert(err.message);
  }
}

function closeMergeModal() {
  document.getElementById("merge-modal").classList.remove("open");
}

async function confirmAcceptMerge() {
  const errEl = document.getElementById("merge-modal-err");
  errEl.style.display = "none";
  try {
    const res = await api("/api/merge", {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    });
    closeMergeModal();
    const note = document.getElementById("merge-result-note");
    note.style.display = "block";
    note.textContent = `Merged locally into ${res.base_branch} (safety tag: ${res.safety_tag}). Undo: ${res.undo_command}`;
    await refreshAll();
    await loadResults();
  } catch (err) {
    errEl.style.display = "block";
    errEl.textContent = err.message;
  }
}

async function undoAcceptedMerge() {
  const lm = state.project && state.project.last_merge;
  const tag = lm && lm.safety_tag;
  if (!tag) return alert("No accepted merge safety tag recorded.");
  if (!confirm(`Undo merge on ${lm.base_branch} back to safety tag ${tag}?`)) return;
  try {
    await api("/api/merge/undo", {
      method: "POST",
      body: JSON.stringify({ safety_tag: tag, base_branch: lm.base_branch, confirm: true }),
    });
    document.getElementById("merge-result-note").style.display = "none";
    await refreshAll();
    await loadResults();
  } catch (err) {
    alert(err.message);
  }
}

async function refreshAll() {
  const proj = await loadProject();
  if (!proj.desktop_mode || proj.granted) {
    await loadModules();
  } else {
    state.modules = [];
    renderSidebarModules();
    renderSpecCards();
  }
  await loadHealth(false);
}

function bindListeners() {
  const onClick = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", fn);
  };

  onClick("btn-dismiss-error", () => {
    state.errors = [];
    const panel = document.getElementById("ui-error-panel");
    if (panel) panel.classList.remove("open");
  });
  onClick("btn-revoke", revokeFolderGrant);
  onClick("btn-refresh", () => refreshAll());
  onClick("btn-dismiss-welcome", dismissWelcome);
  onClick("btn-pick-folder", pickDesktopFolder);
  onClick("btn-grant-cancel", closeGrantModal);
  onClick("btn-grant-confirm", confirmGrantFolder);
  onClick("btn-init-project", async () => {
    const chk = document.getElementById("chk-init-git");
    try {
      await api("/api/project/init", {
        method: "POST",
        body: JSON.stringify({ confirmed: true, init_git: Boolean(chk && chk.checked) }),
      });
      await refreshAll();
    } catch (err) {
      alert(err.message);
    }
  });
  onClick("btn-new-proj-cancel", closeNewProjectModal);
  onClick("btn-new-proj-confirm", confirmCreateNewProject);
  onClick("btn-merge-cancel", closeMergeModal);
  onClick("btn-merge-confirm", confirmAcceptMerge);
  onClick("btn-browse", () => toggleBrowser());
  onClick("btn-open-project", () => selectProject());
  onClick("btn-new-project", openNewProjectPrompt);
  onClick("btn-desktop-open", pickDesktopFolder);
  onClick("btn-desktop-new", openNewProjectPrompt);
  onClick("btn-sidebar-revoke", revokeFolderGrant);
  onClick("btn-sidebar-new-spec", newBlankSpec);
  onClick("btn-live-probe", () => loadHealth(true));
  onClick("btn-build-sandbox", buildSandboxImage);
  onClick("btn-load-template", insertSpecTemplate);
  onClick("btn-spec-new-module", newBlankSpec);
  onClick("btn-spec-save", saveCurrentSpec);
  onClick("btn-spec-delete", deleteCurrentSpec);
  onClick("btn-spec-check", validateCurrentSpec);
  onClick("mode-plan-btn", () => setChatMode("plan"));
  onClick("mode-ask-btn", () => setChatMode("ask"));
  onClick("btn-draft-plan", draftPlan);
  onClick("btn-validate-plan", validatePlanDraft);
  onClick("btn-approve-plan", approvePlanDraft);
  onClick("btn-ask-clear", clearAskHistory);
  onClick("btn-ask-send", sendAskQuestion);
  onClick("btn-run-one", () => startRun(false));
  onClick("btn-run-all", () => startRun(true));
  onClick("btn-stop", stopRun);
  onClick("btn-undo-run", undoLastRun);
  onClick("btn-reset-mod", resetSelectedModule);
  onClick("btn-results-reload", () => loadResults());
  onClick("btn-accept-merge", openAcceptMergeModal);
  onClick("btn-undo-merge", undoAcceptedMerge);

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  const specEditor = document.getElementById("spec-editor-text");
  if (specEditor) specEditor.addEventListener("input", scheduleValidateSpec);

  const logSelect = document.getElementById("result-log-select");
  if (logSelect) logSelect.addEventListener("change", showSelectedLog);
}

document.addEventListener("DOMContentLoaded", () => {
  bindListeners();
  refreshAll().catch((err) => reportUiError("Startup", err.message || String(err)));
});
