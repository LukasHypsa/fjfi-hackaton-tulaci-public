/** Patient NiiVue inspection view: Compare (3-pane) & polished 3D Quad + collapsible info panel. */

import {
  bindLeftSidebarToggle,
  renderLeftSidebarToggle,
  renderVerdictBadge,
} from "./components.js";
import { Icons } from "./icons.js";
import { NiiVueController, drawColorbar } from "./niivue_ctrl.js";
import { WINDOW_PRESETS, escapeHtml, formatNumber, thresholdClass } from "./state.js";

const ZOOM_STEPS = [1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0];
const ZOOM_MIN = 1.01;
const ZOOM_MAX = 5.99;

let activeCtrl = null;
let loadedCaseId = null;
// Bumped whenever the viewer is torn down, so an older async load that is still
// downloading or decoding can tell it is stale and stop.
let loadGeneration = 0;

/** Tear down the NiiVue viewer and cancel any volume load still in flight. */
export function destroyInspectViewer() {
  loadGeneration += 1;
  if (activeCtrl) {
    activeCtrl.destroy();
    activeCtrl = null;
  }
  loadedCaseId = null;
}

/**
 * The active NiiVue controller, or null when the Inspect view shows no case.
 * @returns {NiiVueController | null}
 */
export function getInspectViewer() {
  return activeCtrl;
}

/**
 * Switch the Compare layout to another slice orientation without rebuilding
 * the viewer, as the Axial / Coronal / Sagittal buttons do.
 * @param {ParentNode} container The Inspect view root element.
 * @param {object} state Application state from state.js.
 * @param {"axial" | "coronal" | "sagittal"} plane
 */
export function selectInspectPlane(container, state, plane) {
  state.viewer.plane = plane;
  container.querySelectorAll("[data-plane]").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-plane") === plane);
  });
  activeCtrl?.applyPlane(plane);
}

// ---------------------------------------------------------------------------
// Templates
// ---------------------------------------------------------------------------

function renderSidebarContent(detail, summary) {
  const m = detail?.metrics || summary.metrics;
  if (!m) return `<div class="sidebar-empty">Metrics unavailable.</div>`;

  const row = (label, value, unit, cls = "") => `
    <div class="metric-row">
      <span class="metric-name">${escapeHtml(label)}</span>
      <span class="metric-val ${cls}">${escapeHtml(value)}${unit ? ` ${escapeHtml(unit)}` : ""}</span>
    </div>`;

  const tx = m.translation_mm || [0, 0, 0];
  const rx = m.rotation_deg || [0, 0, 0];
  const tissues = detail?.tissue_breakdown || summary.tissue_breakdown || [];

  const tissueRows = tissues
    .map(
      (t) => `
      <tr>
        <td title="${escapeHtml(t.range_label)}">${escapeHtml(t.label)}</td>
        <td class="num">${formatNumber(t.mae_hu, 1)}</td>
        <td class="num">${formatNumber(t.mean_error_hu, 1, true)}</td>
      </tr>`
    )
    .join("");

  const tissueHtml = tissues.length
    ? `
      <div>
        <h3 class="metric-section-title">By tissue type (HU)</h3>
        <table class="tissue-mini-table">
          <thead>
            <tr>
              <th>Region</th>
              <th class="num">MAE</th>
              <th class="num">Bias</th>
            </tr>
          </thead>
          <tbody>${tissueRows}</tbody>
        </table>
      </div>`
    : "";

  const timings = detail?.timings_s
    ? Object.entries(detail.timings_s)
        .map(([k, v]) => `${k}: ${Number(v).toFixed(2)} s`)
        .join(", ")
    : "";

  const detailsHtml = detail
    ? `
      <details class="details-box">
        <summary>Technical details</summary>
        <dl class="details-dl">
          <dt>ROI volume</dt>
          <dd class="tabular">${formatNumber(m.roi_volume_pct, 1)} % of full pCT (${(detail.roi_dims || []).join(" × ")} voxels)</dd>
          <dt>Voxel spacing</dt>
          <dd class="tabular">${(detail.roi_spacing_mm || []).join(" × ")} mm</dd>
          <dt>Shift vector (mm)</dt>
          <dd class="tabular">(${tx.map((v) => formatNumber(v, 2, true)).join(", ")})</dd>
          <dt>Rotation (deg)</dt>
          <dd class="tabular">(${rx.map((v) => formatNumber(v, 2, true)).join(", ")})</dd>
          <dt>Registration iterations</dt>
          <dd class="tabular">${m.iterations}</dd>
          ${timings ? `<dt>Stage timings</dt><dd class="tabular">${escapeHtml(timings)}</dd>` : ""}
          <dt>pCT folder</dt>
          <dd class="mono">${escapeHtml(detail.sources?.pct_dir || "")}</dd>
          <dt>sCT folder</dt>
          <dd class="mono">${escapeHtml(detail.sources?.sct_dir || "")}</dd>
        </dl>
      </details>`
    : "";

  const hasRegAccuracy = m.mda_mm !== undefined || m.dsc !== undefined;

  const regAccuracyHtml = hasRegAccuracy
    ? `
      <div class="metric-section-divided">
        <h3 class="metric-section-title">Alignment accuracy</h3>
        ${row("MDA (bone)", formatNumber(m.mda_mm, 2), "mm", thresholdClass("mda_mm", m.mda_mm))}
        ${row("DSC (bone)", formatNumber(m.dsc, 3), "", thresholdClass("dsc", m.dsc))}
        ${row("Applied shift", formatNumber(m.translation_norm_mm, 2), "mm")}
        ${row("Applied rotation", formatNumber(m.rotation_max_deg, 2), "°")}
      </div>`
    : `
      <div>
        <h3 class="metric-section-title">Rigid registration</h3>
        ${row("Applied shift", formatNumber(m.translation_norm_mm, 2), "mm")}
        ${row("Applied rotation", formatNumber(m.rotation_max_deg, 2), "°")}
      </div>`;

  return `
    <div>
      <h3 class="metric-section-title">HU error (inside body)</h3>
      ${row("Mean absolute error", formatNumber(m.mae_hu, 1), "HU", thresholdClass("mae_hu", m.mae_hu))}
      ${row("Mean error (bias)", formatNumber(m.mean_error_hu, 1, true), "HU", thresholdClass("mean_error_hu", m.mean_error_hu))}
      ${row("Standard deviation", formatNumber(m.std_hu, 1), "HU")}
      ${row("RMSE", formatNumber(m.rmse_hu, 1), "HU")}
      ${row("95th percentile |HU|", formatNumber(m.p95_abs_hu, 1), "HU")}
    </div>
    <div>
      <h3 class="metric-section-title">Image similarity</h3>
      ${row("PSNR", formatNumber(m.psnr_db, 2), "dB", thresholdClass("psnr_db", m.psnr_db))}
      ${row("3D SSIM", formatNumber(m.ssim, 4), "", thresholdClass("ssim", m.ssim))}
    </div>
    ${regAccuracyHtml}
    ${tissueHtml}
    ${detailsHtml}`;
}

/** Simple page (no viewer) for a missing, failed, or still-running case. */
function renderStatusPage(container, state, actions, { headingHtml, bodyHtml }) {
  destroyInspectViewer();
  container.innerHTML = `
      <div class="page-wrap">
        <div class="page-header">
          <div class="page-header-left">
            ${renderLeftSidebarToggle(state.leftSidebarOpen)}
            ${headingHtml}
          </div>
        </div>
        ${bodyHtml}
      </div>`;
  bindLeftSidebarToggle(container, actions);
}

function renderNoCasePage(container, state, actions) {
  renderStatusPage(container, state, actions, {
    headingHtml: `<div><h1>Inspect</h1></div>`,
    bodyHtml: `<div class="notice">Pick a finished case from the sidebar to look at its slices and 3D view.</div>`,
  });
}

function renderFailedCasePage(container, state, actions, summary) {
  const tracebackHtml = summary.error_detail
    ? `<section class="panel panel-body">
                 <details class="details-box details-box-flush">
                   <summary>Error traceback</summary>
                   <pre class="traceback-box">${escapeHtml(summary.error_detail)}</pre>
                 </details>
               </section>`
    : "";
  renderStatusPage(container, state, actions, {
    headingHtml: `
            <div>
              <h1>${escapeHtml(summary.label)}</h1>
              <p>${escapeHtml(summary.error || "Validation failed for this case.")}</p>
            </div>`,
    bodyHtml: tracebackHtml,
  });
}

function renderPendingCasePage(container, state, actions, summary) {
  const message = summary.message ? ` · ${escapeHtml(summary.message)}` : "";
  renderStatusPage(container, state, actions, {
    headingHtml: `
            <div>
              <h1>${escapeHtml(summary.label)}</h1>
              <p>${escapeHtml(summary.stage)}${message}</p>
            </div>`,
    bodyHtml: `<div class="notice">Still processing this case. The viewer will load here as soon as it's done.</div>`,
  });
}

/** Layout-specific toolbar controls: plane + slice (Compare) or base + overlay (Quad). */
function renderModeControls(v) {
  if (v.layout === "compare") {
    const planeBtn = (plane, label) =>
      `<button type="button" class="${v.plane === plane ? "active" : ""}" data-plane="${plane}">${label}</button>`;
    return `
        <div class="segmented segmented-sm" role="group" aria-label="Slice orientation">
          ${planeBtn("axial", "Axial")}
          ${planeBtn("coronal", "Coronal")}
          ${planeBtn("sagittal", "Sagittal")}
        </div>
        <label class="tool-group">
          <span>Slice</span>
          <input id="sl-slice" class="range-slider" type="range" min="1" max="100" value="50" />
          <span id="val-slice" class="tabular slice-readout">—</span>
        </label>`;
  }
  const opacityPct = Math.round(v.overlayOpacity * 100);
  return `
        <label class="tool-group">
          <span>Base</span>
          <select id="sel-quad-base" class="select select-sm">
            <option value="reference" ${v.quadBase === "reference" ? "selected" : ""}>pCT</option>
            <option value="evaluated" ${v.quadBase === "evaluated" ? "selected" : ""}>sCT</option>
          </select>
        </label>
        <label class="tool-group">
          <span>Overlay</span>
          <input id="sl-opacity" class="range-slider" type="range" min="0" max="100" step="5" value="${opacityPct}" />
          <span id="val-opacity" class="tabular">${opacityPct} %</span>
        </label>
        <label class="tool-group" title="Hide differences smaller than this so the bigger ones stand out in 3D">
          <span>Hide &lt;</span>
          <input id="sl-diff-thresh" class="range-slider" type="range" min="0" max="150" step="5" value="${v.diffThreshold}" />
          <span id="val-diff-thresh" class="tabular">${v.diffThreshold} HU</span>
        </label>`;
}

function renderToolbar(v, hasContext) {
  const windowOptions = [
    ...Object.entries(WINDOW_PRESETS).map(
      ([k, p]) =>
        `<option value="${k}" ${v.windowPreset === k ? "selected" : ""}>${escapeHtml(p.label)}</option>`
    ),
    `<option value="custom" ${v.windowPreset === "custom" ? "selected" : ""}>Custom</option>`,
  ].join("");

  const contextHtml = hasContext
    ? `<label class="checkbox-label"><input id="chk-context" type="checkbox" ${v.contextOn ? "checked" : ""} /> Context</label>`
    : "";

  const zoom = Number(v.zoom || 1);
  return `
      <div class="inspect-toolbar">
        <div class="segmented segmented-sm" role="group" aria-label="Viewer layout">
          <button type="button" class="${v.layout === "compare" ? "active" : ""}" data-layout="compare">Compare</button>
          <button type="button" class="${v.layout === "quad" ? "active" : ""}" data-layout="quad">3D Quad</button>
        </div>
        ${renderModeControls(v)}
        <label class="tool-group">
          <span>Window</span>
          <select id="sel-window" class="select select-sm">${windowOptions}</select>
        </label>
        <label class="tool-group">
          <span>Range</span>
          <input id="sl-diff-range" class="range-slider" type="range" min="50" max="1000" step="25" value="${v.diffRange}" />
          <span id="val-diff-range" class="tabular">±${v.diffRange} HU</span>
        </label>
        ${contextHtml}
        <div class="tool-group" role="group" aria-label="Image zoom and pan">
          <span>Zoom</span>
          <div class="segmented segmented-sm">
            <button type="button" id="btn-zoom-out" title="Zoom out (or Ctrl + Scroll)" aria-label="Zoom out" ${zoom <= ZOOM_MIN ? "disabled" : ""}>&minus;</button>
            <button type="button" id="btn-zoom-reset" class="tabular zoom-readout" title="Click to reset zoom to 1.0x">${zoom.toFixed(1)}&times;</button>
            <button type="button" id="btn-zoom-in" title="Zoom in around crosshair (or Ctrl + Scroll)" aria-label="Zoom in" ${zoom >= ZOOM_MAX ? "disabled" : ""}>+</button>
          </div>
          <button type="button" class="btn btn-secondary btn-sm btn-pan-toggle ${v.dragMode === "pan" ? "active" : ""}" id="btn-drag-pan" title="Left-drag image to pan (mouse wheel always scrolls slices; middle-drag pans anytime)" aria-pressed="${v.dragMode === "pan"}">Pan</button>
        </div>
        <div class="tool-spacer"></div>
        <button type="button" class="btn btn-icon" id="btn-reset-view" title="Reset view" aria-label="Reset view">${Icons.reset}</button>
      </div>`;
}

/** Colorbar end labels: Compare spells out the direction, Quad stays compact. */
function colorbarLabels(layout, rangeHu) {
  return layout === "compare"
    ? { min: `−${rangeHu} HU · sCT lower`, max: `sCT higher · +${rangeHu} HU` }
    : { min: `−${rangeHu}`, max: `+${rangeHu}` };
}

function renderStage(v, hasContext) {
  const labels = colorbarLabels(v.layout, v.diffRange);
  if (v.layout === "compare") {
    const leftTitle = v.contextOn && hasContext ? "Full pCT (ROI outlined)" : "Planning CT";
    return `
        <div class="compare-grid">
          <div class="pane">
            <div class="pane-caption">${leftTitle}</div>
            <canvas id="nv-cmp-0" class="nv-canvas"></canvas>
          </div>
          <div class="pane">
            <div class="pane-caption">Synthetic CT (registered)</div>
            <canvas id="nv-cmp-1" class="nv-canvas"></canvas>
          </div>
          <div class="pane">
            <div class="pane-caption">Difference (sCT &minus; pCT)</div>
            <canvas id="nv-cmp-2" class="nv-canvas"></canvas>
            <div class="colorbar-strip">
              <canvas id="diff-colorbar" class="colorbar-canvas"></canvas>
              <div class="colorbar-labels">
                <span id="cb-min">${labels.min}</span>
                <span>0</span>
                <span id="cb-max">${labels.max}</span>
              </div>
            </div>
          </div>
        </div>`;
  }
  return `
        <div class="pane pane-single">
          <canvas id="nv-quad" class="nv-canvas"></canvas>
          <div class="colorbar-strip colorbar-strip-corner">
            <canvas id="diff-colorbar" class="colorbar-canvas"></canvas>
            <div class="colorbar-labels">
              <span id="cb-min">${labels.min}</span>
              <span>0 HU</span>
              <span id="cb-max">${labels.max}</span>
            </div>
          </div>
          <div id="sw-3d-banner" class="software-3d-banner">
            <span>3D view paused (software graphics detected)</span>
            <button type="button" class="btn btn-secondary btn-sm" id="btn-enable-3d">Enable 3D</button>
          </div>
        </div>`;
}

function rightToggleLook(isOpen) {
  const label = isOpen ? "Hide info" : "Show info";
  return { label, icon: isOpen ? Icons.panelRightClose : Icons.panelRightOpen };
}

function renderViewerShell(state, summary, cachedDetail) {
  const v = state.viewer;
  const m = cachedDetail?.metrics || summary.metrics || {};
  const verdict = cachedDetail?.verdict || summary.verdict;
  const hasContext = Boolean(cachedDetail?.has_context ?? summary.has_context);
  const headline = `MAE ${formatNumber(m.mae_hu, 1)} HU · SSIM ${formatNumber(m.ssim, 4)} · Shift ${formatNumber(m.translation_norm_mm, 2)} mm`;
  const rightOpen = state.rightSidebarOpen;
  const right = rightToggleLook(rightOpen);

  return `
    <div class="inspect-shell">
      <div class="inspect-header">
        <div class="inspect-title-row">
          ${renderLeftSidebarToggle(state.leftSidebarOpen)}
          <h1>${escapeHtml(summary.label)}</h1>
          ${renderVerdictBadge(verdict)}
          <span class="inspect-summary tabular">${escapeHtml(headline)}</span>
        </div>
        <div class="header-actions">
          <button type="button" class="btn btn-secondary btn-sm" id="btn-save-png">
            ${Icons.download}
            <span>Save Heatmap PNG</span>
          </button>
          <button
            type="button"
            class="btn btn-secondary btn-sm btn-sidebar-toggle ${rightOpen ? "active" : ""}"
            id="btn-toggle-right-sidebar"
            title="${right.label} panel"
            aria-label="${right.label} panel"
            aria-pressed="${rightOpen}"
          >
            ${right.icon}
            <span>${right.label}</span>
          </button>
        </div>
      </div>

      ${renderToolbar(v, hasContext)}

      <div class="inspect-body ${rightOpen ? "" : "right-collapsed"}" id="inspect-body">
        <div class="viewer-stage">
          <div class="canvas-area ${v.dragMode === "pan" ? "pan-mode" : ""}" id="canvas-area">
            ${renderStage(v, hasContext)}
            <div class="canvas-loading" id="canvas-loading">Loading CT volumes…</div>
          </div>
          <div class="status-strip">
            <span id="status-coords">Slice —</span>
            <span id="status-readout">Hover over a slice to read HU values</span>
          </div>
        </div>
        <aside class="metrics-aside" id="metrics-aside" aria-label="Case metrics">
          ${renderSidebarContent(cachedDetail, summary)}
        </aside>
      </div>
    </div>`;
}

// ---------------------------------------------------------------------------
// Wiring
// ---------------------------------------------------------------------------

function getCanvasElements(container) {
  return {
    compareCanvases: [
      container.querySelector("#nv-cmp-0"),
      container.querySelector("#nv-cmp-1"),
      container.querySelector("#nv-cmp-2"),
    ],
    quadCanvas: container.querySelector("#nv-quad"),
  };
}

function setText(container, selector, text) {
  const el = container.querySelector(selector);
  if (el) el.textContent = text;
}

function syncZoomButtons(container, zoom) {
  const z = Number(zoom || 1.0);
  setText(container, "#btn-zoom-reset", `${z.toFixed(1)}×`);
  const outBtn = container.querySelector("#btn-zoom-out");
  const inBtn = container.querySelector("#btn-zoom-in");
  if (outBtn) outBtn.disabled = z <= ZOOM_MIN;
  if (inBtn) inBtn.disabled = z >= ZOOM_MAX;
}

/** Callbacks the NiiVue controller uses to report back into this view's DOM. */
function createViewerCallbacks(container, v) {
  // Looked up once: onStatus fires on every mouse move over a slice.
  const coordsEl = container.querySelector("#status-coords");
  const readoutEl = container.querySelector("#status-readout");
  const sliceSlider = container.querySelector("#sl-slice");
  const sliceVal = container.querySelector("#val-slice");
  const canvasAreaEl = container.querySelector("#canvas-area");
  return {
    onStatus: ({ coordText, readoutText }) => {
      if (coordsEl) coordsEl.textContent = coordText;
      if (readoutEl) readoutEl.textContent = readoutText;
    },
    onSliceChange: ({ current, total }) => {
      if (sliceSlider) {
        sliceSlider.max = String(total);
        sliceSlider.value = String(current);
      }
      if (sliceVal) sliceVal.textContent = `${current} / ${total}`;
    },
    onWindowDragged: ([minHu, maxHu]) => {
      v.windowPreset = "custom";
      v.customWindow = [minHu, maxHu];
      const sel = container.querySelector("#sel-window");
      if (sel) sel.value = "custom";
    },
    onZoomChange: (zoom) => {
      v.zoom = zoom;
      syncZoomButtons(container, zoom);
    },
    onPanDragging: (isDragging) => {
      canvasAreaEl?.classList.toggle("is-panning", isDragging);
    },
  };
}

/**
 * Wire every toolbar and header control. Controller calls are safe before the
 * volumes load: they no-op until volumes exist, and the viewer state `v` they
 * update is read when the volumes are built.
 */
function bindViewerControls(container, state, actions, summary, redrawColorbar) {
  const v = state.viewer;
  const on = (selector, event, handler) =>
    container.querySelector(selector)?.addEventListener(event, handler);

  bindLeftSidebarToggle(container, actions);
  on("#btn-save-png", "click", () => actions.downloadHeatmap(summary.case_id));

  // Live in-place right sidebar toggle (preserves WebGL state & camera angle).
  on("#btn-toggle-right-sidebar", "click", (evt) => {
    state.rightSidebarOpen = !state.rightSidebarOpen;
    const isOpen = state.rightSidebarOpen;
    container.querySelector("#inspect-body")?.classList.toggle("right-collapsed", !isOpen);
    const btn = evt.currentTarget;
    const { label, icon } = rightToggleLook(isOpen);
    btn.classList.toggle("active", isOpen);
    btn.setAttribute("aria-pressed", String(isOpen));
    btn.title = `${label} panel`;
    btn.setAttribute("aria-label", `${label} panel`);
    btn.innerHTML = `${icon}<span>${label}</span>`;
    activeCtrl?.resize();
  });

  container.querySelectorAll("[data-layout]").forEach((btn) => {
    btn.addEventListener("click", () => {
      v.layout = btn.getAttribute("data-layout");
      actions.rerenderInspect();
    });
  });
  container.querySelectorAll("[data-plane]").forEach((btn) => {
    btn.addEventListener("click", () => {
      selectInspectPlane(container, state, btn.getAttribute("data-plane"));
    });
  });
  on("#sl-slice", "input", (evt) => {
    activeCtrl?.setSliceIndex(v.plane, Number(evt.target.value));
  });
  on("#sel-quad-base", "change", (evt) => {
    v.quadBase = evt.target.value;
    actions.rerenderInspect();
  });
  on("#sl-opacity", "input", (evt) => {
    const pct = Number(evt.target.value);
    setText(container, "#val-opacity", `${pct} %`);
    v.overlayOpacity = pct / 100;
    activeCtrl?.applyOverlayOpacity(v.overlayOpacity);
  });
  on("#sl-diff-thresh", "input", (evt) => {
    const val = Number(evt.target.value);
    v.diffThreshold = val;
    setText(container, "#val-diff-thresh", `${val} HU`);
    redrawColorbar();
    activeCtrl?.applyDiffRange(v.diffRange, val);
  });
  on("#sel-window", "change", (evt) => {
    v.windowPreset = evt.target.value;
    activeCtrl?.applyWindow(v);
  });
  on("#sl-diff-range", "input", (evt) => {
    const val = Number(evt.target.value);
    v.diffRange = val;
    setText(container, "#val-diff-range", `±${val} HU`);
    const labels = colorbarLabels(v.layout, val);
    setText(container, "#cb-min", labels.min);
    setText(container, "#cb-max", labels.max);
    redrawColorbar();
    activeCtrl?.applyDiffRange(val, v.diffThreshold);
  });
  on("#chk-context", "change", (evt) => {
    v.contextOn = evt.target.checked;
    actions.rerenderInspect();
  });

  on("#btn-zoom-in", "click", () => {
    const cur = Number(v.zoom || 1.0);
    const next = ZOOM_STEPS.find((z) => z > cur + 0.05) ?? ZOOM_STEPS[ZOOM_STEPS.length - 1];
    activeCtrl?.applyZoom(next);
  });
  on("#btn-zoom-out", "click", () => {
    const cur = Number(v.zoom || 1.0);
    const prev = [...ZOOM_STEPS].reverse().find((z) => z < cur - 0.05) ?? 1.0;
    activeCtrl?.applyZoom(prev);
  });
  on("#btn-zoom-reset", "click", () => {
    activeCtrl?.applyZoom(1.0);
  });
  on("#btn-drag-pan", "click", (evt) => {
    v.dragMode = v.dragMode === "pan" ? "contrast" : "pan";
    const isPan = v.dragMode === "pan";
    evt.currentTarget.classList.toggle("active", isPan);
    evt.currentTarget.setAttribute("aria-pressed", String(isPan));
    container.querySelector("#canvas-area")?.classList.toggle("pan-mode", isPan);
    activeCtrl?.applyDragMode(v.dragMode);
  });
  on("#btn-reset-view", "click", () => {
    v.windowPreset = "soft";
    const sel = container.querySelector("#sel-window");
    if (sel) sel.value = "soft";
    activeCtrl?.resetView(v);
  });
}

/** Show the "3D paused" banner in Quad layout when only software WebGL is available. */
function showSoftware3dBanner(container, v, actions) {
  const swBanner = container.querySelector("#sw-3d-banner");
  if (!swBanner || !activeCtrl?.getCapability().software || v.enable3D) return;
  swBanner.classList.add("visible");
  container.querySelector("#btn-enable-3d")?.addEventListener("click", () => {
    v.enable3D = true;
    actions.rerenderInspect();
  });
}

// ---------------------------------------------------------------------------
// Loading
// ---------------------------------------------------------------------------

/** Same case already loaded: rebuild its panes on the freshly rendered canvases. */
async function rebuildLoadedCase(container, v, actions, callbacks, loadingEl) {
  activeCtrl.elements = getCanvasElements(container);
  activeCtrl.callbacks = callbacks;
  showSoftware3dBanner(container, v, actions);
  try {
    await activeCtrl.rebuild(v);
    loadingEl?.classList.add("hidden");
  } catch (err) {
    if (loadingEl) loadingEl.textContent = `Could not render view: ${err.message || err}`;
  }
}

/** Create a new controller and download, decode, and display the case volumes. */
async function loadNewCase(container, state, actions, api, summary, callbacks, loadingEl) {
  const v = state.viewer;
  const cachedDetail = state.caseDetails.get(summary.case_id) || null;

  destroyInspectViewer();
  const generation = loadGeneration;
  const ctrl = new NiiVueController(getCanvasElements(container), callbacks);
  activeCtrl = ctrl;
  // True once another render replaced this load (or the viewer was closed).
  const isStale = () => generation !== loadGeneration || ctrl.destroyed;

  const cap = ctrl.getCapability();
  if (!cap.supported) {
    if (loadingEl) {
      loadingEl.textContent = "WebGL2 is required to view CT slices and 3D volumes.";
    }
    return;
  }
  if (cap.software) {
    v.enable3D = false;
  }
  showSoftware3dBanner(container, v, actions);

  try {
    const detail = cachedDetail || (await api.getCaseDetail(summary.case_id));
    if (isStale()) return;
    state.caseDetails.set(summary.case_id, detail);
    const aside = container.querySelector("#metrics-aside");
    if (aside) aside.innerHTML = renderSidebarContent(detail, summary);

    const fetchVolume = (name) => api.getVolumeBuffer(summary.case_id, name);
    const [refBuf, evalBuf, diffBuf, maskBuf, ctxBuf] = await Promise.all([
      fetchVolume("reference"),
      fetchVolume("evaluated"),
      fetchVolume("difference"),
      fetchVolume("mask"),
      detail.has_context ? fetchVolume("context") : Promise.resolve(null),
    ]);
    if (isStale()) return;

    await ctrl.loadCase(
      detail,
      {
        reference: refBuf,
        evaluated: evalBuf,
        difference: diffBuf,
        mask: maskBuf,
        context: ctxBuf,
      },
      v
    );
    if (isStale()) return;
    // Only mark the case loaded once it fully is, so a re-render during the
    // download starts a fresh load instead of rebuilding a half-loaded one.
    loadedCaseId = summary.case_id;
    loadingEl?.classList.add("hidden");
  } catch (err) {
    if (isStale()) return;
    console.error("NiiVue load failed:", err);
    if (loadingEl) loadingEl.textContent = `Could not load volumes: ${err.message || err}`;
  }
}

/**
 * Render the Inspect page for `state.selectedCaseId` into *container*.
 * @param {HTMLElement} container
 * @param {object} state Application state from state.js.
 * @param {object} actions Action callbacks from main.js.
 * @param {object} api The REST client from api.js.
 */
export async function renderInspectView(container, state, actions, api) {
  const summary = state.cases.find((c) => c.case_id === state.selectedCaseId);
  if (!summary) {
    renderNoCasePage(container, state, actions);
    return;
  }
  if (summary.state === "failed") {
    renderFailedCasePage(container, state, actions, summary);
    return;
  }
  if (summary.state !== "done") {
    renderPendingCasePage(container, state, actions, summary);
    return;
  }

  const v = state.viewer;
  const cachedDetail = state.caseDetails.get(summary.case_id) || null;
  container.innerHTML = renderViewerShell(state, summary, cachedDetail);

  const redrawColorbar = () => {
    drawColorbar(
      container.querySelector("#diff-colorbar"),
      v.layout === "quad" ? { rangeHu: v.diffRange, thresholdHu: v.diffThreshold } : {}
    );
  };
  redrawColorbar();

  const loadingEl = container.querySelector("#canvas-loading");
  const callbacks = createViewerCallbacks(container, v);
  // Wire every control before the (slow) volume download so the toolbar and
  // sidebar toggles work while loading and even when WebGL is unavailable.
  bindViewerControls(container, state, actions, summary, redrawColorbar);

  if (loadedCaseId === summary.case_id && activeCtrl) {
    await rebuildLoadedCase(container, v, actions, callbacks, loadingEl);
  } else {
    await loadNewCase(container, state, actions, api, summary, callbacks, loadingEl);
  }
}
