# Rigid Registration Method & Parameters

This document describes the 3D rigid image registration (RIR) stage, `pipeline/step3_registration.py::register_rigid`: the 4-stage hybrid method in use and how it was chosen.

---

## Current method: 4-stage hybrid (Optuna strategy search)

Registration is still **rigid** (6 degrees of freedom, `VersorRigid3DTransform`, no deformation), but one transform is now refined in place by four stages instead of one. The method is "Hybrid #34": Optuna study `phase2_winner_polish`, trial #1, a re-run of the Phase 1 trial #34 architecture with a smaller conjugate-gradient step (0.1736 mm instead of 1.0 mm). The search ran `scripts/search_best_rir_strategy.py`. Its primary objective was the ground-truth registration error (TRE) in the changed region of 32 synthetic sCTs with known truth (`asg-3/data_synthetic`); the 5 task patients served as a clinical check. The full configuration is in [`outputs/strategy_search/best_strategy_config.json`](../../outputs/strategy_search/best_strategy_config.json).

### The four stages

All stages use `seed` (default 42) for random metric sampling and physical-unit smoothing sigmas.

| Stage | What it does | Metric and masks | Optimizer | Pyramid (shrink / sigma mm) | Sampling |
|---|---|---|---|---|---|
| 1. Bone-centroid initialisation | Sets the translation to the offset between bone (> 200 HU) centroids, inside the field of view both images share | none (no optimizer) | none | none | all voxels; falls back to zero shift if either image has < 500 bone voxels |
| 2. Bone-surface alignment | Aligns the bone masks via signed Maurer distance maps clamped to ±30 mm | Mean squares, no masks | Gradient descent line search: rate 1.0, 30 iterations, 6 line-search steps, max step 1.0 mm, physical-shift scales | `(2, 1)` / `(1.0, 0.0)` | random, 60,000 / all voxels, clipped to [1 %, 100 %]; skipped if either image has < 1,000 bone voxels |
| 3. Main intensity registration | Mattes mutual information on raw HU | 48 bins; fixed **and** moving masks `HU > -500` (body without lungs) | Conjugate gradient line search: rate 1.2534, 10 iterations per level, 3 line-search steps, max step 0.1736 mm, **Jacobian** scales | `(2, 1)` / `(0.0, 0.0)` | random, 80,000 / masked voxels, clipped to [0.3 %, 25 %] |
| 4. Fine polish | Normalized correlation on raw HU at full resolution | Correlation; same masks as stage 3 | Gradient descent line search: rate 1.0, 10 iterations, 4 line-search steps, max step 0.25 mm, physical-shift scales | `(1)` / `(0.0)` | random, 60,000 / masked voxels, clipped to [0.3 %, 25 %] |

The keyword arguments of `register_rigid` (`mask_threshold_hu`, `target_samples`, `histogram_bins`, `max_iterations`, `line_search_iters`, `max_step_mm`, `shrink_factors`, `smoothing_sigmas`) set **stage 3**; stages 2 and 4 use the fixed values above. `RegistrationResult.iterations` is the sum over stages 2–4, and `final_metric` is the stage 3 Mattes MI value. The progress hook counts iterations of stages 2–4 against a budget of `2·30 + levels·max_iterations + 10` (90 with the defaults) and always ends at 100 %.

### Why this method

Evidence from the 32 ground-truth synthetic cases and the 5 task patients (all files in `outputs/strategy_search/`):

| Measure | Previous single-stage default | **4-stage hybrid** | Better? |
|---|---|---|---|
| Changed-region TRE, ground truth (mm) | 2.217 | **2.176** | yes |
| Excess over the ideal-rigid floor (mm) | 0.181 | **0.139** | yes, −23 % |
| Worst ground-truth case (mm) | 3.20 | **3.07** | yes |
| Unchanged-anatomy error (mm) | 0.290 | **0.271** | yes |
| Worst unchanged-anatomy case (mm) | 0.80 | **0.70** | yes |
| Whole-body error (mm) | 0.643 | **0.618** | yes |
| Known shift A residual (mm / °) | 0.151 / 0.036 | **0.035 / 0.010** | yes |
| Known shift B residual (mm / °) | 0.351 / 0.036 | **0.177 / 0.041** | yes |
| Mean RMSE over 5 patients (HU) | 130.07 | **128.66** | yes |
| Mean MAE over 5 patients (HU) | **49.29** | 52.67 | no (see caveats) |
| Mean SSIM / PSNR | 0.877 / 30.00 dB | 0.873 / 30.10 dB | ≈ |
| Time for 5 patients (s, 4 threads) | **6.3** | 18.2 | ~3× slower |

Phase 2 trial #24 reached a slightly lower changed-region TRE (2.165 mm) but was worse on unchanged anatomy (0.297 mm), whole-body error (0.634 mm) and MAE (55.4 HU). The original Phase 1 #34 (1.0 mm step) scored 2.172 mm TRE but 53.6 HU MAE and was not re-scored on unchanged anatomy; the smaller step mainly improved the HU metrics. In `rescore_unchanged_anatomy.md` the chosen configuration is the row labelled "Phase 1 #34" (it carries the 0.1736 mm step).

Per-patient results with the default settings (reproducible to the printed precision with `seed=42`):

| Patient | RMSE (HU) | MAE (HU) | SSIM | PSNR (dB) | Translation (mm) | Rotation (°) |
|---|---|---|---|---|---|---|
| 1 | 166.51 | 74.62 | 0.805 | 27.61 | (−0.474, 0.115, 0.821) | (0.010, 0.285, 0.109) |
| 2 | 128.49 | 52.76 | 0.861 | 29.86 | (−0.131, 0.080, −0.763) | (0.040, 0.010, −0.001) |
| 3 | 96.83 | 44.51 | 0.871 | 32.32 | (−0.299, −0.177, 1.720) | (−0.281, 0.307, 0.046) |
| 4 | 92.75 | 28.94 | 0.932 | 32.70 | (−0.029, −0.320, −0.179) | (−0.126, 0.043, −0.093) |
| 5 | 158.71 | 62.49 | 0.898 | 28.03 | (0.336, 0.439, −0.420) | (0.244, 0.013, 0.063) |
| **Mean** | **128.66** | **52.67** | **0.873** | **30.10** | | |

Supporting material:
- Phase 1 (which stage combination, metric, optimizer, mask, …): [`charts_phase1/`](../../outputs/strategy_search/charts_phase1/), [`table_phase1_modes.md`](../../outputs/strategy_search/table_phase1_modes.md)
- Phase 2 (hyperparameters of the best architectures): [`charts_phase2/`](../../outputs/strategy_search/charts_phase2/), [`table_phase2_hyperparameters.md`](../../outputs/strategy_search/table_phase2_hyperparameters.md)
- Unchanged-anatomy re-score of the finalists: [`rescore_unchanged_anatomy.md`](../../outputs/strategy_search/rescore_unchanged_anatomy.md)
- Search summary: [`best_strategy_report.md`](../../outputs/strategy_search/best_strategy_report.md)

![Strategy families compared](../../outputs/strategy_search/strategy_family_comparison.png)

### Caveats

- **Runtime is about 3× the old default**: roughly 2–5 s per patient instead of about 1.3 s, and about 18 s instead of 6 s for all 5 patients.
- **Patient 5's MAE rises from 48 to 62 HU although its RMSE improves** (162.8 → 158.7 HU). This is not a misalignment. Patient 5 has 5 mm slices on the same voxel grid, so sampling without any shift is artificially sharp: a 0.5 mm shift alone raises its MAE from 41 to 64 HU. On ground truth the new method aligns unchanged anatomy better. Its verdict therefore drops from "Good" to "Moderate" (the MAE limit for "Good" is 55 HU). See [`patient5_difference.png`](../../outputs/strategy_search/patient5_difference.png).
- **The stage 3 mask moved from −950 to −500 HU**, so lungs are now excluded from the mutual-information stage. In the earlier single-stage design, lung structure helped find the coarse alignment; in the 4-stage hybrid, the bone stages provide the coarse alignment, and the search found that dropping the lungs improves the result.
- Patient 2's RMSE regresses slightly (125.66 → 128.49 HU) while its MAE improves (55.6 → 52.8 HU); patient 4's MAE rises a little (27.97 → 28.94 HU) while its RMSE improves (93.50 → 92.75 HU). These changes are within the noise of the HU metrics.

---

## Reference: What the Output Quality Metrics Mean

All accuracy metrics are computed strictly inside the patient body mask (`HU > -500`, excluding empty background air) over the cropped ROI:

- **Body RMSE (Root Mean Squared Error, HU):** Square root of the mean squared voxel difference `(sCT − pCT)²`. Strongly penalizes large localized geometric or tissue errors (such as misaligned bone or organ boundaries); lower is better (`0 HU` = exact match).
- **MAE (Mean Absolute Error, HU):** Average `|sCT − pCT|` across body voxels. Reflects typical voxel-level HU fidelity relevant to radiation dose calculation; lower is better.
- **PSNR (Peak Signal-to-Noise Ratio, dB):** Logarithmic signal-to-error ratio over the standard `4000 HU` clinical CT dynamic range (`[-1000, +3000] HU`): $\text{PSNR} = 20 \log_{10}(4000 / \text{RMSE})$. Higher is better.
- **3D SSIM (Structural Similarity Index):** Measures local 3D luminance, contrast, and structural correlation across `7 × 7 × 7` voxel windows (Wang et al., 2004). Ranges up to `1.0` (identical structure); higher is better.
- **Synthetic Shift Residual (mm):** Euclidean error between the recovered translation and a known artificial 3D misalignment (`+3.5, -2.5, +5.0 mm` + `1.5°` rotation) applied to a real CT volume — verifies generalization to genuinely shifted unseen scans.

---

## Reproducing the Strategy Search

To re-run the strategy search behind the current method (long; see `scripts/run_strategy_search.pbs` for the cluster job):

```powershell
uv run python -m scripts.search_best_rir_strategy --help
```
