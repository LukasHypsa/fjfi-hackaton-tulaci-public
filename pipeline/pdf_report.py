"""Multi-page clinical PDF summary report and cohort charts (Matplotlib).

Inputs are case summaries from :func:`pipeline.case_summary.build_case_summary`
(the viewer passes its ``meta.json`` dicts, which hold the same keys). Used by
``validate-sct`` and by the viewer's *Export PDF* button.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib.image as mpimg
from matplotlib.axes import Axes
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure

from pipeline.case_summary import cohort_metric_mean, mean_or_none
from pipeline.constants import PIPELINE_VERSION

__all__ = ["build_summary_figure", "build_summary_pdf", "save_histogram_figure"]

# Landscape A4 dimensions in inches for wide tables and 2x3 medical figures.
_PAGE_SIZE: tuple[float, float] = (11.69, 8.27)
_TEXT_DARK = "#1c1917"
_TEXT_MUTED = "#57534e"
_BORDER = "#d6d3d1"
_BG_ALT = "#fafaf9"
_BG_HEADER = "#f5f5f4"
_ACCENT = "#2554b0"
_BAR_MUTED = "#a8a29e"

_VERDICT_COLORS: dict[str, str] = {
    "good": "#15803d",
    "fair": "#b45309",
    "poor": "#b91c1c",
    "unknown": "#57534e",
}


def _fmt(val: Any, decimals: int = 1, *, signed: bool = False) -> str:
    """Format a numeric metric cleanly for PDF tables and labels."""
    if val is None:
        return "-"
    num = float(val)
    text = f"{num:.{decimals}f}"
    return f"+{text}" if signed and num > 0 else text


# Numeric columns of the two summary tables: (metrics key, decimals, signed).
_HU_TABLE_KEYS: tuple[tuple[str, int, bool], ...] = (
    ("mae_hu", 1, False),
    ("mean_error_hu", 1, True),
    ("std_hu", 1, False),
    ("rmse_hu", 1, False),
    ("p95_abs_hu", 1, False),
    ("psnr_db", 2, False),
    ("ssim", 4, False),
)
_ALIGNMENT_TABLE_KEYS: tuple[tuple[str, int, bool], ...] = (
    ("mda_mm", 2, False),
    ("dsc", 3, False),
    ("translation_norm_mm", 2, False),
    ("rotation_max_deg", 2, False),
)


def _metric_cells(
    metrics: dict[str, Any], keys: Sequence[tuple[str, int, bool]]
) -> list[str]:
    """Format one case's values for the numeric columns described by *keys*."""
    return [_fmt(metrics.get(key), dec, signed=signed) for key, dec, signed in keys]


def _mean_cells(
    cases: Sequence[dict[str, Any]], keys: Sequence[tuple[str, int, bool]]
) -> list[str]:
    """Format the cohort mean of each numeric column described by *keys*."""
    return [
        _fmt(cohort_metric_mean(cases, key), dec, signed=signed)
        for key, dec, signed in keys
    ]


def _draw_metric_table(
    axis: Axes,
    *,
    columns: Sequence[str],
    rows: Sequence[Sequence[str]],
    col_widths: Sequence[float],
    has_mean: bool,
    left_columns: frozenset[int],
    verdict_column: int | None = None,
    verdict_levels: Sequence[str] = (),
) -> None:
    """Draw a styled summary table; the last row is the cohort mean if *has_mean*.

    Args:
        left_columns: Column indices aligned left (all others align right).
        verdict_column: Column whose data cells are colored by *verdict_levels*.
        verdict_levels: Verdict level (``good`` / ``fair`` / ...) per case row.
    """
    axis.axis("off")
    table = axis.table(
        cellText=rows,
        colLabels=columns,
        colWidths=col_widths,
        loc="upper center",
        cellLoc="right",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(8.0)
    # Shrink row height for large cohorts so the table keeps its fixed box.
    row_scale = 1.22 if len(rows) <= 7 else max(1.0, 8.2 / len(rows))
    table.scale(1.0, row_scale)

    for (r_idx, c_idx), cell in table.get_celld().items():
        text = cell.get_text()
        cell.set_edgecolor(_BORDER)
        cell.set_linewidth(0.6)
        if r_idx == 0:
            cell.set_facecolor(_BG_HEADER)
            text.set_weight("bold")
            text.set_color(_TEXT_MUTED)
            text.set_ha("left" if c_idx in left_columns else "right")
            continue

        data_idx = r_idx - 1
        is_mean_row = has_mean and data_idx == len(rows) - 1
        if is_mean_row:
            cell.set_facecolor(_BG_HEADER)
            text.set_weight("bold")
        else:
            cell.set_facecolor(_BG_ALT if data_idx % 2 == 1 else "#ffffff")
        text.set_color(_TEXT_DARK)

        if c_idx in left_columns:
            text.set_ha("left")
        if c_idx == verdict_column and not is_mean_row:
            level = verdict_levels[data_idx]
            text.set_color(_VERDICT_COLORS.get(level, _TEXT_DARK))
            text.set_weight("bold")


def _draw_cohort_table(axis: Axes, cases: Sequence[dict[str, Any]]) -> None:
    """Render the Image & HU Similarity cohort metrics table."""
    columns = [
        "Case",
        "MAE\n(HU)",
        "Bias\n(HU)",
        "Std\n(HU)",
        "RMSE\n(HU)",
        "P95\n(HU)",
        "PSNR\n(dB)",
        "SSIM",
        "Verdict",
    ]
    rows = [
        [
            str(meta["label"]),
            *_metric_cells(meta["metrics"], _HU_TABLE_KEYS),
            str(meta["verdict"]["label"]),
        ]
        for meta in cases
    ]
    has_mean = len(cases) > 1
    if has_mean:
        rows.append(["Cohort Mean", *_mean_cells(cases, _HU_TABLE_KEYS), ""])

    verdict_column = len(columns) - 1
    _draw_metric_table(
        axis,
        columns=columns,
        rows=rows,
        col_widths=[0.15, 0.10, 0.10, 0.10, 0.10, 0.10, 0.10, 0.11, 0.14],
        has_mean=has_mean,
        left_columns=frozenset({0, verdict_column}),
        verdict_column=verdict_column,
        verdict_levels=[str(meta["verdict"].get("level", "unknown")) for meta in cases],
    )


def _draw_alignment_table(axis: Axes, cases: Sequence[dict[str, Any]]) -> None:
    """Render the separate Registration Accuracy table (MDA, DSC)."""
    columns = [
        "Case",
        "MDA (bone)\n(mm)",
        "DSC (bone)",
        "Applied Shift\n(mm)",
        "Applied Rot.\n(deg)",
    ]
    rows = [
        [str(meta["label"]), *_metric_cells(meta["metrics"], _ALIGNMENT_TABLE_KEYS)]
        for meta in cases
    ]
    has_mean = len(cases) > 1
    if has_mean:
        rows.append(["Cohort Mean", *_mean_cells(cases, _ALIGNMENT_TABLE_KEYS)])

    _draw_metric_table(
        axis,
        columns=columns,
        rows=rows,
        col_widths=[0.24, 0.19, 0.19, 0.19, 0.19],
        has_mean=has_mean,
        left_columns=frozenset({0}),
    )


def _set_chart_title(axis: Axes, title: str) -> None:
    """Apply the shared left-aligned bold chart title style."""
    axis.set_title(
        title, fontsize=9.5, fontweight="bold", color=_TEXT_DARK, loc="left", pad=8
    )


def _style_bar_axis(axis: Axes) -> None:
    """Hide the top/right spines and mute the axis colors of a bar chart."""
    axis.spines["top"].set_visible(False)
    axis.spines["right"].set_visible(False)
    axis.spines["left"].set_color(_BORDER)
    axis.spines["bottom"].set_color(_BORDER)
    axis.tick_params(axis="x", labelsize=7.5, colors=_TEXT_MUTED)
    axis.tick_params(axis="y", length=0)


def _draw_metric_bars(
    axis: Axes,
    cases: Sequence[dict[str, Any]],
    *,
    key: str,
    title: str,
    unit: str,
    decimals: int,
    higher_is_better: bool,
) -> None:
    """Draw a clean horizontal comparison bar chart for one cohort metric."""
    labels = [str(c["label"]) for c in cases]
    values = [float(c["metrics"][key]) for c in cases]
    best_val = max(values) if higher_is_better else min(values)
    colors = [
        _ACCENT if (len(values) > 1 and abs(v - best_val) < 1e-9) else _BAR_MUTED
        for v in values
    ]
    y_pos = list(range(len(labels)))
    axis.barh(y_pos, values, height=0.58, color=colors)
    axis.invert_yaxis()
    axis.set_yticks(y_pos)
    axis.set_yticklabels(labels, fontsize=8, color=_TEXT_DARK)
    _set_chart_title(axis, f"{title} ({unit})" if unit else title)

    if key == "ssim":
        lo = max(0.0, min(values) - 0.08)
        axis.set_xlim(lo, 1.03)
    else:
        axis.set_xlim(0.0, max(1.0, max(values)) * 1.24)

    if len(values) > 1:
        mean_val = cohort_metric_mean(cases, key)
        axis.axvline(mean_val, color=_TEXT_MUTED, linestyle="--", linewidth=1.0)

    span = axis.get_xlim()[1] - axis.get_xlim()[0]
    for idx, val in enumerate(values):
        axis.text(
            val + span * 0.02,
            idx,
            _fmt(val, decimals),
            va="center",
            ha="left",
            fontsize=8,
            color=_TEXT_DARK,
        )

    _style_bar_axis(axis)


def _draw_tissue_bars(axis: Axes, cases: Sequence[dict[str, Any]]) -> None:
    """Draw mean MAE across Lung, Soft tissue, and Bone density bands."""
    order = (
        ("lung", "Lung / Low"),
        ("soft_tissue", "Soft tissue"),
        ("bone", "Bone / High"),
    )
    labels: list[str] = []
    means: list[float] = []
    biases: list[float | None] = []
    for key, short_label in order:
        items = [
            item
            for meta in cases
            for item in meta.get("tissue_breakdown", [])
            if item.get("key") == key and item.get("mae_hu") is not None
        ]
        if items:
            labels.append(short_label)
            means.append(float(mean_or_none(item["mae_hu"] for item in items)))
            biases.append(mean_or_none(item.get("mean_error_hu") for item in items))

    if not labels:
        axis.axis("off")
        return

    y_pos = list(range(len(labels)))
    bar_colors = ["#64748b", _ACCENT, "#44403c"][: len(labels)]
    axis.barh(y_pos, means, height=0.52, color=bar_colors)
    axis.invert_yaxis()
    axis.set_yticks(y_pos)
    axis.set_yticklabels(labels, fontsize=8, color=_TEXT_DARK)
    _set_chart_title(axis, "Mean MAE by Tissue Type (HU)")
    max_x = max(10.0, max(means)) * 1.38
    axis.set_xlim(0.0, max_x)

    for idx, (mae, bias) in enumerate(zip(means, biases, strict=True)):
        bias_part = f" (bias {bias:+.1f})" if bias is not None else ""
        axis.text(
            mae + max_x * 0.02,
            idx,
            f"{mae:.1f} HU{bias_part}",
            va="center",
            ha="left",
            fontsize=7.5,
            color=_TEXT_DARK,
        )

    _style_bar_axis(axis)


def build_summary_figure(cases: Sequence[dict[str, Any]]) -> Figure:
    """Build the cohort overview page: metric tables plus comparison bar charts.

    This is page 1 of the PDF report; ``validate-sct`` also saves it as a PNG.

    Raises:
        ValueError: If *cases* is empty.
    """
    if not cases:
        raise ValueError("Cannot build a cohort summary with no cases.")
    fig = Figure(figsize=_PAGE_SIZE, facecolor="#ffffff")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    fig.text(
        0.04,
        0.945,
        "Synthetic CT Validation Summary Report",
        fontsize=16,
        fontweight="bold",
        color=_TEXT_DARK,
    )
    fig.text(
        0.04,
        0.912,
        f"Generated {stamp}   |   {len(cases)} case(s) evaluated   |   "
        f"Pipeline v{PIPELINE_VERSION}",
        fontsize=9,
        color=_TEXT_MUTED,
    )
    # Two lines: as one line the footer ran past the right edge of the page.
    fig.text(
        0.04,
        0.012,
        "Methods: 4-stage 6-DOF rigid registration (bone centroid, bone distance map, "
        "Mattes MI, correlation) on ROI; body mask > -500 HU "
        "(tissue breakdown: > -950 HU, keeps lung);\n"
        "bone MDA/DSC validate alignment (AAPM TG-132); PSNR/SSIM on [-1000, 3000] HU.",
        fontsize=7.2,
        color=_TEXT_MUTED,
        va="bottom",
        linespacing=1.4,
    )

    fig.text(
        0.04,
        0.875,
        "1. Image & HU Similarity (Dosimetric Quality)",
        fontsize=9.5,
        fontweight="bold",
        color=_TEXT_DARK,
    )
    table_ax = fig.add_axes([0.04, 0.65, 0.92, 0.215])
    _draw_cohort_table(table_ax, cases)

    fig.text(
        0.04,
        0.618,
        "2. Registration Accuracy (AAPM TG-132 — Bone MDA & DSC)",
        fontsize=9.5,
        fontweight="bold",
        color=_TEXT_DARK,
    )
    align_ax = fig.add_axes([0.04, 0.395, 0.92, 0.215])
    _draw_alignment_table(align_ax, cases)

    mae_ax = fig.add_axes([0.11, 0.085, 0.23, 0.245])
    _draw_metric_bars(
        mae_ax,
        cases,
        key="mae_hu",
        title="Mean Absolute Error",
        unit="HU",
        decimals=1,
        higher_is_better=False,
    )

    ssim_ax = fig.add_axes([0.42, 0.085, 0.23, 0.245])
    _draw_metric_bars(
        ssim_ax,
        cases,
        key="ssim",
        title="3D Structural Similarity",
        unit="",
        decimals=4,
        higher_is_better=True,
    )

    tissue_ax = fig.add_axes([0.73, 0.085, 0.23, 0.245])
    _draw_tissue_bars(tissue_ax, cases)
    return fig


def _render_patient_page(
    pdf: PdfPages,
    meta: dict[str, Any],
    heatmap_path: Path | None,
) -> None:
    """Build one dedicated diagnostic page per patient with heatmap image & details."""
    fig = Figure(figsize=_PAGE_SIZE, facecolor="#ffffff")
    m = meta["metrics"]
    v = meta["verdict"]
    verdict_color = _VERDICT_COLORS.get(str(v.get("level", "unknown")), _TEXT_DARK)

    fig.text(
        0.04,
        0.945,
        f"{meta['label']}  —  {v['label']}",
        fontsize=14,
        fontweight="bold",
        color=verdict_color,
    )
    fig.text(
        0.04,
        0.915,
        f"MAE {m['mae_hu']:.1f} HU  |  Bias {m['mean_error_hu']:+.1f} HU  |  "
        f"Std {m['std_hu']:.1f} HU  |  RMSE {m['rmse_hu']:.1f} HU  |  "
        f"P95 {m['p95_abs_hu']:.1f} HU  |  PSNR {_fmt(m['psnr_db'], 2)} dB  |  "
        f"SSIM {m['ssim']:.4f}",
        fontsize=8.8,
        color=_TEXT_DARK,
    )

    if heatmap_path is not None and heatmap_path.is_file():
        img_ax = fig.add_axes([0.03, 0.20, 0.94, 0.69])
        img_ax.axis("off")
        img_ax.imshow(mpimg.imread(str(heatmap_path)))
    else:
        placeholder_ax = fig.add_axes([0.04, 0.25, 0.92, 0.60])
        placeholder_ax.axis("off")
        placeholder_ax.text(
            0.5,
            0.5,
            "Diagnostic heatmap image unavailable for this case.",
            ha="center",
            va="center",
            fontsize=10,
            color=_TEXT_MUTED,
        )

    # Compact footer details: tissue breakdown + registration vector
    tissues = meta.get("tissue_breakdown", [])
    tissue_parts = [
        f"{t.get('label', t.get('key', 'Tissue'))}: MAE {_fmt(t.get('mae_hu'), 1)} HU "
        f"(bias {_fmt(t.get('mean_error_hu'), 1, signed=True)}, "
        f"P95 {_fmt(t.get('p95_abs_hu'), 1)}, {_fmt(t.get('share_pct'), 1)}% vol)"
        for t in tissues
        if t.get("mae_hu") is not None
    ]
    tx = m.get("translation_mm", [0.0, 0.0, 0.0])
    rx = m.get("rotation_deg", [0.0, 0.0, 0.0])
    reg_line = (
        f"Rigid Registration: shift {m['translation_norm_mm']:.2f} mm "
        f"({tx[0]:+.2f}, {tx[1]:+.2f}, {tx[2]:+.2f}) mm   |   "
        f"rotation ({rx[0]:+.2f}, {rx[1]:+.2f}, {rx[2]:+.2f}) deg   |   "
        f"ROI {m['roi_volume_pct']:.1f}% of full pCT"
    )
    align_parts: list[str] = []
    if m.get("mda_mm") is not None:
        align_parts.append(f"MDA (bone) {_fmt(m.get('mda_mm'), 2)} mm")
    if m.get("dsc") is not None:
        align_parts.append(f"DSC (bone) {_fmt(m.get('dsc'), 3)}")

    if tissue_parts:
        fig.text(
            0.04,
            0.145,
            "Tissue-type HU error breakdown:",
            fontsize=8.5,
            fontweight="bold",
            color=_TEXT_DARK,
        )
        fig.text(
            0.04,
            0.115,
            "   |   ".join(tissue_parts),
            fontsize=7.8,
            color=_TEXT_MUTED,
        )
    if align_parts:
        fig.text(
            0.04,
            0.075,
            "Registration Accuracy (AAPM TG-132): " + "   |   ".join(align_parts),
            fontsize=8.0,
            fontweight="bold",
            color=_TEXT_DARK,
        )
    fig.text(0.04, 0.038, reg_line, fontsize=7.8, color=_TEXT_MUTED)

    pdf.savefig(fig, dpi=150)


def build_summary_pdf(
    entries: Sequence[tuple[dict[str, Any], Path | None]],
) -> bytes:
    """Generate a multi-page summarizing PDF (cohort stats + per-patient pages).

    Args:
        entries: Sequence of ``(case_summary, heatmap_png | None)`` pairs. Each
            patient gets its own page, with the 2x3 diagnostic heatmap PNG
            embedded when the path is given and exists.

    Returns:
        Raw PDF bytes ready to stream or save to disk.

    Raises:
        ValueError: If *entries* is empty.
    """
    if not entries:
        raise ValueError("Cannot generate a PDF report with no completed cases.")

    cases = [meta for meta, _ in entries]
    buf = io.BytesIO()
    with PdfPages(buf) as pdf:
        pdf.savefig(build_summary_figure(cases), dpi=150)
        for meta, heatmap_path in entries:
            _render_patient_page(pdf, meta, heatmap_path)
    return buf.getvalue()


def _draw_case_histogram(axis: Axes, case: dict[str, Any]) -> None:
    """Draw one case's body HU-error histogram (bars, outline, zero line)."""
    hist = case["histogram"]
    counts = hist["counts"]
    min_hu, max_hu = float(hist["min_hu"]), float(hist["max_hu"])
    bin_width = (max_hu - min_hu) / len(counts)
    centers = [min_hu + (i + 0.5) * bin_width for i in range(len(counts))]

    axis.bar(centers, counts, width=bin_width * 0.95, color=_BORDER)
    axis.plot(centers, counts, color=_ACCENT, linewidth=1.3)
    axis.axvline(0.0, color=_TEXT_MUTED, linestyle="--", linewidth=0.9)
    axis.set_xlim(min_hu, max_hu)
    axis.set_yticks([])
    _set_chart_title(
        axis, f"{case['label']}   MAE {_fmt(case['metrics'].get('mae_hu'), 1)} HU"
    )
    _style_bar_axis(axis)


def save_histogram_figure(cases: Sequence[dict[str, Any]], path: Path) -> Path:
    """Save a grid of per-case body HU-error histograms (sCT - pCT) as a PNG.

    Mirrors the viewer's *HU difference histograms* panel: inside the body mask
    only, binned over the fixed range stored in each case's ``histogram``.

    Returns:
        The written *path* (parent directories are created automatically).

    Raises:
        ValueError: If no case carries histogram counts.
    """
    with_hist = [c for c in cases if c.get("histogram", {}).get("counts")]
    if not with_hist:
        raise ValueError("Cannot plot histograms: no case has histogram counts.")

    n_cols = min(3, len(with_hist))
    n_rows = -(-len(with_hist) // n_cols)  # ceiling division
    fig = Figure(figsize=(4.0 * n_cols, 2.6 * n_rows + 0.7), facecolor="#ffffff")
    min_hu = with_hist[0]["histogram"]["min_hu"]
    max_hu = with_hist[0]["histogram"]["max_hu"]
    fig.suptitle(
        f"HU difference histograms (sCT - pCT), inside body only, "
        f"{min_hu:+.0f} to {max_hu:+.0f} HU",
        fontsize=11,
        fontweight="bold",
        color=_TEXT_DARK,
    )
    for idx, case in enumerate(with_hist):
        _draw_case_histogram(fig.add_subplot(n_rows, n_cols, idx + 1), case)
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.94))

    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=120)
    return path
