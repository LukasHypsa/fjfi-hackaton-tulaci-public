"""Step 2 of 5 - Automatic ROI detection and SimpleITK cropping to the changed region.

Previous step: ``pipeline.step1_io`` | Next step: ``pipeline.step3_registration``

sCT volumes are padded with air (-1000 HU) outside a pre-cropped sub-volume, and
inside that footprint most anatomy is unchanged. Cropping tightly around the
primary changed region focuses rigid registration on the shifted treatment area
and reduces voxel count by 7x-80x.

Run standalone to inspect ROI bounds on a single patient:
    uv run python -m pipeline.step2_cropping --patient 1
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import SimpleITK as sitk

from pipeline.constants import same_physical_grid
from pipeline.step1_io import (
    find_patient,
    load_patient_pair,
    parse_patient_cli_args,
    resample_to_reference,
    validate_volume_3d,
)

# Projection thresholds separating the primary changed region from stray noise voxels.
_MIN_ACTIVE_Z_VOXELS: int = 200
_Z_PEAK_RATIO: float = 0.10
_MIN_ACTIVE_XY_VOXELS: int = 20
_XY_PEAK_RATIO: float = 0.05


@dataclass(frozen=True, slots=True)
class AxisSpan:
    """Half-open voxel interval ``[start, stop)`` along a single axis."""

    start: int
    stop: int


@dataclass(frozen=True, slots=True)
class Bounds3D:
    """3D bounding box indexed explicitly by ``(z, y, x)`` anatomical axes."""

    z: AxisSpan
    y: AxisSpan
    x: AxisSpan

    def as_slices(self) -> tuple[slice, slice, slice]:
        """Return a ``(z, y, x)`` slice tuple for indexing a NumPy volume."""
        return (
            slice(self.z.start, self.z.stop),
            slice(self.y.start, self.y.stop),
            slice(self.x.start, self.x.stop),
        )


@dataclass(frozen=True, slots=True)
class CropResult:
    """Cropped pCT/sCT pair ready for rigid registration.

    Attributes:
        fixed_pct: pCT cropped tightly around the primary changed region.
        moving_sct: sCT cropped with an extra physical margin around ``fixed_pct``
            (clamped to the valid sCT FOV) so boundary slices never fall outside
            the moving domain during registration or resampling.
        roi_index: SimpleITK ``(x, y, z)`` start index of ``fixed_pct`` in full pCT.
        roi_size: SimpleITK ``(x, y, z)`` voxel dimensions of ``fixed_pct``.
        volume_fraction: Fraction of the full CT volume retained in ``fixed_pct``.
    """

    fixed_pct: sitk.Image
    moving_sct: sitk.Image
    roi_index: tuple[int, int, int]
    roi_size: tuple[int, int, int]
    volume_fraction: float


def _same_voxel_grid(first: sitk.Image, second: sitk.Image) -> bool:
    """Return True if *first* and *second* match up to DICOM header rounding."""
    return same_physical_grid(first, second)


def _longest_true_run(mask: np.ndarray) -> AxisSpan:
    """Return the longest contiguous True run in a 1D boolean mask."""
    if not mask.any():
        return AxisSpan(0, len(mask))
    padded = np.concatenate(([False], mask, [False]))
    starts = np.flatnonzero(~padded[:-1] & padded[1:])
    stops = np.flatnonzero(padded[:-1] & ~padded[1:])
    longest_index = int(np.argmax(stops - starts))
    return AxisSpan(int(starts[longest_index]), int(stops[longest_index]))


def _active_span(counts: np.ndarray, *, min_voxels: int, peak_ratio: float) -> AxisSpan:
    """Return the bounding span of indices whose counts exceed an adaptive floor."""
    threshold = max(min_voxels, peak_ratio * float(counts.max()))
    active = np.flatnonzero(counts > threshold)
    if active.size == 0:
        return AxisSpan(0, len(counts))
    return AxisSpan(int(active[0]), int(active[-1]) + 1)


def _find_valid_footprint(sct_zyx: np.ndarray, air_threshold_hu: float) -> Bounds3D:
    """Locate the non-air sCT bounding box, excluding padded ``-1000 HU`` borders."""
    valid_z = np.flatnonzero((sct_zyx > air_threshold_hu).any(axis=(1, 2)))
    if valid_z.size == 0:
        raise ValueError(
            f"sCT volume has no voxels above air_threshold_hu ({air_threshold_hu} HU)."
        )
    z_span = AxisSpan(int(valid_z[0]), int(valid_z[-1]) + 1)

    valid_slab = sct_zyx[z_span.start : z_span.stop]
    valid_y = np.flatnonzero((valid_slab > air_threshold_hu).any(axis=(0, 2)))
    valid_x = np.flatnonzero((valid_slab > air_threshold_hu).any(axis=(0, 1)))
    return Bounds3D(
        z=z_span,
        y=AxisSpan(int(valid_y[0]), int(valid_y[-1]) + 1),
        x=AxisSpan(int(valid_x[0]), int(valid_x[-1]) + 1),
    )


def _find_changed_bounds(
    pct_zyx: np.ndarray,
    sct_zyx: np.ndarray,
    valid: Bounds3D,
    diff_threshold_hu: float,
) -> Bounds3D:
    """Locate the primary contiguous changed box inside *valid* via 1D projections."""
    valid_slices = valid.as_slices()
    changed_mask = np.abs(sct_zyx[valid_slices] - pct_zyx[valid_slices]) > (
        diff_threshold_hu
    )

    # Longest active Z run keeps distant 1-2 slice noise specks from widening the crop.
    z_counts = changed_mask.sum(axis=(1, 2))
    z_floor = max(_MIN_ACTIVE_Z_VOXELS, _Z_PEAK_RATIO * float(z_counts.max()))
    rel_z = _longest_true_run(z_counts > z_floor)

    changed_slab = changed_mask[rel_z.start : rel_z.stop]
    rel_y = _active_span(
        changed_slab.sum(axis=(0, 2)),
        min_voxels=_MIN_ACTIVE_XY_VOXELS,
        peak_ratio=_XY_PEAK_RATIO,
    )
    rel_x = _active_span(
        changed_slab.sum(axis=(0, 1)),
        min_voxels=_MIN_ACTIVE_XY_VOXELS,
        peak_ratio=_XY_PEAK_RATIO,
    )

    return Bounds3D(
        z=AxisSpan(valid.z.start + rel_z.start, valid.z.start + rel_z.stop),
        y=AxisSpan(valid.y.start + rel_y.start, valid.y.start + rel_y.stop),
        x=AxisSpan(valid.x.start + rel_x.start, valid.x.start + rel_x.stop),
    )


def _pad_and_clamp_xyz(
    region: Bounds3D,
    limit: Bounds3D,
    spacing_xyz: tuple[float, float, float],
    margin_mm: float,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Expand *region* by *margin_mm*, clamp in *limit*, and return ITK index/size."""
    # Convert from NumPy (z, y, x) order to SimpleITK (x, y, z) order explicitly.
    region_xyz = (region.x, region.y, region.z)
    limit_xyz = (limit.x, limit.y, limit.z)

    indices: list[int] = []
    sizes: list[int] = []
    for axis in range(3):
        pad_voxels = round(margin_mm / spacing_xyz[axis])
        start = max(limit_xyz[axis].start, region_xyz[axis].start - pad_voxels)
        stop = min(limit_xyz[axis].stop, region_xyz[axis].stop + pad_voxels)
        indices.append(start)
        sizes.append(stop - start)

    return (indices[0], indices[1], indices[2]), (sizes[0], sizes[1], sizes[2])


def crop_changed_roi(
    pct: sitk.Image,
    sct: sitk.Image,
    *,
    air_threshold_hu: float = -990.0,
    diff_threshold_hu: float = 50.0,
    fixed_margin_mm: float = 10.0,
    moving_extra_margin_mm: float = 25.0,
) -> CropResult:
    """Detect the primary changed anatomical region and crop both volumes via SimpleITK.

    Uses zero-copy ``float32`` NumPy views for fast O(N) 1D axis projections, then
    performs physical-coordinate-preserving cropping with ``sitk.RegionOfInterest``.
    The moving sCT retains an extra margin beyond ``fixed_pct`` so Z-shifts never
    push boundary slices outside the moving FOV into ``-1000 HU`` background air.

    Args:
        pct: Full planning CT (reference) volume.
        sct: Full synthetic CT (moving) volume.
        air_threshold_hu: Voxels strictly above this HU define the non-padded sCT FOV.
        diff_threshold_hu: Minimum ``|sCT - pCT|`` (HU) counted as a visible change.
        fixed_margin_mm: Physical context margin added around the changed box for pCT.
        moving_extra_margin_mm: Extra physical margin added to sCT beyond ``fixed_pct``.

    Returns:
        A :class:`CropResult` holding the cropped fixed pCT and padded moving sCT.

    Raises:
        ValueError: If volumes are invalid, margins are negative, or sCT is all air.
    """
    validate_volume_3d(pct, "pct")
    validate_volume_3d(sct, "sct")
    if diff_threshold_hu < 0.0:
        raise ValueError(f"diff_threshold_hu must be >= 0, got {diff_threshold_hu}")
    if fixed_margin_mm < 0.0 or moving_extra_margin_mm < 0.0:
        raise ValueError("Crop margins must be non-negative.")

    same_grid = _same_voxel_grid(pct, sct)
    sct_on_pct = sct if same_grid else resample_to_reference(sct, pct)

    pct_zyx = sitk.GetArrayViewFromImage(pct)
    sct_zyx = sitk.GetArrayViewFromImage(sct_on_pct)

    valid_bounds = _find_valid_footprint(sct_zyx, air_threshold_hu)
    changed_bounds = _find_changed_bounds(
        pct_zyx, sct_zyx, valid_bounds, diff_threshold_hu
    )

    spacing_xyz = pct.GetSpacing()
    fixed_index, fixed_size = _pad_and_clamp_xyz(
        changed_bounds, valid_bounds, spacing_xyz, fixed_margin_mm
    )
    moving_index, moving_size = _pad_and_clamp_xyz(
        changed_bounds,
        valid_bounds,
        spacing_xyz,
        fixed_margin_mm + moving_extra_margin_mm,
    )

    fixed_pct = sitk.RegionOfInterest(pct, size=fixed_size, index=fixed_index)
    # When sCT uses a different voxel grid, pCT indices do not map onto sCT; keep
    # the uncropped moving volume and let Step 3 align them in physical coordinates.
    moving_sct = (
        sitk.RegionOfInterest(sct, size=moving_size, index=moving_index)
        if same_grid
        else sct
    )

    full_voxels = int(np.prod(pct.GetSize()))
    crop_voxels = int(np.prod(fixed_size))
    return CropResult(
        fixed_pct=fixed_pct,
        moving_sct=moving_sct,
        roi_index=fixed_index,
        roi_size=fixed_size,
        volume_fraction=crop_voxels / full_voxels,
    )


def _main() -> None:
    args = parse_patient_cli_args("Test Step 2: detect changed ROI and crop.")
    pair = find_patient(args.patient, args.data_root)
    pct, sct = load_patient_pair(pair)

    start_time = time.perf_counter()
    crop = crop_changed_roi(pct, sct)
    elapsed_ms = (time.perf_counter() - start_time) * 1e3

    print(
        f"P{pair.patient_id} crop ({elapsed_ms:.0f} ms): "
        f"full={pct.GetSize()} -> fixed={crop.roi_size} at idx={crop.roi_index} "
        f"({crop.volume_fraction * 100:.1f}% vol) | moving={crop.moving_sct.GetSize()}"
    )


if __name__ == "__main__":
    _main()
