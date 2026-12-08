"""Step 4 of 5 - Voxel-wise HU difference map and quantitative sCT validation metrics.

Previous step: ``pipeline.step3_registration`` | Next step: ``pipeline.step5_visualize``

Computes ``HU_difference = registered_sCT - pCT`` natively in SimpleITK (float32),
then evaluates HU error statistics, PSNR, and vectorized float32 3D SSIM strictly
inside the patient body mask (excluding empty background air).

Run standalone to compare before vs. after registration metrics on one patient:
    uv run python -m pipeline.step4_metrics --patient 1
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np
import SimpleITK as sitk
from scipy.ndimage import (
    binary_erosion,
    distance_transform_edt,
    uniform_filter,
)

from pipeline import constants as ct
from pipeline.step1_io import (
    find_patient,
    load_patient_pair,
    parse_patient_cli_args,
    resample_to_reference,
)
from pipeline.step2_cropping import crop_changed_roi
from pipeline.step3_registration import register_rigid

BODY_THRESHOLD_HU = ct.BODY_THRESHOLD_HU
TISSUE_MASK_THRESHOLD_HU = ct.TISSUE_MASK_THRESHOLD_HU
HU_CLIP_BOUNDS = ct.HU_CLIP_BOUNDS
HU_DATA_RANGE = ct.HU_DATA_RANGE
LUNG_MAX_HU = ct.LUNG_MAX_HU
SOFT_TISSUE_MAX_HU = ct.SOFT_TISSUE_MAX_HU
validate_finite_arrays = ct.validate_finite_arrays
validate_matching_grid = ct.validate_matching_grid

# Bone contour alignment (AAPM TG-132 DSC & MDA).
_BONE_THRESHOLD_HU: float = 150.0
_MIN_BONE_VOXELS: int = 500

# Standard Wang et al. (2004) SSIM stabilization constants.
_SSIM_K1: float = 0.01
_SSIM_K2: float = 0.03


@dataclass(frozen=True, slots=True)
class ValidationMetrics:
    """Quantitative quality summary comparing registered sCT against reference pCT."""

    mae_hu: float
    mean_error_hu: float
    std_hu: float
    rmse_hu: float
    p95_abs_hu: float
    psnr_db: float
    ssim: float
    body_voxels: int
    mda_mm: float | None = None
    dsc: float | None = None
    lung_mae_hu: float | None = None
    soft_tissue_mae_hu: float | None = None
    bone_mae_hu: float | None = None

    @property
    def verdict(self) -> str:
        """Concise human-readable quality rating for terminal summaries."""
        if self.mae_hu <= 30.0 and self.ssim >= 0.90:
            return "Excellent"
        if self.mae_hu <= 55.0 and self.ssim >= 0.85:
            return "Good"
        if self.mae_hu <= 80.0 and self.ssim >= 0.80:
            return "Moderate"
        return "Needs review"


def compute_hu_difference(
    fixed_pct: sitk.Image, registered_sct: sitk.Image
) -> sitk.Image:
    """Compute ``HU_difference = registered_sCT - pCT`` directly in SimpleITK float32.

    Raises:
        ValueError: If *fixed_pct* and *registered_sct* do not have matching dimensions.
    """
    if fixed_pct.GetSize() != registered_sct.GetSize():
        raise ValueError(
            "fixed_pct and registered_sct must share the same voxel dimensions: "
            f"{fixed_pct.GetSize()} vs {registered_sct.GetSize()}"
        )
    validate_matching_grid(
        fixed_pct,
        registered_sct,
        reference_label="fixed_pct",
        candidate_label="registered_sct",
    )
    return sitk.Subtract(registered_sct, fixed_pct)


def build_body_mask(
    pct_zyx: np.ndarray,
    sct_zyx: np.ndarray,
    *,
    body_threshold_hu: float = BODY_THRESHOLD_HU,
) -> np.ndarray:
    """Return boolean mask of patient tissue voxels (union of pCT and sCT above cutoff).

    Using the union ``(pCT > -500) | (sCT > -500)`` excludes empty background air
    while retaining tissue boundaries where shifted anatomy overlaps air.
    """
    return (pct_zyx > body_threshold_hu) | (sct_zyx > body_threshold_hu)


def compute_ssim_3d(
    reference: np.ndarray,
    candidate: np.ndarray,
    mask: np.ndarray,
    *,
    hu_bounds: tuple[float, float] = HU_CLIP_BOUNDS,
    win_size: int = 7,
) -> float:
    """Compute exact 3D SSIM (Wang et al., 2004) in ``float32`` averaged over *mask*.

    Uses separable 1D box filters (``scipy.ndimage.uniform_filter``) with the
    unbiased ``N / (N - 1)`` sample-covariance factor so results match
    ``skimage.metrics.structural_similarity`` to ~1e-8 at half the memory footprint.

    Args:
        reference: Reference 3D HU array.
        candidate: Candidate 3D HU array with the same shape as *reference*.
        mask: Non-empty boolean array selecting voxels included in the mean SSIM.
        hu_bounds: ``(min_hu, max_hu)`` clipping window defining the dynamic range.
        win_size: Odd side length (>= 3) of the cubic local statistics window.

    Returns:
        Scalar mean SSIM over *mask* in ``[-1.0, 1.0]``.
    """
    min_hu, max_hu = hu_bounds
    if max_hu <= min_hu:
        raise ValueError(f"hu_bounds must satisfy max > min, got {hu_bounds}")
    if win_size < 3 or win_size % 2 == 0:
        raise ValueError(f"win_size must be an odd integer >= 3, got {win_size}")
    if reference.shape != candidate.shape or reference.shape != mask.shape:
        raise ValueError(
            "reference, candidate, and mask must have identical shapes: "
            f"{reference.shape}, {candidate.shape}, {mask.shape}"
        )
    if not mask.any():
        raise ValueError("SSIM evaluation mask cannot be empty.")
    validate_finite_arrays(arrays=((reference, "reference"), (candidate, "candidate")))
    if mask.dtype.kind != "b":
        raise ValueError("SSIM evaluation mask must be boolean.")

    data_range = np.float32(max_hu - min_hu)
    ref_clipped = np.clip(reference, min_hu, max_hu).astype(np.float32, copy=False)
    cand_clipped = np.clip(candidate, min_hu, max_hu).astype(np.float32, copy=False)

    window_voxels = float(win_size**3)
    cov_norm = np.float32(window_voxels / (window_voxels - 1.0))

    mean_ref = uniform_filter(ref_clipped, size=win_size, mode="reflect")
    mean_cand = uniform_filter(cand_clipped, size=win_size, mode="reflect")
    mean_ref_sq = uniform_filter(
        ref_clipped * ref_clipped, size=win_size, mode="reflect"
    )
    mean_cand_sq = uniform_filter(
        cand_clipped * cand_clipped, size=win_size, mode="reflect"
    )
    mean_cross = uniform_filter(
        ref_clipped * cand_clipped, size=win_size, mode="reflect"
    )

    # Clamp small negative float32 rounding residuals in local variance to zero.
    var_ref = np.maximum(
        cov_norm * (mean_ref_sq - mean_ref * mean_ref), np.float32(0.0)
    )
    var_cand = np.maximum(
        cov_norm * (mean_cand_sq - mean_cand * mean_cand), np.float32(0.0)
    )
    cov_ref_cand = cov_norm * (mean_cross - mean_ref * mean_cand)

    luminance_stab = np.float32((_SSIM_K1 * data_range) ** 2)
    contrast_stab = np.float32((_SSIM_K2 * data_range) ** 2)

    numerator = (np.float32(2.0) * mean_ref * mean_cand + luminance_stab) * (
        np.float32(2.0) * cov_ref_cand + contrast_stab
    )
    denominator = (mean_ref * mean_ref + mean_cand * mean_cand + luminance_stab) * (
        var_ref + var_cand + contrast_stab
    )
    ssim_map = numerator / denominator
    return float(np.mean(ssim_map[mask], dtype=np.float64))


def evaluate_sct(
    fixed_pct: sitk.Image,
    registered_sct: sitk.Image,
    *,
    body_threshold_hu: float = BODY_THRESHOLD_HU,
    hu_bounds: tuple[float, float] = HU_CLIP_BOUNDS,
) -> tuple[sitk.Image, ValidationMetrics]:
    """Compute the HU difference volume and body-masked validation metrics.

    Args:
        fixed_pct: Cropped reference pCT image (``sitkFloat32``).
        registered_sct: Registered sCT resampled onto ``fixed_pct``'s exact grid.
        body_threshold_hu: Threshold separating patient tissue from background air.
        hu_bounds: Clinical HU intensity window ``(min, max)`` defining ``data_range``
            for PSNR and SSIM (default ``[-1000, 3000]`` -> ``4000 HU``).

    Returns:
        Tuple ``(hu_difference_image, metrics)``.

    Raises:
        ValueError: If grids mismatch, *hu_bounds* is invalid, or body mask is empty.
    """
    min_hu, max_hu = hu_bounds
    if max_hu <= min_hu:
        raise ValueError(f"hu_bounds must satisfy max > min, got {hu_bounds}")

    hu_diff = compute_hu_difference(fixed_pct, registered_sct)
    pct_zyx = sitk.GetArrayViewFromImage(fixed_pct)
    sct_zyx = sitk.GetArrayViewFromImage(registered_sct)
    diff_zyx = sitk.GetArrayViewFromImage(hu_diff)
    validate_finite_arrays(
        arrays=(
            (pct_zyx, "pCT"),
            (sct_zyx, "registered sCT"),
            (diff_zyx, "HU difference"),
        )
    )

    body_mask = build_body_mask(pct_zyx, sct_zyx, body_threshold_hu=body_threshold_hu)
    if not body_mask.any():
        raise ValueError("Body mask is empty; check HU range or body_threshold_hu.")

    body_errors = diff_zyx[body_mask]
    abs_errors = np.abs(body_errors)

    # Accumulate in float64 to avoid precision loss across millions of voxels.
    mae_hu = float(np.mean(abs_errors, dtype=np.float64))
    mean_error_hu = float(np.mean(body_errors, dtype=np.float64))
    std_hu = float(np.std(body_errors, dtype=np.float64))
    rmse_hu = float(math.sqrt(np.mean(np.square(body_errors, dtype=np.float64))))
    p95_abs_hu = float(np.percentile(abs_errors, 95))

    data_range = max_hu - min_hu
    psnr_db = 20.0 * math.log10(data_range / rmse_hu) if rmse_hu > 0.0 else float("inf")
    ssim = compute_ssim_3d(pct_zyx, sct_zyx, body_mask, hu_bounds=hu_bounds)

    spacing_xyz = fixed_pct.GetSpacing()
    spacing_zyx = (float(spacing_xyz[2]), float(spacing_xyz[1]), float(spacing_xyz[0]))

    # Wider -950 HU union mask keeps lung parenchyma (~-850 HU) for per-tissue MAE.
    tissue_mask = build_body_mask(
        pct_zyx, sct_zyx, body_threshold_hu=TISSUE_MASK_THRESHOLD_HU
    )
    lung_mae = _band_mae(pct_zyx, diff_zyx, tissue_mask, None, LUNG_MAX_HU)
    soft_mae = _band_mae(
        pct_zyx, diff_zyx, tissue_mask, LUNG_MAX_HU, SOFT_TISSUE_MAX_HU
    )
    bone_mae = _band_mae(pct_zyx, diff_zyx, tissue_mask, SOFT_TISSUE_MAX_HU, None)
    mda_mm, dsc = compute_bone_alignment(pct_zyx, sct_zyx, body_mask, spacing_zyx)

    metrics = ValidationMetrics(
        mae_hu=mae_hu,
        mean_error_hu=mean_error_hu,
        std_hu=std_hu,
        rmse_hu=rmse_hu,
        p95_abs_hu=p95_abs_hu,
        psnr_db=psnr_db,
        ssim=ssim,
        body_voxels=int(body_mask.sum()),
        mda_mm=mda_mm,
        dsc=dsc,
        lung_mae_hu=lung_mae,
        soft_tissue_mae_hu=soft_mae,
        bone_mae_hu=bone_mae,
    )
    return hu_diff, metrics


def _band_mae(
    pct_zyx: np.ndarray,
    diff_zyx: np.ndarray,
    tissue_mask: np.ndarray,
    low_hu: float | None,
    high_hu: float | None,
) -> float | None:
    """Mean absolute HU error inside one pCT tissue band, or None if empty."""
    mask = tissue_mask.copy()
    if low_hu is not None:
        mask &= pct_zyx >= low_hu
    if high_hu is not None:
        mask &= pct_zyx < high_hu
    if not mask.any():
        return None
    return float(np.mean(np.abs(diff_zyx[mask]), dtype=np.float64))


def compute_bone_alignment(
    pct_zyx: np.ndarray,
    sct_zyx: np.ndarray,
    body_mask: np.ndarray,
    spacing_zyx: tuple[float, float, float],
) -> tuple[float | None, float | None]:
    """Compute AAPM TG-132 bone surface MDA (mm) and volumetric DSC (HU > 150)."""
    pct_bone = body_mask & (pct_zyx > _BONE_THRESHOLD_HU)
    sct_bone = body_mask & (sct_zyx > _BONE_THRESHOLD_HU)
    pct_voxels = int(np.count_nonzero(pct_bone))
    sct_voxels = int(np.count_nonzero(sct_bone))
    if min(pct_voxels, sct_voxels) < _MIN_BONE_VOXELS:
        return None, None

    dsc = 2.0 * float(np.count_nonzero(pct_bone & sct_bone)) / (pct_voxels + sct_voxels)

    union = np.argwhere(pct_bone | sct_bone)
    margin = 3
    box = tuple(
        slice(max(0, lo - margin), min(n, hi + margin + 1))
        for lo, hi, n in zip(union.min(0), union.max(0), pct_bone.shape, strict=True)
    )
    pct_box, sct_box = pct_bone[box], sct_bone[box]
    surf_pct = pct_box & ~binary_erosion(pct_box)
    surf_sct = sct_box & ~binary_erosion(sct_box)
    dist_to_pct = distance_transform_edt(~surf_pct, sampling=spacing_zyx)
    dist_to_sct = distance_transform_edt(~surf_sct, sampling=spacing_zyx)
    distances = np.concatenate([dist_to_sct[surf_pct], dist_to_pct[surf_sct]])
    return float(distances.mean()), dsc


def _main() -> None:
    args = parse_patient_cli_args("Test Step 4: HU difference and metrics.")
    pair = find_patient(args.patient, args.data_root)
    pct, sct = load_patient_pair(pair)
    crop = crop_changed_roi(pct, sct)

    unregistered = resample_to_reference(crop.moving_sct, crop.fixed_pct)
    _, before = evaluate_sct(crop.fixed_pct, unregistered)

    registration = register_rigid(crop.fixed_pct, crop.moving_sct)
    start_time = time.perf_counter()
    _, after = evaluate_sct(crop.fixed_pct, registration.registered_sct)
    elapsed_seconds = time.perf_counter() - start_time

    print(
        f"P{pair.patient_id} BEFORE reg: MAE={before.mae_hu:5.1f}  "
        f"RMSE={before.rmse_hu:5.1f} HU  PSNR={before.psnr_db:5.2f} dB  "
        f"SSIM={before.ssim:.4f}"
    )
    print(
        f"P{pair.patient_id} AFTER  reg: MAE={after.mae_hu:5.1f}  "
        f"RMSE={after.rmse_hu:5.1f} HU  PSNR={after.psnr_db:5.2f} dB  "
        f"SSIM={after.ssim:.4f}  Bias={after.mean_error_hu:+.1f}  "
        f"Std={after.std_hu:.1f}  P95={after.p95_abs_hu:.0f}  "
        f"[{after.verdict}] ({elapsed_seconds:.2f}s)"
    )


if __name__ == "__main__":
    _main()
