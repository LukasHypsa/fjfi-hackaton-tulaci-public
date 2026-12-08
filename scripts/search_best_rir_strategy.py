"""Accuracy-first Optuna search over every Rigid Image Registration (RIR) strategy.

Implements the brief in ``docs/optuna_rir_strategy_agent_prompt.md``: each trial
runs a composable 4-stage rigid pipeline (center-of-image -> contour -> primary
intensity -> fine intensity) that refines one ``VersorRigid3DTransform`` in place,
so all standalone strategies of ``asg-3/ASSIGNMENT.md`` and all their hybrids are
searched. Trials are scored by mean ground-truth registration error (TRE, mm) on
synthetic sCTs with known truth (``scripts/ground_truth_cases.py``), report the
brief's body HU metrics on the 5 task patients, and must recover two known
synthetic 6-DOF misalignments before they can win.

Phase 1 explores strategy architectures; Phase 2 tunes the 2 best architectures.
All results go to ``outputs/strategy_search/`` (``study.db``, CSVs, PNGs, report).

Usage:
    uv run python -m scripts.search_best_rir_strategy --phase1-trials 20 \
        --phase2-trials 10
    uv run python -m scripts.search_best_rir_strategy --phase1-trials 100 \
        --phase2-trials 60 --resume --workers 8
    uv run python -m scripts.search_best_rir_strategy --report-only
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import multiprocessing as mp
import os
import shutil
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np
import optuna
import SimpleITK as sitk
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FormatStrFormatter

from pipeline.step1_io import (
    AIR_HU,
    DEFAULT_DATA_ROOT,
    discover_patients,
    load_patient_pair,
)
from pipeline.step2_cropping import crop_changed_roi
from pipeline.step3_registration import (
    _build_centered_rigid_transform,
    _rotation_angles_deg,
)
from pipeline.step4_metrics import ValidationMetrics, evaluate_sct
from scripts.ground_truth_cases import (
    DEFAULT_GT_ROOT,
    GroundTruthCase,
    ground_truth_errors,
    load_ground_truth_cache,
    prepare_ground_truth_cache,
)

# ---------------------------------------------------------------------------
# Constants: search space, gates, champion baseline
# ---------------------------------------------------------------------------

DEFAULT_OUTPUT_DIR = Path("outputs/strategy_search")
PHASE1_STUDY = "phase1_strategy_search"
PHASE2_STUDY = "phase2_winner_polish"
SEED = 42

PATIENT_ORDER_AFTER_P4: tuple[int, ...] = (1, 2, 3, 5)
FAST_FAIL_PATIENT = 4
CHAMPION_RMSE_BY_PATIENT: dict[int, float] = {
    1: 167.1,
    2: 125.7,
    3: 101.3,
    4: 93.5,
    5: 162.7,
}
CHAMPION_MEAN_RMSE_HU = 130.07
REGRESSION_TOLERANCE_HU = 0.5

GATE_TRANSLATION_MM = 0.60
GATE_ROTATION_DEG = 0.30
PRUNE_SYNTHETIC_MM = 2.0
PRUNE_P4_RMSE_HU = 110.0
GATE_FAIL_PENALTY_HU = 1000.0
# Ground-truth cases: prune when the rigid-offset cases are this far above the floor.
PRUNE_GT_EXCESS_MM = 2.0

BODY_HU = -500.0
LUNG_BODY_HU = -950.0
BONE_HU = 200.0
VALID_FOV_HU = -990.0
OUTSIDE_SENTINEL_HU = -5000.0
MIN_BONE_VOXELS_CENTER = 500
MIN_BONE_VOXELS_CONTOUR = 1000
MAX_FULL_SAMPLING_VOXELS = 600_000
CONTOUR_DISTANCE_CLIP_MM = 30.0

PYRAMIDS: dict[str, tuple[tuple[int, ...], tuple[float, ...]]] = {
    "single_raw": ((1,), (0.0,)),
    "two_raw": ((2, 1), (0.0, 0.0)),
    "two_blur_1mm": ((2, 1), (1.0, 0.0)),
    "two_blur_1p5mm": ((2, 1), (1.5, 0.0)),
    "two_blur_2mm": ((2, 1), (2.0, 0.0)),
    "three_blur": ((4, 2, 1), (2.0, 1.0, 0.0)),
    "three_strong_blur": ((4, 2, 1), (3.0, 1.5, 0.0)),
}
MASK_THRESHOLDS: dict[str, float | None] = {
    "full_roi": None,
    "body_and_lungs": LUNG_BODY_HU,
    "soft_tissue_and_bone": BODY_HU,
    "bone_focus": BONE_HU,
}
HU_PREPROCESS_WINDOWS: dict[str, tuple[float, float] | None] = {
    "raw": None,
    "clip_body_window": (-1000.0, 1500.0),
    "clip_soft_tissue": (-200.0, 400.0),
}
CENTER_MODES = (
    "none",
    "body_geometric_center",
    "body_moments",
    "lung_body_moments",
    "bone_moments",
)
CONTOUR_MODES = (
    "none",
    "contour_body_distance",
    "contour_body_smoothed",
    "contour_bone_distance",
)
METRICS = ("mattes_mi", "joint_hist_mi", "correlation", "ants_ncc", "mean_squares")
OPTIMIZERS = (
    "gradient_descent_line_search",
    "conjugate_gradient_line_search",
    "regular_step_gradient_descent",
    "lbfgsb",
    "powell",
    "one_plus_one_evolutionary",
)
FINE_MODES = (
    "none",
    "fine_correlation",
    "fine_mean_squares_clipped",
    "fine_mattes_mi_dense",
)
ARCHITECTURE_KEYS = (
    "center_mode",
    "contour_mode",
    "intensity_mode",
    "metric",
    "optimizer",
    "fine_refine_mode",
)

PLAIN_NAMES: dict[str, str] = {
    "mattes_mi": "Mattes mutual information",
    "joint_hist_mi": "Joint-histogram mutual information",
    "correlation": "Normalized cross-correlation",
    "ants_ncc": "Local neighborhood correlation (ANTs)",
    "mean_squares": "Mean squares",
    "gradient_descent_line_search": "Line-search gradient descent",
    "conjugate_gradient_line_search": "Line-search conjugate gradient",
    "regular_step_gradient_descent": "Regular-step gradient descent",
    "lbfgsb": "Limited-memory BFGS (bounded)",
    "powell": "Powell",
    "one_plus_one_evolutionary": "One-plus-one evolutionary",
    "none": "none",
    "body_geometric_center": "body bounding-box center",
    "body_moments": "body center of mass",
    "lung_body_moments": "body + lung center of mass",
    "bone_moments": "bone center of mass",
    "contour_body_distance": "body outline distance map",
    "contour_body_smoothed": "smoothed body outline",
    "contour_bone_distance": "bone surface distance map",
    "fine_correlation": "fine normalized cross-correlation",
    "fine_mean_squares_clipped": "fine mean squares (clipped HU)",
    "fine_mattes_mi_dense": "fine dense Mattes mutual information",
}


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IntensitySettings:
    """One intensity-based registration pass (Stage 3 or Stage 4)."""

    metric: str = "mattes_mi"
    histogram_bins: int = 24
    joint_pdf_smoothing_var: float = 1.5
    ncc_radius: int = 2
    hu_preprocess: str = "raw"
    optimizer: str = "gradient_descent_line_search"
    learning_rate: float = 1.0
    max_step_mm: float = 0.5
    line_search_iters: int = 4
    max_iterations: int = 14
    min_step: float = 1e-3
    relaxation_factor: float = 0.5
    gradient_tolerance: float = 1e-5
    step_length: float = 0.5
    initial_radius: float = 1.0
    growth_factor: float = 1.05
    shrink_factor: float = 0.95
    shrink_factors: tuple[int, ...] = (2, 1)
    smoothing_sigmas: tuple[float, ...] = (1.5, 0.0)
    mask_threshold_hu: float | None = LUNG_BODY_HU
    use_moving_mask: bool = False
    sampling_strategy: str = "RANDOM"
    target_samples: int = 45_000
    reg_interpolator: str = "linear"
    scales_mode: str = "physical_shift"


@dataclass(frozen=True, slots=True)
class StrategyConfig:
    """Full 4-stage rigid strategy evaluated by one trial."""

    center_mode: str = "none"
    contour_mode: str = "none"
    intensity: IntensitySettings | None = None
    fine_refine_mode: str = "none"

    def to_flat(self) -> dict[str, Any]:
        """Flatten to JSON-friendly ``{name: value}`` for CSV and the report."""
        flat: dict[str, Any] = {
            "center_mode": self.center_mode,
            "contour_mode": self.contour_mode,
            "intensity_mode": "intensity" if self.intensity else "none",
            "fine_refine_mode": self.fine_refine_mode,
        }
        if self.intensity is not None:
            flat.update(asdict(self.intensity))
        return flat


@dataclass(frozen=True, slots=True)
class PreparedCase:
    """Cropped patient pair kept in RAM for all trials of one worker."""

    patient_id: int
    fixed: sitk.Image
    moving: sitk.Image


@dataclass(frozen=True, slots=True)
class SyntheticCase:
    """Known 6-DOF misalignment applied to a clean pCT ROI (ground truth exists)."""

    name: str
    fixed: sitk.Image
    moving: sitk.Image
    applied: sitk.Euler3DTransform


@dataclass(slots=True)
class StrategyRun:
    """Outcome of one 4-stage registration on one image pair."""

    transform: sitk.VersorRigid3DTransform
    seconds: float
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SearchSettings:
    """Run-wide knobs shared by all worker processes."""

    output_dir: Path
    cache_dir: Path
    threads_per_worker: int
    registration_budget_s: float
    trial_budget_s: float


class TrialBudgetExceeded(RuntimeError):
    """Raised when one trial exceeds its wall-clock budget."""


# ---------------------------------------------------------------------------
# Data preparation (load + crop once, cache to disk for worker processes)
# ---------------------------------------------------------------------------


def build_synthetic_moving(
    full_pct: sitk.Image,
    reference_grid: sitk.Image,
    applied: sitk.Transform,
) -> sitk.Image:
    """Resample *full_pct* through *applied* so that ``applied o recovered = I``.

    The moving image is sampled on *reference_grid* (the padded sCT crop) so the
    synthetic case has the same field-of-view asymmetry as the real data.
    """
    return sitk.Resample(
        full_pct, reference_grid, applied, sitk.sitkLinear, AIR_HU, sitk.sitkFloat32
    )


def make_applied_transform(
    fixed: sitk.Image,
    shift_mm: tuple[float, float, float],
    rotation_deg: tuple[float, float, float],
) -> sitk.Euler3DTransform:
    """Build the known misalignment pivoting at the fixed ROI center."""
    pivot = _build_centered_rigid_transform(fixed).GetCenter()
    applied = sitk.Euler3DTransform()
    applied.SetCenter(pivot)
    applied.SetRotation(*(math.radians(angle) for angle in rotation_deg))
    applied.SetTranslation(shift_mm)
    return applied


SYNTHETIC_SPECS: tuple[tuple[str, int, tuple[float, ...], tuple[float, ...]], ...] = (
    ("A", 3, (3.5, -2.5, 5.0), (0.0, 0.0, 1.5)),
    ("B", 4, (-4.0, 3.0, -5.0), (1.5, -1.5, -1.0)),
)


def _cache_paths(cache_dir: Path, stem: str) -> tuple[Path, Path]:
    return cache_dir / f"{stem}_fixed.mha", cache_dir / f"{stem}_moving.mha"


def prepare_cache(data_root: Path, cache_dir: Path) -> None:
    """Load and crop every patient once and write crops + synthetic cases to disk."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    if (cache_dir / "manifest.json").is_file():
        return

    patient_ids: list[int] = []
    for pair in discover_patients(data_root):
        pct, sct = load_patient_pair(pair)
        crop = crop_changed_roi(pct, sct)
        fixed_path, moving_path = _cache_paths(cache_dir, f"patient_{pair.patient_id}")
        sitk.WriteImage(crop.fixed_pct, str(fixed_path))
        sitk.WriteImage(crop.moving_sct, str(moving_path))
        patient_ids.append(pair.patient_id)

        for name, source_id, shift, rotation in SYNTHETIC_SPECS:
            if source_id != pair.patient_id:
                continue
            applied = make_applied_transform(crop.fixed_pct, shift, rotation)
            moving = build_synthetic_moving(pct, crop.moving_sct, applied)
            fixed_path, moving_path = _cache_paths(cache_dir, f"synthetic_{name}")
            sitk.WriteImage(crop.fixed_pct, str(fixed_path))
            sitk.WriteImage(moving, str(moving_path))

    manifest = {"patients": patient_ids, "synthetic": [s[0] for s in SYNTHETIC_SPECS]}
    (cache_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def load_cache(cache_dir: Path) -> tuple[dict[int, PreparedCase], list[SyntheticCase]]:
    """Read cached crops and synthetic cases written by :func:`prepare_cache`."""
    manifest = json.loads((cache_dir / "manifest.json").read_text(encoding="utf-8"))
    cases: dict[int, PreparedCase] = {}
    for patient_id in manifest["patients"]:
        fixed_path, moving_path = _cache_paths(cache_dir, f"patient_{patient_id}")
        cases[patient_id] = PreparedCase(
            patient_id,
            sitk.ReadImage(str(fixed_path), sitk.sitkFloat32),
            sitk.ReadImage(str(moving_path), sitk.sitkFloat32),
        )

    synthetics: list[SyntheticCase] = []
    for name, _, shift, rotation in SYNTHETIC_SPECS:
        if name not in manifest["synthetic"]:
            continue
        fixed_path, moving_path = _cache_paths(cache_dir, f"synthetic_{name}")
        fixed = sitk.ReadImage(str(fixed_path), sitk.sitkFloat32)
        synthetics.append(
            SyntheticCase(
                name,
                fixed,
                sitk.ReadImage(str(moving_path), sitk.sitkFloat32),
                make_applied_transform(fixed, shift, rotation),
            )
        )
    return cases, synthetics


# ---------------------------------------------------------------------------
# Stage 1: center-of-image initialization
# ---------------------------------------------------------------------------


def _shared_fov_arrays(
    fixed: sitk.Image, moving: sitk.Image
) -> tuple[np.ndarray, np.ndarray]:
    """Return fixed and moving HU arrays restricted to their shared physical domain.

    The moving image is resampled (identity) onto the fixed grid, which drops the
    extra moving margin; voxels the moving image does not cover are blanked in
    both arrays. Hence neither the asymmetric +25 mm moving margin nor -1000 HU
    box padding can create a fake centroid offset.
    """
    moving_on_fixed = sitk.Resample(
        moving,
        fixed,
        sitk.Transform(),
        sitk.sitkLinear,
        OUTSIDE_SENTINEL_HU,
        sitk.sitkFloat32,
    )
    fixed_zyx = sitk.GetArrayFromImage(fixed)
    moving_zyx = sitk.GetArrayFromImage(moving_on_fixed)
    outside = moving_zyx < (OUTSIDE_SENTINEL_HU + AIR_HU) / 2.0
    fixed_zyx[outside] = AIR_HU
    moving_zyx[outside] = AIR_HU
    return fixed_zyx, moving_zyx


def _mask_center_index(mask_zyx: np.ndarray, geometric: bool) -> np.ndarray:
    """Return the ``(x, y, z)`` continuous index of a mask's bbox center or centroid."""
    coords = np.argwhere(mask_zyx)
    if geometric:
        center_zyx = (coords.min(axis=0) + coords.max(axis=0)) / 2.0
    else:
        center_zyx = coords.mean(axis=0)
    return center_zyx[::-1].astype(np.float64)


def compute_center_offset(
    fixed: sitk.Image, moving: sitk.Image, center_mode: str
) -> tuple[tuple[float, float, float], str | None]:
    """Return the fixed->moving translation (mm) aligning tissue centers.

    Returns:
        ``(translation_mm, note)``; *note* explains a fallback to zero shift.
    """
    if center_mode == "none":
        return (0.0, 0.0, 0.0), None
    thresholds = {
        "body_geometric_center": BODY_HU,
        "body_moments": BODY_HU,
        "lung_body_moments": LUNG_BODY_HU,
        "bone_moments": BONE_HU,
    }
    threshold = thresholds[center_mode]
    fixed_zyx, moving_zyx = _shared_fov_arrays(fixed, moving)
    fixed_mask = fixed_zyx > threshold
    moving_mask = moving_zyx > threshold

    min_voxels = MIN_BONE_VOXELS_CENTER if center_mode == "bone_moments" else 1
    if min(fixed_mask.sum(), moving_mask.sum()) < min_voxels:
        return (0.0, 0.0, 0.0), f"{center_mode}: too few voxels, zero shift used"

    geometric = center_mode == "body_geometric_center"
    fixed_point = fixed.TransformContinuousIndexToPhysicalPoint(
        _mask_center_index(fixed_mask, geometric).tolist()
    )
    moving_point = fixed.TransformContinuousIndexToPhysicalPoint(
        _mask_center_index(moving_mask, geometric).tolist()
    )
    offset = np.asarray(moving_point) - np.asarray(fixed_point)
    return (float(offset[0]), float(offset[1]), float(offset[2])), None


# ---------------------------------------------------------------------------
# Shared registration helpers
# ---------------------------------------------------------------------------


def _attach_time_budget(
    registration: sitk.ImageRegistrationMethod, budget_s: float
) -> None:
    """Stop the optimizer cleanly once *budget_s* seconds have elapsed."""
    if budget_s <= 0 or not hasattr(registration, "StopRegistration"):
        return
    deadline = time.perf_counter() + budget_s

    def _check() -> None:
        if time.perf_counter() > deadline:
            registration.StopRegistration()

    registration.AddCommand(sitk.sitkIterationEvent, _check)


def _set_pyramid(
    registration: sitk.ImageRegistrationMethod,
    shrink_factors: Iterable[int],
    smoothing_sigmas: Iterable[float],
) -> None:
    registration.SetShrinkFactorsPerLevel(shrinkFactors=list(shrink_factors))
    registration.SetSmoothingSigmasPerLevel(smoothingSigmas=list(smoothing_sigmas))
    registration.SmoothingSigmasAreSpecifiedInPhysicalUnitsOn()


def _set_line_search_descent(
    registration: sitk.ImageRegistrationMethod,
    *,
    learning_rate: float,
    max_iterations: int,
    line_search_iters: int,
    max_step_mm: float,
) -> None:
    registration.SetOptimizerAsGradientDescentLineSearch(
        learningRate=learning_rate,
        numberOfIterations=max_iterations,
        convergenceMinimumValue=1e-5,
        convergenceWindowSize=5,
        lineSearchMaximumIterations=line_search_iters,
        estimateLearningRate=registration.EachIteration,
        maximumStepSizeInPhysicalUnits=max_step_mm,
    )


def _binary_mask(image: sitk.Image, threshold_hu: float) -> sitk.Image:
    return sitk.Cast(sitk.Greater(image, threshold_hu), sitk.sitkUInt8)


def _count_nonzero(mask: sitk.Image) -> int:
    return int(np.count_nonzero(sitk.GetArrayViewFromImage(mask)))


# ---------------------------------------------------------------------------
# Stage 2: contour-based registration
# ---------------------------------------------------------------------------


def _contour_feature(mask: sitk.Image, contour_mode: str) -> sitk.Image:
    """Turn a binary outline into a smooth float image a rigid metric can follow."""
    if contour_mode == "contour_body_smoothed":
        return sitk.SmoothingRecursiveGaussian(sitk.Cast(mask, sitk.sitkFloat32), 2.0)
    distance = sitk.SignedMaurerDistanceMap(
        mask, insideIsPositive=False, squaredDistance=False, useImageSpacing=True
    )
    return sitk.Clamp(
        distance,
        sitk.sitkFloat32,
        -CONTOUR_DISTANCE_CLIP_MM,
        CONTOUR_DISTANCE_CLIP_MM,
    )


def run_contour_stage(
    fixed: sitk.Image,
    moving: sitk.Image,
    transform: sitk.VersorRigid3DTransform,
    contour_mode: str,
    budget_s: float = 0.0,
) -> str | None:
    """Refine *transform* in place by aligning anatomical contours (6-DOF).

    Returns:
        A note when the stage was skipped (e.g. too little bone), else ``None``.
    """
    if contour_mode == "none":
        return None
    is_bone = contour_mode == "contour_bone_distance"
    threshold = BONE_HU if is_bone else BODY_HU
    fixed_mask = _binary_mask(fixed, threshold)
    moving_mask = _binary_mask(moving, threshold)
    min_voxels = MIN_BONE_VOXELS_CONTOUR if is_bone else 1
    if min(_count_nonzero(fixed_mask), _count_nonzero(moving_mask)) < min_voxels:
        return f"{contour_mode}: too few voxels, stage skipped"

    registration = sitk.ImageRegistrationMethod()
    registration.SetMetricAsMeanSquares()
    total_voxels = int(np.prod(fixed.GetSize()))
    registration.SetMetricSamplingStrategy(registration.RANDOM)
    registration.SetMetricSamplingPercentage(
        float(np.clip(60_000 / total_voxels, 0.01, 1.0)), seed=SEED
    )
    registration.SetInterpolator(sitk.sitkLinear)
    _set_line_search_descent(
        registration,
        learning_rate=1.0,
        max_iterations=30,
        line_search_iters=6,
        max_step_mm=1.0,
    )
    registration.SetOptimizerScalesFromPhysicalShift()
    registration.SetInitialTransform(transform, inPlace=True)
    _set_pyramid(registration, (2, 1), (1.0, 0.0))
    _attach_time_budget(registration, budget_s)
    registration.Execute(
        _contour_feature(fixed_mask, contour_mode),
        _contour_feature(moving_mask, contour_mode),
    )
    return None


# ---------------------------------------------------------------------------
# Stages 3 & 4: intensity-based registration
# ---------------------------------------------------------------------------


def _set_metric(
    registration: sitk.ImageRegistrationMethod, settings: IntensitySettings
) -> None:
    metric = settings.metric
    if metric == "mattes_mi":
        registration.SetMetricAsMattesMutualInformation(
            numberOfHistogramBins=settings.histogram_bins
        )
    elif metric == "joint_hist_mi":
        registration.SetMetricAsJointHistogramMutualInformation(
            numberOfHistogramBins=settings.histogram_bins,
            varianceForJointPDFSmoothing=settings.joint_pdf_smoothing_var,
        )
    elif metric == "correlation":
        registration.SetMetricAsCorrelation()
    elif metric == "ants_ncc":
        registration.SetMetricAsANTSNeighborhoodCorrelation(radius=settings.ncc_radius)
    elif metric == "mean_squares":
        registration.SetMetricAsMeanSquares()
    else:
        raise ValueError(f"Unknown metric: {metric}")


def _set_optimizer(
    registration: sitk.ImageRegistrationMethod, settings: IntensitySettings
) -> None:
    name = settings.optimizer
    if name == "gradient_descent_line_search":
        _set_line_search_descent(
            registration,
            learning_rate=settings.learning_rate,
            max_iterations=settings.max_iterations,
            line_search_iters=settings.line_search_iters,
            max_step_mm=settings.max_step_mm,
        )
    elif name == "conjugate_gradient_line_search":
        registration.SetOptimizerAsConjugateGradientLineSearch(
            learningRate=settings.learning_rate,
            numberOfIterations=settings.max_iterations,
            convergenceMinimumValue=1e-5,
            convergenceWindowSize=5,
            lineSearchMaximumIterations=settings.line_search_iters,
            estimateLearningRate=registration.EachIteration,
            maximumStepSizeInPhysicalUnits=settings.max_step_mm,
        )
    elif name == "regular_step_gradient_descent":
        # Regular-step descent normalizes the gradient, so the rate is a step in mm.
        registration.SetOptimizerAsRegularStepGradientDescent(
            learningRate=settings.learning_rate,
            minStep=settings.min_step,
            numberOfIterations=settings.max_iterations,
            relaxationFactor=settings.relaxation_factor,
            gradientMagnitudeTolerance=1e-6,
            estimateLearningRate=registration.Never,
        )
    elif name == "lbfgsb":
        registration.SetOptimizerAsLBFGSB(
            gradientConvergenceTolerance=settings.gradient_tolerance,
            numberOfIterations=settings.max_iterations,
            maximumNumberOfCorrections=5,
            maximumNumberOfFunctionEvaluations=4 * settings.max_iterations,
            costFunctionConvergenceFactor=1e7,
        )
    elif name == "powell":
        registration.SetOptimizerAsPowell(
            numberOfIterations=settings.max_iterations,
            maximumLineIterations=10,
            stepLength=settings.step_length,
            stepTolerance=1e-4,
            valueTolerance=1e-6,
        )
    elif name == "one_plus_one_evolutionary":
        registration.SetOptimizerAsOnePlusOneEvolutionary(
            numberOfIterations=settings.max_iterations,
            epsilon=1.5e-4,
            initialRadius=settings.initial_radius,
            growthFactor=settings.growth_factor,
            shrinkFactor=settings.shrink_factor,
            seed=SEED,
        )
    else:
        raise ValueError(f"Unknown optimizer: {name}")


def _preprocess_intensity(image: sitk.Image, hu_preprocess: str) -> sitk.Image:
    """Clamp HU for the registration input only (evaluation always uses raw HU)."""
    window = HU_PREPROCESS_WINDOWS[hu_preprocess]
    if window is None:
        return image
    return sitk.Clamp(image, sitk.sitkFloat32, window[0], window[1])


def _resolve_fixed_mask(
    fixed: sitk.Image, settings: IntensitySettings, notes: list[str]
) -> sitk.Image | None:
    """Build the fixed metric mask, falling back from bone focus when bone is scarce."""
    threshold = settings.mask_threshold_hu
    if threshold is None:
        return None
    mask = _binary_mask(fixed, threshold)
    if threshold >= BONE_HU and _count_nonzero(mask) < MIN_BONE_VOXELS_CONTOUR:
        notes.append("bone_focus mask: too little bone, used body_and_lungs")
        mask = _binary_mask(fixed, LUNG_BODY_HU)
    return mask


def _set_sampling(
    registration: sitk.ImageRegistrationMethod,
    settings: IntensitySettings,
    sampled_voxels: int,
    notes: list[str],
) -> None:
    """Apply the sampling strategy, keeping full-voxel sampling tractable."""
    strategy = settings.sampling_strategy
    target = settings.target_samples
    if strategy == "NONE" and settings.metric == "ants_ncc":
        notes.append("full sampling too slow for local correlation: random 45k used")
        strategy, target = "RANDOM", 45_000
    elif strategy == "NONE" and sampled_voxels > MAX_FULL_SAMPLING_VOXELS:
        notes.append("full sampling over voxel cap: random 120k used")
        strategy, target = "RANDOM", 120_000

    if strategy == "NONE":
        registration.SetMetricSamplingStrategy(registration.NONE)
        return
    # Same fraction rule as the production default so the champion is reproduced.
    fraction = float(np.clip(target / max(sampled_voxels, 1), 0.003, 0.25))
    method = registration.RANDOM if strategy == "RANDOM" else registration.REGULAR
    registration.SetMetricSamplingStrategy(method)
    registration.SetMetricSamplingPercentage(fraction, seed=SEED)


def run_intensity_stage(
    fixed: sitk.Image,
    moving: sitk.Image,
    transform: sitk.VersorRigid3DTransform,
    settings: IntensitySettings,
    budget_s: float = 0.0,
) -> list[str]:
    """Refine *transform* in place with one multi-resolution intensity registration.

    Returns:
        Notes describing any fallback applied to the requested settings.
    """
    notes: list[str] = []
    registration = sitk.ImageRegistrationMethod()
    _set_metric(registration, settings)

    fixed_mask = _resolve_fixed_mask(fixed, settings, notes)
    if fixed_mask is not None:
        registration.SetMetricFixedMask(fixed_mask)
        sampled_voxels = _count_nonzero(fixed_mask)
    else:
        sampled_voxels = int(np.prod(fixed.GetSize()))
    if settings.use_moving_mask:
        moving_threshold = settings.mask_threshold_hu
        if moving_threshold is None or moving_threshold >= BONE_HU:
            moving_threshold = VALID_FOV_HU
        registration.SetMetricMovingMask(_binary_mask(moving, moving_threshold))

    _set_sampling(registration, settings, sampled_voxels, notes)
    interpolator = (
        sitk.sitkBSpline if settings.reg_interpolator == "bspline" else sitk.sitkLinear
    )
    registration.SetInterpolator(interpolator)
    _set_optimizer(registration, settings)
    if settings.scales_mode == "jacobian":
        registration.SetOptimizerScalesFromJacobian()
    else:
        registration.SetOptimizerScalesFromPhysicalShift()
    registration.SetInitialTransform(transform, inPlace=True)
    _set_pyramid(registration, settings.shrink_factors, settings.smoothing_sigmas)
    _attach_time_budget(registration, budget_s)

    registration.Execute(
        _preprocess_intensity(fixed, settings.hu_preprocess),
        _preprocess_intensity(moving, settings.hu_preprocess),
    )
    return notes


def fine_refine_settings(
    fine_mode: str, primary: IntensitySettings
) -> IntensitySettings | None:
    """Return the fixed full-resolution Stage 4 settings for *fine_mode*."""
    if fine_mode == "none":
        return None
    base = replace(
        primary,
        optimizer="gradient_descent_line_search",
        learning_rate=1.0,
        line_search_iters=4,
        max_iterations=10,
        shrink_factors=(1,),
        smoothing_sigmas=(0.0,),
        sampling_strategy="RANDOM",
        target_samples=60_000,
        hu_preprocess="raw",
        reg_interpolator="linear",
        scales_mode="physical_shift",
    )
    if fine_mode == "fine_correlation":
        return replace(base, metric="correlation", max_step_mm=0.25)
    if fine_mode == "fine_mean_squares_clipped":
        return replace(
            base,
            metric="mean_squares",
            hu_preprocess="clip_body_window",
            max_step_mm=0.25,
        )
    if fine_mode == "fine_mattes_mi_dense":
        return replace(
            base,
            metric="mattes_mi",
            histogram_bins=32,
            target_samples=100_000,
            max_step_mm=0.20,
        )
    raise ValueError(f"Unknown fine refinement mode: {fine_mode}")


# ---------------------------------------------------------------------------
# Full 4-stage pipeline + evaluation
# ---------------------------------------------------------------------------


def register_with_strategy(
    fixed: sitk.Image,
    moving: sitk.Image,
    config: StrategyConfig,
    budget_s: float = 0.0,
) -> StrategyRun:
    """Run all enabled stages, refining one rigid transform in place."""
    start = time.perf_counter()
    transform = _build_centered_rigid_transform(fixed)
    notes: list[str] = []

    offset, note = compute_center_offset(fixed, moving, config.center_mode)
    transform.SetTranslation(offset)
    if note:
        notes.append(note)

    note = run_contour_stage(fixed, moving, transform, config.contour_mode, budget_s)
    if note:
        notes.append(note)

    if config.intensity is not None:
        notes += run_intensity_stage(
            fixed, moving, transform, config.intensity, budget_s
        )
        fine = fine_refine_settings(config.fine_refine_mode, config.intensity)
        if fine is not None:
            notes += run_intensity_stage(fixed, moving, transform, fine, budget_s)

    return StrategyRun(transform, time.perf_counter() - start, notes)


def synthetic_residual(
    applied: sitk.Transform,
    recovered: sitk.Transform,
    reference_point: tuple[float, float, float],
) -> tuple[float, float]:
    """Return ``(translation_mm, rotation_deg)`` left by ``applied o recovered``.

    A perfect recovery is the exact inverse of *applied*, giving ``(0, 0)``.
    """
    mapped = applied.TransformPoint(recovered.TransformPoint(reference_point))
    translation_mm = float(np.linalg.norm(np.subtract(mapped, reference_point)))
    applied_matrix = np.asarray(applied.GetMatrix()).reshape(3, 3)
    recovered_matrix = np.asarray(recovered.GetMatrix()).reshape(3, 3)
    combined = applied_matrix @ recovered_matrix
    cos_angle = float(np.clip((np.trace(combined) - 1.0) / 2.0, -1.0, 1.0))
    return translation_mm, math.degrees(math.acos(cos_angle))


def resample_onto_fixed(
    fixed: sitk.Image, moving: sitk.Image, transform: sitk.Transform
) -> sitk.Image:
    """Resample with linear interpolation on the exact fixed grid (fair evaluation)."""
    return sitk.Resample(
        moving, fixed, transform, sitk.sitkLinear, AIR_HU, sitk.sitkFloat32
    )


def evaluate_patient(
    case: PreparedCase, config: StrategyConfig, budget_s: float
) -> tuple[ValidationMetrics, StrategyRun]:
    """Register one patient with *config* and compute Step 4 validation metrics."""
    run = register_with_strategy(case.fixed, case.moving, config, budget_s)
    registered = resample_onto_fixed(case.fixed, case.moving, run.transform)
    _, metrics = evaluate_sct(case.fixed, registered)
    return metrics, run


def evaluate_synthetic(
    case: SyntheticCase, config: StrategyConfig, budget_s: float
) -> tuple[float, float, StrategyRun]:
    """Register a synthetic case and return its translation/rotation residuals."""
    run = register_with_strategy(case.fixed, case.moving, config, budget_s)
    center = _build_centered_rigid_transform(case.fixed).GetCenter()
    translation_mm, rotation_deg = synthetic_residual(
        case.applied, run.transform, center
    )
    return translation_mm, rotation_deg, run


# ---------------------------------------------------------------------------
# Search space: Phase 1 (architecture discovery) and Phase 2 (polish)
# ---------------------------------------------------------------------------


def _suggest_optimizer_settings(
    trial: optuna.Trial, optimizer: str, phase: int
) -> dict[str, Any]:
    """Suggest the conditional hyperparameters of *optimizer*."""
    wide = phase == 2
    if optimizer == "gradient_descent_line_search":
        return {
            "learning_rate": trial.suggest_float("gdls_learning_rate", 0.25, 2.0),
            "max_step_mm": trial.suggest_float(
                "gdls_max_step_mm", 0.15 if wide else 0.2, 1.5
            ),
            "line_search_iters": (
                trial.suggest_int("gdls_line_search_iters", 2, 12)
                if wide
                else trial.suggest_categorical(
                    "gdls_line_search_iters", [3, 4, 6, 8, 10]
                )
            ),
            "max_iterations": (
                trial.suggest_int("gdls_max_iterations", 8, 35)
                if wide
                else trial.suggest_categorical("gdls_max_iterations", [10, 14, 20, 30])
            ),
        }
    if optimizer == "conjugate_gradient_line_search":
        return {
            "learning_rate": trial.suggest_float("cg_learning_rate", 0.25, 2.0),
            "max_step_mm": trial.suggest_float("cg_max_step_mm", 0.15, 1.5)
            if wide
            else 1.0,
            "line_search_iters": (
                trial.suggest_int("cg_line_search_iters", 2, 12)
                if wide
                else trial.suggest_categorical("cg_line_search_iters", [3, 5, 8])
            ),
            "max_iterations": (
                trial.suggest_int("cg_max_iterations", 8, 35)
                if wide
                else trial.suggest_categorical("cg_max_iterations", [10, 15, 25])
            ),
        }
    if optimizer == "regular_step_gradient_descent":
        return {
            "learning_rate": trial.suggest_float("rsgd_learning_rate", 0.2, 2.0),
            "min_step": trial.suggest_float("rsgd_min_step", 1e-4, 1e-2, log=True),
            "relaxation_factor": trial.suggest_float("rsgd_relaxation", 0.3, 0.7),
            "max_iterations": (
                trial.suggest_int("rsgd_max_iterations", 15, 80)
                if wide
                else trial.suggest_categorical("rsgd_max_iterations", [20, 40, 60])
            ),
        }
    if optimizer == "lbfgsb":
        return {
            "max_iterations": (
                trial.suggest_int("lbfgsb_max_iterations", 10, 60)
                if wide
                else trial.suggest_categorical("lbfgsb_max_iterations", [15, 30, 50])
            ),
            "gradient_tolerance": trial.suggest_float(
                "lbfgsb_tolerance", 1e-6, 1e-4, log=True
            ),
        }
    if optimizer == "powell":
        return {
            "max_iterations": (
                trial.suggest_int("powell_max_iterations", 5, 25)
                if wide
                else trial.suggest_categorical("powell_max_iterations", [10, 20])
            ),
            "step_length": trial.suggest_float("powell_step_length", 0.15, 1.5)
            if wide
            else trial.suggest_float("powell_step_length", 0.2, 1.5),
        }
    return {
        "initial_radius": trial.suggest_float("opo_initial_radius", 0.5, 2.0),
        "growth_factor": trial.suggest_float("opo_growth", 1.02, 1.10),
        "shrink_factor": trial.suggest_float("opo_shrink", 0.85, 0.98),
        "max_iterations": (
            trial.suggest_int("opo_max_iterations", 60, 200)
            if wide
            else trial.suggest_categorical("opo_max_iterations", [80, 150])
        ),
    }


def _suggest_metric_settings(
    trial: optuna.Trial, metric: str, phase: int
) -> dict[str, Any]:
    """Suggest the conditional hyperparameters of *metric*."""
    wide = phase == 2
    if metric == "mattes_mi":
        bins = (
            trial.suggest_int("mattes_bins", 12, 64, step=4)
            if wide
            else trial.suggest_categorical("mattes_bins", [16, 20, 24, 32, 48, 64])
        )
        return {"histogram_bins": bins}
    if metric == "joint_hist_mi":
        bins = (
            trial.suggest_int("jhmi_bins", 12, 64, step=4)
            if wide
            else trial.suggest_categorical("jhmi_bins", [16, 24, 32, 48])
        )
        return {
            "histogram_bins": bins,
            "joint_pdf_smoothing_var": trial.suggest_float(
                "jhmi_smoothing_var", 0.5, 2.0
            ),
        }
    if metric == "ants_ncc":
        return {"ncc_radius": trial.suggest_categorical("ncc_radius", [2, 3, 4])}
    if metric == "mean_squares" and not wide:
        return {
            "hu_preprocess": trial.suggest_categorical(
                "ms_hu_preprocess", list(HU_PREPROCESS_WINDOWS)
            )
        }
    return {}


def _suggest_phase1_sampling(trial: optuna.Trial) -> dict[str, Any]:
    strategy = trial.suggest_categorical(
        "sampling_strategy", ["RANDOM", "REGULAR", "NONE"]
    )
    if strategy == "RANDOM":
        target = trial.suggest_categorical(
            "random_target_samples", [20_000, 45_000, 80_000, 120_000]
        )
    elif strategy == "REGULAR":
        target = trial.suggest_categorical("regular_target_samples", [30_000, 60_000])
    else:
        target = 0
    return {"sampling_strategy": strategy, "target_samples": target}


def suggest_phase1_config(trial: optuna.Trial) -> StrategyConfig:
    """Sample one 4-stage strategy from the full Phase 1 search space."""
    center_mode = trial.suggest_categorical("center_mode", list(CENTER_MODES))
    contour_mode = trial.suggest_categorical("contour_mode", list(CONTOUR_MODES))
    intensity_mode = trial.suggest_categorical("intensity_mode", ["none", "intensity"])
    if intensity_mode == "none":
        return StrategyConfig(center_mode, contour_mode, None, "none")

    metric = trial.suggest_categorical("metric", list(METRICS))
    optimizer = trial.suggest_categorical("optimizer", list(OPTIMIZERS))
    pyramid = trial.suggest_categorical("pyramid", list(PYRAMIDS))
    mask_mode = trial.suggest_categorical("mask_mode", list(MASK_THRESHOLDS))
    shrink_factors, smoothing_sigmas = PYRAMIDS[pyramid]
    values: dict[str, Any] = {
        "metric": metric,
        "optimizer": optimizer,
        "shrink_factors": shrink_factors,
        "smoothing_sigmas": smoothing_sigmas,
        "mask_threshold_hu": MASK_THRESHOLDS[mask_mode],
        "use_moving_mask": trial.suggest_categorical("use_moving_mask", [False, True]),
        "reg_interpolator": trial.suggest_categorical(
            "reg_interpolator", ["linear", "bspline"]
        ),
        "scales_mode": trial.suggest_categorical(
            "scales_mode", ["physical_shift", "jacobian"]
        ),
    }
    values.update(_suggest_metric_settings(trial, metric, phase=1))
    values.update(_suggest_optimizer_settings(trial, optimizer, phase=1))
    values.update(_suggest_phase1_sampling(trial))
    fine_mode = trial.suggest_categorical("fine_refine_mode", list(FINE_MODES))
    return StrategyConfig(
        center_mode, contour_mode, IntensitySettings(**values), fine_mode
    )


def architecture_key(flat: dict[str, Any]) -> str:
    """Stable text key identifying a strategy architecture."""
    return "|".join(str(flat.get(key, "none")) for key in ARCHITECTURE_KEYS)


def suggest_phase2_config(
    trial: optuna.Trial, architectures: list[dict[str, Any]]
) -> StrategyConfig:
    """Tune hyperparameters finely inside one of the locked winning architectures."""
    keys = [arch["key"] for arch in architectures]
    arch = architectures[keys.index(trial.suggest_categorical("architecture", keys))]
    shrink_factors = tuple(arch["shrink_factors"])
    coarse_sigma = trial.suggest_float("coarse_smoothing_sigma_mm", 0.0, 3.0, step=0.25)
    levels = len(shrink_factors)
    smoothing_sigmas = tuple(
        coarse_sigma * (levels - 1 - level) / max(levels - 1, 1)
        if levels > 1
        else coarse_sigma
        for level in range(levels)
    )
    sampling = trial.suggest_categorical("p2_sampling", ["RANDOM", "NONE"])
    target = (
        trial.suggest_int("p2_target_samples", 15_000, 150_000, step=5_000)
        if sampling == "RANDOM"
        else 0
    )
    values: dict[str, Any] = {
        "metric": arch["metric"],
        "optimizer": arch["optimizer"],
        "hu_preprocess": arch.get("hu_preprocess", "raw"),
        "scales_mode": arch.get("scales_mode", "physical_shift"),
        "shrink_factors": shrink_factors,
        "smoothing_sigmas": smoothing_sigmas,
        "mask_threshold_hu": trial.suggest_float(
            "mask_threshold_hu", -975.0, -300.0, step=25.0
        ),
        "use_moving_mask": trial.suggest_categorical("use_moving_mask", [False, True]),
        "reg_interpolator": trial.suggest_categorical(
            "reg_interpolator", ["linear", "bspline"]
        ),
        "sampling_strategy": sampling,
        "target_samples": target,
    }
    values.update(_suggest_metric_settings(trial, arch["metric"], phase=2))
    values.update(_suggest_optimizer_settings(trial, arch["optimizer"], phase=2))
    return StrategyConfig(
        arch["center_mode"],
        arch["contour_mode"],
        IntensitySettings(**values),
        arch["fine_refine_mode"],
    )


def _intensity_anchor(metric: str, **metric_params: Any) -> dict[str, Any]:
    """Champion-style block: line-search descent, 1.5 mm 2-level pyramid, body mask."""
    params: dict[str, Any] = {
        "intensity_mode": "intensity",
        "metric": metric,
        "optimizer": "gradient_descent_line_search",
        "gdls_learning_rate": 1.0,
        "gdls_max_step_mm": 0.5,
        "gdls_line_search_iters": 4,
        "gdls_max_iterations": 14,
        "pyramid": "two_blur_1p5mm",
        "mask_mode": "body_and_lungs",
        "use_moving_mask": False,
        "sampling_strategy": "RANDOM",
        "random_target_samples": 45_000,
        "reg_interpolator": "linear",
        "scales_mode": "physical_shift",
        "fine_refine_mode": "none",
    }
    params.update(metric_params)
    return params


def anchor_trials() -> list[tuple[str, dict[str, Any]]]:
    """The 14 deterministic anchor configurations required by the brief."""
    no_intensity = {"intensity_mode": "none"}
    mattes = _intensity_anchor("mattes_mi", mattes_bins=24)
    anchors: list[tuple[str, dict[str, Any]]] = [
        (
            "Unregistered",
            {"center_mode": "none", "contour_mode": "none", **no_intensity},
        ),
        (
            "Pure center (geometric)",
            {
                "center_mode": "body_geometric_center",
                "contour_mode": "none",
                **no_intensity,
            },
        ),
        (
            "Pure center (center of mass)",
            {"center_mode": "body_moments", "contour_mode": "none", **no_intensity},
        ),
        (
            "Pure contour (body distance map)",
            {
                "center_mode": "none",
                "contour_mode": "contour_body_distance",
                **no_intensity,
            },
        ),
        (
            "Center + contour",
            {
                "center_mode": "body_moments",
                "contour_mode": "contour_body_distance",
                **no_intensity,
            },
        ),
        (
            "Current champion (Mattes MI)",
            {"center_mode": "none", "contour_mode": "none", **mattes},
        ),
        (
            "Pure intensity (normalized cross-correlation)",
            {
                "center_mode": "none",
                "contour_mode": "none",
                **_intensity_anchor("correlation"),
            },
        ),
        (
            "Pure intensity (mean squares, clipped HU)",
            {
                "center_mode": "none",
                "contour_mode": "none",
                **_intensity_anchor(
                    "mean_squares", ms_hu_preprocess="clip_body_window"
                ),
            },
        ),
        (
            "Pure intensity (joint-histogram MI)",
            {
                "center_mode": "none",
                "contour_mode": "none",
                **_intensity_anchor(
                    "joint_hist_mi", jhmi_bins=24, jhmi_smoothing_var=1.5
                ),
            },
        ),
        (
            "Pure intensity (local ANTs correlation)",
            {
                "center_mode": "none",
                "contour_mode": "none",
                **_intensity_anchor("ants_ncc", ncc_radius=2),
            },
        ),
        (
            "Center + intensity",
            {"center_mode": "body_moments", "contour_mode": "none", **mattes},
        ),
        (
            "Contour + intensity",
            {"center_mode": "none", "contour_mode": "contour_body_distance", **mattes},
        ),
        (
            "Center + contour + intensity",
            {
                "center_mode": "body_moments",
                "contour_mode": "contour_body_distance",
                **mattes,
                "fine_refine_mode": "fine_correlation",
            },
        ),
        (
            "Two-stage intensity (coarse MI -> fine correlation)",
            {
                "center_mode": "none",
                "contour_mode": "none",
                **mattes,
                "fine_refine_mode": "fine_correlation",
            },
        ),
    ]
    return anchors


# ---------------------------------------------------------------------------
# Objective
# ---------------------------------------------------------------------------


def _record_metrics(
    trial: optuna.Trial, patient_id: int, metrics: ValidationMetrics, run: StrategyRun
) -> None:
    prefix = f"p{patient_id}_"
    trial.set_user_attr(prefix + "rmse_hu", metrics.rmse_hu)
    trial.set_user_attr(prefix + "mae_hu", metrics.mae_hu)
    trial.set_user_attr(prefix + "bias_hu", metrics.mean_error_hu)
    trial.set_user_attr(prefix + "p95_hu", metrics.p95_abs_hu)
    trial.set_user_attr(prefix + "psnr_db", metrics.psnr_db)
    trial.set_user_attr(prefix + "ssim", metrics.ssim)
    trial.set_user_attr(prefix + "reg_s", run.seconds)
    for axis, value in zip("xyz", run.transform.GetTranslation(), strict=True):
        trial.set_user_attr(f"{prefix}t{axis}_mm", float(value))
    for axis, value in zip("xyz", _rotation_angles_deg(run.transform), strict=True):
        trial.set_user_attr(f"{prefix}r{axis}_deg", float(value))


def _stop_trial(trial: optuna.Trial, reason: str) -> None:
    """Record why a trial stopped early and prune it (bad score for the sampler)."""
    trial.set_user_attr("prune_reason", reason)
    trial.report(GATE_FAIL_PENALTY_HU * 2, step=0)
    raise optuna.TrialPruned(reason)


def _evaluate_ground_truth(
    trial: optuna.Trial,
    gt_cases: list[GroundTruthCase],
    config: StrategyConfig,
    budget_s: float,
    is_baseline: bool,
    check_deadline: Callable[[], None] = lambda: None,
) -> tuple[dict[str, tuple[float, float, float]], list[str]]:
    """Register every ground-truth case; return ``{name: (tre, excess, rigid)}``.

    Rigid-offset cases run first; a config that misses them badly is pruned
    before spending time on the remaining cases.
    """
    errors: dict[str, tuple[float, float, float]] = {}
    notes: list[str] = []
    total_s = 0.0
    for index, case in enumerate(gt_cases):
        run = register_with_strategy(case.fixed, case.moving, config, budget_s)
        total_s += run.seconds
        notes += run.notes
        tre, rigid_error = ground_truth_errors(case, run.transform)
        errors[case.name] = (tre, tre - case.ideal_floor_mm, rigid_error)
        trial.set_user_attr(f"gt_{case.name}_tre_mm", tre)
        last_offset_case = case.has_rigid_offset and (
            index + 1 == len(gt_cases) or not gt_cases[index + 1].has_rigid_offset
        )
        if last_offset_case and not is_baseline:
            excess = float(np.mean([e[1] for e in errors.values()]))
            if excess > PRUNE_GT_EXCESS_MM:
                trial.set_user_attr("gt_reg_s", total_s)
                _stop_trial(trial, f"ground-truth offset cases off by {excess:.2f} mm")
        trial.set_user_attr("gt_reg_s", total_s)
        check_deadline()
    trial.set_user_attr("gt_reg_s", total_s)
    return errors, notes


def _summarize_ground_truth(
    trial: optuna.Trial,
    gt_cases: list[GroundTruthCase],
    gt_errors: dict[str, tuple[float, float, float]],
) -> float | None:
    """Store ground-truth aggregates; return mean TRE (mm) or None without cases."""
    if not gt_errors:
        return None
    offset_names = {case.name for case in gt_cases if case.has_rigid_offset}
    tres = [e[0] for e in gt_errors.values()]
    aggregates = {
        "gt_mean_tre_mm": float(np.mean(tres)),
        "gt_worst_tre_mm": float(np.max(tres)),
        "gt_mean_excess_tre_mm": float(np.mean([e[1] for e in gt_errors.values()])),
        "gt_mean_rigid_error_mm": float(np.mean([e[2] for e in gt_errors.values()])),
        "gt_offset_cases_tre_mm": float(
            np.mean([gt_errors[n][0] for n in offset_names if n in gt_errors] or [0])
        ),
        "gt_cases": len(gt_errors),
    }
    for key, value in aggregates.items():
        trial.set_user_attr(key, value)
    return aggregates["gt_mean_tre_mm"]


def _summarize_trial(
    trial: optuna.Trial,
    patient_metrics: dict[int, ValidationMetrics],
    synthetic_errors: dict[str, tuple[float, float]],
    total_reg_s: float,
    gt_mean_tre_mm: float | None = None,
) -> float:
    """Store mean metrics and gate flags; return the scored objective value.

    The objective is the mean ground-truth TRE (mm) when ground-truth cases are
    available (the direct correctness measure), else the brief's mean body RMSE.
    """
    values = list(patient_metrics.values())
    mean_rmse = float(np.mean([m.rmse_hu for m in values]))
    means = {
        "mean_rmse_hu": mean_rmse,
        "mean_mae_hu": float(np.mean([m.mae_hu for m in values])),
        "mean_bias_hu": float(np.mean([m.mean_error_hu for m in values])),
        "mean_p95_hu": float(np.mean([m.p95_abs_hu for m in values])),
        "mean_psnr_db": float(np.mean([m.psnr_db for m in values])),
        "mean_ssim": float(np.mean([m.ssim for m in values])),
        "total_reg_s": total_reg_s,
    }
    synth_translation = float(np.mean([e[0] for e in synthetic_errors.values()]))
    synth_rotation = float(np.mean([e[1] for e in synthetic_errors.values()]))
    passes_gate = (
        synth_translation <= GATE_TRANSLATION_MM and synth_rotation <= GATE_ROTATION_DEG
    )
    regressions = [
        pid
        for pid, metric in patient_metrics.items()
        if metric.rmse_hu > CHAMPION_RMSE_BY_PATIENT[pid] + REGRESSION_TOLERANCE_HU
    ]
    for key, value in means.items():
        trial.set_user_attr(key, value)
    trial.set_user_attr("synth_mean_translation_mm", synth_translation)
    trial.set_user_attr("synth_mean_rotation_deg", synth_rotation)
    trial.set_user_attr("passes_gate", passes_gate)
    trial.set_user_attr("regressed_patients", ",".join(map(str, regressions)))
    trial.set_user_attr("no_patient_regression", not regressions)
    primary = mean_rmse if gt_mean_tre_mm is None else gt_mean_tre_mm
    return primary if passes_gate else primary + GATE_FAIL_PENALTY_HU


def make_objective(
    cases: dict[int, PreparedCase],
    synthetics: list[SyntheticCase],
    suggest: Callable[[optuna.Trial], StrategyConfig],
    settings: SearchSettings,
    gt_cases: list[GroundTruthCase] | None = None,
) -> Callable[[optuna.Trial], float]:
    """Build the fail-fast objective.

    Order: Synthetic A, Patient 4, ground-truth cases (rigid offsets first),
    Patients 1, 2, 3, 5, Synthetic B.
    """
    gt_cases = gt_cases or []

    def objective(trial: optuna.Trial) -> float:
        config = suggest(trial)
        is_baseline = bool(trial.user_attrs.get("is_baseline", False))
        trial.set_user_attr("config_json", json.dumps(config.to_flat()))
        trial.set_user_attr("is_baseline", is_baseline)
        deadline = time.perf_counter() + settings.trial_budget_s
        budget = settings.registration_budget_s
        notes: list[str] = []
        total_reg_s = 0.0

        def check_deadline() -> None:
            if settings.trial_budget_s > 0 and time.perf_counter() > deadline:
                raise TrialBudgetExceeded("trial wall-clock budget exceeded")

        try:
            synthetic_errors: dict[str, tuple[float, float]] = {}
            first = synthetics[0]
            translation, rotation, run = evaluate_synthetic(first, config, budget)
            notes += run.notes
            synthetic_errors[first.name] = (translation, rotation)
            trial.set_user_attr(f"synth_{first.name}_translation_mm", translation)
            trial.set_user_attr(f"synth_{first.name}_rotation_deg", rotation)
            if translation > PRUNE_SYNTHETIC_MM and not is_baseline:
                _stop_trial(
                    trial, f"synthetic {first.name} diverged ({translation:.2f} mm)"
                )
            check_deadline()

            patient_metrics: dict[int, ValidationMetrics] = {}
            gt_errors: dict[str, tuple[float, float, float]] = {}
            for patient_id in (FAST_FAIL_PATIENT, *PATIENT_ORDER_AFTER_P4):
                metrics, run = evaluate_patient(cases[patient_id], config, budget)
                patient_metrics[patient_id] = metrics
                total_reg_s += run.seconds
                notes += run.notes
                _record_metrics(trial, patient_id, metrics, run)
                if (
                    patient_id == FAST_FAIL_PATIENT
                    and metrics.rmse_hu > PRUNE_P4_RMSE_HU
                    and not is_baseline
                ):
                    _stop_trial(trial, f"Patient 4 RMSE {metrics.rmse_hu:.1f} HU")
                check_deadline()
                if patient_id == FAST_FAIL_PATIENT:
                    gt_errors, gt_notes = _evaluate_ground_truth(
                        trial, gt_cases, config, budget, is_baseline, check_deadline
                    )
                    notes += gt_notes
                    check_deadline()

            for synthetic in synthetics[1:]:
                translation, rotation, run = evaluate_synthetic(
                    synthetic, config, budget
                )
                notes += run.notes
                synthetic_errors[synthetic.name] = (translation, rotation)
                trial.set_user_attr(
                    f"synth_{synthetic.name}_translation_mm", translation
                )
                trial.set_user_attr(f"synth_{synthetic.name}_rotation_deg", rotation)
        except (RuntimeError, TrialBudgetExceeded) as error:
            message = str(error).strip().splitlines()
            _stop_trial(
                trial,
                f"error: {message[-1] if message else type(error).__name__}"[:300],
            )
        finally:
            trial.set_user_attr("notes", "; ".join(sorted(set(notes))))

        gt_mean_tre = _summarize_ground_truth(trial, gt_cases, gt_errors)
        return _summarize_trial(
            trial, patient_metrics, synthetic_errors, total_reg_s, gt_mean_tre
        )

    return objective


# ---------------------------------------------------------------------------
# Study orchestration (multi-process workers on one SQLite study)
# ---------------------------------------------------------------------------


def _storage(output_dir: Path) -> optuna.storages.RDBStorage:
    url = f"sqlite:///{(output_dir / 'study.db').resolve().as_posix()}"
    return optuna.storages.RDBStorage(
        url, engine_kwargs={"connect_args": {"timeout": 120}}
    )


def _sampler(worker_index: int) -> optuna.samplers.TPESampler:
    # Distinct seeds per worker keep parallel workers from proposing duplicates.
    return optuna.samplers.TPESampler(
        seed=SEED + worker_index,
        multivariate=True,
        group=True,
        constant_liar=True,
        n_startup_trials=10,
    )


def _configure_threads(threads: int) -> None:
    os.environ["ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS"] = str(threads)
    sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(threads)


def _run_worker(
    worker_index: int, phase: int, n_trials: int, settings: SearchSettings
) -> None:
    """Worker process: load cached data and run trials until the study is full."""
    _configure_threads(settings.threads_per_worker)
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    cases, synthetics = load_cache(settings.cache_dir)
    gt_cases = load_ground_truth_cache(settings.cache_dir)
    study_name = PHASE1_STUDY if phase == 1 else PHASE2_STUDY
    study = optuna.load_study(
        study_name=study_name,
        storage=_storage(settings.output_dir),
        sampler=_sampler(worker_index),
    )
    if phase == 1:
        suggest: Callable[[optuna.Trial], StrategyConfig] = suggest_phase1_config
    else:
        architectures = study.user_attrs["architectures"]

        def suggest(trial: optuna.Trial) -> StrategyConfig:
            return suggest_phase2_config(trial, architectures)

    objective = make_objective(cases, synthetics, suggest, settings, gt_cases)
    states = (
        optuna.trial.TrialState.COMPLETE,
        optuna.trial.TrialState.PRUNED,
        optuna.trial.TrialState.FAIL,
    )
    # Two workers can pop the same enqueued (WAITING) trial from SQLite; the slower
    # one then fails with "Cannot tell a COMPLETE trial". That trial is already
    # recorded by the other worker, so just keep going instead of dying.
    while _finished_count(study) < n_trials:
        try:
            study.optimize(
                objective,
                callbacks=[optuna.study.MaxTrialsCallback(n_trials, states=states)],
                catch=(Exception,),
                gc_after_trial=True,
            )
        except ValueError as error:
            print(f"worker {worker_index}: {error} (continuing)", flush=True)


def _run_phase(
    phase: int, n_trials: int, workers: int, settings: SearchSettings
) -> None:
    """Run *workers* processes in parallel until *n_trials* trials have finished."""
    if workers == 1:
        _run_worker(0, phase, n_trials, settings)
        return
    context = mp.get_context("spawn")
    processes = [
        context.Process(target=_run_worker, args=(index, phase, n_trials, settings))
        for index in range(workers)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join()


def _finished_count(study: optuna.Study) -> int:
    return sum(trial.state.is_finished() for trial in study.trials)


def _fail_stale_running(study: optuna.Study) -> None:
    """Mark trials left RUNNING by a killed job as FAIL so resumes ignore them."""
    for trial in study.get_trials(
        deepcopy=False, states=(optuna.trial.TrialState.RUNNING,)
    ):
        study._storage.set_trial_state_values(
            trial._trial_id, optuna.trial.TrialState.FAIL
        )


def _create_phase1(storage: optuna.storages.RDBStorage) -> optuna.Study:
    study = optuna.create_study(
        study_name=PHASE1_STUDY,
        storage=storage,
        direction="minimize",
        load_if_exists=True,
    )
    if not study.trials:
        for label, params in anchor_trials():
            study.enqueue_trial(
                params, user_attrs={"is_baseline": True, "anchor_label": label}
            )
    return study


def top_architectures(
    rows: list[dict[str, Any]], count: int = 2
) -> list[dict[str, Any]]:
    """Return the *count* best gate-passing intensity architectures by mean RMSE."""
    best: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["state"] != "COMPLETE" or not row.get("passes_gate"):
            continue
        flat = row["config"]
        if flat.get("intensity_mode") != "intensity":
            continue
        key = architecture_key(flat)
        if key not in best or primary_score(row) < primary_score(best[key]):
            best[key] = row
    ranked = sorted(best.values(), key=primary_score)[:count]
    return [
        {
            "key": architecture_key(row["config"]),
            "seed_row": row["number"],
            **row["config"],
        }
        for row in ranked
    ]


def _phase2_seed_params(
    arch: dict[str, Any], phase1_params: dict[str, Any]
) -> dict[str, Any]:
    """Translate a Phase 1 winner's parameters into Phase 2 parameter names."""
    params = {
        key: value
        for key, value in phase1_params.items()
        if key.split("_")[0]
        in {"gdls", "cg", "rsgd", "lbfgsb", "powell", "opo", "mattes", "jhmi"}
        or key in {"ncc_radius", "use_moving_mask", "reg_interpolator"}
    }
    sigmas = arch["smoothing_sigmas"]
    params["architecture"] = arch["key"]
    params["coarse_smoothing_sigma_mm"] = float(sigmas[0])
    threshold = arch.get("mask_threshold_hu")
    params["mask_threshold_hu"] = float(
        np.clip(-975.0 if threshold is None else threshold, -975.0, -300.0)
    )
    full_sampling = arch["sampling_strategy"] == "NONE"
    params["p2_sampling"] = "NONE" if full_sampling else "RANDOM"
    if not full_sampling:
        params["p2_target_samples"] = int(arch["target_samples"])
    return params


def _create_phase2(
    storage: optuna.storages.RDBStorage, phase1: optuna.Study
) -> optuna.Study | None:
    """Create the Phase 2 study locked to the top 2 Phase 1 architectures."""
    rows = study_rows(phase1, phase=1)
    architectures = top_architectures(rows)
    if not architectures:
        print("No gate-passing intensity architecture in Phase 1: Phase 2 skipped.")
        return None
    study = optuna.create_study(
        study_name=PHASE2_STUDY,
        storage=storage,
        direction="minimize",
        load_if_exists=True,
    )
    if not study.trials:
        study.set_user_attr("architectures", architectures)
        trials_by_number = {trial.number: trial for trial in phase1.trials}
        for arch in architectures:
            seed = trials_by_number[arch["seed_row"]]
            study.enqueue_trial(
                _phase2_seed_params(arch, seed.params),
                user_attrs={
                    "is_baseline": True,
                    "anchor_label": f"Phase 1 #{seed.number}",
                },
            )
    return study


def run_search(args: argparse.Namespace, settings: SearchSettings) -> None:
    """Prepare data, then run Phase 1 and Phase 2 (resumable)."""
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    db_path = settings.output_dir / "study.db"
    if db_path.exists() and not args.resume:
        raise SystemExit(
            f"{db_path} exists: pass --resume to continue it, or delete it."
        )

    print("Preloading and cropping all patients once (cached)...", flush=True)
    prepare_cache(args.data_root, settings.cache_dir)
    if args.gt_root.is_dir():
        prepare_ground_truth_cache(
            args.gt_root, settings.cache_dir, args.gt_legacy_cases
        )
    gt_count = len(load_ground_truth_cache(settings.cache_dir))
    print(f"Ground-truth cases: {gt_count} (objective: mean TRE in mm)", flush=True)
    storage = _storage(settings.output_dir)

    phase1 = _create_phase1(storage)
    _fail_stale_running(phase1)
    remaining = args.phase1_trials - _finished_count(phase1)
    print(f"Phase 1: {remaining} trials to run with {args.workers} workers", flush=True)
    if remaining > 0:
        _run_phase(1, args.phase1_trials, args.workers, settings)

    phase1 = optuna.load_study(study_name=PHASE1_STUDY, storage=storage)
    phase2 = _create_phase2(storage, phase1)
    if phase2 is not None and args.phase2_trials > 0:
        _fail_stale_running(phase2)
        remaining = args.phase2_trials - _finished_count(phase2)
        print(f"Phase 2: {remaining} trials to run", flush=True)
        if remaining > 0:
            _run_phase(2, args.phase2_trials, args.workers, settings)


# ---------------------------------------------------------------------------
# Reporting: rows, families, CSVs
# ---------------------------------------------------------------------------


def primary_score(row: dict[str, Any]) -> float:
    """Accuracy score used for ranking: ground-truth TRE (mm), else body RMSE (HU)."""
    tre = row.get("gt_mean_tre_mm")
    if isinstance(tre, float) and not math.isnan(tre):
        return tre
    return float(row.get("mean_rmse_hu", math.inf))


def family_of(flat: dict[str, Any]) -> str:
    """Map a strategy to its plain-English family from ``asg-3/ASSIGNMENT.md``."""
    has_center = flat.get("center_mode", "none") != "none"
    has_contour = flat.get("contour_mode", "none") != "none"
    has_intensity = flat.get("intensity_mode") == "intensity"
    two_stage = flat.get("fine_refine_mode", "none") != "none"

    if has_center and has_contour and has_intensity:
        return "Hybrid: center + contour + intensity"
    if has_center and has_contour:
        return "Hybrid: center + contour"
    if has_center and has_intensity:
        return "Hybrid: center + intensity"
    if has_contour and has_intensity:
        return "Hybrid: contour + intensity"
    if has_intensity and two_stage:
        return "Hybrid: two-stage intensity (coarse to fine)"
    if has_intensity:
        return f"Intensity: {PLAIN_NAMES[flat['metric']]}"
    if has_contour:
        bone = flat["contour_mode"] == "contour_bone_distance"
        return "Contour: bone surface" if bone else "Contour: body outline"
    if has_center:
        geometric = flat["center_mode"] == "body_geometric_center"
        return (
            "Center of image: geometric center"
            if geometric
            else ("Center of image: center of mass")
        )
    return "Unregistered (no alignment)"


def study_rows(study: optuna.Study, phase: int) -> list[dict[str, Any]]:
    """Convert finished trials into flat report rows."""
    rows: list[dict[str, Any]] = []
    for trial in study.trials:
        if not trial.state.is_finished():
            continue
        attrs = dict(trial.user_attrs)
        config = json.loads(attrs.pop("config_json", "{}"))
        row: dict[str, Any] = {
            "phase": phase,
            "number": trial.number,
            "state": trial.state.name,
            "objective": trial.value,
            "family": family_of(config) if config else "",
            "config": config,
            **attrs,
        }
        row.setdefault("mean_rmse_hu", math.nan)
        rows.append(row)
    return rows


def describe_strategy(flat: dict[str, Any]) -> str:
    """One-line plain-English description of a strategy configuration."""
    parts: list[str] = []
    if flat.get("center_mode", "none") != "none":
        parts.append(f"center: {PLAIN_NAMES[flat['center_mode']]}")
    if flat.get("contour_mode", "none") != "none":
        parts.append(f"contour: {PLAIN_NAMES[flat['contour_mode']]}")
    if flat.get("intensity_mode") == "intensity":
        parts.append(
            f"intensity: {PLAIN_NAMES[flat['metric']]} "
            f"+ {PLAIN_NAMES[flat['optimizer']]}"
        )
    if flat.get("fine_refine_mode", "none") != "none":
        parts.append(f"then {PLAIN_NAMES[flat['fine_refine_mode']]}")
    return "; ".join(parts) if parts else "no registration"


def _is_valid(row: dict[str, Any]) -> bool:
    return row["state"] == "COMPLETE" and bool(row.get("passes_gate"))


def rank_winners(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gate-passing complete trials, most accurate first.

    Ranked by ground-truth TRE (mm), with the 5-patient body RMSE as tie-breaker.
    """
    valid = [row for row in rows if _is_valid(row)]
    return sorted(valid, key=lambda row: (primary_score(row), row["mean_rmse_hu"]))


def write_trials_csv(rows: list[dict[str, Any]], path: Path) -> None:
    """Write every finished trial with all parameters and metrics."""
    leading = [
        "phase", "number", "state", "prune_reason", "family", "anchor_label",
        "objective", "gt_mean_tre_mm", "gt_mean_excess_tre_mm",
        "gt_mean_rigid_error_mm", "gt_offset_cases_tre_mm", "gt_worst_tre_mm",
        "gt_reg_s", "mean_rmse_hu", "mean_mae_hu", "mean_bias_hu", "mean_p95_hu",
        "mean_psnr_db", "mean_ssim", "total_reg_s", "synth_mean_translation_mm",
        "synth_mean_rotation_deg", "passes_gate", "no_patient_regression",
    ]  # fmt: skip
    config_keys = sorted({key for row in rows for key in row["config"]})
    attr_keys = sorted(
        {key for row in rows for key in row if key not in leading and key != "config"}
    )
    fieldnames = leading + [f"cfg_{key}" for key in config_keys] + attr_keys
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            record = {key: row.get(key, "") for key in leading + attr_keys}
            record.update({f"cfg_{k}": v for k, v in row["config"].items()})
            writer.writerow(record)


FAMILY_ORDER = (
    "Unregistered (no alignment)",
    "Center of image: geometric center",
    "Center of image: center of mass",
    "Contour: body outline",
    "Contour: bone surface",
    "Intensity: Mattes mutual information",
    "Intensity: Joint-histogram mutual information",
    "Intensity: Normalized cross-correlation",
    "Intensity: Local neighborhood correlation (ANTs)",
    "Intensity: Mean squares",
    "Hybrid: center + contour",
    "Hybrid: center + intensity",
    "Hybrid: contour + intensity",
    "Hybrid: center + contour + intensity",
    "Hybrid: two-stage intensity (coarse to fine)",
)


def family_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Best trial per strategy family (gate-passing preferred), ranked by accuracy."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row["family"]:
            grouped[row["family"]].append(row)

    summary: list[dict[str, Any]] = []
    for family in FAMILY_ORDER:
        members = grouped.get(family, [])
        complete = [r for r in members if r["state"] == "COMPLETE"]
        valid = [r for r in complete if r.get("passes_gate")]
        pool = valid or complete
        best = min(pool, key=primary_score) if pool else None
        record: dict[str, Any] = {
            "family": family,
            "trials_run": len(members),
            "trials_complete": len(complete),
            "trials_passing_gate": len(valid),
        }
        if best is not None:
            record.update(
                {
                    "best_trial": f"P{best['phase']}#{best['number']}",
                    "passes_gate": bool(best.get("passes_gate")),
                    "gt_mean_tre_mm": best.get("gt_mean_tre_mm", math.nan),
                    "gt_mean_excess_tre_mm": best.get(
                        "gt_mean_excess_tre_mm", math.nan
                    ),
                    "gt_mean_rigid_error_mm": best.get(
                        "gt_mean_rigid_error_mm", math.nan
                    ),
                    "gt_offset_cases_tre_mm": best.get(
                        "gt_offset_cases_tre_mm", math.nan
                    ),
                    "mean_rmse_hu": best["mean_rmse_hu"],
                    "mean_mae_hu": best.get("mean_mae_hu", math.nan),
                    "mean_bias_hu": best.get("mean_bias_hu", math.nan),
                    "mean_p95_hu": best.get("mean_p95_hu", math.nan),
                    "mean_psnr_db": best.get("mean_psnr_db", math.nan),
                    "mean_ssim": best.get("mean_ssim", math.nan),
                    "synth_translation_mm": best.get(
                        "synth_mean_translation_mm", math.nan
                    ),
                    "synth_rotation_deg": best.get("synth_mean_rotation_deg", math.nan),
                    "registration_time_s": best.get("total_reg_s", math.nan),
                    "gt_registration_time_s": best.get("gt_reg_s", math.nan),
                    "strategy": describe_strategy(best["config"]),
                }
            )
        summary.append(record)
    return sorted(
        summary,
        key=lambda r: (
            not r.get("passes_gate", False),
            primary_score(r) if "mean_rmse_hu" in r else math.inf,
        ),
    )


SUMMARY_COLUMNS = (
    "family", "best_trial", "passes_gate", "gt_mean_tre_mm", "gt_mean_excess_tre_mm",
    "gt_mean_rigid_error_mm", "gt_offset_cases_tre_mm", "mean_rmse_hu", "mean_mae_hu",
    "mean_bias_hu", "mean_p95_hu", "mean_psnr_db", "mean_ssim",
    "synth_translation_mm", "synth_rotation_deg", "registration_time_s",
    "gt_registration_time_s", "trials_run", "trials_complete",
    "trials_passing_gate", "strategy",
)  # fmt: skip


def write_summary_csv(summary: list[dict[str, Any]], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(SUMMARY_COLUMNS))
        writer.writeheader()
        for record in summary:
            writer.writerow(
                {key: _format_cell(record.get(key, "")) for key in SUMMARY_COLUMNS}
            )


def _format_cell(value: Any) -> Any:
    if isinstance(value, float):
        return (
            ""
            if math.isnan(value)
            else f"{value:.4f}"
            if abs(value) < 1
            else f"{value:.2f}"
        )
    return value


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------

PALETTE = (
    "#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442",
    "#000000", "#7f7f7f", "#8c564b", "#17becf", "#9467bd", "#bcbd22", "#e377c2",
    "#2ca02c",
)  # fmt: skip
MARKERS = "osD^vP*Xph<>8Hd"


def _despine(axis: Any) -> None:
    axis.spines["top"].set_visible(False)
    axis.spines["right"].set_visible(False)
    axis.grid(axis="x", alpha=0.25)


def _new_figure(width: float, height: float) -> Figure:
    figure = Figure(figsize=(width, height), constrained_layout=True)
    FigureCanvasAgg(figure)
    return figure


def plot_family_comparison(summary: list[dict[str, Any]], path: Path) -> None:
    """Three aligned horizontal bar panels: RMSE, MAE, synthetic shift error."""
    records = [r for r in summary if "mean_rmse_hu" in r][::-1]
    labels = [r["family"] for r in records]
    colors = ["#0072B2" if r.get("passes_gate") else "#BBBBBB" for r in records]
    panels = (
        (
            "gt_mean_tre_mm",
            "Ground-truth registration error (mm)\n32 synthetic cases, lower is better",
        ),
        ("mean_rmse_hu", "Mean body RMSE (HU)\n5 patients, lower is better"),
        ("mean_mae_hu", "Mean body MAE (HU)\n5 patients, lower is better"),
        (
            "synth_translation_mm",
            "Known-shift recovery error (mm, log scale)\nlower is better",
        ),
    )
    figure = _new_figure(19.0, 0.42 * len(records) + 2.0)
    axes = figure.subplots(1, 4, sharey=True)
    for axis, (key, title) in zip(axes, panels, strict=True):
        values = [r.get(key, math.nan) for r in records]
        axis.barh(labels, values, color=colors)
        for index, value in enumerate(values):
            if not math.isnan(value):
                axis.text(value, index, f" {value:.2f}", va="center", fontsize=8)
        axis.set_title(title, fontsize=10)
        _despine(axis)
    axes[1].axvline(CHAMPION_MEAN_RMSE_HU, color="#D55E00", linestyle="--", linewidth=1)
    axes[3].axvline(GATE_TRANSLATION_MM, color="#D55E00", linestyle="--", linewidth=1)
    # One diverged family can be ~100x worse than the rest; log keeps both readable.
    axes[3].set_xscale("log")
    axes[3].xaxis.set_major_formatter(FormatStrFormatter("%g"))
    figure.suptitle(
        "Best trial of every registration strategy family "
        "(blue = passes the synthetic shift gate, grey = fails it; "
        "dashed = current champion / gate limit)",
        fontsize=11,
    )
    figure.savefig(path, dpi=160)


def _pareto_front(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    front: list[tuple[float, float]] = []
    for time_s, rmse in sorted(points):
        if not front or rmse < front[-1][1]:
            front.append((time_s, rmse))
    return front


def plot_accuracy_runtime(
    rows: list[dict[str, Any]], winner: dict[str, Any] | None, path: Path
) -> None:
    """Scatter of registration time vs. accuracy for all gate-passing trials."""
    valid = [r for r in rows if _is_valid(r) and r.get("total_reg_s", 0.0) > 0.0]
    has_gt = any("gt_mean_tre_mm" in r for r in valid)
    figure = _new_figure(11.0, 6.5)
    axis = figure.subplots()
    families = [f for f in FAMILY_ORDER if any(r["family"] == f for r in valid)]
    for index, family in enumerate(families):
        members = [r for r in valid if r["family"] == family]
        axis.scatter(
            [r["total_reg_s"] for r in members],
            [primary_score(r) for r in members],
            color=PALETTE[index % len(PALETTE)],
            marker=MARKERS[index % len(MARKERS)],
            s=42,
            alpha=0.8,
            label=family,
        )
    front = _pareto_front([(r["total_reg_s"], primary_score(r)) for r in valid])
    if front:
        axis.plot(*zip(*front, strict=True), color="#D55E00", linewidth=1.5,
                  label="Pareto frontier (faster or more accurate)")  # fmt: skip
    if winner is not None:
        axis.scatter([winner["total_reg_s"]], [primary_score(winner)], marker="*",
                     s=320, facecolor="none", edgecolor="black", linewidth=1.5,
                     label="Overall accuracy winner")  # fmt: skip
    if not has_gt:
        champion_label = f"Current champion ({CHAMPION_MEAN_RMSE_HU} HU)"
        axis.axhline(CHAMPION_MEAN_RMSE_HU, color="#7f7f7f", linestyle="--",
                     linewidth=1, label=champion_label)  # fmt: skip
    axis.set_xscale("log")
    axis.xaxis.set_major_formatter(FormatStrFormatter("%g"))
    axis.xaxis.set_minor_formatter(FormatStrFormatter("%g"))
    axis.set_xlabel("Total registration time over all 5 patients (seconds, log scale)")
    axis.set_ylabel(
        "Mean ground-truth registration error (mm)"
        if has_gt
        else "Mean body RMSE over all 5 patients (HU)"
    )
    axis.set_title(
        "Accuracy versus runtime of all trials that pass the synthetic shift gate"
    )
    axis.spines["top"].set_visible(False)
    axis.spines["right"].set_visible(False)
    axis.grid(alpha=0.25)
    axis.legend(
        fontsize=7.5, loc="center left", bbox_to_anchor=(1.01, 0.5), frameon=False
    )
    figure.savefig(path, dpi=160)


def _patient_values(row: dict[str, Any], metric: str) -> list[float]:
    return [float(row.get(f"p{pid}_{metric}", math.nan)) for pid in range(1, 6)]


def plot_per_patient(
    unregistered: dict[str, Any] | None,
    champion: dict[str, Any] | None,
    winner: dict[str, Any] | None,
    path: Path,
) -> None:
    """Per-patient body RMSE and SSIM: unregistered vs champion vs new best."""
    series = [
        ("Unregistered", unregistered, "#BBBBBB"),
        ("Current champion (Mattes mutual information)", champion, "#E69F00"),
        ("New Optuna global best", winner, "#0072B2"),
    ]
    series = [(label, row, color) for label, row, color in series if row is not None]
    figure = _new_figure(12.0, 4.8)
    axes = figure.subplots(1, 2)
    patients = np.arange(1, 6)
    width = 0.8 / max(len(series), 1)
    panels = (
        ("rmse_hu", "Body RMSE (HU), lower is better"),
        ("ssim", "Body 3D SSIM, higher is better"),
    )
    for axis, (metric, label) in zip(axes, panels, strict=True):
        for index, (name, row, color) in enumerate(series):
            offset = (index - (len(series) - 1) / 2) * width
            values = _patient_values(row, metric)
            axis.bar(patients + offset, values, width, label=name, color=color)
        axis.set_xticks(patients, [f"Patient {pid}" for pid in patients])
        axis.set_title(label, fontsize=10)
        axis.spines["top"].set_visible(False)
        axis.spines["right"].set_visible(False)
        axis.grid(axis="y", alpha=0.25)
    axes[1].set_ylim(0.0, 1.0)
    axes[0].legend(fontsize=8, frameon=False)
    figure.suptitle("Per-patient accuracy after rigid registration", fontsize=11)
    figure.savefig(path, dpi=160)


# ---------------------------------------------------------------------------
# Markdown report
# ---------------------------------------------------------------------------


def _md_table(headers: list[str], body: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += [
        "| " + " | ".join(str(_format_cell(c)) for c in row) + " |" for row in body
    ]
    return "\n".join(lines)


def _find_anchor(rows: list[dict[str, Any]], label: str) -> dict[str, Any] | None:
    for row in rows:
        if row.get("anchor_label") == label and row["state"] == "COMPLETE":
            return row
    return None


def _failure_modes(rows: list[dict[str, Any]]) -> list[list[Any]]:
    counter: Counter[tuple[str, str]] = Counter()
    for row in rows:
        config = row["config"]
        if config.get("intensity_mode") != "intensity":
            continue
        reason = ""
        if row["state"] == "PRUNED":
            reason = (
                str(row.get("prune_reason", "pruned")).split("(")[0].split(" RMSE")[0]
            )
        elif row["state"] == "COMPLETE" and not row.get("passes_gate"):
            reason = "failed synthetic gate"
        if reason:
            label = (
                f"{PLAIN_NAMES[config['metric']]} + {PLAIN_NAMES[config['optimizer']]}"
            )
            counter[(label, reason.strip())] += 1
    return [
        [label, reason, count] for (label, reason), count in counter.most_common(15)
    ]


def write_report(
    rows: list[dict[str, Any]], summary: list[dict[str, Any]], path: Path
) -> dict[str, Any] | None:
    """Write the reviewer-ready markdown report and return the overall winner row."""
    ranked = rank_winners(rows)
    winner = ranked[0] if ranked else None
    champion = _find_anchor(rows, "Current champion (Mattes MI)")
    lines = ["# Best rigid image registration strategy (Optuna search)", ""]
    finished = Counter(row["state"] for row in rows)
    lines.append(
        f"Trials finished: {len(rows)} ({finished.get('COMPLETE', 0)} complete, "
        f"{finished.get('PRUNED', 0)} pruned early, {finished.get('FAIL', 0)} failed). "
        "Primary objective: mean ground-truth registration error (TRE, mm) over the "
        "synthetic cases with known truth (`asg-3/data_synthetic`), measured in each "
        "case's changed region; tie-breaker and clinical check: mean body RMSE over "
        "the 5 task patients (body mask HU > -500). "
        f"Gate: mean known-shift residual <= {GATE_TRANSLATION_MM} mm and "
        f"<= {GATE_ROTATION_DEG} degrees. 'Excess' TRE is TRE minus the floor that "
        "even the ideal rigid fit leaves (the organ warp itself)."
    )
    lines.append("")
    if winner is None:
        lines.append("**No trial passed the synthetic shift gate.**")
    else:
        delta = winner["mean_rmse_hu"] - CHAMPION_MEAN_RMSE_HU
        regressed = (
            "none"
            if winner.get("no_patient_regression")
            else f"patients {winner.get('regressed_patients')}"
        )
        lines += [
            "## Winner",
            "",
            f"Phase {winner['phase']} trial #{winner['number']} "
            f"({winner['family']}): ground-truth TRE "
            f"**{winner.get('gt_mean_tre_mm', math.nan):.3f} mm** "
            f"(excess over ideal rigid "
            f"{winner.get('gt_mean_excess_tre_mm', math.nan):.3f} mm, rigid-offset "
            f"error {winner.get('gt_mean_rigid_error_mm', math.nan):.3f} mm); "
            f"**{winner['mean_rmse_hu']:.2f} HU** mean body "
            f"RMSE ({delta:+.2f} HU vs. the {CHAMPION_MEAN_RMSE_HU} HU champion), "
            f"MAE {winner['mean_mae_hu']:.2f} HU, "
            f"PSNR {winner['mean_psnr_db']:.2f} dB, "
            f"SSIM {winner['mean_ssim']:.4f}, "
            f"registration {winner['total_reg_s']:.1f} s for 5 patients. "
            f"Per-patient regression vs. champion: {regressed}.",
            "",
            f"Strategy: {describe_strategy(winner['config'])}",
            "",
            "```python",
            "WINNING_STRATEGY = " + json.dumps(winner["config"], indent=4),
            "```",
            "",
        ]
    lines += ["## Strategy families (best trial each, sorted by accuracy)", ""]
    headers = [
        "Strategy family", "Passes gate", "GT TRE (mm)", "GT excess (mm)",
        "GT rigid offset error (mm)", "RMSE (HU)", "MAE (HU)", "Bias (HU)",
        "PSNR (dB)", "SSIM", "Known shift (mm)", "Known rotation (deg)",
        "Time, 5 patients (s)", "Trials",
    ]  # fmt: skip
    metric_keys = (
        "gt_mean_tre_mm", "gt_mean_excess_tre_mm", "gt_mean_rigid_error_mm",
        "mean_rmse_hu", "mean_mae_hu", "mean_bias_hu", "mean_psnr_db", "mean_ssim",
        "synth_translation_mm", "synth_rotation_deg", "registration_time_s",
    )  # fmt: skip
    body = [
        [
            r["family"],
            "yes" if r.get("passes_gate") else "no",
            *(r.get(key, "") for key in metric_keys),
            r["trials_run"],
        ]
        for r in summary
    ]
    lines += [_md_table(headers, body), ""]

    if winner is not None:
        lines += ["## Per-patient breakdown (winner vs. champion)", ""]
        per_patient = []
        for pid in range(1, 6):
            per_patient.append([
                f"Patient {pid}",
                champion.get(f"p{pid}_rmse_hu", "") if champion else "",
                winner.get(f"p{pid}_rmse_hu", ""),
                champion.get(f"p{pid}_mae_hu", "") if champion else "",
                winner.get(f"p{pid}_mae_hu", ""),
                champion.get(f"p{pid}_psnr_db", "") if champion else "",
                winner.get(f"p{pid}_psnr_db", ""),
                champion.get(f"p{pid}_ssim", "") if champion else "",
                winner.get(f"p{pid}_ssim", ""),
            ])  # fmt: skip
        lines += [
            _md_table(
                [
                    "Patient",
                    "Champion RMSE",
                    "Winner RMSE",
                    "Champion MAE",
                    "Winner MAE",
                    "Champion PSNR",
                    "Winner PSNR",
                    "Champion SSIM",
                    "Winner SSIM",
                ],
                per_patient,
            ),
            "",
            "## Synthetic 6-DOF recovery (winner)",
            "",
            _md_table(
                [
                    "Case",
                    "Applied",
                    "Residual translation (mm)",
                    "Residual rotation (deg)",
                ],
                [
                    [
                        f"{name} (Patient {pid})",
                        f"shift {shift} mm, rotation {rot} deg",
                        winner.get(f"synth_{name}_translation_mm", ""),
                        winner.get(f"synth_{name}_rotation_deg", ""),
                    ]
                    for name, pid, shift, rot in SYNTHETIC_SPECS
                ],
            ),
            "",
        ]
    lines += [
        "## Observed failure modes (intensity trials)",
        "",
        _md_table(["Metric + optimizer", "Failure", "Trials"], _failure_modes(rows)),
        "",
        "Figures: `strategy_family_comparison.png`, "
        "`accuracy_vs_runtime_landscape.png`, `per_patient_comparison.png`. "
        "Full log: `trials.csv`.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return winner


def generate_reports(output_dir: Path) -> None:
    """Regenerate CSVs, figures and the markdown report from ``study.db``."""
    storage = _storage(output_dir)
    rows: list[dict[str, Any]] = []
    for phase, name in ((1, PHASE1_STUDY), (2, PHASE2_STUDY)):
        try:
            rows += study_rows(
                optuna.load_study(study_name=name, storage=storage), phase
            )
        except KeyError:
            continue
    if not rows:
        raise SystemExit(f"No finished trials in {output_dir / 'study.db'}")

    write_trials_csv(rows, output_dir / "trials.csv")
    summary = family_summary(rows)
    write_summary_csv(summary, output_dir / "strategy_family_summary.csv")
    winner = write_report(rows, summary, output_dir / "best_strategy_report.md")
    plot_family_comparison(summary, output_dir / "strategy_family_comparison.png")
    plot_accuracy_runtime(
        rows, winner, output_dir / "accuracy_vs_runtime_landscape.png"
    )
    plot_per_patient(
        _find_anchor(rows, "Unregistered"),
        _find_anchor(rows, "Current champion (Mattes MI)"),
        winner,
        output_dir / "per_patient_comparison.png",
    )
    _print_summary(summary)


def _print_summary(summary: list[dict[str, Any]]) -> None:
    print(f"\n{'Strategy family':48s} {'gate':>4s} {'GT TRE':>7s} {'RMSE':>8s} "
          f"{'MAE':>7s} {'PSNR':>6s} {'SSIM':>6s} {'synth mm':>8s} "
          f"{'time s':>7s}")  # fmt: skip
    for r in summary:
        if "mean_rmse_hu" not in r:
            print(f"{r['family']:48s}  (no completed trial)")
            continue
        print(
            f"{r['family']:48s} {'yes' if r['passes_gate'] else 'no':>4s} "
            f"{r.get('gt_mean_tre_mm', math.nan):7.3f} "
            f"{r['mean_rmse_hu']:8.2f} {r['mean_mae_hu']:7.2f} "
            f"{r['mean_psnr_db']:6.2f} {r['mean_ssim']:6.4f} "
            f"{r['synth_translation_mm']:8.2f} "
            f"{r['registration_time_s']:7.1f}"
        )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Accuracy-first Optuna search over rigid registration strategies."
    )
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "rir_strategy_cache",
        help="Where cropped volumes are cached for worker processes.",
    )
    parser.add_argument(
        "--gt-root",
        type=Path,
        default=DEFAULT_GT_ROOT,
        help="Synthetic sCTs with ground truth (skipped if missing; a prebuilt "
        "ground-truth cache in --cache-dir is used either way).",
    )
    parser.add_argument(
        "--gt-legacy-cases",
        type=int,
        default=6,
        help="How many old single_lungs_fixed_8mm cases to include.",
    )
    parser.add_argument("--phase1-trials", type=int, default=100)
    parser.add_argument("--phase2-trials", type=int, default=60)
    parser.add_argument("--workers", type=int, default=1, help="Parallel processes.")
    parser.add_argument(
        "--threads", type=int, default=0, help="Total CPU threads (0 = all cores)."
    )
    parser.add_argument("--registration-budget-s", type=float, default=180.0)
    parser.add_argument("--trial-budget-s", type=float, default=1200.0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument(
        "--clear-cache", action="store_true", help="Rebuild the cropped-volume cache."
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    if args.workers <= 0:
        raise SystemExit("--workers must be >= 1")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    if args.report_only:
        generate_reports(args.output_dir)
        return
    if args.clear_cache and args.cache_dir.exists():
        shutil.rmtree(args.cache_dir)

    total_threads = args.threads or os.cpu_count() or 1
    settings = SearchSettings(
        output_dir=args.output_dir,
        cache_dir=args.cache_dir,
        threads_per_worker=max(1, total_threads // args.workers),
        registration_budget_s=args.registration_budget_s,
        trial_budget_s=args.trial_budget_s,
    )
    _configure_threads(settings.threads_per_worker)
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    start = time.perf_counter()
    run_search(args, settings)
    print(
        f"Search finished in {(time.perf_counter() - start) / 60:.1f} min", flush=True
    )
    generate_reports(args.output_dir)


if __name__ == "__main__":
    main()
