"""Unit tests for the rigid registration strategy search (phantoms only, no DICOM)."""

from __future__ import annotations

import numpy as np
import optuna
import pytest
import SimpleITK as sitk

from pipeline.step1_io import AIR_HU
from pipeline.step3_registration import _build_centered_rigid_transform
from scripts.ground_truth_cases import GroundTruthCase, apply_rigid, ground_truth_errors
from scripts.search_best_rir_strategy import (
    IntensitySettings,
    StrategyConfig,
    anchor_trials,
    build_synthetic_moving,
    compute_center_offset,
    family_of,
    make_applied_transform,
    register_with_strategy,
    run_contour_stage,
    run_intensity_stage,
    suggest_phase1_config,
    synthetic_residual,
)

SPACING = (1.0, 1.0, 2.5)


def _phantom_canvas(shape_zyx: tuple[int, int, int] = (48, 110, 110)) -> sitk.Image:
    """Torso-like phantom (body, lung, spine, organ) surrounded by air."""
    depth, height, width = shape_zyx
    zz, yy, xx = np.ogrid[:depth, :height, :width]
    cz, cy, cx = depth / 2.0, height / 2.0, width / 2.0
    volume = np.full(shape_zyx, AIR_HU, dtype=np.float32)

    def ellipsoid(dy: float, dx: float, dz: float, ry: float, rx: float, rz: float):
        return (
            ((yy - (cy + dy)) / ry) ** 2
            + ((xx - (cx + dx)) / rx) ** 2
            + ((zz - (cz + dz)) / rz) ** 2
        ) <= 1.0

    volume[ellipsoid(0, 0, 0, 30, 36, 16)] = 40.0
    volume[ellipsoid(-6, -12, 0, 11, 9, 8)] = -750.0
    volume[ellipsoid(16, 0, 0, 5, 6, 13)] = 650.0
    volume[ellipsoid(-6, 14, 3, 6, 8, 5)] = 180.0
    image = sitk.GetImageFromArray(volume)
    image.SetSpacing(SPACING)
    image.SetOrigin((-55.0, -55.0, -60.0))
    return image


def _fixed_and_moving_grid(canvas: sitk.Image) -> tuple[sitk.Image, sitk.Image]:
    """Fixed ROI around the body and a larger, asymmetric moving grid."""
    fixed = sitk.RegionOfInterest(canvas, size=(90, 80, 40), index=(10, 15, 4))
    moving_grid = sitk.RegionOfInterest(canvas, size=(104, 96, 44), index=(2, 5, 2))
    return fixed, moving_grid


def test_center_of_mass_recovers_shift_without_padding_bias() -> None:
    canvas = _phantom_canvas()
    fixed, moving_grid = _fixed_and_moving_grid(canvas)
    shift = (3.0, -2.0, 5.0)
    moving = sitk.Resample(
        canvas,
        moving_grid,
        sitk.TranslationTransform(3, [-value for value in shift]),
        sitk.sitkLinear,
        AIR_HU,
        sitk.sitkFloat32,
    )
    # Extra tissue only inside the larger moving margin (outside the fixed ROI),
    # plus an asymmetric -1000 HU padding slab, as in the pre-cropped sCT volumes.
    moving_array = sitk.GetArrayFromImage(moving)
    moving_array[:, :, 99:] = 40.0
    moving_array[:, :, :6] = AIR_HU
    padded = sitk.GetImageFromArray(moving_array)
    padded.CopyInformation(moving)

    offset, note = compute_center_offset(fixed, padded, "body_moments")
    assert note is None
    assert np.allclose(offset, shift, atol=0.35)


def test_contour_distance_map_recovers_shift_and_rotation() -> None:
    canvas = _phantom_canvas()
    fixed, moving_grid = _fixed_and_moving_grid(canvas)
    applied = make_applied_transform(fixed, (2.0, -1.5, 2.5), (0.0, 0.0, 2.0))
    moving = build_synthetic_moving(canvas, moving_grid, applied)

    transform = _build_centered_rigid_transform(fixed)
    note = run_contour_stage(fixed, moving, transform, "contour_body_distance")
    translation_mm, rotation_deg = synthetic_residual(
        applied, transform, transform.GetCenter()
    )
    assert note is None
    assert translation_mm < 1.0
    assert rotation_deg < 1.0


def test_stage_chaining_keeps_one_versor_transform() -> None:
    canvas = _phantom_canvas()
    fixed, moving_grid = _fixed_and_moving_grid(canvas)
    applied = make_applied_transform(fixed, (3.0, -2.0, 4.0), (0.0, 0.0, 1.5))
    moving = build_synthetic_moving(canvas, moving_grid, applied)

    transform = _build_centered_rigid_transform(fixed)
    offset, _ = compute_center_offset(fixed, moving, "body_moments")
    transform.SetTranslation(offset)
    run_intensity_stage(fixed, moving, transform, IntensitySettings(max_iterations=30))
    assert isinstance(transform, sitk.VersorRigid3DTransform)
    assert len(transform.GetTranslation()) == 3

    config = StrategyConfig(
        center_mode="body_moments",
        intensity=IntensitySettings(max_iterations=30),
        fine_refine_mode="fine_correlation",
    )
    run = register_with_strategy(fixed, moving, config)
    assert isinstance(run.transform, sitk.VersorRigid3DTransform)
    translation_mm, rotation_deg = synthetic_residual(
        applied, run.transform, run.transform.GetCenter()
    )
    assert translation_mm < 0.6
    assert rotation_deg < 0.5


def test_synthetic_residual_is_zero_for_exact_inverse() -> None:
    fixed = _phantom_canvas()
    applied = make_applied_transform(fixed, (-4.0, 3.0, -5.0), (1.5, -1.5, -1.0))
    exact = sitk.VersorRigid3DTransform()
    exact.SetCenter(applied.GetCenter())
    inverse = applied.GetInverse()
    exact.SetMatrix(inverse.GetMatrix())
    exact.SetTranslation(inverse.GetTranslation())

    translation_mm, rotation_deg = synthetic_residual(
        applied, exact, applied.GetCenter()
    )
    assert translation_mm == pytest.approx(0.0, abs=1e-6)
    assert rotation_deg == pytest.approx(0.0, abs=1e-4)

    identity = _build_centered_rigid_transform(fixed)
    translation_mm, _ = synthetic_residual(applied, identity, identity.GetCenter())
    assert translation_mm == pytest.approx(np.linalg.norm((-4.0, 3.0, -5.0)), rel=1e-6)


def test_ground_truth_errors_match_point_mapping() -> None:
    rng = np.random.default_rng(0)
    points = rng.uniform(-50.0, 50.0, size=(200, 3))
    truth = sitk.Euler3DTransform(
        (5.0, -3.0, 10.0), 0.01, -0.02, 0.015, (1.5, -2.0, 0.7)
    )
    targets = np.asarray([truth.TransformPoint(p.tolist()) for p in points])
    assert np.allclose(apply_rigid(truth, points), targets, atol=1e-9)

    case = GroundTruthCase(
        name="phantom",
        scenario="test",
        has_rigid_offset=True,
        fixed=sitk.Image(4, 4, 4, sitk.sitkFloat32),
        moving=sitk.Image(4, 4, 4, sitk.sitkFloat32),
        points_mm=points,
        true_targets_mm=targets,
        rigid_targets_mm=targets,
        ideal_floor_mm=0.0,
    )
    tre, rigid_error = ground_truth_errors(case, truth)
    assert tre == pytest.approx(0.0, abs=1e-9)
    assert rigid_error == pytest.approx(0.0, abs=1e-9)
    tre_identity, _ = ground_truth_errors(case, sitk.Euler3DTransform())
    assert tre_identity > 1.0


def test_anchors_build_valid_configs_covering_every_family() -> None:
    families = set()
    for _, params in anchor_trials():
        config = suggest_phase1_config(optuna.trial.FixedTrial(params))
        families.add(family_of(config.to_flat()))
    assert {
        "Unregistered (no alignment)",
        "Center of image: geometric center",
        "Center of image: center of mass",
        "Contour: body outline",
        "Hybrid: center + contour",
        "Intensity: Mattes mutual information",
        "Intensity: Normalized cross-correlation",
        "Intensity: Mean squares",
        "Intensity: Joint-histogram mutual information",
        "Intensity: Local neighborhood correlation (ANTs)",
        "Hybrid: center + intensity",
        "Hybrid: contour + intensity",
        "Hybrid: center + contour + intensity",
        "Hybrid: two-stage intensity (coarse to fine)",
    } <= families


def test_config_from_flat_round_trips_every_anchor() -> None:
    from scripts.rescore_strategies import config_from_flat

    for _, params in anchor_trials():
        config = suggest_phase1_config(optuna.trial.FixedTrial(params))
        assert config_from_flat(config.to_flat()) == config


def test_body_errors_split_unchanged_and_whole_body(tmp_path) -> None:
    from scripts.ground_truth_cases import body_errors

    points = np.array([[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 10.0, 0.0]])
    targets = points + np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [4.0, 0.0, 0.0]])
    np.savez(
        tmp_path / "gt_case_body.npz",
        points=points,
        true_targets=targets,
        rigid_targets=points + np.array([1.0, 0.0, 0.0]),
        unchanged=np.array([True, True, False]),
    )
    euler = sitk.Euler3DTransform()
    euler.SetTranslation((1.0, 0.0, 0.0))
    unchanged, whole = body_errors(tmp_path, "case", euler)
    assert unchanged == pytest.approx(0.0)
    assert whole == pytest.approx(1.0)
