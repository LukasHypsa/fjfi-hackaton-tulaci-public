/** Client application store, clinical presets, and formatting helpers. */

export const WINDOW_PRESETS = {
  soft: { label: "Soft tissue (W400 / L40)", min: -160, max: 240 },
  lung: { label: "Lung (W1500 / L-600)", min: -1350, max: 150 },
  bone: { label: "Bone (W1800 / L400)", min: -500, max: 1300 },
};

export const TABLE_COLUMNS = [
  { key: "mae_hu", label: "MAE", unit: "HU", decimals: 1, dir: "lower", tip: "Average absolute HU difference inside the body." },
  { key: "mean_error_hu", label: "Bias", unit: "HU", decimals: 1, dir: "zero", signed: true, tip: "Average signed difference (sCT minus pCT). Positive means sCT reads higher." },
  { key: "std_hu", label: "Std", unit: "HU", decimals: 1, dir: "lower", tip: "Standard deviation (spread) of HU errors inside the body." },
  { key: "rmse_hu", label: "RMSE", unit: "HU", decimals: 1, dir: "lower", tip: "Root-mean-square HU error inside the body (weights big outliers more than MAE)." },
  { key: "p95_abs_hu", label: "P95 |HU|", unit: "HU", decimals: 1, dir: "lower", tip: "95% of body voxels have an error at or below this number." },
  { key: "psnr_db", label: "PSNR", unit: "dB", decimals: 2, dir: "higher", tip: "Peak signal-to-noise ratio across the 4000 HU CT range. Higher is better." },
  { key: "ssim", label: "SSIM", unit: "", decimals: 4, dir: "higher", tip: "3D structural similarity inside the body (1.0 = exact match)." },
];

export const ALIGNMENT_COLUMNS = [
  { key: "mda_mm", label: "MDA", unit: "mm", decimals: 2, dir: "lower", tip: "Average gap (mm) between pCT and sCT bone surfaces (HU > 150). Lower is better." },
  { key: "dsc", label: "DSC", unit: "", decimals: 3, dir: "higher", tip: "3D overlap of bone regions (HU > 150) after alignment (1.0 = exact overlap)." },
  { key: "translation_norm_mm", label: "Applied Shift", unit: "mm", decimals: 2, dir: null, tip: "Total shift (mm) applied to line up sCT with pCT (for reference only)." },
  { key: "rotation_max_deg", label: "Applied Rot.", unit: "\u00b0", decimals: 2, dir: null, tip: "Largest rotation angle applied to align the scans (for reference only)." },
];

/** Fresh application state: selected folders, run progress, cases, and viewer settings. */
export function createInitialState() {
  return {
    view: "data", // "data" | "results" | "inspect"
    info: null,
    bootError: null, // Message shown when the initial server requests fail.
    inputMode: "cohort", // "cohort" | "pair"
    cohort: {
      pctDir: "",
      sctDir: "",
      pairs: [],
      checkedIds: new Set(),
      unmatchedPct: [],
      unmatchedSct: [],
      ambiguous: [],
      error: null,
      scanning: false,
    },
    singlePair: {
      pctDir: "",
      sctDir: "",
      label: "",
      pair: null,
      error: null,
      scanning: false,
    },
    running: false,
    runId: null,
    runStartedAt: null,
    lastRunPairs: [],
    cases: [],
    caseDetails: new Map(),
    selectedCaseId: null,
    sortCol: "case_id",
    sortAsc: true,
    guideOpen: false,
    alignmentGuideOpen: false,
    leftSidebarOpen: true,
    rightSidebarOpen: true,
    viewer: {
      layout: "compare", // "compare" | "quad"
      plane: "axial", // "axial" | "coronal" | "sagittal"
      windowPreset: "soft",
      customWindow: [-160, 240],
      diffRange: 200,
      diffThreshold: 40,
      quadBase: "reference", // "reference" | "evaluated"
      overlayOpacity: 0.65,
      contextOn: false,
      enable3D: true,
      zoom: 1.0,
      dragMode: "contrast", // "contrast" | "pan"
    },
  };
}

/**
 * Escape a value for safe use in HTML text and quoted attributes.
 * @param {unknown} value `null` and `undefined` become "".
 * @returns {string}
 */
export function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Fixed-decimal number text, or an em dash for a missing or non-finite value.
 * @param {number | string | null | undefined} value
 * @param {number} [decimals]
 * @param {boolean} [signed] Prefix positive values with "+".
 * @returns {string}
 */
export function formatNumber(value, decimals = 1, signed = false) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) {
    return "\u2014";
  }
  const num = Number(value);
  const fixed = num.toFixed(decimals);
  return signed && num > 0 ? `+${fixed}` : fixed;
}

/** Elapsed time as "12.3 s" or "2 min 5 s". */
export function formatElapsed(seconds) {
  const s = Math.max(0, Number(seconds || 0));
  if (s < 60) return `${s.toFixed(1)} s`;
  const mins = Math.floor(s / 60);
  const rem = Math.round(s % 60);
  return `${mins} min ${rem} s`;
}

/** Short local date and time ("Dec 5, 07:47 PM") for an ISO timestamp. */
export function formatTimestamp(isoString) {
  if (!isoString) return "";
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return isoString;
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Good / acceptable limits per metric, shared by cell coloring and the guides.
 * `better` says which way is good: "lower", "higher", or "zero" (closest to 0).
 * `decimals` only controls how the limits are printed in the guide tables.
 */
export const METRIC_THRESHOLDS = {
  mae_hu: { better: "lower", good: 30, fair: 55, unit: "HU", decimals: 0 },
  mean_error_hu: { better: "zero", good: 10, fair: 25, unit: "HU", decimals: 0 },
  psnr_db: { better: "higher", good: 32, fair: 28, unit: "dB", decimals: 0 },
  ssim: { better: "higher", good: 0.9, fair: 0.85, unit: "", decimals: 2 },
  mda_mm: { better: "lower", good: 1.0, fair: 2.0, unit: "mm", decimals: 1 },
  dsc: { better: "higher", good: 0.85, fair: 0.75, unit: "", decimals: 2 },
};

/**
 * CSS level class (`level-good` / `level-fair` / `level-poor`) for a metric value,
 * or "" when the metric has no thresholds or the value is missing.
 * @param {string} key Metric key, e.g. "mae_hu".
 * @param {number | null | undefined} value
 * @returns {string}
 */
export function thresholdClass(key, value) {
  const t = METRIC_THRESHOLDS[key];
  if (!t || value === null || value === undefined || !Number.isFinite(Number(value))) {
    return "";
  }
  const v = Number(value);
  let level;
  if (t.better === "higher") {
    level = v >= t.good ? "good" : v >= t.fair ? "fair" : "poor";
  } else {
    const score = t.better === "zero" ? Math.abs(v) : v;
    level = score <= t.good ? "good" : score <= t.fair ? "fair" : "poor";
  }
  return `level-${level}`;
}

/**
 * HTML labels for the Good / Acceptable / Needs review guide columns of a metric.
 * @param {string} key Metric key present in {@link METRIC_THRESHOLDS}.
 * @returns {[string, string, string]}
 */
export function thresholdBandLabels(key) {
  const t = METRIC_THRESHOLDS[key];
  const num = (x) => x.toFixed(t.decimals);
  const unit = t.unit ? ` ${t.unit}` : "";
  const good = num(t.good);
  const fair = num(t.fair);
  if (t.better === "zero") {
    return [
      `&minus;${good} to +${good}${unit}`,
      `&plusmn;${good} to &plusmn;${fair}${unit}`,
      `Beyond &plusmn;${fair}${unit}`,
    ];
  }
  if (t.better === "higher") {
    return [`&ge; ${good}${unit}`, `${fair} &ndash; ${good}${unit}`, `&lt; ${fair}${unit}`];
  }
  return [`&le; ${good}${unit}`, `${good} &ndash; ${fair}${unit}`, `&gt; ${fair}${unit}`];
}

/** Last *segments* parts of a file path, joined with "/" (for compact table cells). */
export function shortTail(pathStr, segments = 2) {
  if (!pathStr) return "";
  const parts = pathStr.split(/[\\/]+/).filter(Boolean);
  return parts.slice(-segments).join("/");
}

