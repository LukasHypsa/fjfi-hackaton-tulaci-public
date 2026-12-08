"""Cohort reporting: per-patient results, cohort averages, CSV/PDF/PNG exports.

Used by ``pipeline.run`` after Step 5. Kept separate from the orchestrator so the
output format (columns, rounding, layout) can change without touching the
compute/threading code.
"""

from __future__ import annotations

import csv
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from statistics import fmean
from typing import Any

from pipeline.case_summary import mean_or_none
from pipeline.pdf_report import (
    build_summary_figure,
    build_summary_pdf,
    save_histogram_figure,
)
from pipeline.step4_metrics import BODY_THRESHOLD_HU, HU_DATA_RANGE, ValidationMetrics

CSV_FIELDNAMES: tuple[str, ...] = (
    "patient_id",
    "roi_fraction_pct",
    "tx_mm",
    "ty_mm",
    "tz_mm",
    "rx_deg",
    "ry_deg",
    "rz_deg",
    "translation_norm_mm",
    "rotation_max_deg",
    "mda_mm",
    "dsc",
    "mae_hu",
    "mean_error_hu",
    "std_hu",
    "rmse_hu",
    "p95_abs_hu",
    "psnr_db",
    "ssim",
    "lung_mae_hu",
    "soft_tissue_mae_hu",
    "bone_mae_hu",
    "verdict",
    "elapsed_s",
)
_POSE_FIELDNAMES: tuple[str, ...] = (
    "tx_mm",
    "ty_mm",
    "tz_mm",
    "rx_deg",
    "ry_deg",
    "rz_deg",
)


def _translation_norm_mm(translation_mm: tuple[float, float, float]) -> float:
    """Euclidean magnitude of the applied 3D rigid translation (mm)."""
    return math.hypot(*translation_mm)


def _rotation_max_deg(rotation_deg: tuple[float, float, float]) -> float:
    """Maximum absolute rigid rotation angle across X/Y/Z axes (deg)."""
    return max(abs(angle) for angle in rotation_deg)


def _optional_fmean(values: Iterable[float | None]) -> float | None:
    """Return the mean of non-None values, or None if no values are available."""
    present = [v for v in values if v is not None]
    return fmean(present) if present else None


def _fmt_opt(value: float | None, decimals: int, *, missing: str = "-") -> str:
    """Format an optional float to fixed decimals, or *missing* when None."""
    if value is None:
        return missing
    return f"{value:.{decimals}f}"


@dataclass(frozen=True, slots=True)
class PatientReport:
    """Aggregated outputs and runtime for one validated patient pair.

    Attributes:
        case_summary: Rounded metrics, histogram and tissue breakdown from
            :func:`pipeline.case_summary.build_case_summary`; feeds the PDF,
            cohort charts and tissue CSV. Empty when not computed.
    """

    patient_id: int
    roi_volume_fraction: float
    translation_mm: tuple[float, float, float]
    rotation_deg: tuple[float, float, float]
    metrics: ValidationMetrics
    heatmap_path: Path
    elapsed_seconds: float
    case_summary: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CohortAverages:
    """Mean validation metrics across a multi-patient cohort.

    Metric attribute names deliberately mirror :class:`ValidationMetrics` so both
    can be formatted by the same helpers below.
    """

    roi_fraction_pct: float
    mae_hu: float
    mean_error_hu: float
    std_hu: float
    rmse_hu: float
    p95_abs_hu: float
    psnr_db: float
    ssim: float
    total_seconds: float
    translation_norm_mm: float = 0.0
    rotation_max_deg: float = 0.0
    mda_mm: float | None = None
    dsc: float | None = None
    lung_mae_hu: float | None = None
    soft_tissue_mae_hu: float | None = None
    bone_mae_hu: float | None = None


def compute_cohort_averages(reports: list[PatientReport]) -> CohortAverages:
    """Average every metric across *reports* (elapsed time is summed, not averaged)."""
    if not reports:
        raise ValueError("Cannot average an empty report list.")
    metrics = [report.metrics for report in reports]
    return CohortAverages(
        roi_fraction_pct=fmean(r.roi_volume_fraction * 100.0 for r in reports),
        mae_hu=fmean(m.mae_hu for m in metrics),
        mean_error_hu=fmean(m.mean_error_hu for m in metrics),
        std_hu=fmean(m.std_hu for m in metrics),
        rmse_hu=fmean(m.rmse_hu for m in metrics),
        p95_abs_hu=fmean(m.p95_abs_hu for m in metrics),
        psnr_db=fmean(m.psnr_db for m in metrics),
        ssim=fmean(m.ssim for m in metrics),
        total_seconds=sum(r.elapsed_seconds for r in reports),
        translation_norm_mm=fmean(
            _translation_norm_mm(r.translation_mm) for r in reports
        ),
        rotation_max_deg=fmean(_rotation_max_deg(r.rotation_deg) for r in reports),
        mda_mm=_optional_fmean(m.mda_mm for m in metrics),
        dsc=_optional_fmean(m.dsc for m in metrics),
        lung_mae_hu=_optional_fmean(m.lung_mae_hu for m in metrics),
        soft_tissue_mae_hu=_optional_fmean(m.soft_tissue_mae_hu for m in metrics),
        bone_mae_hu=_optional_fmean(m.bone_mae_hu for m in metrics),
    )


# --------------------------------------------------------------------------- CSV


def _metric_csv_fields(source: ValidationMetrics | CohortAverages) -> dict[str, str]:
    """Format the HU/PSNR/SSIM/registration/tissue columns shared by all rows."""
    return {
        "mda_mm": _fmt_opt(source.mda_mm, 3, missing=""),
        "dsc": _fmt_opt(source.dsc, 4, missing=""),
        "mae_hu": f"{source.mae_hu:.2f}",
        "mean_error_hu": f"{source.mean_error_hu:.2f}",
        "std_hu": f"{source.std_hu:.2f}",
        "rmse_hu": f"{source.rmse_hu:.2f}",
        "p95_abs_hu": f"{source.p95_abs_hu:.1f}",
        "psnr_db": f"{source.psnr_db:.2f}",
        "ssim": f"{source.ssim:.4f}",
        "lung_mae_hu": _fmt_opt(source.lung_mae_hu, 2, missing=""),
        "soft_tissue_mae_hu": _fmt_opt(source.soft_tissue_mae_hu, 2, missing=""),
        "bone_mae_hu": _fmt_opt(source.bone_mae_hu, 2, missing=""),
    }


def _patient_csv_row(report: PatientReport) -> dict[str, object]:
    """Serialize one :class:`PatientReport` into a flat CSV row."""
    pose = (*report.translation_mm, *report.rotation_deg)
    return {
        "patient_id": report.patient_id,
        "roi_fraction_pct": f"{report.roi_volume_fraction * 100.0:.1f}",
        **{
            name: f"{value:.2f}"
            for name, value in zip(_POSE_FIELDNAMES, pose, strict=True)
        },
        "translation_norm_mm": f"{_translation_norm_mm(report.translation_mm):.3f}",
        "rotation_max_deg": f"{_rotation_max_deg(report.rotation_deg):.3f}",
        **_metric_csv_fields(report.metrics),
        "verdict": report.metrics.verdict,
        "elapsed_s": f"{report.elapsed_seconds:.2f}",
    }


def _mean_csv_row(averages: CohortAverages) -> dict[str, object]:
    """Serialize cohort averages into the trailing ``MEAN`` CSV row."""
    return {
        "patient_id": "MEAN",
        "roi_fraction_pct": f"{averages.roi_fraction_pct:.1f}",
        **dict.fromkeys(_POSE_FIELDNAMES, ""),  # a mean pose is not meaningful
        "translation_norm_mm": f"{averages.translation_norm_mm:.3f}",
        "rotation_max_deg": f"{averages.rotation_max_deg:.3f}",
        **_metric_csv_fields(averages),
        "verdict": "",
        "elapsed_s": f"{averages.total_seconds:.2f}",
    }


def save_csv_summary(reports: list[PatientReport], csv_path: Path) -> Path:
    """Export per-patient metrics (plus a cohort ``MEAN`` row when > 1 patient) to CSV.

    Returns:
        The written *csv_path* (parent directories are created automatically).

    Raises:
        ValueError: If *reports* is empty.
    """
    if not reports:
        raise ValueError("Cannot write CSV summary for an empty report list.")

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        writer.writerows(_patient_csv_row(report) for report in reports)
        if len(reports) > 1:
            writer.writerow(_mean_csv_row(compute_cohort_averages(reports)))
    return csv_path


TISSUE_CSV_FIELDNAMES: tuple[str, ...] = (
    "patient_id",
    "tissue",
    "range_hu",
    "voxel_count",
    "share_pct",
    "mae_hu",
    "mean_error_hu",
    "std_hu",
    "p95_abs_hu",
)
_TISSUE_STAT_FIELDS: tuple[str, ...] = (
    "share_pct",
    "mae_hu",
    "mean_error_hu",
    "std_hu",
    "p95_abs_hu",
)


def _summaries(reports: list[PatientReport]) -> list[dict[str, Any]]:
    """Return every report's case summary, failing loudly if one is missing."""
    missing = [r.patient_id for r in reports if not r.case_summary]
    if missing:
        raise ValueError(f"Reports without a case summary: patients {missing}.")
    return [r.case_summary for r in reports]


def _blank_if_none(value: object) -> object:
    """CSV cell for an optional value: empty string instead of ``None``."""
    return "" if value is None else value


def save_tissue_breakdown_csv(reports: list[PatientReport], csv_path: Path) -> Path:
    """Export per-tissue HU errors (lung / soft tissue / bone) for every patient.

    One row per patient and tissue band with voxel count, volume share, MAE,
    bias, Std and P95; with > 1 patient, one ``MEAN`` row per tissue follows.

    Returns:
        The written *csv_path* (parent directories are created automatically).

    Raises:
        ValueError: If *reports* is empty or a report has no case summary.
    """
    if not reports:
        raise ValueError("Cannot write tissue CSV for an empty report list.")
    summaries = _summaries(reports)

    rows: list[dict[str, object]] = []
    for report, summary in zip(reports, summaries, strict=True):
        for tissue in summary["tissue_breakdown"]:
            rows.append(
                {
                    "patient_id": report.patient_id,
                    "tissue": tissue["key"],
                    "range_hu": tissue["range_label"],
                    "voxel_count": tissue["voxel_count"],
                    **{
                        name: _blank_if_none(tissue[name])
                        for name in _TISSUE_STAT_FIELDS
                    },
                }
            )

    if len(reports) > 1:
        first_bands = summaries[0]["tissue_breakdown"]
        for band in first_bands:
            band_rows = [
                t
                for s in summaries
                for t in s["tissue_breakdown"]
                if t["key"] == band["key"]
            ]
            means = {
                name: mean_or_none(t[name] for t in band_rows)
                for name in _TISSUE_STAT_FIELDS
            }
            rows.append(
                {
                    "patient_id": "MEAN",
                    "tissue": band["key"],
                    "range_hu": band["range_label"],
                    "voxel_count": "",
                    **{
                        name: "" if value is None else f"{value:.2f}"
                        for name, value in means.items()
                    },
                }
            )

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=TISSUE_CSV_FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)
    return csv_path


def write_cohort_reports(
    reports: list[PatientReport], output_dir: Path
) -> dict[str, Path]:
    """Write the report files the viewer can also export, from the CLI run.

    Files (in *output_dir*):
        * ``tissue_breakdown.csv``: per-tissue MAE / bias / Std / P95 / share.
        * ``cohort_summary.png``: metric tables and MAE / SSIM / tissue bar charts.
        * ``hu_error_histograms.png``: body HU-error histogram per patient.
        * ``sct_validation_summary.pdf``: the overview page plus one page per
          patient with its diagnostic heatmap.

    Returns:
        Mapping of a short name to each written path.

    Raises:
        ValueError: If *reports* is empty or a report has no case summary.
    """
    if not reports:
        raise ValueError("Cannot write cohort reports for an empty report list.")
    summaries = _summaries(reports)
    output_dir.mkdir(parents=True, exist_ok=True)

    tissue_csv = save_tissue_breakdown_csv(reports, output_dir / "tissue_breakdown.csv")

    overview_png = output_dir / "cohort_summary.png"
    build_summary_figure(summaries).savefig(overview_png, dpi=150)

    histograms_png = save_histogram_figure(
        summaries, output_dir / "hu_error_histograms.png"
    )

    pdf_path = output_dir / "sct_validation_summary.pdf"
    pdf_path.write_bytes(
        build_summary_pdf(
            [(r.case_summary, r.heatmap_path) for r in reports],
        )
    )
    return {
        "tissue_csv": tissue_csv,
        "cohort_summary_png": overview_png,
        "histograms_png": histograms_png,
        "pdf": pdf_path,
    }


# ---------------------------------------------------------------- Terminal table


def _metric_table_cells(source: ValidationMetrics | CohortAverages) -> str:
    """Format the MAE..SSIM cells shared by patient rows and the MEAN row."""
    return (
        f"{source.mae_hu:6.1f}  {source.mean_error_hu:+6.1f}  "
        f"{source.std_hu:6.1f}  {source.rmse_hu:6.1f}  "
        f"{source.p95_abs_hu:6.1f}  {source.psnr_db:7.2f}  {source.ssim:6.4f}"
    )


def _alignment_table_cells(
    source: ValidationMetrics | CohortAverages,
    *,
    shift_norm_mm: float,
    rot_max_deg: float,
    shift_xyz: str,
) -> str:
    """Format the AAPM TG-132 registration accuracy and tissue MAE cells."""
    return (
        f"{_fmt_opt(source.mda_mm, 2):>8}  {_fmt_opt(source.dsc, 3):>6}  "
        f"{shift_norm_mm:8.2f}  {rot_max_deg:8.2f}  "
        f"{shift_xyz:<19}  {_fmt_opt(source.lung_mae_hu, 1):>6}  "
        f"{_fmt_opt(source.soft_tissue_mae_hu, 1):>6}  "
        f"{_fmt_opt(source.bone_mae_hu, 1):>6}"
    )


def print_summary(reports: list[PatientReport], total_seconds: float) -> None:
    """Print aligned HU similarity and registration accuracy tables to the terminal.

    Args:
        reports: Per-patient results, printed in the given order.
        total_seconds: Wall-clock time of the whole run (shown in the MEAN row;
            smaller than the sum of per-patient times when patients ran in parallel).

    Raises:
        ValueError: If *reports* is empty.
    """
    if not reports:
        raise ValueError("Cannot print summary for an empty report list.")

    averages = compute_cohort_averages(reports) if len(reports) > 1 else None

    hu_header = (
        f"{'Patient':<8} {'ROI%':>5}  "
        f"{'MAE':>6}  {'Bias':>6}  {'Std':>6}  {'RMSE':>6}  {'P95':>6}  "
        f"{'PSNR':>7}  {'SSIM':>6}  {'Verdict':<12}  {'Time':>6}"
    )
    hu_divider = "-" * len(hu_header)
    print(
        "\nSynthetic CT Validation Report - Image & HU Similarity "
        f"(Body Mask: HU > {BODY_THRESHOLD_HU:.0f} | Range: {HU_DATA_RANGE:.0f} HU)"
    )
    print(hu_divider)
    print(hu_header)
    print(hu_divider)

    for report in reports:
        print(
            f"P{report.patient_id:<7} {report.roi_volume_fraction * 100.0:5.1f}  "
            f"{_metric_table_cells(report.metrics)}  "
            f"{report.metrics.verdict:<12}  {report.elapsed_seconds:5.1f}s"
        )

    if averages is not None:
        print(hu_divider)
        print(
            f"{'MEAN':<8} {averages.roi_fraction_pct:5.1f}  "
            f"{_metric_table_cells(averages)}  {'':<12}  {total_seconds:5.1f}s"
        )
    print(hu_divider)

    reg_header = (
        f"{'Patient':<8} {'MDA(mm)':>8}  {'DSC':>6}  "
        f"{'Shift':>8}  {'Rot(deg)':>8}  {'Shift (x,y,z mm)':<19}  "
        f"{'Lung':>6}  {'Soft':>6}  {'Bone':>6}"
    )
    reg_divider = "-" * len(reg_header)
    print("\nRegistration Accuracy (AAPM TG-132) & Tissue MAE (HU)")
    print(reg_divider)
    print(reg_header)
    print(reg_divider)

    for report in reports:
        sx, sy, sz = report.translation_mm
        shift_label = f"({sx:+.1f},{sy:+.1f},{sz:+.1f})"
        cells = _alignment_table_cells(
            report.metrics,
            shift_norm_mm=_translation_norm_mm(report.translation_mm),
            rot_max_deg=_rotation_max_deg(report.rotation_deg),
            shift_xyz=shift_label,
        )
        print(f"P{report.patient_id:<7} {cells}")

    if averages is not None:
        print(reg_divider)
        mean_cells = _alignment_table_cells(
            averages,
            shift_norm_mm=averages.translation_norm_mm,
            rot_max_deg=averages.rotation_max_deg,
            shift_xyz="",
        )
        print(f"{'MEAN':<8} {mean_cells}")
    print(reg_divider)
