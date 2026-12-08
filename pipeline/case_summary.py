"""Per-case summary dictionaries shared by the CLI reports and the web viewer.

A *case summary* is a JSON-friendly dict holding one patient's rounded metrics,
verdict, body HU-error histogram, and per-tissue error breakdown. The CLI turns
these into the PDF report, cohort charts and tissue CSV; the viewer stores the
same dict (plus cache-only fields) as ``meta.json``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np
import SimpleITK as sitk

from pipeline.constants import TISSUE_MASK_THRESHOLD_HU
from pipeline.step4_metrics import (
    BODY_THRESHOLD_HU,
    LUNG_MAX_HU,
    SOFT_TISSUE_MAX_HU,
    build_body_mask,
)

if TYPE_CHECKING:  # pipeline.run imports this module, so avoid a runtime cycle.
    from pipeline.run import ComputedPatient

__all__ = [
    "build_case_summary",
    "build_tissue_mask",
    "cohort_metric_mean",
    "compute_histogram",
    "compute_tissue_breakdown",
    "mean_or_none",
    "metrics_summary",
    "verdict_summary",
]

_HIST_MIN_HU: float = -500.0
_HIST_MAX_HU: float = 500.0
_HIST_BINS: int = 60

# Bands are taken from the pCT and partition the tissue mask: every voxel in the
# mask lands in exactly one band, so the shares add up to 100 %.
_TISSUE_BANDS: tuple[tuple[str, str, str, float | None, float | None], ...] = (
    (
        "lung",
        "Lung / Low-density",
        f"< {LUNG_MAX_HU:+.0f} HU",
        None,
        LUNG_MAX_HU,
    ),
    (
        "soft_tissue",
        "Soft tissue",
        f"{LUNG_MAX_HU:+.0f} to {SOFT_TISSUE_MAX_HU:+.0f} HU",
        LUNG_MAX_HU,
        SOFT_TISSUE_MAX_HU,
    ),
    (
        "bone",
        "Bone / High-density",
        f">= {SOFT_TISSUE_MAX_HU:+.0f} HU",
        SOFT_TISSUE_MAX_HU,
        None,
    ),
)

_VERDICT_LEVELS: dict[str, tuple[str, str]] = {
    "Excellent": ("good", "MAE <= 30 HU and SSIM >= 0.90"),
    "Good": ("good", "MAE <= 55 HU and SSIM >= 0.85"),
    "Moderate": ("fair", "MAE <= 80 HU and SSIM >= 0.80"),
    "Needs review": ("poor", "MAE > 80 HU or SSIM < 0.80"),
}


def compute_histogram(body_errors: np.ndarray) -> dict[str, Any]:
    """Bin body-masked HU errors over [-500, +500] HU for charts."""
    counts, _ = np.histogram(
        body_errors,
        bins=_HIST_BINS,
        range=(_HIST_MIN_HU, _HIST_MAX_HU),
    )
    return {
        "min_hu": _HIST_MIN_HU,
        "max_hu": _HIST_MAX_HU,
        "bins": _HIST_BINS,
        "counts": [int(c) for c in counts],
    }


def build_tissue_mask(pct_zyx: np.ndarray, sct_zyx: np.ndarray) -> np.ndarray:
    """Wider mask for per-tissue numbers that keeps lung parenchyma.

    The -500 HU body mask used for the headline metrics drops lung tissue
    (~-850 HU), so the tissue breakdown uses a -950 HU union mask.
    """
    return (pct_zyx > TISSUE_MASK_THRESHOLD_HU) | (sct_zyx > TISSUE_MASK_THRESHOLD_HU)


def compute_tissue_breakdown(
    pct_zyx: np.ndarray,
    diff_zyx: np.ndarray,
    tissue_mask: np.ndarray,
) -> list[dict[str, Any]]:
    """Evaluate HU error metrics separately for lung, soft tissue, and bone.

    Bands come from the pCT and together cover all of *tissue_mask*.
    """
    total_voxels = max(1, int(tissue_mask.sum()))
    results: list[dict[str, Any]] = []

    for key, label, range_label, low_hu, high_hu in _TISSUE_BANDS:
        band_mask = tissue_mask.copy()
        if low_hu is not None:
            band_mask &= pct_zyx >= low_hu
        if high_hu is not None:
            band_mask &= pct_zyx < high_hu

        voxel_count = int(band_mask.sum())
        if voxel_count == 0:
            results.append(
                {
                    "key": key,
                    "label": label,
                    "range_label": range_label,
                    "voxel_count": 0,
                    "share_pct": 0.0,
                    "mae_hu": None,
                    "mean_error_hu": None,
                    "std_hu": None,
                    "p95_abs_hu": None,
                }
            )
            continue

        errs = diff_zyx[band_mask]
        abs_errs = np.abs(errs)
        results.append(
            {
                "key": key,
                "label": label,
                "range_label": range_label,
                "voxel_count": voxel_count,
                "share_pct": round(100.0 * voxel_count / total_voxels, 1),
                "mae_hu": round(float(np.mean(abs_errs, dtype=np.float64)), 2),
                "mean_error_hu": round(float(np.mean(errs, dtype=np.float64)), 2),
                "std_hu": round(float(np.std(errs, dtype=np.float64)), 2),
                "p95_abs_hu": round(float(np.percentile(abs_errs, 95)), 1),
            }
        )
    return results


def verdict_summary(verdict: str) -> dict[str, str]:
    """Attach the display level and threshold explanation to a pipeline verdict."""
    level, explanation = _VERDICT_LEVELS.get(verdict, ("unknown", "Custom verdict"))
    return {"label": verdict, "level": level, "explanation": explanation}


def metrics_summary(computed: ComputedPatient) -> dict[str, Any]:
    """Round the pipeline metrics and registration parameters for reports."""
    m = computed.metrics
    tx, ty, tz = computed.registration.translation_mm
    rx, ry, rz = computed.registration.rotation_deg
    return {
        "mae_hu": round(m.mae_hu, 3),
        "mean_error_hu": round(m.mean_error_hu, 3),
        "std_hu": round(m.std_hu, 3),
        "rmse_hu": round(m.rmse_hu, 3),
        "p95_abs_hu": round(m.p95_abs_hu, 2),
        "psnr_db": round(m.psnr_db, 3) if math.isfinite(m.psnr_db) else None,
        "ssim": round(m.ssim, 5),
        "body_voxels": int(m.body_voxels),
        "translation_norm_mm": round(math.sqrt(tx * tx + ty * ty + tz * tz), 3),
        "translation_mm": [round(tx, 3), round(ty, 3), round(tz, 3)],
        "rotation_max_deg": round(max(abs(rx), abs(ry), abs(rz)), 3),
        "rotation_deg": [round(rx, 3), round(ry, 3), round(rz, 3)],
        "roi_volume_pct": round(computed.crop.volume_fraction * 100.0, 1),
        "iterations": int(computed.registration.iterations),
        "mda_mm": round(m.mda_mm, 3) if m.mda_mm is not None else None,
        "dsc": round(m.dsc, 4) if m.dsc is not None else None,
    }


def build_case_summary(
    computed: ComputedPatient,
    *,
    case_id: str,
    label: str,
) -> dict[str, Any]:
    """Summarize one computed patient: verdict, metrics, histogram, tissue errors.

    Args:
        computed: Steps 1-4 output for the patient.
        case_id: Stable identifier (e.g. ``"3"``).
        label: Display name used in tables and charts (e.g. ``"Patient 3"``).

    Returns:
        A JSON-serializable dict with keys ``case_id``, ``label``, ``verdict``,
        ``metrics``, ``histogram`` and ``tissue_breakdown``.
    """
    pct_zyx = sitk.GetArrayViewFromImage(computed.crop.fixed_pct)
    sct_zyx = sitk.GetArrayViewFromImage(computed.registration.registered_sct)
    diff_zyx = sitk.GetArrayViewFromImage(computed.hu_diff)
    body_mask = build_body_mask(pct_zyx, sct_zyx, body_threshold_hu=BODY_THRESHOLD_HU)
    return {
        "case_id": case_id,
        "label": label,
        "verdict": verdict_summary(computed.metrics.verdict),
        "metrics": metrics_summary(computed),
        "histogram": compute_histogram(diff_zyx[body_mask]),
        "tissue_breakdown": compute_tissue_breakdown(
            pct_zyx, diff_zyx, build_tissue_mask(pct_zyx, sct_zyx)
        ),
    }


def mean_or_none(values: Iterable[float | int | None]) -> float | None:
    """Return the mean of the values that are present, or ``None`` if all are missing.

    Shared by the CSV, terminal, and PDF cohort-mean rows so they always agree.
    """
    present = [float(v) for v in values if v is not None]
    return sum(present) / len(present) if present else None


def cohort_metric_mean(cases: Sequence[dict[str, Any]], key: str) -> float | None:
    """Mean of ``case["metrics"][key]`` across *cases*, skipping missing values."""
    return mean_or_none(case["metrics"].get(key) for case in cases)
