"""Unit tests for the modular SimpleITK sCT validation pipeline.

Uses lightweight synthetic 3D CT phantoms so the entire suite runs in seconds
without requiring the 1.1 GB DICOM dataset on disk.
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest
import SimpleITK as sitk

from pipeline.case_summary import build_case_summary
from pipeline.reporting import (
    PatientReport,
    compute_cohort_averages,
    print_summary,
    save_csv_summary,
    write_cohort_reports,
)
from pipeline.run import ComputedPatient, iter_computed, run_cohort
from pipeline.step1_io import (
    AIR_HU,
    PatientPair,
    _list_dicom_files,
    _stack_sorted_slices,
    discover_patients,
    find_patient,
    load_dicom_series,
    validate_volume_3d,
)
from pipeline.step2_cropping import crop_changed_roi
from pipeline.step3_registration import (
    RegistrationConfig,
    _bone_centroid_offset,
    register_rigid,
)
from pipeline.step4_metrics import compute_hu_difference, compute_ssim_3d, evaluate_sct
from pipeline.step5_visualize import save_difference_heatmap
from pipeline.volume_export import write_case_volumes


def _make_ct_image(
    array_zyx: np.ndarray,
    *,
    spacing_xyz: tuple[float, float, float] = (1.0, 1.0, 2.5),
    origin_xyz: tuple[float, float, float] = (-50.0, -50.0, -100.0),
) -> sitk.Image:
    """Wrap a NumPy ``(z, y, x)`` array as a ``float32`` SimpleITK image."""
    image = sitk.GetImageFromArray(array_zyx.astype(np.float32))
    image.SetSpacing(spacing_xyz)
    image.SetOrigin(origin_xyz)
    return image


def _make_synthetic_phantom(
    shape_zyx: tuple[int, int, int] = (40, 80, 80),
) -> np.ndarray:
    """Create a 3D torso-like phantom with soft tissue, lung cavity, and spine bone."""
    depth, height, width = shape_zyx
    zz, yy, xx = np.ogrid[:depth, :height, :width]
    cz, cy, cx = depth / 2.0, height / 2.0, width / 2.0

    volume = np.full(shape_zyx, AIR_HU, dtype=np.float32)

    # Ellipsoidal body (+40 HU soft tissue)
    body = ((yy - cy) / 28.0) ** 2 + ((xx - cx) / 30.0) ** 2 + (
        (zz - cz) / 15.0
    ) ** 2 <= 1.0
    volume[body] = 40.0

    # Lung-like low-density cavity (-750 HU)
    lung = ((yy - (cy - 4)) / 10.0) ** 2 + ((xx - (cx - 10)) / 9.0) ** 2 + (
        (zz - cz) / 8.0
    ) ** 2 <= 1.0
    volume[lung] = -750.0

    # High-contrast spine column (+650 HU bone)
    spine = ((yy - (cy + 14)) / 5.0) ** 2 + ((xx - cx) / 6.0) ** 2 + (
        (zz - cz) / 12.0
    ) ** 2 <= 1.0
    volume[spine] = 650.0

    # Smooth off-center organ (+180 HU) to break symmetry along all 3 axes
    organ = ((yy - (cy - 6)) / 6.0) ** 2 + ((xx - (cx + 11)) / 7.0) ** 2 + (
        (zz - (cz + 3)) / 5.0
    ) ** 2 <= 1.0
    volume[organ] = 180.0
    return volume


# ---------------------------------------------------------------------------
# Step 1: DICOM discovery & loading
# ---------------------------------------------------------------------------


def test_discover_and_find_patients_skips_hidden_entries(tmp_path: Path) -> None:
    for patient_id in (10, 2):
        (tmp_path / "pCT_Data" / f"pCT_{patient_id}" / "series_a").mkdir(parents=True)
        (tmp_path / "sCT_data (deformed)" / f"sCT_{patient_id}").mkdir(parents=True)

    # macOS metadata sidecars should be ignored cleanly.
    (tmp_path / "pCT_Data" / "._pCT_2").mkdir(parents=True)
    (tmp_path / "pCT_Data" / "pCT_2" / "._hidden").mkdir(parents=True)

    pairs = discover_patients(tmp_path)
    assert [pair.patient_id for pair in pairs] == [2, 10]
    assert find_patient(10, tmp_path).patient_id == 10

    with pytest.raises(ValueError, match="Available IDs: \\[2, 10\\]"):
        find_patient(99, tmp_path)


def test_io_errors_on_missing_or_empty_folders(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        discover_patients(tmp_path / "does_not_exist")

    empty_dir = tmp_path / "empty_dicom"
    empty_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        load_dicom_series(empty_dir)

    with pytest.raises(ValueError, match="max_workers"):
        load_dicom_series(empty_dir, max_workers=0)


def test_load_dicom_series_rejects_unreadable_files(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt"
    corrupt.mkdir()
    (corrupt / "slice.dcm").write_bytes(b"not a DICOM file")
    with pytest.raises(RuntimeError):
        load_dicom_series(corrupt)


def test_list_dicom_files_skips_appledouble_and_stack_sorts_slices(
    tmp_path: Path,
) -> None:
    (tmp_path / "slice_a.dcm").write_bytes(b"")
    (tmp_path / "slice_b.IMA").write_bytes(b"")
    (tmp_path / "slice_c.dicom").write_bytes(b"")
    (tmp_path / "._slice_a.dcm").write_bytes(b"")
    (tmp_path / ".DS_Store").write_bytes(b"")
    (tmp_path / "notes.txt").write_text("ignore", encoding="utf-8")

    found = _list_dicom_files(tmp_path)
    assert [entry.name for entry in found] == [
        "slice_a.dcm",
        "slice_b.IMA",
        "slice_c.dicom",
    ]

    # Feed out-of-order single-slice images and confirm stacking sorts by physical Z.
    slices: list[sitk.Image] = []
    for z_pos, hu_value in ((15.0, 300.0), (5.0, 100.0), (10.0, 200.0)):
        slice_img = _make_ct_image(
            np.full((1, 8, 8), hu_value, dtype=np.float32),
            spacing_xyz=(1.0, 1.0, 5.0),
            origin_xyz=(-10.0, -10.0, z_pos),
        )
        slices.append(slice_img)

    stacked = _stack_sorted_slices(slices)
    assert stacked.GetSize() == (8, 8, 3)
    assert stacked.GetOrigin() == (-10.0, -10.0, 5.0)
    assert stacked.GetSpacing() == (1.0, 1.0, 5.0)
    arr = sitk.GetArrayViewFromImage(stacked)
    assert [float(arr[i, 0, 0]) for i in range(3)] == [100.0, 200.0, 300.0]

    with pytest.raises(ValueError, match="empty slice list"):
        _stack_sorted_slices([])

    img_2d = sitk.GetImageFromArray(np.zeros((4, 4), dtype=np.float32))
    with pytest.raises(ValueError, match="non-empty 3D image"):
        validate_volume_3d(img_2d, "slice")


def test_stack_rejects_inconsistent_dicom_slice_geometry() -> None:
    first = _make_ct_image(
        np.zeros((1, 8, 8), dtype=np.float32),
        spacing_xyz=(1.0, 1.0, 2.5),
    )
    inconsistent = _make_ct_image(
        np.zeros((1, 8, 8), dtype=np.float32),
        spacing_xyz=(2.0, 1.0, 2.5),
    )
    with pytest.raises(ValueError, match="spacing"):
        _stack_sorted_slices([first, inconsistent])


def test_stack_rejects_in_plane_origin_mismatch() -> None:
    first = _make_ct_image(
        np.zeros((1, 8, 8), dtype=np.float32),
        origin_xyz=(-10.0, -10.0, 5.0),
    )
    mismatched = _make_ct_image(
        np.zeros((1, 8, 8), dtype=np.float32),
        origin_xyz=(-11.0, -10.0, 10.0),
    )
    with pytest.raises(ValueError, match="origin"):
        _stack_sorted_slices([first, mismatched])


def test_metrics_reject_origin_and_direction_mismatches() -> None:
    reference = _make_ct_image(
        np.full((10, 12, 12), 40.0, dtype=np.float32),
        origin_xyz=(-50.0, -50.0, -100.0),
    )
    wrong_origin = _make_ct_image(
        np.full((10, 12, 12), 40.0, dtype=np.float32),
        origin_xyz=(-51.0, -50.0, -100.0),
    )
    with pytest.raises(ValueError, match="same physical grid"):
        compute_hu_difference(reference, wrong_origin)

    wrong_direction = _make_ct_image(np.full((10, 12, 12), 40.0, dtype=np.float32))
    wrong_direction.SetDirection((1.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 1.0, 0.0))
    with pytest.raises(ValueError, match="same physical grid"):
        compute_hu_difference(reference, wrong_direction)


# ---------------------------------------------------------------------------
# Step 2: ROI detection & cropping
# ---------------------------------------------------------------------------


def test_crop_changed_roi_isolates_change_and_pads_moving() -> None:
    pct_arr = _make_synthetic_phantom((48, 96, 96))
    sct_arr = pct_arr.copy()

    # Simulate pre-cropped sCT padded with air outside [z=4..44, y=8..88, x=8..88].
    sct_arr[:4] = AIR_HU
    sct_arr[44:] = AIR_HU
    sct_arr[:, :8, :] = AIR_HU
    sct_arr[:, 88:, :] = AIR_HU

    # Localized anatomical change in the center plus one distant noise speck.
    sct_arr[18:28, 34:62, 34:62] += 220.0
    sct_arr[6, 12, 12] += 400.0

    pct = _make_ct_image(pct_arr, spacing_xyz=(1.0, 1.0, 2.5))
    sct = _make_ct_image(sct_arr, spacing_xyz=(1.0, 1.0, 2.5))

    crop = crop_changed_roi(pct, sct, fixed_margin_mm=5.0, moving_extra_margin_mm=15.0)

    assert 0.0 < crop.volume_fraction < 0.4
    # Moving crop must strictly enclose or match fixed crop along every axis.
    for fixed_dim, moving_dim in zip(
        crop.fixed_pct.GetSize(), crop.moving_sct.GetSize(), strict=True
    ):
        assert moving_dim >= fixed_dim
    # Cropped fixed origin must match the full image physical coordinate mapping.
    expected_origin = pct.TransformIndexToPhysicalPoint(crop.roi_index)
    assert np.allclose(crop.fixed_pct.GetOrigin(), expected_origin, atol=1e-5)


def test_crop_changed_roi_rejects_invalid_inputs() -> None:
    all_air = _make_ct_image(np.full((12, 16, 16), AIR_HU, dtype=np.float32))
    with pytest.raises(ValueError, match="air_threshold_hu"):
        crop_changed_roi(all_air, all_air)

    phantom = _make_ct_image(_make_synthetic_phantom((16, 32, 32)))
    with pytest.raises(ValueError, match="non-negative"):
        crop_changed_roi(phantom, phantom, fixed_margin_mm=-1.0)


# ---------------------------------------------------------------------------
# Step 3: Rigid registration
# ---------------------------------------------------------------------------


def test_register_rigid_recovers_known_translation_and_is_deterministic() -> None:
    fixed = _make_ct_image(_make_synthetic_phantom((36, 72, 72)))

    # Shift moving image by (+2.0, -3.0, +2.5) mm in physical space.
    known_shift = (2.0, -3.0, 2.5)
    shift_tx = sitk.TranslationTransform(3, known_shift)
    moving = sitk.Resample(
        fixed, fixed, shift_tx.GetInverse(), sitk.sitkLinear, AIR_HU, sitk.sitkFloat32
    )

    _, before = evaluate_sct(fixed, moving)
    ticks: list[tuple[int, int]] = []
    first_run = register_rigid(
        fixed,
        moving,
        seed=42,
        on_iteration=lambda done, total: ticks.append((done, total)),
    )
    second_run = register_rigid(fixed, moving, seed=42)
    _, after = evaluate_sct(fixed, first_run.registered_sct)

    assert after.rmse_hu < before.rmse_hu * 0.35
    assert after.ssim > before.ssim
    assert ticks and ticks[0][0] == 1
    assert first_run.translation_mm == pytest.approx(
        second_run.translation_mm, abs=1e-6
    )


def _shifted_phantom_pair(
    volume_zyx: np.ndarray, shift_mm: tuple[float, float, float]
) -> tuple[sitk.Image, sitk.Image]:
    """Return ``(fixed, moving)`` where *moving* is *fixed* translated by *shift_mm*."""
    fixed = _make_ct_image(volume_zyx)
    shift_tx = sitk.TranslationTransform(3, shift_mm)
    moving = sitk.Resample(
        fixed, fixed, shift_tx.GetInverse(), sitk.sitkLinear, AIR_HU, sitk.sitkFloat32
    )
    return fixed, moving


def test_register_rigid_falls_back_without_bone() -> None:
    # No voxel above the 200 HU bone threshold: stages 1 and 2 must fall back.
    volume = _make_synthetic_phantom((36, 72, 72))
    volume[volume > 100.0] = 100.0
    known_shift = (2.0, -3.0, 2.5)
    fixed, moving = _shifted_phantom_pair(volume, known_shift)
    assert _bone_centroid_offset(fixed, moving) is None

    _, before = evaluate_sct(fixed, moving)
    result = register_rigid(fixed, moving)
    _, after = evaluate_sct(fixed, result.registered_sct)

    assert after.rmse_hu < before.rmse_hu * 0.35
    assert result.translation_mm == pytest.approx(known_shift, abs=0.5)


def test_register_rigid_progress_contract() -> None:
    fixed, moving = _shifted_phantom_pair(
        _make_synthetic_phantom((36, 72, 72)), (2.0, -3.0, 2.5)
    )
    ticks: list[tuple[int, int]] = []
    register_rigid(
        fixed, moving, on_iteration=lambda done, total: ticks.append((done, total))
    )

    done_values = [done for done, _ in ticks]
    totals = {total for _, total in ticks}
    assert len(totals) == 1
    total = totals.pop()
    assert total == 2 * 30 + 2 * 10 + 10  # stage 2 + stage 3 + stage 4 budgets
    assert done_values[0] == 1
    assert done_values[-1] == total
    assert all(a <= b for a, b in pairwise(done_values))
    assert max(done_values) <= total


def test_register_rigid_accepts_typed_config() -> None:
    fixed, moving = _shifted_phantom_pair(
        _make_synthetic_phantom((36, 72, 72)), (1.5, -2.0, 3.0)
    )
    config = RegistrationConfig(max_iterations=5, seed=42)

    configured = register_rigid(fixed, moving, config=config)
    legacy = register_rigid(fixed, moving, max_iterations=5, seed=42)

    assert configured.transform.GetParameters() == pytest.approx(
        legacy.transform.GetParameters(), abs=1e-6
    )
    assert configured.transform.GetFixedParameters() == pytest.approx(
        legacy.transform.GetFixedParameters(), abs=1e-9
    )


def test_register_rigid_progress_skips_contour_budget_without_bone() -> None:
    volume = _make_synthetic_phantom((36, 72, 72))
    volume[volume > 100.0] = 100.0
    fixed, moving = _shifted_phantom_pair(volume, (2.0, -3.0, 2.5))
    ticks: list[tuple[int, int]] = []

    register_rigid(
        fixed,
        moving,
        on_iteration=lambda done, total: ticks.append((done, total)),
    )

    assert ticks
    assert {total for _, total in ticks} == {2 * 10 + 10}


def test_register_rigid_matches_strategy_search_reference() -> None:
    pytest.importorskip("optuna")
    config_path = (
        Path(__file__).resolve().parents[1]
        / "outputs"
        / "strategy_search"
        / "best_strategy_config.json"
    )
    if not config_path.is_file():
        pytest.skip(f"reference config not found: {config_path}")
    rescore = pytest.importorskip("scripts.rescore_strategies")
    search = pytest.importorskip("scripts.search_best_rir_strategy")
    config_from_flat = rescore.config_from_flat
    register_with_strategy = search.register_with_strategy

    config = config_from_flat(json.loads(config_path.read_text())["config"])
    fixed, moving = _shifted_phantom_pair(
        _make_synthetic_phantom((36, 72, 72)), (1.5, -2.0, 3.0)
    )

    ported = register_rigid(fixed, moving)
    reference = register_with_strategy(fixed, moving, config)

    assert ported.transform.GetParameters() == pytest.approx(
        reference.transform.GetParameters(), abs=1e-6
    )
    assert ported.transform.GetFixedParameters() == pytest.approx(
        reference.transform.GetFixedParameters(), abs=1e-9
    )


def test_register_rigid_rejects_all_air_or_bad_params() -> None:
    all_air = _make_ct_image(np.full((12, 16, 16), AIR_HU, dtype=np.float32))
    with pytest.raises(ValueError, match="mask threshold"):
        register_rigid(all_air, all_air)

    phantom = _make_ct_image(_make_synthetic_phantom((16, 24, 24)))
    with pytest.raises(ValueError, match="max_iterations"):
        register_rigid(phantom, phantom, max_iterations=0)


# ---------------------------------------------------------------------------
# Step 4: HU difference & quantitative metrics
# ---------------------------------------------------------------------------


def test_metrics_exact_on_identical_and_constant_bias_volumes() -> None:
    pct_arr = _make_synthetic_phantom((24, 48, 48))
    pct = _make_ct_image(pct_arr)

    hu_diff_zero, identical = evaluate_sct(pct, pct)
    assert float(np.max(np.abs(sitk.GetArrayViewFromImage(hu_diff_zero)))) == 0.0
    assert identical.mae_hu == 0.0
    assert identical.rmse_hu == 0.0
    assert math.isinf(identical.psnr_db)
    assert identical.ssim == pytest.approx(1.0, abs=1e-6)
    assert identical.verdict == "Excellent"
    assert identical.mda_mm == pytest.approx(0.0, abs=1e-4)
    assert identical.dsc == pytest.approx(1.0, abs=1e-6)
    assert identical.soft_tissue_mae_hu == 0.0
    assert identical.bone_mae_hu == 0.0

    # Shift ONLY body voxels by +25 HU while keeping air untouched at -1000 HU.
    shifted_arr = pct_arr.copy()
    shifted_arr[pct_arr > -500.0] += 25.0
    shifted = _make_ct_image(shifted_arr)

    hu_diff, biased = evaluate_sct(pct, shifted)
    # Verify sign convention: HU_difference = sCT - pCT = +25 HU inside body.
    assert float(
        sitk.GetArrayViewFromImage(hu_diff)[pct_arr > -500.0].mean()
    ) == pytest.approx(25.0, abs=1e-4)
    assert biased.mae_hu == pytest.approx(25.0, abs=1e-4)
    assert biased.mean_error_hu == pytest.approx(25.0, abs=1e-4)
    assert biased.std_hu == pytest.approx(0.0, abs=1e-4)
    assert biased.rmse_hu == pytest.approx(25.0, abs=1e-4)


def test_metrics_reject_invalid_inputs() -> None:
    small = _make_ct_image(np.zeros((10, 12, 12), dtype=np.float32))
    large = _make_ct_image(np.zeros((10, 14, 14), dtype=np.float32))

    with pytest.raises(ValueError, match="same voxel dimensions"):
        compute_hu_difference(small, large)

    wrong_spacing = _make_ct_image(
        np.zeros((10, 12, 12), dtype=np.float32),
        spacing_xyz=(2.0, 1.0, 2.5),
    )
    same_shape = _make_ct_image(np.zeros((10, 12, 12), dtype=np.float32))
    with pytest.raises(ValueError, match="same physical grid"):
        compute_hu_difference(same_shape, wrong_spacing)

    with pytest.raises(ValueError, match="hu_bounds"):
        evaluate_sct(small, small, hu_bounds=(100.0, 100.0))

    with pytest.raises(ValueError, match="odd integer"):
        compute_ssim_3d(
            np.zeros((10, 10, 10), dtype=np.float32),
            np.zeros((10, 10, 10), dtype=np.float32),
            np.ones((10, 10, 10), dtype=bool),
            win_size=4,
        )

    with pytest.raises(ValueError, match="identical shapes"):
        compute_ssim_3d(
            np.zeros((10, 10, 10), dtype=np.float32),
            np.zeros((10, 10, 12), dtype=np.float32),
            np.ones((10, 10, 10), dtype=bool),
        )

    all_air = _make_ct_image(np.full((10, 12, 12), AIR_HU, dtype=np.float32))
    with pytest.raises(ValueError, match="Body mask is empty"):
        evaluate_sct(all_air, all_air)


def test_metrics_reject_nan_hu_and_non_boolean_ssim_mask() -> None:
    reference = _make_ct_image(np.full((10, 12, 12), 40.0, dtype=np.float32))
    candidate_array = np.full((10, 12, 12), 40.0, dtype=np.float32)
    candidate_array[5, 6, 6] = np.nan
    candidate = _make_ct_image(candidate_array)

    with pytest.raises(ValueError, match="contains NaN or infinite values"):
        evaluate_sct(reference, candidate)

    with pytest.raises(ValueError, match="must be boolean"):
        compute_ssim_3d(
            np.zeros((10, 10, 10), dtype=np.float32),
            np.zeros((10, 10, 10), dtype=np.float32),
            np.ones((10, 10, 10), dtype=np.uint8),
        )


# ---------------------------------------------------------------------------
# Step 5 & 6: Heatmap visualization & CSV reporting
# ---------------------------------------------------------------------------


def test_visualize_and_csv_summary(tmp_path: Path) -> None:
    pct_arr = _make_synthetic_phantom((24, 48, 48))
    sct_arr = pct_arr.copy()
    sct_arr[8:16, 16:32, 16:32] += 80.0

    pct = _make_ct_image(pct_arr)
    sct = _make_ct_image(sct_arr)
    crop = crop_changed_roi(pct, sct, fixed_margin_mm=2.0, moving_extra_margin_mm=4.0)
    reg = register_rigid(crop.fixed_pct, crop.moving_sct, max_iterations=5)
    hu_diff, metrics = evaluate_sct(crop.fixed_pct, reg.registered_sct)

    heatmap_file = tmp_path / "example_heatmap.png"
    saved = save_difference_heatmap(
        crop.fixed_pct,
        reg.registered_sct,
        hu_diff,
        metrics,
        heatmap_file,
        patient_id=1,
        dpi=80,
    )
    assert saved.is_file()
    assert saved.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    with pytest.raises(ValueError, match="diff_limit_hu"):
        save_difference_heatmap(
            crop.fixed_pct,
            reg.registered_sct,
            hu_diff,
            metrics,
            heatmap_file,
            diff_limit_hu=0.0,
        )

    all_air = _make_ct_image(np.full((8, 12, 12), AIR_HU, dtype=np.float32))
    with pytest.raises(ValueError, match="identical sizes"):
        save_difference_heatmap(crop.fixed_pct, all_air, hu_diff, metrics, heatmap_file)
    with pytest.raises(ValueError, match="Body mask is empty"):
        save_difference_heatmap(all_air, all_air, all_air, metrics, heatmap_file)

    reports = [
        PatientReport(
            patient_id=1,
            roi_volume_fraction=crop.volume_fraction,
            translation_mm=reg.translation_mm,
            rotation_deg=reg.rotation_deg,
            metrics=metrics,
            heatmap_path=heatmap_file,
            elapsed_seconds=1.25,
        ),
        PatientReport(
            patient_id=2,
            roi_volume_fraction=crop.volume_fraction,
            translation_mm=reg.translation_mm,
            rotation_deg=reg.rotation_deg,
            metrics=metrics,
            heatmap_path=heatmap_file,
            elapsed_seconds=1.75,
        ),
    ]
    csv_path = save_csv_summary(reports, tmp_path / "summary.csv")
    with csv_path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["patient_id"] for row in rows] == ["1", "2", "MEAN"]
    assert rows[-1]["elapsed_s"] == "3.00"
    for col in (
        "translation_norm_mm",
        "rotation_max_deg",
        "mda_mm",
        "dsc",
        "lung_mae_hu",
        "soft_tissue_mae_hu",
        "bone_mae_hu",
    ):
        assert col in rows[0]
        assert col in rows[-1]

    print_summary(reports, total_seconds=3.0)

    with pytest.raises(ValueError, match="empty report list"):
        save_csv_summary([], tmp_path / "empty.csv")
    with pytest.raises(ValueError, match="empty report list"):
        compute_cohort_averages([])

    with pytest.raises(ValueError, match="workers"):
        run_cohort([], tmp_path, workers=0)

    # Verify iter_computed routes failures to on_error instead of aborting the loop.
    bad_pair = PatientPair(
        patient_id=99, pct_dir=tmp_path / "missing_p", sct_dir=tmp_path / "missing_s"
    )
    errors: list[tuple[int, BaseException]] = []
    assert (
        list(
            iter_computed(
                [bad_pair],
                workers=1,
                on_error=lambda pair, exc: errors.append((pair.patient_id, exc)),
            )
        )
        == []
    )
    assert len(errors) == 1
    assert errors[0][0] == 99
    assert isinstance(errors[0][1], FileNotFoundError)

    second_bad_pair = PatientPair(
        patient_id=100,
        pct_dir=tmp_path / "missing_p_2",
        sct_dir=tmp_path / "missing_s_2",
    )
    concurrent_errors: list[int] = []
    assert (
        list(
            iter_computed(
                [bad_pair, second_bad_pair],
                workers=2,
                on_error=lambda pair, exc: concurrent_errors.append(pair.patient_id),
            )
        )
        == []
    )
    assert sorted(concurrent_errors) == [99, 100]


def test_cohort_reports_and_volume_export(tmp_path: Path) -> None:
    pct_arr = _make_synthetic_phantom((24, 48, 48))
    sct_arr = pct_arr.copy()
    sct_arr[8:16, 16:32, 16:32] += 80.0
    crop = crop_changed_roi(
        _make_ct_image(pct_arr),
        _make_ct_image(sct_arr),
        fixed_margin_mm=2.0,
        moving_extra_margin_mm=4.0,
    )
    reg = register_rigid(crop.fixed_pct, crop.moving_sct, max_iterations=5)
    hu_diff, metrics = evaluate_sct(crop.fixed_pct, reg.registered_sct)
    heatmap = save_difference_heatmap(
        crop.fixed_pct,
        reg.registered_sct,
        hu_diff,
        metrics,
        tmp_path / "heatmap.png",
        dpi=60,
    )

    reports = []
    for pid in (1, 2):
        computed = ComputedPatient(
            patient_id=pid,
            crop=crop,
            registration=reg,
            hu_diff=hu_diff,
            metrics=metrics,
            compute_seconds=1.0,
        )
        summary = build_case_summary(computed, case_id=str(pid), label=f"P{pid}")
        reports.append(
            PatientReport(
                patient_id=pid,
                roi_volume_fraction=crop.volume_fraction,
                translation_mm=reg.translation_mm,
                rotation_deg=reg.rotation_deg,
                metrics=metrics,
                heatmap_path=heatmap,
                elapsed_seconds=1.0,
                case_summary=summary,
            )
        )

    written = write_cohort_reports(reports, tmp_path / "out")
    assert written["pdf"].read_bytes().startswith(b"%PDF-")
    for key in ("cohort_summary_png", "histograms_png"):
        assert written[key].read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    with written["tissue_csv"].open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [r["patient_id"] for r in rows] == ["1"] * 3 + ["2"] * 3 + ["MEAN"] * 3
    assert [r["tissue"] for r in rows[:3]] == ["lung", "soft_tissue", "bone"]
    # The breakdown MAE must agree with the MAE already reported by Step 4.
    expected = {
        "lung": metrics.lung_mae_hu,
        "soft_tissue": metrics.soft_tissue_mae_hu,
        "bone": metrics.bone_mae_hu,
    }
    for row in rows[:3]:
        if expected[row["tissue"]] is None:
            assert row["mae_hu"] == ""
        else:
            assert float(row["mae_hu"]) == pytest.approx(
                expected[row["tissue"]], abs=0.01
            )

    missing_summary = [replace(reports[0], case_summary={})]
    with pytest.raises(ValueError, match="case summary"):
        write_cohort_reports(missing_summary, tmp_path / "bad")
    with pytest.raises(ValueError, match="empty report list"):
        write_cohort_reports([], tmp_path / "bad")

    body = np.ones(sitk.GetArrayViewFromImage(crop.fixed_pct).shape, dtype=bool)
    vol_dir = tmp_path / "volumes"
    write_case_volumes(
        vol_dir,
        fixed_pct=crop.fixed_pct,
        registered_sct=reg.registered_sct,
        hu_diff=hu_diff,
        body_mask_zyx=body,
    )
    for name in ("reference", "evaluated", "difference", "mask"):
        image = sitk.ReadImage(str(vol_dir / f"{name}.nii.gz"))
        assert image.GetSize() == crop.fixed_pct.GetSize()
        assert image.GetSpacing() == pytest.approx(crop.fixed_pct.GetSpacing())
    assert not (vol_dir / "context.nii.gz").exists()
