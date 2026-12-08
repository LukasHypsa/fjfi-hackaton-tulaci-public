"""Shared CT thresholds and physical-grid tolerances."""

from __future__ import annotations

import numpy as np
import SimpleITK as sitk

# Bump when results change: the viewer cache key and PDF footer include it.
PIPELINE_VERSION: str = "0.1.0"

BODY_THRESHOLD_HU: float = -500.0
# Wider mask for per-tissue breakdowns so lung parenchyma (~-850 HU) is retained.
TISSUE_MASK_THRESHOLD_HU: float = -950.0
HU_CLIP_BOUNDS: tuple[float, float] = (-1000.0, 3000.0)
HU_DATA_RANGE: float = HU_CLIP_BOUNDS[1] - HU_CLIP_BOUNDS[0]

LUNG_MAX_HU: float = -100.0
SOFT_TISSUE_MAX_HU: float = 150.0

# DICOM headers occasionally differ by sub-millimeter rounding even when they
# describe the same physical grid.
GRID_SPACING_TOL_MM: float = 1e-3
GRID_ORIGIN_TOL_MM: float = 1e-2
GRID_DIRECTION_TOL: float = 1e-4


def same_physical_grid(
    first: sitk.Image,
    second: sitk.Image,
) -> bool:
    """Return whether two images describe the same grid within DICOM tolerances."""
    if first.GetDimension() != second.GetDimension():
        return False
    if first.GetSize() != second.GetSize():
        return False

    return (
        np.allclose(
            first.GetSpacing(),
            second.GetSpacing(),
            atol=GRID_SPACING_TOL_MM,
            rtol=0.0,
        )
        and np.allclose(
            first.GetOrigin(),
            second.GetOrigin(),
            atol=GRID_ORIGIN_TOL_MM,
            rtol=0.0,
        )
        and np.allclose(
            first.GetDirection(),
            second.GetDirection(),
            atol=GRID_DIRECTION_TOL,
            rtol=0.0,
        )
    )


def validate_matching_grid(
    reference: sitk.Image,
    candidate: sitk.Image,
    *,
    reference_label: str = "reference",
    candidate_label: str = "candidate",
) -> None:
    """Require *candidate* to match *reference*'s dimension and physical grid."""
    if reference.GetDimension() != candidate.GetDimension():
        raise ValueError(
            f"{reference_label} and {candidate_label} must have identical dimensions: "
            f"{reference.GetDimension()} vs {candidate.GetDimension()}"
        )
    if reference.GetSize() != candidate.GetSize():
        raise ValueError(
            f"{reference_label} and {candidate_label} must have identical sizes: "
            f"{reference.GetSize()} vs {candidate.GetSize()}"
        )
    if not same_physical_grid(reference, candidate):
        raise ValueError(
            f"{reference_label} and {candidate_label} must use the same physical grid "
            "(spacing, origin, and direction)"
        )


def validate_finite_arrays(
    *,
    arrays: tuple[tuple[np.ndarray, str], ...],
) -> None:
    """Reject NaN and infinite values in numerical image arrays."""
    for array, label in arrays:
        if not np.isfinite(array).all():
            raise ValueError(f"{label} contains NaN or infinite values")
