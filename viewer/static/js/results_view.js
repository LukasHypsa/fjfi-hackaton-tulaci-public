/** Results & Charts view: live progress, sortable metrics tables, charts, exports. */

import {
  renderCohortComparisonCharts,
  renderHistogramsSection,
  renderTissueBreakdownSection,
} from "./charts.js";
import {
  bindLeftSidebarToggle,
  renderLeftSidebarToggle,
  renderVerdictBadge,
} from "./components.js";
import { Icons } from "./icons.js";
import {
  ALIGNMENT_COLUMNS,
  TABLE_COLUMNS,
  escapeHtml,
  formatElapsed,
  formatNumber,
  thresholdBandLabels,
  thresholdClass,
} from "./state.js";

const METRIC_GUIDE_HINT = "Show metric guide";
const ALIGNMENT_GUIDE_HINT = "MDA & DSC explained";

function isFiniteMetric(value) {
  return value !== null && value !== undefined && Number.isFinite(Number(value));
}

function renderProgressPanel(cases, runStartedAt) {
  const finished = cases.filter((c) => c.state === "done" || c.state === "failed").length;
  const elapsed = runStartedAt ? (Date.now() - runStartedAt) / 1000 : 0;

  const rows = cases
    .map((c) => {
      const pct =
        c.state === "done"
          ? 100
          : c.state === "failed"
            ? 0
            : Math.round(Math.max(0, Math.min(1, Number(c.fraction || 0))) * 100);
      const stageText =
        c.message && c.state === "running" ? `${c.stage} · ${c.message}` : c.stage;
      return `
        <tr>
          <td>${escapeHtml(c.label)}</td>
          <td>${escapeHtml(stageText)}</td>
          <td>
            <div class="progress-track" aria-label="${pct}%">
              <div class="progress-fill" style="width: ${pct}%;"></div>
            </div>
          </td>
          <td class="num">${formatElapsed(c.elapsed_s)}</td>
        </tr>`;
    })
    .join("");

  return `
    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">Running validation</h2>
        <span class="panel-subtitle tabular">${finished} of ${cases.length} finished · ${formatElapsed(elapsed)}</span>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Case</th>
              <th>Stage</th>
              <th>Progress</th>
              <th class="num">Elapsed</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </section>`;
}

/** Map each ranked column key to the set of case IDs holding the best value. */
function findBestIds(doneCases, columns) {
  const best = new Map();
  if (doneCases.length < 2) return best;

  for (const col of columns) {
    if (!col.dir) continue;
    let bestScore = null;
    let ids = new Set();
    for (const c of doneCases) {
      const raw = c.metrics?.[col.key];
      if (!isFiniteMetric(raw)) continue;
      const val = Number(raw);
      const score = col.dir === "zero" ? Math.abs(val) : val;
      if (bestScore === null) {
        bestScore = score;
        ids = new Set([c.case_id]);
      } else {
        const better = col.dir === "higher" ? score > bestScore : score < bestScore;
        if (Math.abs(score - bestScore) < 1e-9) {
          ids.add(c.case_id);
        } else if (better) {
          bestScore = score;
          ids = new Set([c.case_id]);
        }
      }
    }
    best.set(col.key, ids);
  }
  return best;
}

function sortDoneCases(doneCases, sortCol, sortAsc) {
  const copy = [...doneCases];
  copy.sort((a, b) => {
    let cmp = 0;
    if (sortCol === "case_id") {
      cmp = a.label.localeCompare(b.label, undefined, { numeric: true });
    } else if (sortCol === "verdict") {
      cmp = (a.verdict?.label || "").localeCompare(b.verdict?.label || "");
    } else {
      const va = a.metrics?.[sortCol] ?? Infinity;
      const vb = b.metrics?.[sortCol] ?? Infinity;
      cmp = Number(va) - Number(vb);
    }
    return sortAsc ? cmp : -cmp;
  });
  return copy;
}

function columnMean(doneCases, key) {
  const vals = doneCases.map((c) => c.metrics?.[key]).filter(isFiniteMetric).map(Number);
  return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
}

/**
 * Sortable per-case metrics table with best-value highlighting and a cohort mean row.
 *
 * @param {object} opts
 * @param {string} opts.title Panel heading (HTML allowed).
 * @param {string} opts.subtitle Panel subtitle (HTML allowed).
 * @param {Array<object>} opts.columns Column definitions from state.js.
 * @param {Array<object>} opts.doneCases Finished case summaries.
 * @param {object} opts.state Application state (sort column and direction).
 * @param {boolean} [opts.colorByThreshold] Color cells good / fair / poor.
 * @param {boolean} [opts.showVerdict] Append a sortable verdict column.
 * @param {string} [opts.footerHtml] Extra HTML below the table (e.g. a guide).
 */
function renderMetricTable({
  title,
  subtitle,
  columns,
  doneCases,
  state,
  colorByThreshold = false,
  showVerdict = false,
  footerHtml = "",
}) {
  const bestMap = findBestIds(doneCases, columns);
  const sorted = sortDoneCases(doneCases, state.sortCol, state.sortAsc);

  const arrow = (key) => {
    if (state.sortCol !== key) return "";
    return state.sortAsc ? Icons.arrowUp : Icons.arrowDown;
  };

  const headers = columns
    .map(
      (col) => `
      <th class="num sortable" data-sort="${col.key}" title="${escapeHtml(col.tip)}">
        ${escapeHtml(col.label)}${col.unit ? ` (${escapeHtml(col.unit)})` : ""} ${arrow(col.key)}
      </th>`
    )
    .join("");
  const verdictHeader = showVerdict
    ? `<th class="sortable" data-sort="verdict">Verdict ${arrow("verdict")}</th>`
    : "";

  const rows = sorted
    .map((c) => {
      const cells = columns
        .map((col) => {
          const raw = c.metrics?.[col.key];
          const classes = ["num"];
          if (bestMap.get(col.key)?.has(c.case_id)) classes.push("best-val");
          if (colorByThreshold) classes.push(thresholdClass(col.key, raw));
          const val = formatNumber(raw, col.decimals, col.signed);
          return `<td class="${classes.filter(Boolean).join(" ")}">${escapeHtml(val)}</td>`;
        })
        .join("");
      const verdictCell = showVerdict
        ? `<td>${renderVerdictBadge(c.verdict, "—")}</td>`
        : "";
      return `
        <tr class="clickable" data-open-case="${escapeHtml(c.case_id)}">
          <td>${escapeHtml(c.label)}</td>
          ${cells}
          ${verdictCell}
        </tr>`;
    })
    .join("");

  let tfoot = "";
  if (doneCases.length > 1) {
    const meanCells = columns
      .map((col) => {
        const avg = columnMean(doneCases, col.key);
        const text = avg === null ? "—" : formatNumber(avg, col.decimals, col.signed);
        return `<td class="num">${escapeHtml(text)}</td>`;
      })
      .join("");
    tfoot = `
      <tfoot>
        <tr>
          <td>Cohort Mean</td>
          ${meanCells}
          ${showVerdict ? "<td></td>" : ""}
        </tr>
      </tfoot>`;
  }

  return `
    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">${title}</h2>
        <span class="panel-subtitle">${subtitle}</span>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th class="sortable" data-sort="case_id">Case ${arrow("case_id")}</th>
              ${headers}
              ${verdictHeader}
            </tr>
          </thead>
          <tbody>${rows}</tbody>
          ${tfoot}
        </table>
      </div>
      ${footerHtml}
    </section>`;
}

/** One guide table row; *key* pulls the three threshold cells from state.js. */
function guideRow(name, description, key) {
  const [good, fair, poor] = thresholdBandLabels(key);
  return guideRowCells(name, description, good, fair, poor);
}

function guideRowCells(name, description, good, fair, poor) {
  return `
    <tr>
      <td><strong>${name}</strong></td>
      <td>${description}</td>
      <td class="level-good">${good}</td>
      <td class="level-fair">${fair}</td>
      <td class="level-poor">${poor}</td>
    </tr>`;
}

/** Collapsible guide with an intro paragraph, a threshold table, and extra HTML. */
function renderGuide({ id, isOpen, closedHint, introHtml, rowsHtml, extraHtml = "" }) {
  return `
    <details class="guide-disclosure" id="${id}" ${isOpen ? "open" : ""}>
      <summary>
        <span>What do these numbers mean?</span>
        <span class="guide-disclosure-hint">${isOpen ? "Hide guide" : escapeHtml(closedHint)}</span>
      </summary>
      <div class="guide-body">
        <p class="guide-intro">${introHtml}</p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Metric</th>
                <th>What it means</th>
                <th>Good</th>
                <th>Acceptable</th>
                <th>Needs review</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
        ${extraHtml}
      </div>
    </details>`;
}

function renderVerdictKey() {
  const item = (level, label, rule) => `
    <span class="verdict-key-item">
      <span class="verdict level-${level}"><span class="verdict-sq sq-${level}"></span>${label}</span>
      <span>${rule}</span>
    </span>`;
  return `
    <div class="verdict-key" aria-label="Overall verdict thresholds">
      ${item("good", "Excellent", "MAE &le; 30 HU &amp; SSIM &ge; 0.90")}
      ${item("good", "Good", "MAE &le; 55 HU &amp; SSIM &ge; 0.85")}
      ${item("fair", "Moderate", "MAE &le; 80 HU &amp; SSIM &ge; 0.80")}
      ${item("poor", "Needs review", "MAE &gt; 80 HU or SSIM &lt; 0.80")}
    </div>`;
}

function renderMetricGuide(isOpen) {
  return renderGuide({
    id: "metric-guide",
    isOpen,
    closedHint: METRIC_GUIDE_HINT,
    introHtml:
      "We line up the synthetic CT (sCT) with the planning CT (pCT) first, then compare them only inside the patient's body (ignoring air below &minus;500 HU). The ranges below follow standard sCT validation guidelines so you can quickly see how close the two scans are.",
    rowsHtml: [
      guideRow(
        "MAE (HU)",
        "Average absolute difference from the real CT in Hounsfield Units. This is the main check for whether CT densities are accurate enough for dose calculation. Lower is better.",
        "mae_hu"
      ),
      guideRow(
        "Bias (HU)",
        "Average signed difference (sCT &minus; pCT). Ideally close to 0. Positive means the sCT reads denser (brighter) overall; negative means it reads lower (darker).",
        "mean_error_hu"
      ),
      guideRowCells(
        "Std / RMSE / P95",
        "How spread out the errors are, and how bad the worst 5% get (P95). If MAE looks good but P95 is high, most of the scan is fine and the errors are sitting in a few tricky spots like bone or air edges.",
        "Low, close to MAE",
        "Some spread",
        "Big local spikes"
      ),
      guideRow(
        "PSNR (dB)",
        "Standard image-quality score across the full 4000 HU CT range. Higher is better.",
        "psnr_db"
      ),
      guideRow(
        "SSIM",
        "Checks how well shapes, edges, and contrast match in 3D inside the body. 1.0 would be an exact match, so higher is better.",
        "ssim"
      ),
    ].join(""),
    extraHtml: renderVerdictKey(),
  });
}

function renderAlignmentGuide(isOpen) {
  return renderGuide({
    id: "alignment-guide",
    isOpen,
    closedHint: ALIGNMENT_GUIDE_HINT,
    introHtml:
      "We check alignment separately from HU values, following the <strong>AAPM TG-132</strong> QA guidelines. That way we know the scans actually line up geometrically, rather than relying on brightness numbers alone (a low MAE doesn't always mean the anatomy is in the right place).",
    rowsHtml: [
      guideRow(
        "MDA (mm)",
        "Mean Distance to Agreement. Average 3D gap between the bone surfaces (HU &gt; 150) on the pCT and the aligned sCT. Lower is better.",
        "mda_mm"
      ),
      guideRow(
        "DSC",
        "Dice Similarity Coefficient. How much the 3D bone regions (HU &gt; 150) overlap after alignment. 1.0 means exact overlap, so higher is better.",
        "dsc"
      ),
      `
    <tr>
      <td><strong>Applied Shift &amp; Rot.</strong></td>
      <td>How far we had to shift (mm) and rotate (&deg;) the sCT to line it up with the pCT.</td>
      <td colspan="3" class="cell-muted">For reference only. Smaller isn't better here; it just shows how far off the sCT started before alignment.</td>
    </tr>`,
    ].join(""),
  });
}

/** Keep a guide's open state in *state* and its summary hint text in sync. */
function bindGuideToggle(container, id, onToggle, closedHint) {
  container.querySelector(`#${id}`)?.addEventListener("toggle", (evt) => {
    const isOpen = evt.currentTarget.open;
    onToggle(isOpen);
    const hint = evt.currentTarget.querySelector(".guide-disclosure-hint");
    if (hint) hint.textContent = isOpen ? "Hide guide" : closedHint;
  });
}

/**
 * Render the Results & Charts page into *container* and wire its controls.
 * @param {HTMLElement} container
 * @param {object} state Application state from state.js.
 * @param {object} actions Action callbacks from main.js.
 */
export function renderResultsView(container, state, actions) {
  const cases = state.cases;
  const doneCases = cases.filter((c) => c.state === "done");
  const failedCases = cases.filter((c) => c.state === "failed");

  const rerunDisabled = state.running || !state.lastRunPairs.length;
  const exportDisabled = !doneCases.length;

  let body = "";
  if (!cases.length) {
    body = `
      <section class="panel panel-body">
        <div class="notice">
          No results yet. Head to <strong>Select Data</strong> to pick your pCT and sCT folders and start a run.
        </div>
      </section>`;
  } else {
    if (state.running) {
      body += renderProgressPanel(cases, state.runStartedAt);
    }
    if (failedCases.length) {
      const failList = failedCases
        .map((c) => `${c.label}: ${c.error || "Unknown error"}`)
        .join(" | ");
      body += `<div class="notice notice-error">${escapeHtml(failList)}</div>`;
    }
    if (doneCases.length) {
      body += renderMetricTable({
        title: "Image &amp; HU similarity",
        subtitle: "Click a row to inspect slices in 2D/3D",
        columns: TABLE_COLUMNS,
        doneCases,
        state,
        showVerdict: true,
        footerHtml: renderMetricGuide(state.guideOpen),
      });
      body += renderMetricTable({
        title: "Alignment accuracy",
        subtitle:
          "AAPM TG-132 spatial checks (bone MDA &amp; DSC), measured separately from HU values",
        columns: ALIGNMENT_COLUMNS,
        doneCases,
        state,
        colorByThreshold: true,
        footerHtml: renderAlignmentGuide(state.alignmentGuideOpen),
      });
      body += renderCohortComparisonCharts(doneCases);
      body += renderTissueBreakdownSection(doneCases);
      body += renderHistogramsSection(doneCases);
    }
  }

  container.innerHTML = `
    <div class="page-wrap">
      <div class="page-header">
        <div class="page-header-left">
          ${renderLeftSidebarToggle(state.leftSidebarOpen)}
          <div>
            <h1>Results &amp; charts</h1>
            <p>Summary of HU errors, alignment checks, tissue breakdown, and error distributions.</p>
          </div>
        </div>
        <div class="header-actions">
          <button type="button" class="btn btn-secondary" id="btn-rerun-all" ${rerunDisabled ? "disabled" : ""}>
            Re-run
          </button>
          <button type="button" class="btn btn-secondary" id="btn-export-csv" ${exportDisabled ? "disabled" : ""}>
            ${Icons.download}
            <span>Export CSV</span>
          </button>
          <button type="button" class="btn btn-primary" id="btn-export-pdf" ${exportDisabled ? "disabled" : ""}>
            ${Icons.download}
            <span>Export PDF</span>
          </button>
        </div>
      </div>
      ${body}
    </div>`;

  bindLeftSidebarToggle(container, actions);
  container.querySelector("#btn-rerun-all")?.addEventListener("click", () => {
    actions.rerunCurrent();
  });
  container.querySelector("#btn-export-csv")?.addEventListener("click", () => {
    actions.downloadCsv();
  });
  container.querySelector("#btn-export-pdf")?.addEventListener("click", (evt) => {
    actions.downloadPdf(evt.currentTarget);
  });
  container.querySelectorAll("[data-sort]").forEach((th) => {
    th.addEventListener("click", () => {
      actions.sortResults(th.getAttribute("data-sort"));
    });
  });
  bindGuideToggle(
    container,
    "metric-guide",
    (isOpen) => {
      state.guideOpen = isOpen;
    },
    METRIC_GUIDE_HINT
  );
  bindGuideToggle(
    container,
    "alignment-guide",
    (isOpen) => {
      state.alignmentGuideOpen = isOpen;
    },
    ALIGNMENT_GUIDE_HINT
  );
  container.querySelectorAll("[data-open-case]").forEach((row) => {
    row.addEventListener("click", () => {
      actions.openCase(row.getAttribute("data-open-case"));
    });
  });
}
