# Best rigid image registration strategy (Optuna search)

Trials finished: 174 (149 complete, 20 pruned early, 5 failed). Primary objective: mean ground-truth registration error (TRE, mm) over the synthetic cases with known truth (`asg-3/data_synthetic`), measured in each case's changed region; tie-breaker and clinical check: mean body RMSE over the 5 task patients (body mask HU > -500). Gate: mean known-shift residual <= 0.6 mm and <= 0.3 degrees. 'Excess' TRE is TRE minus the floor that even the ideal rigid fit leaves (the organ warp itself).

## Winner

Phase 2 trial #24 (Hybrid: center + contour + intensity): ground-truth TRE **2.165 mm** (excess over ideal rigid 0.128 mm, rigid-offset error 0.299 mm); **129.53 HU** mean body RMSE (-0.54 HU vs. the 130.07 HU champion), MAE 55.36 HU, PSNR 30.07 dB, SSIM 0.8683, registration 28.1 s for 5 patients. Per-patient regression vs. champion: patients 1,2,5.

Strategy: center: bone center of mass; contour: bone surface distance map; intensity: Mattes mutual information + Limited-memory BFGS (bounded); then fine normalized cross-correlation

```python
WINNING_STRATEGY = {
    "center_mode": "bone_moments",
    "contour_mode": "contour_bone_distance",
    "intensity_mode": "intensity",
    "fine_refine_mode": "fine_correlation",
    "metric": "mattes_mi",
    "histogram_bins": 52,
    "joint_pdf_smoothing_var": 1.5,
    "ncc_radius": 2,
    "hu_preprocess": "raw",
    "optimizer": "lbfgsb",
    "learning_rate": 1.0,
    "max_step_mm": 0.5,
    "line_search_iters": 4,
    "max_iterations": 56,
    "min_step": 0.001,
    "relaxation_factor": 0.5,
    "gradient_tolerance": 2.8022984007800254e-06,
    "step_length": 0.5,
    "initial_radius": 1.0,
    "growth_factor": 1.05,
    "shrink_factor": 0.95,
    "shrink_factors": [
        2,
        1
    ],
    "smoothing_sigmas": [
        2.25,
        0.0
    ],
    "mask_threshold_hu": -350.0,
    "use_moving_mask": true,
    "sampling_strategy": "RANDOM",
    "target_samples": 115000,
    "reg_interpolator": "linear",
    "scales_mode": "jacobian"
}
```

## Strategy families (best trial each, sorted by accuracy)

| Strategy family | Passes gate | GT TRE (mm) | GT excess (mm) | GT rigid offset error (mm) | RMSE (HU) | MAE (HU) | Bias (HU) | PSNR (dB) | SSIM | Known shift (mm) | Known rotation (deg) | Time, 5 patients (s) | Trials |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Hybrid: center + contour + intensity | yes | 2.16 | 0.1281 | 0.2991 | 129.53 | 55.36 | -3.93 | 30.07 | 0.8683 | 0.0826 | 0.0476 | 28.12 | 103 |
| Hybrid: contour + intensity | yes | 2.17 | 0.1355 | 0.3523 | 131.18 | 57.22 | -4.92 | 29.89 | 0.8591 | 0.0988 | 0.0236 | 19.94 | 29 |
| Hybrid: center + intensity | yes | 2.17 | 0.1356 | 0.3527 | 131.16 | 57.22 | -4.92 | 29.89 | 0.8591 | 0.0991 | 0.0237 | 14.33 | 10 |
| Hybrid: two-stage intensity (coarse to fine) | yes | 2.18 | 0.1392 | 0.3143 | 129.57 | 53.19 | -3.97 | 30.01 | 0.8736 | 0.1127 | 0.0251 | 11.12 | 4 |
| Intensity: Normalized cross-correlation | yes | 2.19 | 0.1530 | 0.3604 | 131.19 | 57.93 | -3.93 | 29.89 | 0.8577 | 0.0379 | 0.0172 | 5.62 | 1 |
| Intensity: Mean squares | yes | 2.19 | 0.1545 | 0.3544 | 130.17 | 57.03 | -3.48 | 29.98 | 0.8607 | 0.0240 | 0.0136 | 4.99 | 1 |
| Intensity: Local neighborhood correlation (ANTs) | yes | 2.21 | 0.1702 | 0.2224 | 132.52 | 46.75 | -2.38 | 29.85 | 0.8819 | 0.3920 | 0.1588 | 38.21 | 1 |
| Intensity: Mattes mutual information | yes | 2.22 | 0.1805 | 0.2871 | 130.07 | 49.29 | -3.22 | 30.00 | 0.8774 | 0.2514 | 0.0374 | 5.38 | 1 |
| Hybrid: center + contour | yes | 2.47 | 0.4355 | 0.7620 | 133.43 | 56.35 | -3.22 | 29.75 | 0.8542 | 0.2189 | 0.0798 | 8.03 | 13 |
| Contour: body outline | yes | 2.48 | 0.4398 | 0.7675 | 133.62 | 56.52 | -3.22 | 29.74 | 0.8538 | 0.2187 | 0.0803 | 6.64 | 2 |
| Intensity: Joint-histogram mutual information | no | 2.33 | 0.2938 | 0.6550 | 134.13 | 48.87 | -1.22 | 29.72 | 0.8739 | 62.07 | 17.02 | 6.12 | 1 |
| Center of image: center of mass | no | 2.50 | 0.4602 | 0.7219 | 139.48 | 52.17 | -2.46 | 29.44 | 0.8644 | 5.80 | 1.93 | 0.5067 | 3 |
| Center of image: geometric center | no | 2.64 | 0.6010 | 0.8126 | 136.69 | 45.51 | -1.06 | 29.56 | 0.8768 | 6.36 | 1.93 | 0.4881 | 1 |
| Unregistered (no alignment) | no | 2.66 | 0.6280 | 0.8619 | 135.80 | 43.67 | -0.9527 | 29.63 | 0.8804 | 6.83 | 1.93 | 0.0006 | 2 |
| Contour: bone surface | no | 2.72 | 0.6860 | 1.45 | 135.94 | 57.94 | -2.76 | 29.68 | 0.8614 | 0.7797 | 0.1704 | 6.39 | 2 |

## Per-patient breakdown (winner vs. champion)

| Patient | Champion RMSE | Winner RMSE | Champion MAE | Winner MAE | Champion PSNR | Winner PSNR | Champion SSIM | Winner SSIM |
|---|---|---|---|---|---|---|---|---|
| Patient 1 | 167.11 | 168.59 | 74.13 | 76.55 | 27.58 | 27.50 | 0.8057 | 0.8051 |
| Patient 2 | 125.66 | 126.85 | 55.62 | 53.97 | 30.06 | 29.98 | 0.8548 | 0.8604 |
| Patient 3 | 101.32 | 96.17 | 40.67 | 45.50 | 31.93 | 32.38 | 0.8780 | 0.8678 |
| Patient 4 | 93.50 | 92.76 | 27.97 | 28.67 | 32.63 | 32.69 | 0.9338 | 0.9328 |
| Patient 5 | 162.75 | 163.27 | 48.05 | 72.09 | 27.81 | 27.78 | 0.9149 | 0.8754 |

## Synthetic 6-DOF recovery (winner)

| Case | Applied | Residual translation (mm) | Residual rotation (deg) |
|---|---|---|---|
| A (Patient 3) | shift (3.5, -2.5, 5.0) mm, rotation (0.0, 0.0, 1.5) deg | 0.0552 | 0.0138 |
| B (Patient 4) | shift (-4.0, 3.0, -5.0) mm, rotation (1.5, -1.5, -1.0) deg | 0.1099 | 0.0815 |

## Observed failure modes (intensity trials)

| Metric + optimizer | Failure | Trials |
|---|---|---|
| Mattes mutual information + Line-search conjugate gradient | error: ITK ERROR: MattesMutualInformationImageToImageMetricv4 | 3 |
| Joint-histogram mutual information + Line-search gradient descent | failed synthetic gate | 2 |
| Mattes mutual information + Line-search gradient descent | error: ITK ERROR: MattesMutualInformationImageToImageMetricv4 | 2 |
| Local neighborhood correlation (ANTs) + Line-search gradient descent | error: trial wall-clock budget exceeded | 2 |
| Local neighborhood correlation (ANTs) + One-plus-one evolutionary | error: trial wall-clock budget exceeded | 2 |
| Mattes mutual information + Regular-step gradient descent | Patient 4 | 2 |
| Normalized cross-correlation + One-plus-one evolutionary | failed synthetic gate | 1 |
| Mattes mutual information + Line-search conjugate gradient | Patient 4 | 1 |
| Local neighborhood correlation (ANTs) + Line-search conjugate gradient | error: trial wall-clock budget exceeded | 1 |
| Local neighborhood correlation (ANTs) + Limited-memory BFGS (bounded) | error: trial wall-clock budget exceeded | 1 |
| Mattes mutual information + Line-search gradient descent | Patient 4 | 1 |
| Joint-histogram mutual information + Line-search conjugate gradient | failed synthetic gate | 1 |
| Mattes mutual information + Powell | error: trial wall-clock budget exceeded | 1 |
| Joint-histogram mutual information + Line-search gradient descent | synthetic A diverged | 1 |

Figures: `strategy_family_comparison.png`, `accuracy_vs_runtime_landscape.png`, `per_patient_comparison.png`. Full log: `trials.csv`.
