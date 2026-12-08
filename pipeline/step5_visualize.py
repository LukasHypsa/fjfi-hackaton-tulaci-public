"""Step 5 of 5 - Qualitative HU difference heatmap visualization.

Previous step: ``pipeline.step4_metrics`` | Full runner: ``pipeline.run``

Generates a clean 2x3 diagnostic figure showing:
- Top row: Reference pCT, Registered sCT, and Axial HU Difference Heatmap (sCT - pCT)
- Bottom row: Axial RGB Overlay (Green=pCT, Magenta=sCT), Body HU Error Histogram
  with metrics summary, and Coronal HU Difference Heatmap (true physical aspect ratio).

Run standalone to generate an example heatmap for one patient:
    uv run python -m pipeline.step5_visualize --patient 1
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import SimpleITK as sitk
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from pipeline.constants import validate_matching_grid
from pipeline.step1_io import build_patient_arg_parser, find_patient, load_patient_pair
from pipeline.step2_cropping import crop_changed_roi
from pipeline.step3_registration import register_rigid
from pipeline.step4_metrics import (
    BODY_THRESHOLD_HU,
    ValidationMetrics,
    build_body_mask,
    evaluate_sct,
)

_FIGURE_SIZE_INCHES: tuple[float, float] = (15.5, 9.2)
_HISTOGRAM_BINS: int = 80
_HISTOGRAM_COLOR: str = "#2b6cb0"
_BIAS_LINE_COLOR: str = "#c53030"
_CALLOUT_EDGE_COLOR: str = "#cbd5e0"
# Lossless zlib level 1 cuts PNG save time ~3x vs Pillow's default level 6.
_PNG_COMPRESS_LEVEL: int = 1


def _select_peak_slices(
    diff_zyx: np.ndarray,
    body_mask: np.ndarray,
) -> tuple[int, int]:
    """Return ``(axial_z, coronal_y)`` with the highest total body-masked HU error."""
    # Total error (not per-voxel mean) avoids thin edge slices with few body voxels.
    abs_diff = np.abs(diff_zyx) * body_mask
    z_energy = abs_diff.sum(axis=(1, 2), dtype=np.float64)
    y_energy = abs_diff.sum(axis=(0, 2), dtype=np.float64)

    best_z = int(np.argmax(z_energy)) if z_energy.max() > 0 else diff_zyx.shape[0] // 2
    best_y = int(np.argmax(y_energy)) if y_energy.max() > 0 else diff_zyx.shape[1] // 2
    return best_z, best_y


def _build_rgb_overlay(
    pct_slice: np.ndarray,
    sct_slice: np.ndarray,
    ct_window: tuple[float, float],
) -> np.ndarray:
    """Create a Green (pCT) vs. Magenta (sCT) overlay; aligned anatomy looks gray."""
    window_min, window_max = ct_window
    scale = 1.0 / (window_max - window_min)
    pct_norm = np.clip((pct_slice - window_min) * scale, 0.0, 1.0)
    sct_norm = np.clip((sct_slice - window_min) * scale, 0.0, 1.0)
    return np.stack((sct_norm, pct_norm, sct_norm), axis=-1)


def _plot_image_panels(
    figure: Figure,
    axes: np.ndarray,
    pct_zyx: np.ndarray,
    sct_zyx: np.ndarray,
    diff_zyx: np.ndarray,
    *,
    axial_z: int,
    coronal_y: int,
    coronal_aspect: float,
    ct_window: tuple[float, float],
    diff_limit_hu: float,
) -> None:
    """Render the axial/coronal CT, overlay, and diverging HU difference panels."""
    window_min, window_max = ct_window

    axes[0, 0].imshow(pct_zyx[axial_z], cmap="gray", vmin=window_min, vmax=window_max)
    axes[0, 0].set_title(f"pCT Reference (axial z={axial_z})")

    axes[0, 1].imshow(sct_zyx[axial_z], cmap="gray", vmin=window_min, vmax=window_max)
    axes[0, 1].set_title(f"Registered sCT (axial z={axial_z})")

    diff_artist = axes[0, 2].imshow(
        diff_zyx[axial_z],
        cmap="RdBu_r",
        vmin=-diff_limit_hu,
        vmax=diff_limit_hu,
    )
    axes[0, 2].set_title("HU Difference Heatmap (sCT - pCT)")

    axes[1, 0].imshow(_build_rgb_overlay(pct_zyx[axial_z], sct_zyx[axial_z], ct_window))
    axes[1, 0].set_title("Overlay (Green = pCT, Magenta = sCT)")

    axes[1, 2].imshow(
        diff_zyx[:, coronal_y, :],
        cmap="RdBu_r",
        vmin=-diff_limit_hu,
        vmax=diff_limit_hu,
        origin="lower",
        aspect=coronal_aspect,
    )
    axes[1, 2].axhline(
        axial_z,
        color="gold",
        linestyle="--",
        linewidth=1.2,
        label=f"axial z={axial_z}",
    )
    axes[1, 2].set_title(f"Coronal HU Difference (y={coronal_y})")
    axes[1, 2].legend(loc="upper right", fontsize=8, framealpha=0.85)

    for axis in (axes[0, 0], axes[0, 1], axes[0, 2], axes[1, 0], axes[1, 2]):
        axis.set_xticks([])
        axis.set_yticks([])

    figure.colorbar(
        diff_artist,
        ax=axes[:, 2],
        shrink=0.88,
        pad=0.03,
        label="HU Difference: sCT - pCT (HU)",
    )


def _plot_error_histogram(
    axis: Axes,
    body_errors: np.ndarray,
    metrics: ValidationMetrics,
    *,
    diff_limit_hu: float,
) -> None:
    """Render the body HU error distribution with bias marker and metrics callout."""
    # Pre-binning with np.histogram + stairs draws 1 polygon instead of 80 patches
    # and avoids Matplotlib copying multi-million-voxel arrays.
    counts, bin_edges = np.histogram(
        body_errors,
        bins=_HISTOGRAM_BINS,
        range=(-diff_limit_hu, diff_limit_hu),
        density=True,
    )
    axis.stairs(counts, bin_edges, fill=True, color=_HISTOGRAM_COLOR, alpha=0.85)
    axis.axvline(0.0, color="black", linestyle="--", linewidth=1.0, label="0 HU")
    axis.axvline(
        metrics.mean_error_hu,
        color=_BIAS_LINE_COLOR,
        linestyle="-",
        linewidth=1.4,
        label=f"Bias = {metrics.mean_error_hu:+.1f} HU",
    )
    axis.set_xlim(-diff_limit_hu, diff_limit_hu)
    axis.set_xlabel("HU Difference: sCT - pCT (HU)")
    axis.set_ylabel("Density")
    axis.set_title("Body HU Error Distribution")
    axis.grid(axis="y", alpha=0.25)
    axis.legend(loc="upper right", fontsize=8)

    summary_text = (
        f"MAE:   {metrics.mae_hu:6.1f} HU\n"
        f"Bias:  {metrics.mean_error_hu:+6.1f} HU\n"
        f"Std:   {metrics.std_hu:6.1f} HU\n"
        f"RMSE:  {metrics.rmse_hu:6.1f} HU\n"
        f"P95:   {metrics.p95_abs_hu:6.0f} HU\n"
        f"PSNR:  {metrics.psnr_db:6.2f} dB\n"
        f"SSIM:  {metrics.ssim:6.4f}"
    )
    axis.text(
        0.03,
        0.96,
        summary_text,
        transform=axis.transAxes,
        va="top",
        ha="left",
        family="monospace",
        fontsize=8.5,
        bbox={
            "boxstyle": "round,pad=0.4",
            "facecolor": "white",
            "alpha": 0.9,
            "edgecolor": _CALLOUT_EDGE_COLOR,
        },
    )


def save_difference_heatmap(
    fixed_pct: sitk.Image,
    registered_sct: sitk.Image,
    hu_diff: sitk.Image,
    metrics: ValidationMetrics,
    output_path: Path,
    *,
    patient_id: int | None = None,
    ct_window: tuple[float, float] = (-200.0, 300.0),
    diff_limit_hu: float = 300.0,
    dpi: int = 120,
) -> Path:
    """Render and save a 2x3 qualitative HU difference heatmap PNG.

    Uses Matplotlib's object-oriented ``Figure`` + ``FigureCanvasAgg`` directly so
    it never mutates global ``pyplot`` backend state and runs safely headlessly.

    Args:
        fixed_pct: Cropped reference pCT image.
        registered_sct: Registered sCT on ``fixed_pct``'s grid.
        hu_diff: Precomputed ``registered_sCT - pCT`` volume.
        metrics: Quantitative metrics displayed in the header and summary callout.
        output_path: Destination PNG path (parent directories created automatically).
        patient_id: Optional patient ID shown in the figure title.
        ct_window: ``(min_hu, max_hu)`` soft-tissue display window for CT slices.
        diff_limit_hu: Symmetric colorbar limit ``[-limit, +limit]`` centered on 0 HU.
        dpi: Output resolution in dots per inch.

    Returns:
        The written *output_path*.

    Raises:
        ValueError: If display window, *diff_limit_hu*, or *dpi* is invalid.
    """
    if ct_window[1] <= ct_window[0]:
        raise ValueError(f"ct_window must satisfy max > min, got {ct_window}")
    if diff_limit_hu <= 0.0:
        raise ValueError(f"diff_limit_hu must be > 0, got {diff_limit_hu}")
    if dpi <= 0:
        raise ValueError(f"dpi must be > 0, got {dpi}")
    if not (fixed_pct.GetSize() == registered_sct.GetSize() == hu_diff.GetSize()):
        raise ValueError(
            "fixed_pct, registered_sct, and hu_diff must have identical sizes: "
            f"{fixed_pct.GetSize()}, {registered_sct.GetSize()}, {hu_diff.GetSize()}"
        )
    validate_matching_grid(
        fixed_pct,
        registered_sct,
        reference_label="fixed_pct",
        candidate_label="registered_sct",
    )
    validate_matching_grid(
        fixed_pct,
        hu_diff,
        reference_label="fixed_pct",
        candidate_label="hu_diff",
    )

    pct_zyx = sitk.GetArrayViewFromImage(fixed_pct)
    sct_zyx = sitk.GetArrayViewFromImage(registered_sct)
    diff_zyx = sitk.GetArrayViewFromImage(hu_diff)
    body_mask = build_body_mask(pct_zyx, sct_zyx, body_threshold_hu=BODY_THRESHOLD_HU)
    if not body_mask.any():
        raise ValueError("Body mask is empty; cannot render HU error histogram.")

    axial_z, coronal_y = _select_peak_slices(diff_zyx, body_mask)
    spacing_x, _, spacing_z = fixed_pct.GetSpacing()
    coronal_aspect = spacing_z / spacing_x

    figure = Figure(figsize=_FIGURE_SIZE_INCHES, constrained_layout=True)
    FigureCanvasAgg(figure)
    axes = figure.subplots(2, 3)

    title_prefix = f"Patient {patient_id} — " if patient_id is not None else ""
    figure.suptitle(
        f"{title_prefix}Synthetic CT Validation After Rigid Registration  |  "
        f"MAE = {metrics.mae_hu:.1f} HU  |  PSNR = {metrics.psnr_db:.2f} dB  |  "
        f"SSIM = {metrics.ssim:.4f}  ({metrics.verdict})",
        fontsize=13,
        fontweight="bold",
    )

    _plot_image_panels(
        figure,
        axes,
        pct_zyx,
        sct_zyx,
        diff_zyx,
        axial_z=axial_z,
        coronal_y=coronal_y,
        coronal_aspect=coronal_aspect,
        ct_window=ct_window,
        diff_limit_hu=diff_limit_hu,
    )
    _plot_error_histogram(
        axes[1, 1],
        diff_zyx[body_mask],
        metrics,
        diff_limit_hu=diff_limit_hu,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        figure.savefig(
            output_path, dpi=dpi, pil_kwargs={"compress_level": _PNG_COMPRESS_LEVEL}
        )
    finally:
        figure.clear()
    return output_path


def _main() -> None:
    parser = build_patient_arg_parser("Test Step 5: generate HU difference heatmap.")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    pair = find_patient(args.patient, args.data_root)
    pct, sct = load_patient_pair(pair)
    crop = crop_changed_roi(pct, sct)
    registration = register_rigid(crop.fixed_pct, crop.moving_sct)
    hu_diff, metrics = evaluate_sct(crop.fixed_pct, registration.registered_sct)

    output_path = (
        args.output or Path("outputs") / f"patient_{pair.patient_id}_heatmap.png"
    )
    saved_path = save_difference_heatmap(
        crop.fixed_pct,
        registration.registered_sct,
        hu_diff,
        metrics,
        output_path,
        patient_id=pair.patient_id,
    )
    print(f"Saved heatmap to {saved_path}")


if __name__ == "__main__":
    _main()
