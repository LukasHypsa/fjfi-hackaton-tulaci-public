/** Application shell controller, routing, SSE subscription, and shortcuts. */

import { Api } from "./api.js";
import { syncLeftSidebarToggles } from "./components.js";
import { renderDataView } from "./data_view.js";
import { Icons } from "./icons.js";
import {
  destroyInspectViewer,
  getInspectViewer,
  renderInspectView,
  selectInspectPlane,
} from "./inspect_view.js";
import { renderResultsView } from "./results_view.js";
import { createInitialState, escapeHtml, formatNumber } from "./state.js";

const STORAGE_KEY = "sct_viewer_paths_v1";
const PLANE_SHORTCUTS = { 1: "axial", 2: "coronal", 3: "sagittal" };
const state = createInitialState();
let unsubscribeSse = null;
let progressTick = null;

const shellEl = document.getElementById("app-shell");
const mainEl = document.getElementById("main-area");
const casesEl = document.getElementById("sidebar-cases");
const statusEl = document.getElementById("sidebar-status");
const csvBtnEl = document.getElementById("btn-sidebar-csv");
const pdfBtnEl = document.getElementById("btn-sidebar-pdf");
const quitBtnEl = document.getElementById("btn-quit");
const brandVerEl = document.getElementById("brand-version");

document.getElementById("icon-nav-data").innerHTML = Icons.folder;
document.getElementById("icon-nav-results").innerHTML = Icons.chart;
syncLeftSidebarToggles(state.leftSidebarOpen);

function savePaths() {
  try {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        pctDir: state.cohort.pctDir,
        sctDir: state.cohort.sctDir,
      })
    );
  } catch {
    // Ignore storage quota / privacy restrictions.
  }
}

function loadSavedPaths() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
  } catch {
    return null;
  }
}

function renderSidebar() {
  document.getElementById("nav-data")?.classList.toggle("active", state.view === "data");
  document.getElementById("nav-results")?.classList.toggle("active", state.view === "results");

  const doneCount = state.cases.filter((c) => c.state === "done").length;
  if (csvBtnEl) csvBtnEl.disabled = doneCount === 0;
  if (pdfBtnEl) pdfBtnEl.disabled = doneCount === 0;

  if (statusEl) {
    if (state.running) {
      statusEl.textContent = `Running: ${doneCount} of ${state.cases.length} done`;
    } else if (doneCount > 0) {
      statusEl.textContent = `${doneCount} case${doneCount === 1 ? "" : "s"} evaluated`;
    } else {
      statusEl.textContent = "Ready";
    }
  }

  if (!state.cases.length) {
    casesEl.innerHTML = `<div class="sidebar-empty">No cases run yet.</div>`;
    return;
  }

  casesEl.innerHTML = state.cases
    .map((c) => {
      const active = state.view === "inspect" && state.selectedCaseId === c.case_id ? "active" : "";
      let subHtml = "";
      if (c.state === "done") {
        const v = c.verdict;
        const mae = formatNumber(c.metrics?.mae_hu, 1);
        subHtml = `
          <span class="verdict level-${escapeHtml(v?.level || "unknown")}">
            <span class="verdict-sq sq-${escapeHtml(v?.level || "unknown")}"></span>
            ${escapeHtml(v?.label || "Done")}
          </span>
          <span class="tabular">\u00b7 ${mae} HU</span>`;
      } else if (c.state === "failed") {
        subHtml = `<span class="level-poor">Failed</span>`;
      } else if (c.state === "running") {
        const pct = Math.round(Math.max(0, Math.min(1, Number(c.fraction || 0))) * 100);
        subHtml = `<span class="tabular">${escapeHtml(c.stage)} \u00b7 ${pct} %</span>`;
      } else {
        subHtml = `<span>Queued</span>`;
      }

      return `
        <button type="button" class="case-row ${active}" data-case-id="${escapeHtml(c.case_id)}">
          <div class="case-row-title">${escapeHtml(c.label)}</div>
          <div class="case-row-sub">${subHtml}</div>
        </button>`;
    })
    .join("");

  casesEl.querySelectorAll("[data-case-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      actions.openCase(btn.getAttribute("data-case-id"));
    });
  });
}

function renderMain() {
  shellEl.classList.toggle("left-collapsed", !state.leftSidebarOpen);
  mainEl.classList.toggle("full-bleed", state.view === "inspect");

  if (state.view === "data") {
    destroyInspectViewer();
    renderDataView(mainEl, state, actions);
  } else if (state.view === "results") {
    destroyInspectViewer();
    renderResultsView(mainEl, state, actions);
  } else {
    renderInspectView(mainEl, state, actions, Api);
  }
}

function renderAll() {
  renderSidebar();
  renderMain();
}

function stopProgressTick() {
  if (progressTick) {
    clearInterval(progressTick);
    progressTick = null;
  }
}

function startProgressTick() {
  stopProgressTick();
  progressTick = setInterval(() => {
    if (state.running && state.view === "results") {
      renderResultsView(mainEl, state, actions);
    }
  }, 1000);
}

function upsertCase(update) {
  const idx = state.cases.findIndex((c) => c.case_id === update.case_id);
  if (idx >= 0) {
    state.cases[idx] = { ...state.cases[idx], ...update };
  } else {
    state.cases.push(update);
  }
}

function subscribeToRun(runId) {
  if (unsubscribeSse) {
    unsubscribeSse();
    unsubscribeSse = null;
  }
  unsubscribeSse = Api.subscribeRun(runId, {
    onProgress: (payload) => {
      upsertCase(payload);
      renderSidebar();
      if (state.view === "results") renderResultsView(mainEl, state, actions);
      if (state.view === "inspect" && state.selectedCaseId === payload.case_id && payload.state === "failed") {
        renderInspectView(mainEl, state, actions, Api);
      }
    },
    onCase: ({ summary }) => {
      upsertCase(summary);
      state.caseDetails.delete(summary.case_id);
      renderSidebar();
      if (state.view === "results") {
        renderResultsView(mainEl, state, actions);
      } else if (state.view === "inspect" && state.selectedCaseId === summary.case_id) {
        renderInspectView(mainEl, state, actions, Api);
      }
    },
    onFinished: () => {
      state.running = false;
      state.runId = null;
      stopProgressTick();
      renderSidebar();
      if (state.view === "results" || state.view === "data") {
        renderMain();
      }
    },
    onError: () => {
      state.running = false;
      stopProgressTick();
      renderSidebar();
    },
  });
}

const actions = {
  setInputMode(mode) {
    state.inputMode = mode === "pair" ? "pair" : "cohort";
    renderMain();
  },

  async pickAndAutofillRoot() {
    const initial = state.cohort.pctDir || state.info?.default_root || "";
    try {
      const { path } = await Api.pickFolder("Select dataset root folder", initial);
      if (!path) return;
      const res = await Api.autofillRoot(path);
      await actions.scanCohort(res.pct_dir, res.sct_dir);
    } catch (err) {
      state.cohort.error = err.message || String(err);
      renderMain();
    }
  },

  async pickCohortFolder(which) {
    const current = which === "pct" ? state.cohort.pctDir : state.cohort.sctDir;
    const title = which === "pct" ? "Select Planning CT (pCT) folder" : "Select Synthetic CT (sCT) folder";
    try {
      const { path } = await Api.pickFolder(title, current || state.info?.default_root || "");
      if (!path) return;
      if (which === "pct") state.cohort.pctDir = path;
      else state.cohort.sctDir = path;
      savePaths();
      if (state.cohort.pctDir && state.cohort.sctDir) {
        await actions.scanCohort(state.cohort.pctDir, state.cohort.sctDir);
      } else {
        renderMain();
      }
    } catch (err) {
      state.cohort.error = err.message || String(err);
      renderMain();
    }
  },

  async scanCohort(pctDir, sctDir) {
    state.cohort.pctDir = pctDir;
    state.cohort.sctDir = sctDir;
    state.cohort.error = null;
    state.cohort.scanning = true;
    savePaths();
    renderMain();
    try {
      const data = await Api.discoverCohort(pctDir, sctDir);
      state.cohort.pairs = data.pairs || [];
      state.cohort.checkedIds = new Set(state.cohort.pairs.map((p) => p.case_id));
      state.cohort.unmatchedPct = data.unmatched_pct || [];
      state.cohort.unmatchedSct = data.unmatched_sct || [];
      state.cohort.ambiguous = data.ambiguous || [];
    } catch (err) {
      state.cohort.pairs = [];
      state.cohort.checkedIds = new Set();
      state.cohort.unmatchedPct = [];
      state.cohort.unmatchedSct = [];
      state.cohort.ambiguous = [];
      state.cohort.error = err.message || String(err);
    } finally {
      state.cohort.scanning = false;
      renderMain();
    }
  },

  toggleCohortPair(caseId, checked) {
    if (checked) state.cohort.checkedIds.add(caseId);
    else state.cohort.checkedIds.delete(caseId);
    renderMain();
  },

  toggleAllCohortPairs(checked) {
    if (checked) {
      state.cohort.checkedIds = new Set(state.cohort.pairs.map((p) => p.case_id));
    } else {
      state.cohort.checkedIds = new Set();
    }
    renderMain();
  },

  async pickSingleFolder(which) {
    const sp = state.singlePair;
    const current = which === "pct" ? sp.pctDir : sp.sctDir;
    const title = which === "pct" ? "Select single pCT scan folder" : "Select single sCT scan folder";
    try {
      const { path } = await Api.pickFolder(title, current || state.info?.default_root || "");
      if (!path) return;
      if (which === "pct") sp.pctDir = path;
      else sp.sctDir = path;
      if (sp.pctDir && sp.sctDir) {
        await actions.verifySinglePair(sp.pctDir, sp.sctDir, sp.label);
      } else {
        renderMain();
      }
    } catch (err) {
      sp.error = err.message || String(err);
      renderMain();
    }
  },

  async verifySinglePair(pctDir, sctDir, label) {
    const sp = state.singlePair;
    sp.pctDir = pctDir;
    sp.sctDir = sctDir;
    sp.label = label;
    sp.error = null;
    sp.scanning = true;
    renderMain();
    try {
      const { pair } = await Api.discoverPair(pctDir, sctDir, label);
      sp.pair = pair;
    } catch (err) {
      sp.pair = null;
      sp.error = err.message || String(err);
    } finally {
      sp.scanning = false;
      renderMain();
    }
  },

  async startRun(pairs, force) {
    if (!pairs.length || state.running) return;
    state.lastRunPairs = pairs.map((p) => ({ ...p }));
    state.running = true;
    state.runStartedAt = Date.now();
    state.caseDetails.clear();
    state.cases = pairs.map((p) => ({
      case_id: p.case_id,
      label: p.label,
      state: "queued",
      stage: "Queued",
      fraction: 0,
      elapsed_s: 0,
    }));
    state.view = "results";
    renderAll();

    try {
      const { run_id } = await Api.startRun(pairs, force);
      state.runId = run_id;
      startProgressTick();
      subscribeToRun(run_id);
    } catch (err) {
      state.running = false;
      state.cohort.error = err.message || String(err);
      state.view = "data";
      renderAll();
    }
  },

  rerunCurrent() {
    if (state.lastRunPairs.length && !state.running) {
      actions.startRun(state.lastRunPairs, true);
    }
  },

  sortResults(col) {
    if (state.sortCol === col) {
      state.sortAsc = !state.sortAsc;
    } else {
      state.sortCol = col;
      state.sortAsc = true;
    }
    renderMain();
  },

  openCase(caseId) {
    state.selectedCaseId = caseId;
    state.view = "inspect";
    renderAll();
  },

  rerenderInspect() {
    renderInspectView(mainEl, state, actions, Api);
  },

  toggleLeftSidebar() {
    state.leftSidebarOpen = !state.leftSidebarOpen;
    shellEl.classList.toggle("left-collapsed", !state.leftSidebarOpen);
    syncLeftSidebarToggles(state.leftSidebarOpen);
    if (state.view === "inspect") {
      getInspectViewer()?.resize();
    }
  },

  downloadCsv() {
    window.location.href = Api.csvDownloadUrl();
  },

  async downloadPdf(triggerBtn = null) {
    const prevHtml = triggerBtn ? triggerBtn.innerHTML : null;
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "Generating PDF\u2026";
    }
    try {
      const res = await fetch(Api.pdfDownloadUrl());
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `PDF export failed (${res.status}).`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "sct_validation_summary.pdf";
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (err) {
      console.error("PDF export failed:", err);
      alert(err.message || "Could not generate PDF report.");
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        if (prevHtml !== null) triggerBtn.innerHTML = prevHtml;
      }
    }
  },

  downloadHeatmap(caseId) {
    window.location.href = Api.heatmapDownloadUrl(caseId);
  },
};

// Navigation & Footer Controls
document.querySelector("#left-sidebar [data-toggle-left-sidebar]")?.addEventListener(
  "click",
  () => actions.toggleLeftSidebar()
);

document.querySelectorAll("[data-nav]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.view = btn.getAttribute("data-nav");
    renderAll();
  });
});

csvBtnEl?.addEventListener("click", () => actions.downloadCsv());
pdfBtnEl?.addEventListener("click", (evt) => actions.downloadPdf(evt.currentTarget));

quitBtnEl?.addEventListener("click", async () => {
  quitBtnEl.disabled = true;
  try {
    await Api.shutdown();
  } catch {
    // Connection may close immediately on shutdown.
  }
  destroyInspectViewer();
  document.body.innerHTML = `
    <div class="page-wrap stopped-page">
      <section class="panel panel-body">
        <h1>sCT Validation stopped</h1>
        <p>Local server stopped. You can close this tab.</p>
      </section>
    </div>`;
});

// Keyboard shortcuts inside Inspect view
window.addEventListener("keydown", (evt) => {
  if (state.view !== "inspect") return;
  const tag = document.activeElement?.tagName;
  if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;

  const ctrl = getInspectViewer();
  if (!ctrl || state.viewer.layout !== "compare") return;

  if (evt.key === "ArrowUp") {
    evt.preventDefault();
    ctrl.stepSlice(state.viewer.plane, 1);
  } else if (evt.key === "ArrowDown") {
    evt.preventDefault();
    ctrl.stepSlice(state.viewer.plane, -1);
  } else if (Object.hasOwn(PLANE_SHORTCUTS, evt.key)) {
    // Same in-place switch as the plane buttons (no viewer rebuild or reload).
    selectInspectPlane(mainEl, state, PLANE_SHORTCUTS[evt.key]);
  }
});

async function bootstrap() {
  try {
    state.info = await Api.getInfo();
    if (brandVerEl && state.info?.pipeline_version) {
      brandVerEl.textContent = `Pipeline v${state.info.pipeline_version}`;
    }

    // Restore any active session cases (e.g., after a browser refresh)
    const session = await Api.listCases();
    if (session.cases?.length) {
      state.cases = session.cases;
      state.lastRunPairs = session.cases
        .filter((c) => c.pct_dir && c.sct_dir)
        .map((c) => ({
          case_id: c.case_id,
          label: c.label,
          pct_dir: c.pct_dir,
          sct_dir: c.sct_dir,
        }));
      state.running = Boolean(session.running);
      state.runId = session.run_id || null;
      if (state.running && state.runId) {
        state.runStartedAt = Date.now();
        state.view = "results";
        startProgressTick();
        subscribeToRun(state.runId);
      }
    }

    const saved = loadSavedPaths();
    const initialPct = saved?.pctDir || state.info?.default_pct_dir || "";
    const initialSct = saved?.sctDir || state.info?.default_sct_dir || "";
    if (initialPct && initialSct) {
      await actions.scanCohort(initialPct, initialSct);
    }
  } catch (err) {
    console.error("Bootstrap error:", err);
    state.bootError = `Could not load the app state from the local server: ${
      err.message || err
    }. Check that the sCT Validation window is still running, then reload this page.`;
  }
  renderAll();
}

bootstrap();
