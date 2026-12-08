/** Clean offline inline-SVG clinical charts for cohort evaluation. */

import { escapeHtml, formatNumber } from "./state.js";

function renderMetricBarChart(doneCases, config) {
  const { key, title, unit, decimals, direction, minDomain } = config;
  const rows = doneCases
    .map((c) => ({
      id: c.case_id,
      label: c.label,
      val: Number(c.metrics?.[key]),
    }))
    .filter((r) => Number.isFinite(r.val));

  if (!rows.length) return "";

  const vals = rows.map((r) => r.val);
  const meanVal = vals.reduce((a, b) => a + b, 0) / vals.length;
  const bestVal = direction === "higher" ? Math.max(...vals) : Math.min(...vals);

  let lo = minDomain ?? 0;
  let hi = Math.max(...vals);
  if (key === "ssim") {
    lo = Math.max(0, Math.floor((Math.min(...vals) - 0.05) * 20) / 20);
    hi = 1.0;
  } else if (key === "psnr_db") {
    lo = Math.max(0, Math.floor((Math.min(...vals) - 4) / 5) * 5);
    hi = Math.ceil((Math.max(...vals) + 2) / 5) * 5;
  } else {
    hi = Math.max(10, hi * 1.18);
  }
  const span = Math.max(1e-6, hi - lo);

  const width = 320;
  const padLeft = 74;
  const padRight = 54;
  const padTop = 10;
  const rowH = 26;
  const barH = 14;
  const plotW = width - padLeft - padRight;
  const plotH = rows.length * rowH;
  const height = padTop + plotH + 24;

  const toX = (v) => padLeft + Math.max(0, Math.min(1, (v - lo) / span)) * plotW;
  const meanX = toX(meanVal);

  const barsSvg = rows
    .map((r, idx) => {
      const y = padTop + idx * rowH;
      const barW = Math.max(2, toX(r.val) - padLeft);
      const isBest = Math.abs(r.val - bestVal) < 1e-9 && rows.length > 1;
      const fill = isBest ? "#2554b0" : "#a8a29e";
      const valText = formatNumber(r.val, decimals);
      const shortLabel = r.label.length > 11 ? `${r.label.slice(0, 10)}\u2026` : r.label;
      return `
        <g>
          <text x="${padLeft - 8}" y="${y + barH / 2 + 4}" text-anchor="end" font-size="11" fill="#57534e">${escapeHtml(shortLabel)}</text>
          <rect x="${padLeft}" y="${y}" width="${barW.toFixed(1)}" height="${barH}" rx="2" fill="${fill}" />
          <text x="${(padLeft + barW + 6).toFixed(1)}" y="${y + barH / 2 + 4}" font-size="11" font-weight="${isBest ? "600" : "400"}" fill="#1c1917">${valText}</text>
        </g>`;
    })
    .join("");

  const meanLine =
    rows.length > 1
      ? `<line x1="${meanX.toFixed(1)}" y1="${padTop - 2}" x2="${meanX.toFixed(1)}" y2="${padTop + plotH}" stroke="#44403c" stroke-width="1" stroke-dasharray="3,2" />`
      : "";

  const meanText =
    rows.length > 1
      ? `Mean ${formatNumber(meanVal, decimals)}${unit ? ` ${unit}` : ""}`
      : `${direction === "higher" ? "Higher is better" : "Lower is better"}`;

  return `
    <div class="panel chart-box">
      <div class="chart-head">
        <span class="chart-title">${escapeHtml(title)}${unit ? ` (${escapeHtml(unit)})` : ""}</span>
        <span class="chart-note tabular">${escapeHtml(meanText)}</span>
      </div>
      <svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(title)} comparison">
        <line x1="${padLeft}" y1="${padTop + plotH}" x2="${padLeft + plotW}" y2="${padTop + plotH}" stroke="#e7e5e4" stroke-width="1" />
        ${barsSvg}
        ${meanLine}
        <text x="${padLeft}" y="${height - 6}" font-size="10" fill="#78716c">${formatNumber(lo, key === "ssim" ? 2 : 0)}</text>
        <text x="${padLeft + plotW}" y="${height - 6}" text-anchor="end" font-size="10" fill="#78716c">${formatNumber(hi, key === "ssim" ? 2 : 0)}</text>
      </svg>
    </div>`;
}

/**
 * Row of MAE / SSIM / PSNR bar charts comparing the finished cases.
 * @param {Array<object>} doneCases Finished case summaries.
 * @returns {string} HTML, or "" when there are no cases.
 */
export function renderCohortComparisonCharts(doneCases) {
  if (!doneCases.length) return "";
  return `
    <section aria-label="Metric comparison charts">
      <div class="charts-row">
        ${renderMetricBarChart(doneCases, {
          key: "mae_hu",
          title: "Mean Absolute Error",
          unit: "HU",
          decimals: 1,
          direction: "lower",
          minDomain: 0,
        })}
        ${renderMetricBarChart(doneCases, {
          key: "ssim",
          title: "Structural Similarity",
          unit: "",
          decimals: 4,
          direction: "higher",
        })}
        ${renderMetricBarChart(doneCases, {
          key: "psnr_db",
          title: "Peak Signal-to-Noise",
          unit: "dB",
          decimals: 2,
          direction: "higher",
        })}
      </div>
    </section>`;
}

/**
 * Average each tissue band's MAE, bias, P95, and volume share across cases,
 * skipping missing values. Bands come back in lung, soft tissue, bone order.
 * @param {Array<object>} doneCases Finished case summaries.
 * @returns {Array<object>}
 */
export function aggregateTissueBreakdown(doneCases) {
  const order = ["lung", "soft_tissue", "bone"];
  const map = new Map();
  for (const c of doneCases) {
    for (const item of c.tissue_breakdown || []) {
      if (!map.has(item.key)) {
        map.set(item.key, {
          key: item.key,
          label: item.label,
          range_label: item.range_label,
          maes: [],
          biases: [],
          p95s: [],
          shares: [],
        });
      }
      const bucket = map.get(item.key);
      if (item.mae_hu !== null && item.mae_hu !== undefined) bucket.maes.push(Number(item.mae_hu));
      if (item.mean_error_hu !== null && item.mean_error_hu !== undefined) bucket.biases.push(Number(item.mean_error_hu));
      if (item.p95_abs_hu !== null && item.p95_abs_hu !== undefined) bucket.p95s.push(Number(item.p95_abs_hu));
      if (item.share_pct !== null && item.share_pct !== undefined) bucket.shares.push(Number(item.share_pct));
    }
  }
  const avg = (arr) => (arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : null);
  return order
    .filter((k) => map.has(k))
    .map((k) => {
      const b = map.get(k);
      return {
        key: b.key,
        label: b.label,
        range_label: b.range_label,
        mae_hu: avg(b.maes),
        mean_error_hu: avg(b.biases),
        p95_abs_hu: avg(b.p95s),
        share_pct: avg(b.shares),
      };
    });
}

/**
 * "Error by tissue type" panel: MAE bar chart plus a per-band table.
 * @param {Array<object>} doneCases Finished case summaries.
 * @returns {string} HTML, or "" when no case has a tissue breakdown.
 */
export function renderTissueBreakdownSection(doneCases) {
  const summary = aggregateTissueBreakdown(doneCases);
  if (!summary.length) return "";

  const maxMae = Math.max(20, ...summary.map((s) => Number(s.mae_hu || 0))) * 1.2;
  const width = 460;
  const padLeft = 132;
  const padRight = 68;
  const padTop = 12;
  const rowH = 38;
  const barH = 18;
  const plotW = width - padLeft - padRight;
  const height = padTop + summary.length * rowH + 22;

  const colors = {
    lung: "#64748b",
    soft_tissue: "#2554b0",
    bone: "#44403c",
  };

  const barsSvg = summary
    .map((s, idx) => {
      const y = padTop + idx * rowH;
      const mae = Number(s.mae_hu || 0);
      const barW = Math.max(2, (mae / maxMae) * plotW);
      return `
        <g>
          <text x="${padLeft - 10}" y="${y + 10}" text-anchor="end" font-size="11.5" font-weight="500" fill="#1c1917">${escapeHtml(s.label)}</text>
          <text x="${padLeft - 10}" y="${y + 23}" text-anchor="end" font-size="10" fill="#78716c">${escapeHtml(s.range_label)}</text>
          <rect x="${padLeft}" y="${y + 3}" width="${barW.toFixed(1)}" height="${barH}" rx="2" fill="${colors[s.key] || "#78716c"}" />
          <text x="${(padLeft + barW + 8).toFixed(1)}" y="${y + 16}" font-size="11.5" font-weight="500" fill="#1c1917">${formatNumber(s.mae_hu, 1)} HU</text>
        </g>`;
    })
    .join("");

  const tableRows = summary
    .map(
      (s) => `
      <tr>
        <td>${escapeHtml(s.label)}</td>
        <td class="num">${formatNumber(s.share_pct, 1)} %</td>
        <td class="num">${formatNumber(s.mae_hu, 1)}</td>
        <td class="num">${formatNumber(s.mean_error_hu, 1, true)}</td>
        <td class="num">${formatNumber(s.p95_abs_hu, 1)}</td>
      </tr>`
    )
    .join("");

  const subtitle =
    doneCases.length > 1
      ? "Average HU error across cases, split by pCT tissue type"
      : "HU error split by pCT tissue type";

  return `
    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">Error by tissue type</h2>
        <span class="panel-subtitle">${escapeHtml(subtitle)}</span>
      </div>
      <div class="tissue-grid">
        <div>
          <svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="MAE by tissue type">
            <line x1="${padLeft}" y1="${padTop + summary.length * rowH}" x2="${padLeft + plotW}" y2="${padTop + summary.length * rowH}" stroke="#e7e5e4" stroke-width="1" />
            ${barsSvg}
            <text x="${padLeft}" y="${height - 4}" font-size="10" fill="#78716c">0 HU</text>
            <text x="${padLeft + plotW}" y="${height - 4}" text-anchor="end" font-size="10" fill="#78716c">${formatNumber(maxMae, 0)} HU</text>
          </svg>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Tissue</th>
                <th class="num">Volume</th>
                <th class="num">MAE (HU)</th>
                <th class="num">Bias (HU)</th>
                <th class="num">P95 (HU)</th>
              </tr>
            </thead>
            <tbody>${tableRows}</tbody>
          </table>
        </div>
      </div>
    </section>`;
}

function renderHistogramSvg(hist) {
  const counts = hist?.counts || [];
  if (!counts.length) return "";
  const w = 240;
  const h = 88;
  const padBottom = 16;
  const plotH = h - padBottom;
  const maxCount = Math.max(1, ...counts);
  const barW = w / counts.length;
  const zeroX = ((0 - hist.min_hu) / (hist.max_hu - hist.min_hu)) * w;

  const bars = counts
    .map((count, i) => {
      const barH = (count / maxCount) * (plotH - 4);
      const x = i * barW;
      const y = plotH - barH;
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${Math.max(1, barW - 0.5).toFixed(1)}" height="${barH.toFixed(1)}" fill="#d6d3d1" />`;
    })
    .join("");

  const polyline = counts
    .map((count, i) => {
      const barH = (count / maxCount) * (plotH - 4);
      return `${((i + 0.5) * barW).toFixed(1)},${(plotH - barH).toFixed(1)}`;
    })
    .join(" ");

  return `
    <svg class="chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="HU difference histogram">
      ${bars}
      <polyline fill="none" stroke="#2554b0" stroke-width="1.5" points="${polyline}" />
      <line x1="${zeroX.toFixed(1)}" y1="0" x2="${zeroX.toFixed(1)}" y2="${plotH}" stroke="#78716c" stroke-width="1" stroke-dasharray="2,2" />
      <line x1="0" y1="${plotH}" x2="${w}" y2="${plotH}" stroke="#e7e5e4" stroke-width="1" />
      <text x="0" y="${h - 2}" font-size="10" fill="#78716c">${hist.min_hu}</text>
      <text x="${zeroX.toFixed(1)}" y="${h - 2}" font-size="10" fill="#78716c" text-anchor="middle">0</text>
      <text x="${w}" y="${h - 2}" font-size="10" fill="#78716c" text-anchor="end">+${hist.max_hu} HU</text>
    </svg>`;
}

/**
 * Grid of per-case HU difference histograms.
 * @param {Array<object>} doneCases Finished case summaries.
 * @returns {string} HTML, or "" when no case has a histogram.
 */
export function renderHistogramsSection(doneCases) {
  const withHist = doneCases.filter((c) => c.histogram?.counts?.length);
  if (!withHist.length) return "";

  const items = withHist
    .map((c) => {
      const mae = formatNumber(c.metrics?.mae_hu, 1);
      return `
        <div class="hist-item">
          <div class="hist-item-head">
            <span>${escapeHtml(c.label)}</span>
            <span class="tabular">MAE ${mae} HU</span>
          </div>
          ${renderHistogramSvg(c.histogram)}
        </div>`;
    })
    .join("");

  // Every case is binned on the same server-defined range; read it from the data.
  const { min_hu: minHu, max_hu: maxHu } = withHist[0].histogram;
  const signedHu = (v) => (v < 0 ? `&minus;${Math.abs(v)}` : `+${v}`);

  return `
    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">HU difference histograms (sCT &minus; pCT)</h2>
        <span class="panel-subtitle">Inside body only, shown from ${signedHu(minHu)} to ${signedHu(maxHu)} HU</span>
      </div>
      <div class="hist-grid">${items}</div>
    </section>`;
}

