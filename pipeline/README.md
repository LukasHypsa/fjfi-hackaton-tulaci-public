# `pipeline/` — Synthetic CT Validation Pipeline

End-to-end SimpleITK + NumPy pipeline for validating synthetic CT (sCT) volumes against reference planning CTs (pCT). Each stage is self-contained and can be run standalone for debugging or together via the orchestrator.

## Quick Start

```bash
uv run validate-sct                 # run all discovered patients, write every output
uv run validate-sct --patient 1     # run a single patient
uv run validate-sct --no-report     # skip PDF, cohort charts and tissue CSV
uv run validate-sct --save-volumes  # also write NIfTI volumes per patient
uv run python -m pipeline.step3_registration --patient 1  # run one stage standalone
```

## Module Breakdown

### Core Stages (Steps 1–5)

- **`step1_io.py` — DICOM Discovery & Volume Loading**
  Discovers patient pCT/sCT folder pairs, decodes DICOM slices (`.dcm`, `.dicom`, `.ima`, or extensionless) in parallel, validates per-slice geometry (2D size, spacing, orientation, pixel type, in-plane origin, positive Z spacing), sorts slices along the physical slice normal, and stacks them into `float32` 3D SimpleITK volumes. Also provides the shared `resample_to_reference` helper.

- **`step2_cropping.py` — Automatic Changed-ROI Detection & Cropping**
  Finds the non-air sCT footprint (`> -990 HU`), computes `|sCT - pCT| > 50 HU`, and uses 1D axis projections (longest active Z run + active X/Y spans) to isolate the primary changed anatomical region. Crops `fixed_pct` with a 10 mm margin and `moving_sct` with an extra 25 mm margin (total 35 mm, clamped to valid FOV) so rigid shifts never pull boundary slices into padded air.

- **`step3_registration.py` — 4-Stage 6-DOF Rigid Registration**
  Aligns `moving_sct` onto `fixed_pct` using a centered 6-DOF rigid transform (`VersorRigid3DTransform`):

  1. **Bone centroid initialization** (coarse translation if enough bone voxels exist).
  2. **Bone-surface alignment** (Gradient Descent Line Search / Mean Squares on clamped signed bone distance maps).
  3. **Multi-resolution Mattes Mutual Information** (body-masked `> -500 HU`, 48 bins, conjugate-gradient line search with Jacobian scales).
  4. **Fine correlation polish** (sub-millimeter refinement).
     Resamples the registered sCT onto `fixed_pct`'s exact physical grid using linear interpolation.

- **`step4_metrics.py` — HU Difference Map & Quantitative Metrics**
  Computes `HU_difference = registered_sCT - pCT` and validates matching grids and finite values. Evaluates:

  - **Headline dosimetric metrics** inside the `-500 HU` union body mask: MAE, Bias (mean error), Std, RMSE, P95 |HU|, PSNR, and vectorized `float32` 3D SSIM over `[-1000, 3000] HU`, plus a quality `verdict`.
  - **Per-tissue MAEs** (Lung `< -100 HU`, Soft tissue `-100..150 HU`, Bone `>= 150 HU`) inside the wider `-950 HU` union mask so lung parenchyma is retained.
  - **AAPM TG-132 bone alignment** (`compute_bone_alignment`): volumetric Dice (`DSC`) and mean surface distance (`MDA`, mm) on bone (`> 150 HU`).

- **`step5_visualize.py` — Diagnostic 2×3 Heatmap PNG**
  Renders a headless Matplotlib figure (`Figure` + `FigureCanvasAgg`, no global `pyplot` state) at the peak-error axial and coronal slices: reference pCT, registered sCT, axial HU difference heatmap (`RdBu_r`), Green/Magenta alignment overlay, body HU error histogram with metrics callout, and coronal HU difference with true physical aspect ratio.

### Orchestration & Support Modules

- **`run.py` — Pipeline Orchestrator & CLI**
  Connects Steps 1–5 for single patients or cohorts (`compute_patient`, `iter_computed`, `run_cohort`, `main`). Runs GIL-releasing Steps 1–4 concurrently on worker threads while keeping Step 5 (Matplotlib) on the main thread, emits stage/iteration progress callbacks for the viewer, and records per-stage timings.

- **`reporting.py` — Cohort Summary, CSV, Report Files & Terminal Tables**
  Computes `CohortAverages` across patients, writes `outputs/metrics_summary.csv` (with a trailing `MEAN` row), and prints formatted HU-similarity and registration-accuracy tables to the terminal. `write_cohort_reports` also writes `tissue_breakdown.csv`, `cohort_summary.png`, `hu_error_histograms.png` and `sct_validation_summary.pdf`.

- **`case_summary.py` — Per-Case Summary Dicts**
  Builds the JSON-friendly per-patient summary shared by the CLI reports and the viewer's `meta.json`: rounded metrics, verdict level, body HU-error histogram, and the `-950 HU` lung-preserving tissue breakdown (MAE, bias, Std, P95, volume share per band).

- **`pdf_report.py` — Multi-Page PDF Report & Cohort Charts**
  Uses Matplotlib `PdfPages` to build a landscape A4 report: page 1 (also saved as `cohort_summary.png`) has the HU similarity table, AAPM TG-132 bone alignment table (MDA/DSC), and MAE/SSIM/tissue bar charts; each later page embeds one patient's 2×3 heatmap with a registration/tissue footer. Also draws the per-patient HU-error histogram grid. Used by both the CLI and the viewer's **Export PDF**.

- **`volume_export.py` — NIfTI Volume Export**
  Writes compressed `int16` NIfTI volumes (`reference`, `evaluated`, `difference`, `mask`, optional downsampled `context`); used by `--save-volumes` and the viewer cache.

- **`constants.py` — Shared Thresholds & Grid Validation**
  Centralizes HU cutoffs (`BODY_THRESHOLD_HU`, `TISSUE_MASK_THRESHOLD_HU`, `LUNG_MAX_HU`, `SOFT_TISSUE_MAX_HU`, `HU_CLIP_BOUNDS`), DICOM grid tolerances, and reusable guards (`same_physical_grid`, `validate_matching_grid`, `validate_finite_arrays`).

- **`concurrency.py` — Worker & ITK Thread Sizing**
  Resolves concurrent patient worker count (capped to bound peak RAM) and splits SimpleITK threads cleanly across active workers.
