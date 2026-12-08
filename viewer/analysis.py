"""Pipeline bridge, NIfTI cache serialization, and viewer exports.

The per-case metrics, histogram and tissue breakdown come from
``pipeline.case_summary`` and the NIfTI writer from ``pipeline.volume_export``,
so the viewer and the ``validate-sct`` CLI report identical numbers.
"""

from __future__ import annotations

import csv
import io
import json
import traceback
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import SimpleITK as sitk

from pipeline.case_summary import (
    build_case_summary,
    cohort_metric_mean,
    mean_or_none,
)
from pipeline.run import PIPELINE_VERSION, ComputedPatient, iter_computed
from pipeline.step1_io import PatientPair
from pipeline.step4_metrics import (
    BODY_THRESHOLD_HU,
    ValidationMetrics,
    build_body_mask,
)
from pipeline.step5_visualize import save_difference_heatmap
from pipeline.volume_export import write_case_volumes
from viewer.cache import CACHE_SCHEMA_VERSION
from viewer.discovery import ScanPair

ProgressCallback = Callable[[str, str, float | None, str | None, str | None], None]
CaseCallback = Callable[[ScanPair, ComputedPatient], None]


def _assign_patient_pairs(
    pairs: Sequence[ScanPair],
) -> tuple[list[PatientPair], dict[int, ScanPair]]:
    """Map string case IDs to unique integer IDs required by ``pipeline.run``."""
    used = {int(p.case_id) for p in pairs if p.case_id.isdigit()}
    next_id = max(used, default=0) + 1
    patient_pairs: list[PatientPair] = []
    id_to_pair: dict[int, ScanPair] = {}

    for spec in pairs:
        if spec.case_id.isdigit() and int(spec.case_id) not in id_to_pair:
            pid = int(spec.case_id)
        else:
            while next_id in id_to_pair or next_id in used:
                next_id += 1
            pid = next_id
            next_id += 1
        id_to_pair[pid] = spec
        patient_pairs.append(
            PatientPair(patient_id=pid, pct_dir=spec.pct_dir, sct_dir=spec.sct_dir)
        )
    return patient_pairs, id_to_pair


def run_validation(
    pairs: Sequence[ScanPair],
    on_progress: ProgressCallback,
    on_case: CaseCallback,
) -> None:
    """Run the existing validation pipeline across *pairs* with live progress hooks.

    A case that fails, either inside the pipeline or while *on_case* saves its
    results, is reported through *on_progress* as ``"Failed"``; the remaining
    cases keep running.
    """
    if not pairs:
        return
    patient_pairs, id_to_pair = _assign_patient_pairs(pairs)

    def _report_failure(spec: ScanPair, exc: BaseException) -> None:
        detail = "".join(traceback.format_exception(exc))
        short = f"{type(exc).__name__}: {exc}".splitlines()[0]
        on_progress(spec.case_id, "Failed", None, short, detail)

    def _handle_progress(
        pid: int, stage: str, fraction: float | None, message: str | None
    ) -> None:
        on_progress(id_to_pair[pid].case_id, stage, fraction, message, None)

    def _handle_error(pair: PatientPair, exc: BaseException) -> None:
        _report_failure(id_to_pair[pair.patient_id], exc)

    for computed in iter_computed(
        patient_pairs,
        progress=_handle_progress,
        include_context=True,
        on_error=_handle_error,
    ):
        spec = id_to_pair[computed.patient_id]
        try:
            on_case(spec, computed)
        except Exception as exc:
            # Without this, one case's save error would escape the loop and
            # mark every remaining case in the cohort as failed.
            _report_failure(spec, exc)


def _context_roi_bounds(computed: ComputedPatient) -> dict[str, Any] | None:
    """Return the cropped ROI's position inside the full pCT, normalized to 0-1.

    The viewer uses it to outline the ROI on the full-pCT context volume.
    Returns ``None`` when the run kept no full pCT.
    """
    if computed.full_pct is None:
        return None
    full_size = computed.full_pct.GetSize()
    roi_idx = computed.crop.roi_index
    roi_sz = computed.crop.roi_size
    min_norm = [round(roi_idx[i] / max(1, full_size[i] - 1), 5) for i in range(3)]
    max_norm = [
        round((roi_idx[i] + roi_sz[i] - 1) / max(1, full_size[i] - 1), 5)
        for i in range(3)
    ]
    return {
        "full_size": list(full_size),
        "roi_min_norm": min_norm,
        "roi_max_norm": max_norm,
    }


def _write_meta(out_dir: Path, meta: dict[str, Any]) -> None:
    """Atomically write ``meta.json``, which marks the cached case as complete."""
    # Drop any cached heatmap PNG from an earlier run so PDF/PNG exports stay in sync.
    (out_dir / "heatmap.png").unlink(missing_ok=True)

    tmp_path = out_dir / "meta.json.tmp"
    tmp_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    tmp_path.replace(out_dir / "meta.json")


def serialize_computed_case(
    spec: ScanPair,
    computed: ComputedPatient,
    out_dir: Path,
) -> dict[str, Any]:
    """Serialize volumes, metrics, histogram, and tissue breakdown into *out_dir*.

    Returns:
        The case metadata, also written to ``out_dir / "meta.json"``.
    """
    fixed_pct = computed.crop.fixed_pct
    pct_zyx = sitk.GetArrayViewFromImage(fixed_pct)
    sct_zyx = sitk.GetArrayViewFromImage(computed.registration.registered_sct)
    body_mask = build_body_mask(pct_zyx, sct_zyx, body_threshold_hu=BODY_THRESHOLD_HU)

    write_case_volumes(
        out_dir,
        fixed_pct=fixed_pct,
        registered_sct=computed.registration.registered_sct,
        hu_diff=computed.hu_diff,
        body_mask_zyx=body_mask,
        full_pct=computed.full_pct,
    )
    context_grid = _context_roi_bounds(computed)
    summary = build_case_summary(computed, case_id=spec.case_id, label=spec.label)

    meta: dict[str, Any] = {
        "schema_version": CACHE_SCHEMA_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "cached_at": datetime.now().isoformat(timespec="seconds"),
        "case_id": summary["case_id"],
        "label": summary["label"],
        "sources": {
            "pct_dir": str(spec.pct_dir),
            "sct_dir": str(spec.sct_dir),
        },
        "verdict": summary["verdict"],
        "metrics": summary["metrics"],
        "histogram": summary["histogram"],
        "tissue_breakdown": summary["tissue_breakdown"],
        "has_context": context_grid is not None,
        "context_grid": context_grid,
        "roi_dims": list(fixed_pct.GetSize()),
        "roi_spacing_mm": [round(s, 3) for s in fixed_pct.GetSpacing()],
        "timings_s": dict(computed.stage_timings_s),
        "compute_seconds": round(computed.compute_seconds, 2),
    }
    _write_meta(out_dir, meta)
    return meta


def ensure_heatmap_png(case_dir: Path, meta: dict[str, Any]) -> Path:
    """Return cached 2x3 diagnostic PNG heatmap, regenerating if missing or stale."""
    png_path = case_dir / "heatmap.png"
    meta_path = case_dir / "meta.json"
    if png_path.is_file() and (
        not meta_path.is_file() or png_path.stat().st_mtime >= meta_path.stat().st_mtime
    ):
        return png_path

    ref = sitk.Cast(
        sitk.ReadImage(str(case_dir / "reference.nii.gz")), sitk.sitkFloat32
    )
    ev = sitk.Cast(sitk.ReadImage(str(case_dir / "evaluated.nii.gz")), sitk.sitkFloat32)
    diff = sitk.Cast(
        sitk.ReadImage(str(case_dir / "difference.nii.gz")), sitk.sitkFloat32
    )
    m = meta["metrics"]
    metrics = ValidationMetrics(
        mae_hu=float(m["mae_hu"]),
        mean_error_hu=float(m["mean_error_hu"]),
        std_hu=float(m["std_hu"]),
        rmse_hu=float(m["rmse_hu"]),
        p95_abs_hu=float(m["p95_abs_hu"]),
        psnr_db=float(m["psnr_db"]) if m.get("psnr_db") is not None else float("inf"),
        ssim=float(m["ssim"]),
        body_voxels=int(m["body_voxels"]),
    )
    case_id = str(meta.get("case_id", ""))
    patient_num = int(case_id) if case_id.isdigit() else None
    return save_difference_heatmap(
        ref, ev, diff, metrics, png_path, patient_id=patient_num
    )


def cached_heatmap_path(case_dir: Path | None, meta: dict[str, Any]) -> Path | None:
    """Heatmap PNG for a cached case, for embedding in the PDF report.

    Regenerates it from the cached NIfTI volumes when they exist, falls back to a
    previously saved ``heatmap.png``, and returns ``None`` when neither exists.
    """
    if case_dir is None:
        return None
    if (case_dir / "reference.nii.gz").is_file():
        return ensure_heatmap_png(case_dir, meta)
    if (case_dir / "heatmap.png").is_file():
        return case_dir / "heatmap.png"
    return None


_CSV_FIELDNAMES: tuple[str, ...] = (
    "case",
    "mae_hu",
    "mean_error_hu",
    "std_hu",
    "rmse_hu",
    "p95_abs_hu",
    "psnr_db",
    "ssim",
    "translation_mm",
    "rotation_max_deg",
    "mda_mm",
    "dsc",
    "roi_volume_pct",
    "lung_mae_hu",
    "soft_tissue_mae_hu",
    "bone_mae_hu",
    "verdict",
)
# Every column between the case label and the verdict is numeric.
_CSV_NUMERIC_COLUMNS: tuple[str, ...] = _CSV_FIELDNAMES[1:-1]
# Similarity scores in 0-1 need more decimals in the mean row than HU or mm.
_CSV_FOUR_DECIMAL_COLUMNS: frozenset[str] = frozenset({"ssim", "dsc"})


def _csv_row(meta: dict[str, Any]) -> dict[str, Any]:
    """Flatten one case's metadata into a CSV row."""
    m = meta["metrics"]
    tissues = {
        item["key"]: item.get("mae_hu") for item in meta.get("tissue_breakdown", [])
    }
    return {
        "case": meta["label"],
        "mae_hu": m["mae_hu"],
        "mean_error_hu": m["mean_error_hu"],
        "std_hu": m["std_hu"],
        "rmse_hu": m["rmse_hu"],
        "p95_abs_hu": m["p95_abs_hu"],
        "psnr_db": m["psnr_db"],
        "ssim": m["ssim"],
        "translation_mm": m["translation_norm_mm"],
        "rotation_max_deg": m["rotation_max_deg"],
        "mda_mm": m.get("mda_mm"),
        "dsc": m.get("dsc"),
        "roi_volume_pct": m["roi_volume_pct"],
        "lung_mae_hu": tissues.get("lung"),
        "soft_tissue_mae_hu": tissues.get("soft_tissue"),
        "bone_mae_hu": tissues.get("bone"),
        "verdict": meta["verdict"]["label"],
    }


def build_cohort_csv(cases: Sequence[dict[str, Any]]) -> str:
    """Serialize completed case summaries into a CSV string with a Cohort Mean row."""
    rows = [_csv_row(meta) for meta in cases]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_CSV_FIELDNAMES)
    writer.writeheader()
    writer.writerows(rows)

    if len(rows) > 1:
        mean_row: dict[str, Any] = {"case": "Cohort Mean", "verdict": ""}
        for col in _CSV_NUMERIC_COLUMNS:
            avg = mean_or_none(row[col] for row in rows)
            decimals = 4 if col in _CSV_FOUR_DECIMAL_COLUMNS else 2
            mean_row[col] = "" if avg is None else round(avg, decimals)
        writer.writerow(mean_row)

    return buf.getvalue()


def format_terminal_summary(
    cases: Sequence[dict[str, Any]],
    elapsed_s: float,
) -> str:
    """Format a plain-language cohort validation table for terminal output."""
    if not cases:
        return "Validation finished with no completed cases."

    sep = "-" * 96
    lines = [
        "",
        "sCT Validation Summary",
        sep,
        f"{'Case':<14} {'MAE':>7} {'Bias':>7} {'Std':>7} {'RMSE':>7} "
        f"{'P95':>6} {'PSNR':>7} {'SSIM':>7} {'Shift':>7}  Verdict",
        f"{'':<14} {'(HU)':>7} {'(HU)':>7} {'(HU)':>7} {'(HU)':>7} "
        f"{'(HU)':>6} {'(dB)':>7} {'':>7} {'(mm)':>7}",
        sep,
    ]

    for meta in cases:
        m = meta["metrics"]
        psnr = m.get("psnr_db")
        psnr_str = f"{psnr:7.2f}" if psnr is not None else f"{'inf':>7}"
        lines.append(
            f"{str(meta['label'])[:14]:<14} {m['mae_hu']:7.1f} "
            f"{m['mean_error_hu']:+7.1f} {m['std_hu']:7.1f} {m['rmse_hu']:7.1f} "
            f"{m['p95_abs_hu']:6.1f} {psnr_str} {m['ssim']:7.4f} "
            f"{m['translation_norm_mm']:7.2f}  {meta['verdict']['label']}"
        )

    if len(cases) > 1:
        lines.append(sep)
        means = {
            key: cohort_metric_mean(cases, key)
            for key in (
                "mae_hu",
                "mean_error_hu",
                "std_hu",
                "rmse_hu",
                "p95_abs_hu",
                "psnr_db",
                "ssim",
                "translation_norm_mm",
            )
        }
        avg_psnr = means["psnr_db"]
        psnr_str = f"{avg_psnr:7.2f}" if avg_psnr is not None else f"{'-':>7}"
        lines.append(
            f"{'Cohort Mean':<14} {means['mae_hu']:7.1f} "
            f"{means['mean_error_hu']:+7.1f} {means['std_hu']:7.1f} "
            f"{means['rmse_hu']:7.1f} {means['p95_abs_hu']:6.1f} {psnr_str} "
            f"{means['ssim']:7.4f} {means['translation_norm_mm']:7.2f}"
        )

    lines.append(sep)
    best_case = min(cases, key=lambda c: float(c["metrics"]["mae_hu"]))
    worst_case = max(cases, key=lambda c: float(c["metrics"]["mae_hu"]))
    if len(cases) > 1:
        best_mae = best_case["metrics"]["mae_hu"]
        best_ssim = best_case["metrics"]["ssim"]
        worst_mae = worst_case["metrics"]["mae_hu"]
        lines.append(
            f"Best match: {best_case['label']} "
            f"(MAE {best_mae:.1f} HU, SSIM {best_ssim:.4f})  |  "
            f"Largest error: {worst_case['label']} (MAE {worst_mae:.1f} HU)"
        )
    lines.append(
        "Quality guide: Excellent (MAE<=30, SSIM>=0.90) | "
        "Good (MAE<=55, SSIM>=0.85) | "
        "Moderate (MAE<=80, SSIM>=0.80) | Needs review (worse)"
    )
    lines.append(f"Completed {len(cases)} case(s) in {elapsed_s:.1f} s.")
    return "\n".join(lines)
