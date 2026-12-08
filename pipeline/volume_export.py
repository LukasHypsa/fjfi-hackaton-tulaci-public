"""Compressed NIfTI export of a patient's cropped CTs, HU difference and body mask.

Used by the web viewer cache and by ``validate-sct --save-volumes`` so the
volumes can be opened in tools such as 3D Slicer.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import SimpleITK as sitk

from pipeline.step1_io import AIR_HU

__all__ = ["write_case_volumes"]

# Clamp ranges (HU) before storing volumes as int16 NIfTI.
_CT_STORE_RANGE_HU: tuple[float, float] = (-1024.0, 3071.0)
_DIFF_STORE_RANGE_HU: tuple[float, float] = (-3000.0, 3000.0)


def _downsample_xy(image: sitk.Image, target_xy: int = 160) -> sitk.Image:
    """Downsample X/Y dimensions for lightweight full-CT context rendering."""
    orig_size = image.GetSize()
    if orig_size[0] <= target_xy and orig_size[1] <= target_xy:
        return image
    orig_spacing = image.GetSpacing()
    new_size = (target_xy, target_xy, orig_size[2])
    new_spacing = (
        orig_spacing[0] * orig_size[0] / target_xy,
        orig_spacing[1] * orig_size[1] / target_xy,
        orig_spacing[2],
    )
    return sitk.Resample(
        image,
        new_size,
        sitk.Transform(),
        sitk.sitkLinear,
        image.GetOrigin(),
        new_spacing,
        image.GetDirection(),
        AIR_HU,
        sitk.sitkFloat32,
    )


def _cast_int16(image: sitk.Image, low: float, high: float) -> sitk.Image:
    """Clamp and cast a float32 CT/diff image to compact int16 for NIfTI."""
    clamped = sitk.Clamp(image, sitk.sitkFloat32, low, high)
    return sitk.Cast(sitk.Round(clamped), sitk.sitkInt16)


def _write_nifti(image: sitk.Image, path: Path) -> None:
    """Write *image* as a compressed NIfTI file."""
    sitk.WriteImage(image, str(path), useCompression=True)


def write_case_volumes(
    out_dir: Path,
    *,
    fixed_pct: sitk.Image,
    registered_sct: sitk.Image,
    hu_diff: sitk.Image,
    body_mask_zyx: np.ndarray,
    full_pct: sitk.Image | None = None,
) -> None:
    """Write the cropped CTs, difference, body mask, and optional full-pCT context.

    Files written to *out_dir* (created if missing): ``reference.nii.gz`` (cropped
    pCT), ``evaluated.nii.gz`` (registered sCT), ``difference.nii.gz`` (sCT - pCT),
    ``mask.nii.gz`` (body mask) and, when *full_pct* is given, ``context.nii.gz``
    (the whole pCT downsampled in X/Y). CT and difference volumes are clamped and
    stored as int16 HU.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    _write_nifti(
        _cast_int16(fixed_pct, *_CT_STORE_RANGE_HU), out_dir / "reference.nii.gz"
    )
    _write_nifti(
        _cast_int16(registered_sct, *_CT_STORE_RANGE_HU),
        out_dir / "evaluated.nii.gz",
    )
    _write_nifti(
        _cast_int16(hu_diff, *_DIFF_STORE_RANGE_HU),
        out_dir / "difference.nii.gz",
    )

    mask_img = sitk.GetImageFromArray(body_mask_zyx.astype(np.uint8))
    mask_img.CopyInformation(fixed_pct)
    _write_nifti(mask_img, out_dir / "mask.nii.gz")

    if full_pct is not None:
        context_img = _downsample_xy(full_pct)
        _write_nifti(
            _cast_int16(context_img, *_CT_STORE_RANGE_HU), out_dir / "context.nii.gz"
        )
