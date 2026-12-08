# `outputs/` — Validation Results & Registration Evidence

Generated outputs from running the sCT validation pipeline (`uv run validate-sct`), plus the Optuna strategy-search evidence backing the final 4-stage rigid registration method.

## Pipeline Results (Root)

- **`metrics_summary.csv`** — Per-patient and cohort `MEAN` validation table (ROI %, rigid translation/rotation, AAPM TG-132 bone `MDA`/`DSC`, body-masked HU errors, PSNR, 3D SSIM, per-tissue MAE for lung/soft tissue/bone, verdict, and runtime).
- **`patient_1_heatmap.png` … `patient_5_heatmap.png`** — 2×3 diagnostic figures for each patient showing axial reference pCT, registered sCT, axial HU difference heatmap (`sCT - pCT`), Green/Magenta alignment overlay, body HU error histogram with metrics summary, and coronal HU difference heatmap.
- **`tissue_breakdown.csv`** — Per-patient lung / soft tissue / bone HU errors (voxel count, volume share, MAE, bias, Std, P95) with per-tissue `MEAN` rows.
- **`cohort_summary.png`** — Cohort overview: HU similarity and registration accuracy tables plus MAE, SSIM and tissue MAE comparison charts.
- **`hu_error_histograms.png`** — Body-masked HU difference histogram for each patient.
- **`sct_validation_summary.pdf`** — Multi-page report: cohort overview page plus one page per patient with its diagnostic heatmap.
- **`volumes/`** — Only with `uv run validate-sct --save-volumes`: per-patient NIfTI volumes (cropped pCT, registered sCT, HU difference, body mask).

## `strategy_search/` — Optuna Registration Strategy Search

Evidence from the 32 ground-truth synthetic cases and 5 task patients used to select the final 4-stage Hybrid #34 rigid registration method (see [`docs/methodology/registration_parameters.md`](../docs/methodology/registration_parameters.md)):

- **`best_strategy_config.json`** — Exact hyperparameter configuration of the winning 4-stage Hybrid #34 method.
- **`best_strategy_report.md`** — Written summary of the strategy search findings and winning configuration.
- **`strategy_family_comparison.png`** & **`strategy_family_summary.csv`** — Comparison of all evaluated registration strategy families.
- **`rescore_unchanged_anatomy.md`** & **`rescore_unchanged_anatomy.csv`** — Finalist re-evaluation on unchanged-anatomy alignment accuracy.
- **`patient5_difference.png`** — Diagnostic comparison explaining Patient 5's MAE vs. RMSE behavior on 5 mm slices.
- **`accuracy_vs_runtime_landscape.png`** & **`per_patient_comparison.png`** — Overview plots of accuracy vs. runtime trade-offs and per-patient results.
- **`table_phase1_modes.md`**, **`table_phase1_modes.csv`**, & **`charts_phase1/`** — Phase 1 architecture/component comparisons (strategy family, initialization, contour stage, similarity metric, optimizer, pyramid, mask, sampling, histogram bins, HU preprocessing, interpolator, parameter scaling, final polish).
- **`table_phase2_hyperparameters.md`**, **`table_phase2_hyperparameters.csv`**, & **`charts_phase2/`** — Phase 2 hyperparameter tuning tables and charts for the top architectures.
- **`trials.csv`** — Raw Optuna trial log used to regenerate the Phase 1 and Phase 2 charts.

## Local Cache (Gitignored)

- **`sct_viewer_cache/`** — Local disk cache created automatically by the interactive web viewer (`uv run python -m viewer`) to store compressed NIfTI volumes, `meta.json`, and cached heatmap PNGs for fast reloads. Safe to delete anytime; regenerated automatically on the next run.
