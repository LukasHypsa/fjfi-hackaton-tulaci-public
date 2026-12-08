"""Synthetic sCTs with known ground truth (``asg-3/data_synthetic``) for scoring RIR.

Each synthetic sCT was made from a TCIA planning CT by a known organ warp and, in
about a third of the cases, an extra known global rigid offset. That lets us
measure registration error in millimetres instead of only HU differences:

* **TRE** (target registration error): distance between where our rigid transform
  sends a changed-region pCT point and where the true (warp + offset) transform
  sends it. Even the ideal rigid fit leaves a floor (the non-rigid warp), which
  the metadata stores, so we also report the *excess* over that floor.
* **Rigid offset error**: distance to the true global rigid offset (identity when
  no offset was applied) over the same points.

Cases are cropped exactly like the real pipeline (``crop_changed_roi``) once,
then cached as compressed ``.mha`` crops plus ``.npz`` point sets, so the cluster
only needs the small cache, not the 8 GB of DICOM.
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import SimpleITK as sitk

from pipeline.step2_cropping import crop_changed_roi

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GT_ROOT = REPO_ROOT / "asg-3" / "data_synthetic"
GT_MANIFEST = "gt_manifest.json"
MAX_POINTS_PER_CASE = 2000
LEGACY_SCENARIO = "single_lungs_fixed_8mm"


@dataclass(frozen=True, slots=True)
class GroundTruthCase:
    """One cropped synthetic pair plus the true positions of changed-region points.

    Attributes:
        name: sCT folder name (unique id).
        scenario: Warp scenario folder, e.g. ``single_heart``.
        has_rigid_offset: True when a global rigid offset was applied.
        fixed: Cropped pCT (fixed image).
        moving: Cropped sCT (moving image).
        points_mm: ``(N, 3)`` changed-region pCT points (physical x, y, z).
        true_targets_mm: ``(N, 3)`` true sCT positions of *points_mm* (warp+offset).
        rigid_targets_mm: ``(N, 3)`` positions under the true global rigid offset.
        ideal_floor_mm: Mean residual left even by the ideal rigid fit.
    """

    name: str
    scenario: str
    has_rigid_offset: bool
    fixed: sitk.Image
    moving: sitk.Image
    points_mm: np.ndarray
    true_targets_mm: np.ndarray
    rigid_targets_mm: np.ndarray
    ideal_floor_mm: float


def select_case_dirs(gt_root: Path, legacy_cases: int) -> list[Path]:
    """All current-generator cases plus *legacy_cases* old lung cases (one each)."""
    with (gt_root / "index.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    selected: list[Path] = []
    legacy_patients: set[str] = set()
    for row in rows:
        folder = REPO_ROOT / row["folder"]
        if not row["verified"].lower().startswith("t"):
            continue
        if row["scenario"] != LEGACY_SCENARIO:
            selected.append(folder)
        elif (
            len(legacy_patients) < legacy_cases
            and row["source_patient"] not in legacy_patients
        ):
            legacy_patients.add(row["source_patient"])
            selected.append(folder)
    return selected


def _euler_from_block(block: dict) -> sitk.Euler3DTransform:
    transform = sitk.Euler3DTransform()
    transform.SetCenter(block["center_mm"])
    transform.SetRotation(*block["angles_rad_xyz"])
    transform.SetTranslation(block["translation_mm"])
    return transform


def true_rigid_transform(metadata: dict) -> sitk.Transform:
    """True global rigid offset (fixed pCT -> moving sCT), identity if none applied."""
    offset = metadata["ground_truth"].get("global_rigid_offset") or {}
    if not offset.get("applied"):
        return sitk.Euler3DTransform()
    return _euler_from_block(offset["fixed_pct_to_moving_sct"])


def _changed_region_points(mask_path: Path) -> np.ndarray:
    """Evenly subsample changed-region voxel centres to at most MAX_POINTS_PER_CASE."""
    mask = sitk.ReadImage(str(mask_path))
    indices_zyx = np.argwhere(sitk.GetArrayViewFromImage(mask) > 0)
    stride = max(1, math.ceil(len(indices_zyx) / MAX_POINTS_PER_CASE))
    return np.asarray(
        [
            mask.TransformIndexToPhysicalPoint([int(v) for v in index[::-1]])
            for index in indices_zyx[::stride]
        ],
        dtype=np.float64,
    )


def _read_series(folder: Path) -> sitk.Image:
    """Read a DICOM series the way ``generate_sct.py`` did (skips LICENSE files)."""
    series_ids = sitk.ImageSeriesReader.GetGDCMSeriesIDs(str(folder))
    reader = sitk.ImageSeriesReader()
    reader.SetFileNames(
        sitk.ImageSeriesReader.GetGDCMSeriesFileNames(str(folder), series_ids[0])
    )
    reader.SetOutputPixelType(sitk.sitkFloat32)
    return reader.Execute()


def _map_points(transform: sitk.Transform, points_mm: np.ndarray) -> np.ndarray:
    return np.asarray([transform.TransformPoint(p.tolist()) for p in points_mm])


def _manifest_entry(case_dir: Path, metadata: dict) -> dict:
    ideal = metadata["ground_truth"]["ideal_rigid_for_changed_region"]
    offset = metadata["ground_truth"].get("global_rigid_offset") or {}
    return {
        "name": case_dir.name,
        "scenario": case_dir.parent.name,
        "has_rigid_offset": bool(offset.get("applied")),
        "ideal_floor_mm": float(ideal["residual_after_rigid_mm"]["mean"]),
    }


def _prepare_one(case_dir: Path, cache_dir: Path) -> dict:
    """Crop one case like the real pipeline and cache images + ground-truth points."""
    metadata = json.loads((case_dir / "metadata.json").read_text(encoding="utf-8"))
    entry = _manifest_entry(case_dir, metadata)
    if (cache_dir / f"gt_{case_dir.name}_points.npz").is_file():
        return entry
    pct = _read_series(REPO_ROOT / metadata["source_pct"]["repo_relative_path"])
    sct = _read_series(case_dir / "sCT")
    crop = crop_changed_roi(pct, sct)

    name = case_dir.name
    sitk.WriteImage(crop.fixed_pct, str(cache_dir / f"gt_{name}_fixed.mha"), True)
    sitk.WriteImage(crop.moving_sct, str(cache_dir / f"gt_{name}_moving.mha"), True)

    truth_dir = case_dir / "ground_truth"
    points = _changed_region_points(truth_dir / "changed_region_mask.nii.gz")
    field = sitk.ReadImage(str(truth_dir / "displacement_field_inverse.mha"))
    true_transform = sitk.DisplacementFieldTransform(
        sitk.Cast(field, sitk.sitkVectorFloat64)
    )
    np.savez_compressed(
        cache_dir / f"gt_{name}_points.npz",
        points=points,
        true_targets=_map_points(true_transform, points),
        rigid_targets=_map_points(true_rigid_transform(metadata), points),
    )
    return entry


def prepare_ground_truth_cache(
    gt_root: Path, cache_dir: Path, legacy_cases: int = 6
) -> int:
    """Build the ground-truth cache once (skipped if its manifest exists).

    Returns:
        Number of cached cases.
    """
    manifest_path = cache_dir / GT_MANIFEST
    if manifest_path.is_file():
        return len(json.loads(manifest_path.read_text(encoding="utf-8")))
    cache_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for case_dir in select_case_dirs(gt_root, legacy_cases):
        print(f"  ground truth: {case_dir.name}", flush=True)
        entries.append(_prepare_one(case_dir, cache_dir))
    manifest_path.write_text(json.dumps(entries, indent=1), encoding="utf-8")
    return len(entries)


def load_ground_truth_cache(cache_dir: Path) -> list[GroundTruthCase]:
    """Load cached cases, rigid-offset cases first (they fail fastest when wrong)."""
    manifest_path = cache_dir / GT_MANIFEST
    if not manifest_path.is_file():
        return []
    cases = []
    for entry in json.loads(manifest_path.read_text(encoding="utf-8")):
        name = entry["name"]
        arrays = np.load(cache_dir / f"gt_{name}_points.npz")
        cases.append(
            GroundTruthCase(
                name=name,
                scenario=entry["scenario"],
                has_rigid_offset=entry["has_rigid_offset"],
                fixed=sitk.ReadImage(
                    str(cache_dir / f"gt_{name}_fixed.mha"), sitk.sitkFloat32
                ),
                moving=sitk.ReadImage(
                    str(cache_dir / f"gt_{name}_moving.mha"), sitk.sitkFloat32
                ),
                points_mm=arrays["points"],
                true_targets_mm=arrays["true_targets"],
                rigid_targets_mm=arrays["rigid_targets"],
                ideal_floor_mm=entry["ideal_floor_mm"],
            )
        )
    return sorted(cases, key=lambda case: not case.has_rigid_offset)


MAX_BODY_POINTS = 6000
BODY_HU = -500.0
UNCHANGED_WARP_MM = 0.5


def _body_points(fixed: sitk.Image) -> np.ndarray:
    """Evenly subsample body voxels (HU > -500) of the cropped pCT."""
    indices_zyx = np.argwhere(sitk.GetArrayViewFromImage(fixed) > BODY_HU)
    stride = max(1, math.ceil(len(indices_zyx) / MAX_BODY_POINTS))
    return np.asarray(
        [
            fixed.TransformIndexToPhysicalPoint([int(v) for v in index[::-1]])
            for index in indices_zyx[::stride]
        ],
        dtype=np.float64,
    )


def prepare_body_points(gt_root: Path, cache_dir: Path, legacy_cases: int = 6) -> int:
    """Add whole-body ground truth (``gt_<name>_body.npz``) to an existing cache.

    For body points the true target comes from the same inverse displacement
    field; points the organ warp moves by < 0.5 mm are flagged *unchanged*: there
    the correct rigid answer is just the global offset (identity if none).

    Returns:
        Number of cases written.
    """
    count = 0
    for case_dir in select_case_dirs(gt_root, legacy_cases):
        out = cache_dir / f"gt_{case_dir.name}_body.npz"
        if out.is_file():
            count += 1
            continue
        metadata = json.loads((case_dir / "metadata.json").read_text(encoding="utf-8"))
        fixed = sitk.ReadImage(str(cache_dir / f"gt_{case_dir.name}_fixed.mha"))
        points = _body_points(fixed)
        field = sitk.ReadImage(
            str(case_dir / "ground_truth" / "displacement_field_inverse.mha")
        )
        true_transform = sitk.DisplacementFieldTransform(
            sitk.Cast(field, sitk.sitkVectorFloat64)
        )
        true_targets = _map_points(true_transform, points)
        rigid_targets = _map_points(true_rigid_transform(metadata), points)
        unchanged = (
            np.linalg.norm(true_targets - rigid_targets, axis=1) < UNCHANGED_WARP_MM
        )
        np.savez_compressed(
            out,
            points=points,
            true_targets=true_targets,
            rigid_targets=rigid_targets,
            unchanged=unchanged,
        )
        print(f"  body points: {case_dir.name} ({unchanged.mean():.0%} unchanged)")
        count += 1
    return count


def body_errors(
    cache_dir: Path, name: str, transform: sitk.Transform
) -> tuple[float, float]:
    """Return ``(mean error on unchanged anatomy, mean error on whole body)`` in mm."""
    arrays = np.load(cache_dir / f"gt_{name}_body.npz")
    mapped = apply_rigid(transform, arrays["points"])
    error = np.linalg.norm(mapped - arrays["true_targets"], axis=1)
    return float(error[arrays["unchanged"]].mean()), float(error.mean())


def apply_rigid(transform: sitk.Transform, points_mm: np.ndarray) -> np.ndarray:
    """Vectorized ``transform.TransformPoint`` for a rigid (matrix+offset) transform."""
    matrix = np.asarray(transform.GetMatrix(), dtype=np.float64).reshape(3, 3)
    center = np.asarray(transform.GetCenter(), dtype=np.float64)
    translation = np.asarray(transform.GetTranslation(), dtype=np.float64)
    return (points_mm - center) @ matrix.T + center + translation


def ground_truth_errors(
    case: GroundTruthCase, transform: sitk.Transform
) -> tuple[float, float]:
    """Return ``(mean TRE mm, mean rigid-offset error mm)`` of *transform* on *case*."""
    mapped = apply_rigid(transform, case.points_mm)
    tre = np.linalg.norm(mapped - case.true_targets_mm, axis=1)
    rigid_error = np.linalg.norm(mapped - case.rigid_targets_mm, axis=1)
    return float(tre.mean()), float(rigid_error.mean())
