"""Step 3 of 5 - Four-stage 3D rigid registration (RIR) via SimpleITK.

Previous step: ``pipeline.step2_cropping`` | Next step: ``pipeline.step4_metrics``

Aligns the cropped sCT (moving) to the cropped pCT (fixed) with a 6-DOF rigid
transform (3D rotation + translation, no deformation). One
``VersorRigid3DTransform`` is refined in place by four stages:

1. **Bone-centroid initialisation** - the translation between the centroids of
   bone (> 200 HU) inside the shared field of view gives a coarse start.
2. **Bone-surface alignment** - mean squares on clamped signed distance maps of
   the bone masks pulls the skeleton into register (2-level pyramid).
3. **Mattes MI intensity registration** - 48 bins, conjugate-gradient line
   search, Jacobian scales, body masks (> -500 HU) on both images.
4. **Fine correlation polish** - full-resolution normalized correlation with a
   0.25 mm step cap.

Stages 1-2 fall back gracefully (zero shift / skipped) when there is too little
bone. This is "Hybrid #34" (Optuna study ``phase2_winner_polish`` trial #1),
chosen on ground-truth TRE over 32 synthetic cases plus the 5 task patients.
The reference implementation is ``scripts/search_best_rir_strategy.py``
(``register_with_strategy``); see ``docs/methodology/registration_parameters.md``
and ``outputs/strategy_search/`` for the evidence.

Run standalone to verify rigid registration on a single patient:
    uv run python -m pipeline.step3_registration --patient 1
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import SimpleITK as sitk

from pipeline.step1_io import (
    AIR_HU,
    find_patient,
    load_patient_pair,
    parse_patient_cli_args,
    resample_to_reference,
    validate_volume_3d,
)
from pipeline.step2_cropping import crop_changed_roi

DEFAULT_SHRINK_FACTORS: tuple[int, ...] = (2, 1)
DEFAULT_SMOOTHING_SIGMAS: tuple[float, ...] = (0.0, 0.0)

# Adaptive sampling bounds for the intensity stages (3 and 4): the 0.3% floor keeps
# target_samples effective on large thorax ROIs while the 25% ceiling bounds
# runtime on small head/neck crops.
_MIN_SAMPLING_FRACTION: float = 0.003
_MAX_SAMPLING_FRACTION: float = 0.25
_DEFAULT_LEARNING_RATE: float = 1.0  # stages 2 and 4
_CONVERGENCE_MIN_VALUE: float = 1e-5
_CONVERGENCE_WINDOW: int = 5

# Stage 3 (Mattes MI, conjugate gradient) learning rate found by the search.
_MI_LEARNING_RATE: float = 1.2533850270823483

# Stages 1-2: bone threshold and the minimum bone needed for each to run.
BONE_HU: float = 200.0
_MIN_BONE_VOXELS_CENTER: int = 500
_MIN_BONE_VOXELS_CONTOUR: int = 1000
# Moving voxels resampled with this value lie outside the shared field of view.
_OUTSIDE_SENTINEL_HU: float = -5000.0

# Stage 2: bone-surface distance-map alignment.
_CONTOUR_DISTANCE_CLIP_MM: float = 30.0
_CONTOUR_TARGET_SAMPLES: int = 60_000
_CONTOUR_SAMPLING_BOUNDS: tuple[float, float] = (0.01, 1.0)
_CONTOUR_MAX_ITERATIONS: int = 30
_CONTOUR_LINE_SEARCH_ITERS: int = 6
_CONTOUR_MAX_STEP_MM: float = 1.0
_CONTOUR_SHRINK_FACTORS: tuple[int, ...] = (2, 1)
_CONTOUR_SMOOTHING_SIGMAS: tuple[float, ...] = (1.0, 0.0)

# Stage 4: full-resolution correlation polish.
_FINE_TARGET_SAMPLES: int = 60_000
_FINE_MAX_ITERATIONS: int = 10
_FINE_LINE_SEARCH_ITERS: int = 4
_FINE_MAX_STEP_MM: float = 0.25
_FINE_SHRINK_FACTORS: tuple[int, ...] = (1,)
_FINE_SMOOTHING_SIGMAS: tuple[float, ...] = (0.0,)

# Fallbacks when a caller asks for a bone-level (>= BONE_HU) metric mask.
_LUNG_BODY_HU: float = -950.0
_VALID_FOV_HU: float = -990.0


@dataclass(frozen=True, slots=True)
class RegistrationResult:
    """Output of 3D rigid registration and resampling onto the fixed pCT grid."""

    registered_sct: sitk.Image
    transform: sitk.Transform
    translation_mm: tuple[float, float, float]
    rotation_deg: tuple[float, float, float]
    iterations: int
    final_metric: float


@dataclass(frozen=True, slots=True)
class RegistrationConfig:
    """Typed configuration for Mattes MI registration and resampling."""

    mask_threshold_hu: float = -500.0
    target_samples: int = 80_000
    histogram_bins: int = 48
    max_iterations: int = 10
    line_search_iters: int = 3
    max_step_mm: float = 0.17361186575705606
    shrink_factors: tuple[int, ...] = DEFAULT_SHRINK_FACTORS
    smoothing_sigmas: tuple[float, ...] = DEFAULT_SMOOTHING_SIGMAS
    seed: int = 42


def _validate_registration_inputs(
    fixed_pct: sitk.Image,
    moving_sct: sitk.Image,
    *,
    target_samples: int,
    histogram_bins: int,
    max_iterations: int,
    line_search_iters: int,
    max_step_mm: float,
    shrink_factors: tuple[int, ...],
    smoothing_sigmas: tuple[float, ...],
) -> None:
    """Reject malformed volumes or non-positive optimizer settings early."""
    validate_volume_3d(fixed_pct, "fixed_pct")
    validate_volume_3d(moving_sct, "moving_sct")
    if target_samples <= 0:
        raise ValueError(f"target_samples must be > 0, got {target_samples}")
    if histogram_bins < 4:
        raise ValueError(f"histogram_bins must be >= 4, got {histogram_bins}")
    if max_iterations <= 0:
        raise ValueError(f"max_iterations must be > 0, got {max_iterations}")
    if line_search_iters <= 0:
        raise ValueError(f"line_search_iters must be > 0, got {line_search_iters}")
    if max_step_mm <= 0.0:
        raise ValueError(f"max_step_mm must be > 0, got {max_step_mm}")
    if not shrink_factors or len(shrink_factors) != len(smoothing_sigmas):
        raise ValueError("shrink_factors and smoothing_sigmas must match in length.")
    if any(factor <= 0 for factor in shrink_factors):
        raise ValueError(f"shrink_factors must be > 0, got {shrink_factors}")
    if any(sigma < 0.0 for sigma in smoothing_sigmas):
        raise ValueError(f"smoothing_sigmas must be >= 0, got {smoothing_sigmas}")


def _rotation_angles_deg(transform: sitk.Transform) -> tuple[float, float, float]:
    """Extract intrinsic XYZ Euler rotation angles (degrees) from a rigid transform."""
    matrix = np.asarray(transform.GetMatrix(), dtype=np.float64).reshape(3, 3)
    rot_x_deg = math.degrees(math.atan2(matrix[2, 1], matrix[2, 2]))
    rot_y_deg = math.degrees(math.asin(float(np.clip(-matrix[2, 0], -1.0, 1.0))))
    rot_z_deg = math.degrees(math.atan2(matrix[1, 0], matrix[0, 0]))
    return (rot_x_deg, rot_y_deg, rot_z_deg)


def _build_centered_rigid_transform(
    fixed_pct: sitk.Image,
) -> sitk.VersorRigid3DTransform:
    """Create a 6-DOF versor transform whose rotation pivot sits at the ROI center."""
    transform = sitk.VersorRigid3DTransform()
    # Pivoting at the ROI center decouples rotation and translation gradients.
    center_index = [axis_size / 2.0 for axis_size in fixed_pct.GetSize()]
    transform.SetCenter(fixed_pct.TransformContinuousIndexToPhysicalPoint(center_index))
    return transform


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _binary_mask(image: sitk.Image, threshold_hu: float) -> sitk.Image:
    return sitk.Cast(sitk.Greater(image, threshold_hu), sitk.sitkUInt8)


def _count_nonzero(mask: sitk.Image) -> int:
    return int(np.count_nonzero(sitk.GetArrayViewFromImage(mask)))


def _set_physical_pyramid(
    registration: sitk.ImageRegistrationMethod,
    shrink_factors: Sequence[int],
    smoothing_sigmas: Sequence[float],
) -> None:
    registration.SetShrinkFactorsPerLevel(shrinkFactors=list(shrink_factors))
    registration.SetSmoothingSigmasPerLevel(smoothingSigmas=list(smoothing_sigmas))
    registration.SmoothingSigmasAreSpecifiedInPhysicalUnitsOn()


def _line_search_optimizer(
    registration: sitk.ImageRegistrationMethod,
    *,
    max_iterations: int,
    line_search_iters: int,
    max_step_mm: float,
) -> None:
    """Gradient descent with line search and a physical step cap (stages 2 and 4)."""
    registration.SetOptimizerAsGradientDescentLineSearch(
        learningRate=_DEFAULT_LEARNING_RATE,
        numberOfIterations=max_iterations,
        convergenceMinimumValue=_CONVERGENCE_MIN_VALUE,
        convergenceWindowSize=_CONVERGENCE_WINDOW,
        lineSearchMaximumIterations=line_search_iters,
        estimateLearningRate=registration.EachIteration,
        maximumStepSizeInPhysicalUnits=max_step_mm,
    )


def _set_masked_random_sampling(
    registration: sitk.ImageRegistrationMethod,
    *,
    target_samples: int,
    mask_voxels: int,
    seed: int,
) -> None:
    fraction = float(
        np.clip(
            target_samples / max(mask_voxels, 1),
            _MIN_SAMPLING_FRACTION,
            _MAX_SAMPLING_FRACTION,
        )
    )
    registration.SetMetricSamplingStrategy(registration.RANDOM)
    registration.SetMetricSamplingPercentage(fraction, seed=seed)


class _ProgressCounter:
    """One ``(completed, total)`` counter shared by every optimizer stage.

    Values never exceed ``total`` and never go backwards; ``finish`` reports
    ``(total, total)`` once when stages converged early or were skipped.
    """

    def __init__(self, callback: Callable[[int, int], None] | None, total: int):
        self._callback = callback
        self._total = max(1, total)
        self._completed = 0

    def attach(self, registration: sitk.ImageRegistrationMethod) -> None:
        if self._callback is not None:
            registration.AddCommand(sitk.sitkIterationEvent, self._tick)

    def _tick(self) -> None:
        if self._callback is None or self._completed >= self._total:
            return
        self._completed += 1
        self._callback(self._completed, self._total)

    def finish(self) -> None:
        if self._callback is not None and self._completed < self._total:
            self._completed = self._total
            self._callback(self._total, self._total)


# ---------------------------------------------------------------------------
# Stage 1: bone-centroid initialisation
# ---------------------------------------------------------------------------


def _shared_fov_arrays(
    fixed: sitk.Image, moving: sitk.Image
) -> tuple[np.ndarray, np.ndarray]:
    """Return both HU arrays on the fixed grid, blanked outside the moving FOV.

    The moving image is resampled (identity) onto the fixed grid, dropping its
    extra crop margin; voxels it does not cover become air in both arrays, so the
    asymmetric moving margin cannot create a fake centroid offset.
    """
    moving_on_fixed = sitk.Resample(
        moving,
        fixed,
        sitk.Transform(),
        sitk.sitkLinear,
        _OUTSIDE_SENTINEL_HU,
        sitk.sitkFloat32,
    )
    fixed_zyx = sitk.GetArrayFromImage(fixed)
    moving_zyx = sitk.GetArrayFromImage(moving_on_fixed)
    outside = moving_zyx < (_OUTSIDE_SENTINEL_HU + AIR_HU) / 2.0
    fixed_zyx[outside] = AIR_HU
    moving_zyx[outside] = AIR_HU
    return fixed_zyx, moving_zyx


def _bone_centroid_offset(
    fixed: sitk.Image, moving: sitk.Image
) -> tuple[float, float, float] | None:
    """Return the fixed->moving translation (mm) between bone centroids, or None.

    ``None`` means too little bone in the shared field of view (zero shift used).
    """
    fixed_zyx, moving_zyx = _shared_fov_arrays(fixed, moving)
    fixed_bone = fixed_zyx > BONE_HU
    moving_bone = moving_zyx > BONE_HU
    if min(fixed_bone.sum(), moving_bone.sum()) < _MIN_BONE_VOXELS_CENTER:
        return None

    # Both arrays live on the fixed grid, so the fixed geometry maps both centroids.
    def centroid_mm(mask_zyx: np.ndarray) -> np.ndarray:
        index_xyz = np.argwhere(mask_zyx).mean(axis=0)[::-1].astype(np.float64)
        return np.asarray(
            fixed.TransformContinuousIndexToPhysicalPoint(index_xyz.tolist())
        )

    offset = centroid_mm(moving_bone) - centroid_mm(fixed_bone)
    return (float(offset[0]), float(offset[1]), float(offset[2]))


# ---------------------------------------------------------------------------
# Stage 2: bone-surface distance-map alignment
# ---------------------------------------------------------------------------


def _bone_distance_feature(bone_mask: sitk.Image) -> sitk.Image:
    """Signed distance to the bone surface (mm), clamped to +-30 mm."""
    distance = sitk.SignedMaurerDistanceMap(
        bone_mask, insideIsPositive=False, squaredDistance=False, useImageSpacing=True
    )
    return sitk.Clamp(
        distance,
        sitk.sitkFloat32,
        -_CONTOUR_DISTANCE_CLIP_MM,
        _CONTOUR_DISTANCE_CLIP_MM,
    )


def _run_bone_contour_stage(
    fixed: sitk.Image,
    moving: sitk.Image,
    transform: sitk.VersorRigid3DTransform,
    *,
    seed: int,
    progress: _ProgressCounter,
) -> int | None:
    """Refine *transform* in place on bone distance maps.

    Returns:
        Optimizer iterations of the last pyramid level, or ``None`` when the
        stage was skipped because either image has too little bone.
    """
    fixed_bone = _binary_mask(fixed, BONE_HU)
    moving_bone = _binary_mask(moving, BONE_HU)
    if (
        min(_count_nonzero(fixed_bone), _count_nonzero(moving_bone))
        < _MIN_BONE_VOXELS_CONTOUR
    ):
        return None

    registration = sitk.ImageRegistrationMethod()
    registration.SetMetricAsMeanSquares()
    total_voxels = int(np.prod(fixed.GetSize()))
    registration.SetMetricSamplingStrategy(registration.RANDOM)
    registration.SetMetricSamplingPercentage(
        float(
            np.clip(_CONTOUR_TARGET_SAMPLES / total_voxels, *_CONTOUR_SAMPLING_BOUNDS)
        ),
        seed=seed,
    )
    registration.SetInterpolator(sitk.sitkLinear)
    _line_search_optimizer(
        registration,
        max_iterations=_CONTOUR_MAX_ITERATIONS,
        line_search_iters=_CONTOUR_LINE_SEARCH_ITERS,
        max_step_mm=_CONTOUR_MAX_STEP_MM,
    )
    registration.SetOptimizerScalesFromPhysicalShift()
    registration.SetInitialTransform(transform, inPlace=True)
    _set_physical_pyramid(
        registration, _CONTOUR_SHRINK_FACTORS, _CONTOUR_SMOOTHING_SIGMAS
    )
    progress.attach(registration)
    registration.Execute(
        _bone_distance_feature(fixed_bone), _bone_distance_feature(moving_bone)
    )
    return registration.GetOptimizerIteration()


# ---------------------------------------------------------------------------
# Stages 3 and 4: intensity registration on raw HU
# ---------------------------------------------------------------------------


def _resolve_fixed_mask(fixed: sitk.Image, mask_threshold_hu: float) -> sitk.Image:
    """Fixed metric mask; a bone-level threshold falls back to body+lungs if scarce."""
    mask = _binary_mask(fixed, mask_threshold_hu)
    if mask_threshold_hu >= BONE_HU and _count_nonzero(mask) < _MIN_BONE_VOXELS_CONTOUR:
        mask = _binary_mask(fixed, _LUNG_BODY_HU)
    return mask


def _moving_mask(moving: sitk.Image, mask_threshold_hu: float) -> sitk.Image:
    """Moving metric mask; a bone-level threshold widens to the valid field of view."""
    threshold = _VALID_FOV_HU if mask_threshold_hu >= BONE_HU else mask_threshold_hu
    return _binary_mask(moving, threshold)


def _run_mi_stage(
    fixed: sitk.Image,
    moving: sitk.Image,
    transform: sitk.VersorRigid3DTransform,
    *,
    fixed_mask: sitk.Image,
    moving_mask: sitk.Image,
    mask_voxels: int,
    target_samples: int,
    histogram_bins: int,
    max_iterations: int,
    line_search_iters: int,
    max_step_mm: float,
    shrink_factors: Sequence[int],
    smoothing_sigmas: Sequence[float],
    seed: int,
    progress: _ProgressCounter,
) -> tuple[int, float]:
    """Stage 3: Mattes MI with conjugate-gradient line search and Jacobian scales.

    Returns:
        ``(iterations of the last level, final Mattes MI value)``.
    """
    registration = sitk.ImageRegistrationMethod()
    registration.SetMetricAsMattesMutualInformation(
        numberOfHistogramBins=histogram_bins
    )
    registration.SetMetricFixedMask(fixed_mask)
    registration.SetMetricMovingMask(moving_mask)
    _set_masked_random_sampling(
        registration,
        target_samples=target_samples,
        mask_voxels=mask_voxels,
        seed=seed,
    )
    registration.SetInterpolator(sitk.sitkLinear)
    registration.SetOptimizerAsConjugateGradientLineSearch(
        learningRate=_MI_LEARNING_RATE,
        numberOfIterations=max_iterations,
        convergenceMinimumValue=_CONVERGENCE_MIN_VALUE,
        convergenceWindowSize=_CONVERGENCE_WINDOW,
        lineSearchMaximumIterations=line_search_iters,
        estimateLearningRate=registration.EachIteration,
        maximumStepSizeInPhysicalUnits=max_step_mm,
    )
    registration.SetOptimizerScalesFromJacobian()
    registration.SetInitialTransform(transform, inPlace=True)
    _set_physical_pyramid(registration, shrink_factors, smoothing_sigmas)
    progress.attach(registration)
    registration.Execute(fixed, moving)
    return registration.GetOptimizerIteration(), float(registration.GetMetricValue())


def _run_correlation_polish(
    fixed: sitk.Image,
    moving: sitk.Image,
    transform: sitk.VersorRigid3DTransform,
    *,
    fixed_mask: sitk.Image,
    moving_mask: sitk.Image,
    mask_voxels: int,
    seed: int,
    progress: _ProgressCounter,
) -> int:
    """Stage 4: full-resolution normalized correlation with a 0.25 mm step cap."""
    registration = sitk.ImageRegistrationMethod()
    registration.SetMetricAsCorrelation()
    registration.SetMetricFixedMask(fixed_mask)
    registration.SetMetricMovingMask(moving_mask)
    _set_masked_random_sampling(
        registration,
        target_samples=_FINE_TARGET_SAMPLES,
        mask_voxels=mask_voxels,
        seed=seed,
    )
    registration.SetInterpolator(sitk.sitkLinear)
    _line_search_optimizer(
        registration,
        max_iterations=_FINE_MAX_ITERATIONS,
        line_search_iters=_FINE_LINE_SEARCH_ITERS,
        max_step_mm=_FINE_MAX_STEP_MM,
    )
    registration.SetOptimizerScalesFromPhysicalShift()
    registration.SetInitialTransform(transform, inPlace=True)
    _set_physical_pyramid(registration, _FINE_SHRINK_FACTORS, _FINE_SMOOTHING_SIGMAS)
    progress.attach(registration)
    registration.Execute(fixed, moving)
    return registration.GetOptimizerIteration()


def _progress_total(
    max_iterations: int,
    levels: int,
    *,
    contour_iterations: bool,
) -> int:
    """Upper bound on optimizer iterations over stages 2-4 (the progress-bar total)."""
    return (
        (
            len(_CONTOUR_SHRINK_FACTORS) * _CONTOUR_MAX_ITERATIONS
            if contour_iterations
            else 0
        )
        + levels * max_iterations
        + len(_FINE_SHRINK_FACTORS) * _FINE_MAX_ITERATIONS
    )


def register_rigid(
    fixed_pct: sitk.Image,
    moving_sct: sitk.Image,
    *,
    config: RegistrationConfig | None = None,
    mask_threshold_hu: float = -500.0,
    target_samples: int = 80_000,
    histogram_bins: int = 48,
    max_iterations: int = 10,
    line_search_iters: int = 3,
    max_step_mm: float = 0.17361186575705606,
    shrink_factors: Sequence[int] = DEFAULT_SHRINK_FACTORS,
    smoothing_sigmas: Sequence[float] = DEFAULT_SMOOTHING_SIGMAS,
    seed: int = 42,
    on_iteration: Callable[[int, int], None] | None = None,
) -> RegistrationResult:
    """Rigidly register *moving_sct* onto *fixed_pct* with the 4-stage hybrid method.

    Stages (one transform refined in place): bone-centroid initialisation,
    bone-surface distance-map alignment, Mattes MI intensity registration, fine
    correlation polish. The keyword arguments below (except *seed* and
    *on_iteration*) parameterise **Stage 3**; the other stages use fixed
    settings tuned by the Optuna strategy search.

    Args:
        fixed_pct: Cropped reference pCT image (``sitkFloat32``).
        moving_sct: Moving sCT image (``sitkFloat32``), padded beyond ``fixed_pct``.
        config: Optional typed tuning configuration. When supplied, it replaces
            the Stage 3 keyword arguments above.
        mask_threshold_hu: Metric-mask cutoff for stages 3-4 on both images. The
            default -500 HU keeps the body and drops lungs and background air.
        target_samples: Approximate number of masked voxels sampled per metric call.
        histogram_bins: Number of histogram bins for Mattes Mutual Information.
        max_iterations: Maximum optimizer iterations per pyramid level.
        line_search_iters: Maximum line-search evaluations per iteration.
        max_step_mm: Physical step-size ceiling (mm) per line-search step.
        shrink_factors: Multi-resolution shrink factors per pyramid level.
        smoothing_sigmas: Gaussian smoothing sigmas (mm) per pyramid level.
        seed: RNG seed for the random metric sampling of every stage.
        on_iteration: Optional ``(completed_iters, total_budget)`` progress hook,
            invoked on every optimizer iteration of stages 2-4 and once with
            ``(total, total)`` at the end if the stages converged early.

    Returns:
        A :class:`RegistrationResult` with the resampled ``float32`` sCT and transform.
        ``iterations`` is summed over stages 2-4; ``final_metric`` is the Stage 3
        Mattes MI value.

    Raises:
        ValueError: If parameters are invalid or *fixed_pct* has no voxels above
            the mask threshold.
    """
    if config is not None:
        mask_threshold_hu = config.mask_threshold_hu
        target_samples = config.target_samples
        histogram_bins = config.histogram_bins
        max_iterations = config.max_iterations
        line_search_iters = config.line_search_iters
        max_step_mm = config.max_step_mm
        shrink_factors = config.shrink_factors
        smoothing_sigmas = config.smoothing_sigmas
        seed = config.seed

    shrink_factors = tuple(shrink_factors)
    smoothing_sigmas = tuple(smoothing_sigmas)
    _validate_registration_inputs(
        fixed_pct,
        moving_sct,
        target_samples=target_samples,
        histogram_bins=histogram_bins,
        max_iterations=max_iterations,
        line_search_iters=line_search_iters,
        max_step_mm=max_step_mm,
        shrink_factors=shrink_factors,
        smoothing_sigmas=smoothing_sigmas,
    )

    fixed_mask = _resolve_fixed_mask(fixed_pct, mask_threshold_hu)
    mask_voxels = _count_nonzero(fixed_mask)
    if mask_voxels == 0:
        raise ValueError(
            f"Fixed image has no voxels above {mask_threshold_hu} HU mask threshold."
        )
    moving_mask = _moving_mask(moving_sct, mask_threshold_hu)

    fixed_bone = _binary_mask(fixed_pct, BONE_HU)
    moving_bone = _binary_mask(moving_sct, BONE_HU)
    contour_iterations_available = (
        min(_count_nonzero(fixed_bone), _count_nonzero(moving_bone))
        >= _MIN_BONE_VOXELS_CONTOUR
    )
    progress = _ProgressCounter(
        on_iteration,
        _progress_total(
            max_iterations,
            len(shrink_factors),
            contour_iterations=contour_iterations_available,
        ),
    )
    transform = _build_centered_rigid_transform(fixed_pct)

    # Stage 1: coarse translation from bone centroids (identity if bone is scarce).
    offset = _bone_centroid_offset(fixed_pct, moving_sct)
    if offset is not None:
        transform.SetTranslation(offset)

    # Stage 2: bone-surface alignment (skipped if bone is scarce).
    contour_iterations = _run_bone_contour_stage(
        fixed_pct, moving_sct, transform, seed=seed, progress=progress
    )

    # Stage 3: main Mattes MI registration.
    mi_iterations, mi_value = _run_mi_stage(
        fixed_pct,
        moving_sct,
        transform,
        fixed_mask=fixed_mask,
        moving_mask=moving_mask,
        mask_voxels=mask_voxels,
        target_samples=target_samples,
        histogram_bins=histogram_bins,
        max_iterations=max_iterations,
        line_search_iters=line_search_iters,
        max_step_mm=max_step_mm,
        shrink_factors=shrink_factors,
        smoothing_sigmas=smoothing_sigmas,
        seed=seed,
        progress=progress,
    )

    # Stage 4: full-resolution correlation polish.
    fine_iterations = _run_correlation_polish(
        fixed_pct,
        moving_sct,
        transform,
        fixed_mask=fixed_mask,
        moving_mask=moving_mask,
        mask_voxels=mask_voxels,
        seed=seed,
        progress=progress,
    )
    progress.finish()

    registered_sct = resample_to_reference(moving_sct, fixed_pct, transform)
    shift_x, shift_y, shift_z = transform.GetTranslation()
    return RegistrationResult(
        registered_sct=registered_sct,
        transform=transform,
        translation_mm=(float(shift_x), float(shift_y), float(shift_z)),
        rotation_deg=_rotation_angles_deg(transform),
        iterations=(contour_iterations or 0) + mi_iterations + fine_iterations,
        final_metric=mi_value,
    )


def _main() -> None:
    args = parse_patient_cli_args("Test Step 3: rigid registration on one patient.")
    pair = find_patient(args.patient, args.data_root)
    pct, sct = load_patient_pair(pair)
    crop = crop_changed_roi(pct, sct)

    start_time = time.perf_counter()
    result = register_rigid(crop.fixed_pct, crop.moving_sct)
    elapsed_seconds = time.perf_counter() - start_time

    translation = tuple(round(value, 2) for value in result.translation_mm)
    rotation = tuple(round(value, 2) for value in result.rotation_deg)
    print(
        f"P{pair.patient_id} registered in {elapsed_seconds:.2f}s "
        f"({result.iterations} iters) | translation={translation} mm | "
        f"rotation={rotation} deg | MI={result.final_metric:.4f}"
    )


if __name__ == "__main__":
    _main()
