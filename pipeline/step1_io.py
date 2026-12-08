"""Step 1 of 5 - DICOM discovery and float32 volume loading via SimpleITK.

Next step: ``pipeline.step2_cropping``

Run standalone to verify loading on a single patient:
    uv run python -m pipeline.step1_io --patient 1
"""

from __future__ import annotations

import argparse
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import SimpleITK as sitk

from pipeline.constants import (
    GRID_DIRECTION_TOL,
    GRID_ORIGIN_TOL_MM,
    GRID_SPACING_TOL_MM,
)

AIR_HU: float = -1000.0
# Canonical location (see PROJECT_STRUCTURE.md), resolved relative to this file
# so commands work from any working directory.
DEFAULT_DATA_ROOT: Path = Path(__file__).resolve().parents[1] / "asg-3" / "task3data"
DEFAULT_IO_WORKERS: int = min(8, os.cpu_count() or 4)

_THREAD_LOCAL = threading.local()


@dataclass(frozen=True, slots=True)
class PatientPair:
    """Resolved pCT (reference) and sCT (moving) DICOM directories for one patient."""

    patient_id: int
    pct_dir: Path
    sct_dir: Path


def _is_visible_dir(path: Path) -> bool:
    """Return True for non-hidden dirs (skips macOS AppleDouble ``._*`` entries)."""
    return path.is_dir() and not path.name.startswith(".")


def _parse_patient_id(folder_name: str) -> int | None:
    """Extract the integer ID from a ``pCT_<id>`` directory name, or return None."""
    prefix, separator, suffix = folder_name.rpartition("_")
    if prefix == "pCT" and separator and suffix.isdigit():
        return int(suffix)
    return None


def _list_dicom_files(folder: Path) -> list[Path]:
    """List candidate DICOM files while skipping hidden and macOS ``._*`` sidecars."""
    # Filtering sidecars up front avoids thousands of wasted OS opens on cold runs.
    return [
        entry
        for entry in folder.iterdir()
        if entry.is_file()
        and not entry.name.startswith(".")
        and entry.suffix.lower() in ("", ".dcm", ".dicom", ".ima")
    ]


def _read_slice_float32(file_path: Path) -> sitk.Image:
    """Decode one DICOM slice directly via GDCM into ``sitkFloat32`` (releases GIL)."""
    # Reusing a thread-local GDCM reader avoids ITK's 15-format factory probe per slice.
    reader: sitk.ImageFileReader | None = getattr(_THREAD_LOCAL, "gdcm_reader", None)
    if reader is None:
        reader = sitk.ImageFileReader()
        reader.SetImageIO("GDCMImageIO")
        reader.SetOutputPixelType(sitk.sitkFloat32)
        _THREAD_LOCAL.gdcm_reader = reader
    reader.SetFileName(str(file_path))
    return reader.Execute()


def validate_volume_3d(volume: sitk.Image, label: str) -> None:
    """Ensure *volume* is a non-empty 3D image with strictly positive spacing."""
    if volume.GetDimension() != 3 or any(size <= 0 for size in volume.GetSize()):
        raise ValueError(
            f"{label} must be a non-empty 3D image, got size={volume.GetSize()}"
        )
    if any(spacing <= 0.0 for spacing in volume.GetSpacing()):
        raise ValueError(f"{label} has non-positive spacing: {volume.GetSpacing()}")


def resample_to_reference(
    moving: sitk.Image,
    reference: sitk.Image,
    transform: sitk.Transform | None = None,
    *,
    default_hu: float = AIR_HU,
) -> sitk.Image:
    """Linearly resample *moving* onto *reference*'s physical grid as ``float32``."""
    return sitk.Resample(
        moving,
        reference,
        transform if transform is not None else sitk.Transform(),
        sitk.sitkLinear,
        default_hu,
        sitk.sitkFloat32,
    )


def _stack_sorted_slices(slices: list[sitk.Image]) -> sitk.Image:
    """Sort 2D/single-slice images along the physical slice normal and stack into 3D."""
    if not slices:
        raise ValueError("Cannot stack an empty slice list.")

    first = slices[0]
    if first.GetDimension() not in (2, 3):
        raise ValueError(
            f"Cannot stack {first.GetDimension()}D DICOM slices; expected 2D or "
            "single-slice 3D images."
        )

    first_size = first.GetSize()
    first_spacing = first.GetSpacing()
    first_direction = np.asarray(first.GetDirection(), dtype=np.float64)
    first_pixel_id = first.GetPixelID()
    first_origin = np.asarray(first.GetOrigin(), dtype=np.float64)
    if first_direction.size == 4:
        direction_2d = first_direction.reshape(2, 2)
    elif first_direction.size == 9:
        direction_2d = first_direction.reshape(3, 3)[:, :2]
    else:
        raise ValueError(
            f"Invalid DICOM slice direction with {first_direction.size} values."
        )

    def origin_in_plane(image: sitk.Image) -> np.ndarray:
        origin = np.asarray(image.GetOrigin(), dtype=np.float64)
        if origin.size == 2:
            origin_xyz = np.append(origin, 0.0)
        elif origin.size == 3:
            origin_xyz = origin
        else:
            raise ValueError(f"Invalid DICOM slice origin with {origin.size} values.")
        if direction_2d.shape[0] == 2:
            basis = np.column_stack(
                (
                    np.append(direction_2d[:, 0], 0.0),
                    np.append(direction_2d[:, 1], 0.0),
                )
            )
        else:
            basis = direction_2d
        return basis.T @ origin_xyz

    first_in_plane = origin_in_plane(first)
    for index, image in enumerate(slices[1:], start=2):
        if image.GetDimension() not in (2, 3):
            raise ValueError(
                f"DICOM slice {index} has invalid dimension {image.GetDimension()}."
            )
        if image.GetDimension() == 3 and image.GetSize()[2] != 1:
            raise ValueError(
                f"DICOM slice {index} is a 3D volume, not a single 2D slice."
            )
        if image.GetSize()[:2] != first_size[:2]:
            raise ValueError(
                f"DICOM slice {index} size {image.GetSize()} differs from "
                f"the first slice size {first_size}."
            )
        if not np.allclose(
            image.GetSpacing()[:2],
            first_spacing[:2],
            atol=GRID_SPACING_TOL_MM,
            rtol=0.0,
        ):
            raise ValueError(
                f"DICOM slice {index} spacing {image.GetSpacing()} differs from "
                f"the first slice spacing {first_spacing}."
            )
        image_direction = np.asarray(image.GetDirection(), dtype=np.float64)
        if image_direction.size != first_direction.size or not np.allclose(
            image_direction,
            first_direction,
            atol=GRID_DIRECTION_TOL,
            rtol=0.0,
        ):
            raise ValueError(
                f"DICOM slice {index} direction differs from the first slice."
            )
        if image.GetPixelID() != first_pixel_id:
            raise ValueError(
                f"DICOM slice {index} pixel type differs from the first slice."
            )
        if not np.allclose(
            origin_in_plane(image),
            first_in_plane,
            atol=GRID_ORIGIN_TOL_MM,
            rtol=0.0,
        ):
            raise ValueError(
                f"DICOM slice {index} origin differs in-plane from the first slice."
            )

    first_direction = np.asarray(slices[0].GetDirection(), dtype=np.float64)
    if first_direction.size == 4:
        direction_2d = first_direction.reshape(2, 2)
        column_x = direction_2d[:, 0]
        column_y = direction_2d[:, 1]
        normal = np.cross(
            np.append(column_x, 0.0),
            np.append(column_y, 0.0),
        )
        normal_norm = float(np.linalg.norm(normal))
        if normal_norm == 0.0:
            raise ValueError("DICOM slice direction has no valid slice normal.")
        normal /= normal_norm
        direction_3d = np.column_stack(
            (
                np.append(column_x, 0.0),
                np.append(column_y, 0.0),
                normal,
            )
        )
    else:
        if first_direction.size != 9:
            raise ValueError(
                f"Invalid DICOM slice direction with {first_direction.size} values."
            )
        direction_3d = first_direction.reshape(3, 3)
    slice_normal = direction_3d[:, 2]

    # Projecting onto the slice normal handles oblique scans as well as axial CT.
    def slice_position(image: sitk.Image) -> float:
        origin = np.asarray(image.GetOrigin(), dtype=np.float64)
        if origin.size == 2:
            return float(np.dot(np.append(origin, 0.0), slice_normal))
        if origin.size != 3:
            raise ValueError(f"Invalid DICOM slice origin with {origin.size} values.")
        return float(np.dot(origin, slice_normal))

    positioned = sorted(
        ((slice_position(img), img) for img in slices),
        key=lambda item: item[0],
    )
    positions = [pos for pos, _ in positioned]
    ordered = [img for _, img in positioned]

    first_size = ordered[0].GetSize()
    if ordered[0].GetDimension() == 2:
        width, height = first_size
    else:
        width, height, _ = first_size
    volume_zyx = np.empty((len(ordered), height, width), dtype=np.float32)
    for slice_index, slice_image in enumerate(ordered):
        array = sitk.GetArrayViewFromImage(slice_image)
        volume_zyx[slice_index] = array if slice_image.GetDimension() == 2 else array[0]

    volume = sitk.GetImageFromArray(volume_zyx)
    slice_spacing = ordered[0].GetSpacing()
    spacing_x = float(slice_spacing[0])
    spacing_y = float(slice_spacing[1])
    spacing_z = (
        float(np.median(np.abs(np.diff(positions))))
        if len(ordered) > 1
        else float(slice_spacing[2])
        if len(slice_spacing) >= 3
        else 1.0
    )
    if spacing_z <= 0.0:
        raise ValueError("DICOM slices have duplicate or invalid physical Z positions.")

    first_origin = np.asarray(ordered[0].GetOrigin(), dtype=np.float64)
    if first_origin.size == 2:
        first_origin = np.array(
            (first_origin[0], first_origin[1], positions[0]),
            dtype=np.float64,
        )
    volume.SetOrigin(tuple(float(value) for value in first_origin))
    volume.SetSpacing((spacing_x, spacing_y, spacing_z))
    volume.SetDirection(tuple(direction_3d.ravel()))
    return volume


def discover_patients(data_root: Path = DEFAULT_DATA_ROOT) -> list[PatientPair]:
    """Discover matching ``(pCT_<id>, sCT_<id>)`` DICOM folder pairs under *data_root*.

    Args:
        data_root: Root directory containing ``pCT_Data/`` and ``sCT_data (deformed)/``.

    Returns:
        Patient pairs sorted by ascending numeric ``patient_id``.

    Raises:
        FileNotFoundError: If required subfolders or matching sCT folders are missing.
    """
    pct_root = data_root / "pCT_Data"
    sct_root = data_root / "sCT_data (deformed)"
    if not pct_root.is_dir() or not sct_root.is_dir():
        raise FileNotFoundError(
            "Expected 'pCT_Data' and 'sCT_data (deformed)' inside "
            f"{data_root.resolve()}"
        )

    pairs: list[PatientPair] = []
    for case_dir in sorted(p for p in pct_root.iterdir() if _is_visible_dir(p)):
        patient_id = _parse_patient_id(case_dir.name)
        if patient_id is None:
            continue

        series_dirs = sorted(d for d in case_dir.iterdir() if _is_visible_dir(d))
        if not series_dirs:
            raise FileNotFoundError(f"No DICOM series subfolder inside {case_dir}")

        sct_dir = sct_root / f"sCT_{patient_id}"
        if not sct_dir.is_dir():
            raise FileNotFoundError(f"Missing matching sCT folder: {sct_dir}")

        pairs.append(
            PatientPair(
                patient_id=patient_id,
                pct_dir=series_dirs[0],
                sct_dir=sct_dir,
            )
        )

    if not pairs:
        raise FileNotFoundError(f"No patient pairs found under {data_root.resolve()}")
    return sorted(pairs, key=lambda pair: pair.patient_id)


def find_patient(patient_id: int, data_root: Path = DEFAULT_DATA_ROOT) -> PatientPair:
    """Return the :class:`PatientPair` for *patient_id*, or raise a clear ValueError."""
    pairs = discover_patients(data_root)
    for pair in pairs:
        if pair.patient_id == patient_id:
            return pair
    available_ids = [pair.patient_id for pair in pairs]
    raise ValueError(
        f"Patient {patient_id} not found under {data_root.resolve()}. "
        f"Available IDs: {available_ids}"
    )


def build_patient_arg_parser(
    description: str, *, default_patient: int | None = 1
) -> argparse.ArgumentParser:
    """Create a CLI parser pre-populated with shared ``--data-root`` / ``--patient``."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument(
        "--patient",
        type=int,
        default=default_patient,
        help="Patient ID to process."
        if default_patient is not None
        else "Run only one patient ID (default: all patients).",
    )
    return parser


def parse_patient_cli_args(description: str) -> argparse.Namespace:
    """Parse shared ``--data-root`` and ``--patient`` CLI flags for standalone runs."""
    return build_patient_arg_parser(description).parse_args()


def load_dicom_series(
    folder: Path, *, max_workers: int = DEFAULT_IO_WORKERS
) -> sitk.Image:
    """Read a 3D DICOM CT series in a single parallel pass into a ``float32`` image.

    Unlike ``GetGDCMSeriesFileNames`` + ``ImageSeriesReader`` (which scans every file
    including macOS ``._*`` sidecars single-threaded and then opens every slice a
    second time), this skips hidden sidecars up front, decodes each slice once across
    worker threads via SimpleITK, and stacks them along the physical slice normal.

    Args:
        folder: Directory containing the DICOM slices of a single CT series.
        max_workers: Thread pool size for concurrent slice decoding.

    Returns:
        A 3D ``sitk.sitkFloat32`` image in Hounsfield Units.

    Raises:
        FileNotFoundError: If *folder* is missing or contains no readable DICOM files.
        ValueError: If *max_workers* <= 0 or the loaded image is not a valid 3D volume.
    """
    if max_workers <= 0:
        raise ValueError(f"max_workers must be > 0, got {max_workers}")
    if not folder.is_dir():
        raise FileNotFoundError(f"DICOM directory does not exist: {folder}")

    dicom_files = _list_dicom_files(folder)
    if not dicom_files:
        raise FileNotFoundError(f"No readable DICOM files found in {folder}")

    worker_count = min(max_workers, len(dicom_files))
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        slices = list(pool.map(_read_slice_float32, dicom_files))

    volume = _stack_sorted_slices(slices)
    validate_volume_3d(volume, f"volume from {folder}")
    return volume


def load_patient_pair(
    pair: PatientPair, *, max_workers: int = DEFAULT_IO_WORKERS
) -> tuple[sitk.Image, sitk.Image]:
    """Load the ``(pCT, sCT)`` float32 SimpleITK volume pair for a patient."""
    return (
        load_dicom_series(pair.pct_dir, max_workers=max_workers),
        load_dicom_series(pair.sct_dir, max_workers=max_workers),
    )


def _main() -> None:
    args = parse_patient_cli_args("Test Step 1: load a patient's pCT & sCT DICOMs.")
    pair = find_patient(args.patient, args.data_root)

    start_time = time.perf_counter()
    pct, sct = load_patient_pair(pair)
    elapsed_seconds = time.perf_counter() - start_time

    for label, volume in (("pCT", pct), ("sCT", sct)):
        stats = sitk.StatisticsImageFilter()
        stats.Execute(volume)
        spacing_mm = tuple(
            round(axis_spacing, 3) for axis_spacing in volume.GetSpacing()
        )
        origin_mm = tuple(round(axis_origin, 2) for axis_origin in volume.GetOrigin())
        print(
            f"P{pair.patient_id} {label}: size={volume.GetSize()} "
            f"spacing={spacing_mm} mm origin={origin_mm} "
            f"HU=[{stats.GetMinimum():.0f}, {stats.GetMaximum():.0f}] "
            f"dtype={volume.GetPixelIDTypeAsString()}"
        )
    print(f"Loaded both volumes in {elapsed_seconds:.2f}s")


if __name__ == "__main__":
    _main()
