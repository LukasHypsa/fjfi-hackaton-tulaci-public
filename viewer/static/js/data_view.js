/** Data selection view: Cohort (Two Folders) and Single Pair modes. */

import { bindLeftSidebarToggle, renderLeftSidebarToggle } from "./components.js";
import { Icons } from "./icons.js";
import { escapeHtml, formatTimestamp, shortTail } from "./state.js";

function renderCohortForm(state) {
  const c = state.cohort;
  return `
    <section class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Cohort folders</h2>
          <div class="panel-subtitle">Select the pCT and sCT patient folders.</div>
        </div>
        <button type="button" class="btn btn-primary btn-sm" id="btn-autofill-root" ${state.running ? "disabled" : ""}>
          ${Icons.folder}
          <span>Auto-fill from dataset root</span>
        </button>
      </div>
      <div class="panel-body">
        <form class="folder-form" id="cohort-form">
          <div class="field-row">
            <label class="field-label" for="cohort-pct-input">Planning CT (pCT) folder</label>
            <div class="picker-group">
              <input
                id="cohort-pct-input"
                class="input mono"
                type="text"
                value="${escapeHtml(c.pctDir)}"
                placeholder="Path to pCT patient folders"
              />
              <button type="button" class="btn btn-secondary" id="btn-browse-cohort-pct">
                ${Icons.folder}
                <span>Browse</span>
              </button>
            </div>
          </div>

          <div class="field-row">
            <label class="field-label" for="cohort-sct-input">Synthetic CT (sCT) folder</label>
            <div class="picker-group">
              <input
                id="cohort-sct-input"
                class="input mono"
                type="text"
                value="${escapeHtml(c.sctDir)}"
                placeholder="Path to sCT patient folders"
              />
              <button type="button" class="btn btn-secondary" id="btn-browse-cohort-sct">
                ${Icons.folder}
                <span>Browse</span>
              </button>
            </div>
          </div>

          <div class="form-toolbar">
            <span class="field-hint">Patients are matched by number or folder name.</span>
            <button type="submit" class="btn btn-secondary" id="btn-scan-cohort" ${c.scanning ? "disabled" : ""}>
              ${c.scanning ? "Scanning\u2026" : "Scan pairs"}
            </button>
          </div>
        </form>
      </div>
    </section>`;
}

function renderCohortPairs(state) {
  const c = state.cohort;
  if (c.error) {
    return `<div class="notice notice-error">${escapeHtml(c.error)}</div>`;
  }
  if (!c.pairs.length) {
    return `
      <section class="panel panel-body">
        <div class="notice">Select both folders, then scan for matches.</div>
      </section>`;
  }

  const rows = c.pairs
    .map((p) => {
      const checked = c.checkedIds.has(p.case_id) ? "checked" : "";
      const prev = p.cached_at ? `Cached \u00b7 ${formatTimestamp(p.cached_at)}` : "Not run";
      return `
        <tr>
          <td>
            <input type="checkbox" class="pair-chk" data-case-id="${escapeHtml(p.case_id)}" aria-label="Include ${escapeHtml(p.label)}" ${checked} />
          </td>
          <td>${escapeHtml(p.label)}</td>
          <td class="mono" title="${escapeHtml(p.pct_dir)}">${escapeHtml(shortTail(p.pct_dir, 2))}</td>
          <td class="mono" title="${escapeHtml(p.sct_dir)}">${escapeHtml(shortTail(p.sct_dir, 2))}</td>
          <td>${escapeHtml(prev)}</td>
        </tr>`;
    })
    .join("");

  const unmatchedParts = [];
  if (c.unmatchedPct.length) {
    unmatchedParts.push(`Unmatched pCT: ${c.unmatchedPct.join(", ")}`);
  }
  if (c.unmatchedSct.length) {
    unmatchedParts.push(`Unmatched sCT: ${c.unmatchedSct.join(", ")}`);
  }
  if (c.ambiguous?.length) {
    unmatchedParts.push(
      `Not paired, duplicate IDs (use Single Pair mode): ${c.ambiguous.join("; ")}`
    );
  }
  const warnHtml = unmatchedParts.length
    ? `<div class="panel-footer-strip"><div class="notice notice-warn">${escapeHtml(unmatchedParts.join("  \u00b7  "))}</div></div>`
    : "";

  const allChecked = c.checkedIds.size === c.pairs.length;
  return `
    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">Matched pairs</h2>
        <span class="panel-subtitle tabular">${c.checkedIds.size} of ${c.pairs.length} selected</span>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th class="col-check">
                <input type="checkbox" id="chk-all-pairs" aria-label="Select all pairs" ${allChecked ? "checked" : ""} />
              </th>
              <th>Case</th>
              <th>pCT series</th>
              <th>sCT series</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
      ${warnHtml}
    </section>`;
}

function renderSinglePairForm(state) {
  const sp = state.singlePair;
  let statusHtml = "";
  if (sp.error) {
    statusHtml = `<div class="notice notice-error">${escapeHtml(sp.error)}</div>`;
  } else if (sp.pair) {
    const prev = sp.pair.cached_at
      ? `Cached result available (${formatTimestamp(sp.pair.cached_at)})`
      : "Ready to run";
    statusHtml = `
      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">Selected pair</h2>
          <span class="panel-subtitle">${escapeHtml(prev)}</span>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Label</th>
                <th>Resolved pCT DICOM folder</th>
                <th>Resolved sCT DICOM folder</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>${escapeHtml(sp.pair.label)}</td>
                <td class="mono" title="${escapeHtml(sp.pair.pct_dir)}">${escapeHtml(shortTail(sp.pair.pct_dir, 3))}</td>
                <td class="mono" title="${escapeHtml(sp.pair.sct_dir)}">${escapeHtml(shortTail(sp.pair.sct_dir, 3))}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>`;
  }

  return `
    <section class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Single pair</h2>
          <div class="panel-subtitle">Choose one pCT and matching sCT folder.</div>
        </div>
      </div>
      <div class="panel-body">
        <form class="folder-form" id="pair-form">
          <div class="field-row">
            <label class="field-label" for="pair-pct-input">Planning CT (pCT) folder</label>
            <div class="picker-group">
              <input
                id="pair-pct-input"
                class="input mono"
                type="text"
                value="${escapeHtml(sp.pctDir)}"
                placeholder="Path to pCT scan folder"
              />
              <button type="button" class="btn btn-secondary" id="btn-browse-pair-pct">
                ${Icons.folder}
                <span>Browse</span>
              </button>
            </div>
          </div>

          <div class="field-row">
            <label class="field-label" for="pair-sct-input">Synthetic CT (sCT) folder</label>
            <div class="picker-group">
              <input
                id="pair-sct-input"
                class="input mono"
                type="text"
                value="${escapeHtml(sp.sctDir)}"
                placeholder="Path to matching sCT scan folder"
              />
              <button type="button" class="btn btn-secondary" id="btn-browse-pair-sct">
                ${Icons.folder}
                <span>Browse</span>
              </button>
            </div>
          </div>

          <div class="field-row">
            <label class="field-label" for="pair-label-input">Case label (optional)</label>
            <input
              id="pair-label-input"
              class="input input-narrow"
              type="text"
              value="${escapeHtml(sp.label)}"
              placeholder="e.g. Patient 1"
            />
          </div>

          <div class="form-toolbar">
            <span class="field-hint">Nested series are found automatically.</span>
            <button type="submit" class="btn btn-secondary" id="btn-check-pair" ${sp.scanning ? "disabled" : ""}>
              ${sp.scanning ? "Checking\u2026" : "Verify pair"}
            </button>
          </div>
        </form>
      </div>
    </section>
    ${statusHtml}`;
}

function renderStructureGuide(mode) {
  if (mode === "pair") {
    return `
      <details class="panel structure-guide">
        <summary class="panel-header">
          <span class="panel-title">Expected folder structure (Single Pair)</span>
          <span class="panel-subtitle">One folder per scan</span>
        </summary>
        <div class="panel-body">
          <div class="structure-grid">
            <div class="structure-col">
              <div class="structure-col-title">Planning CT (pCT) scan folder</div>
              <pre class="structure-tree">pCT_1/                  &larr; select this folder
  &lt;series-subfolder&gt;/   (optional nested series folder)
    IMG0001.dcm
    IMG0002.dcm
    ...</pre>
            </div>
            <div class="structure-col">
              <div class="structure-col-title">Synthetic CT (sCT) scan folder</div>
              <pre class="structure-tree">sCT_1/                  &larr; select this folder
  IMG0001.dcm           (slices directly inside or nested)
  IMG0002.dcm
  ...</pre>
            </div>
          </div>
          <ul class="structure-notes">
            <li>Pick one patient's pCT folder and its matching sCT folder.</li>
            <li>Slices (<code>.dcm</code>) can sit directly in the folder or inside a nested series subfolder.</li>
          </ul>
        </div>
      </details>`;
  }

  return `
    <details class="panel structure-guide">
      <summary class="panel-header">
        <span class="panel-title">Expected folder structure (Cohort)</span>
        <span class="panel-subtitle">One folder per patient</span>
      </summary>
      <div class="panel-body">
        <div class="structure-grid">
          <div class="structure-col">
            <div class="structure-col-title">Planning CT (pCT) folder</div>
            <pre class="structure-tree">pCT_Data/               &larr; select as pCT folder
  pCT_1/
    &lt;series-subfolder&gt;/ (nested series ok)
      IMG0001.dcm ...
  pCT_2/
    ...</pre>
          </div>
          <div class="structure-col">
            <div class="structure-col-title">Synthetic CT (sCT) folder</div>
            <pre class="structure-tree">sCT_data (deformed)/    &larr; select as sCT folder
  sCT_1/
    IMG0001.dcm ...     (flat or nested ok)
  sCT_2/
    ...</pre>
          </div>
        </div>
        <ul class="structure-notes">
          <li>Patient subfolders are matched by their ending number (like <code>pCT_1</code> with <code>sCT_1</code>, or <code>patient_02</code> with <code>case_2</code>), or by matching folder names.</li>
          <li>If both folders live inside one parent folder (like <code>task3data/</code>), click <strong>Auto-fill from dataset root</strong> above to fill both fields at once.</li>
          <li>Slices (<code>.dcm</code>) can be directly inside each patient folder or in a nested series subfolder. Hidden system files are skipped.</li>
        </ul>
      </div>
    </details>`;
}

function getSelectedPairs(state) {
  if (state.inputMode === "pair") {
    return state.singlePair.pair ? [state.singlePair.pair] : [];
  }
  return state.cohort.pairs.filter((p) => state.cohort.checkedIds.has(p.case_id));
}

function renderModeTab(state, mode, label) {
  const isActive = state.inputMode === mode;
  return `
          <button type="button" role="tab" aria-selected="${isActive}" class="${isActive ? "active" : ""}" data-input-mode="${mode}">
            ${label}
          </button>`;
}

/**
 * Render the Select Data page into *container* and wire its controls.
 * @param {HTMLElement} container
 * @param {object} state Application state from state.js.
 * @param {object} actions Action callbacks from main.js.
 */
export function renderDataView(container, state, actions) {
  const selected = getSelectedPairs(state);
  const count = selected.length;
  const allCached = count > 0 && selected.every((p) => Boolean(p.cached_at));

  const runningAttr = state.running ? "disabled" : "";
  const headerButtons = allCached
    ? `
      <button type="button" class="btn btn-secondary" id="btn-run-force" ${runningAttr}>
        Re-run
      </button>
      <button type="button" class="btn btn-primary" id="btn-run-primary" ${runningAttr}>
        Open cached results (${count})
      </button>`
    : `
      <button type="button" class="btn btn-validation" id="btn-run-primary" ${state.running || count === 0 ? "disabled" : ""}>
        Run validation (${count})
      </button>`;

  const bootErrorBanner = state.bootError
    ? `<div class="notice notice-error">${escapeHtml(state.bootError)}</div>`
    : "";
  const runningBanner = state.running
    ? `<div class="notice">Validation is running. Switch to <strong>Results &amp; Charts</strong> to watch progress.</div>`
    : "";

  const bodyContent =
    state.inputMode === "cohort"
      ? `${renderCohortForm(state)}${renderCohortPairs(state)}${renderStructureGuide("cohort")}`
      : `${renderSinglePairForm(state)}${renderStructureGuide("pair")}`;

  container.innerHTML = `
    <div class="page-wrap">
      <div class="page-header">
        <div class="page-header-left">
          ${renderLeftSidebarToggle(state.leftSidebarOpen)}
          <div>
            <h1>Select data</h1>
            <p>Choose planning and synthetic CT folders to compare.</p>
          </div>
        </div>
        <div class="header-actions">${headerButtons}</div>
      </div>

      ${bootErrorBanner}
      ${runningBanner}

      <div>
        <div class="segmented" role="tablist" aria-label="Selection mode">
          ${renderModeTab(state, "cohort", "Cohort")}
          ${renderModeTab(state, "pair", "Single Pair")}
        </div>
      </div>

      ${bodyContent}
    </div>`;

  bindLeftSidebarToggle(container, actions);

  container.querySelectorAll("[data-input-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      actions.setInputMode(btn.getAttribute("data-input-mode"));
    });
  });

  const on = (selector, event, handler) =>
    container.querySelector(selector)?.addEventListener(event, handler);
  const inputValue = (selector) => container.querySelector(selector)?.value.trim() || "";

  // Cohort events
  on("#btn-autofill-root", "click", () => actions.pickAndAutofillRoot());
  on("#btn-browse-cohort-pct", "click", () => actions.pickCohortFolder("pct"));
  on("#btn-browse-cohort-sct", "click", () => actions.pickCohortFolder("sct"));
  on("#cohort-form", "submit", (evt) => {
    evt.preventDefault();
    actions.scanCohort(inputValue("#cohort-pct-input"), inputValue("#cohort-sct-input"));
  });
  on("#chk-all-pairs", "change", (evt) => actions.toggleAllCohortPairs(evt.target.checked));
  container.querySelectorAll(".pair-chk").forEach((chk) => {
    chk.addEventListener("change", (evt) => {
      actions.toggleCohortPair(chk.getAttribute("data-case-id"), evt.target.checked);
    });
  });

  // Single pair events
  on("#btn-browse-pair-pct", "click", () => actions.pickSingleFolder("pct"));
  on("#btn-browse-pair-sct", "click", () => actions.pickSingleFolder("sct"));
  on("#pair-form", "submit", (evt) => {
    evt.preventDefault();
    actions.verifySinglePair(
      inputValue("#pair-pct-input"),
      inputValue("#pair-sct-input"),
      inputValue("#pair-label-input")
    );
  });

  // Run buttons
  on("#btn-run-primary", "click", () => actions.startRun(selected, false));
  on("#btn-run-force", "click", () => actions.startRun(selected, true));
}
