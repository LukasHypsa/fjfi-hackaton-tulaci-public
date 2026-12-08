# 5-Step Validation Pipeline Architecture (`pipeline/`)

The core validation engine lives in `pipeline/` and is structured as five standalone stage modules (`step1_io.py` … `step5_visualize.py`), plus shared helpers (`constants.py`, `concurrency.py`, `reporting.py`) orchestrated by `pipeline/run.py`. Three report modules are shared with the viewer so the CLI and the exe produce the same numbers and files: `case_summary.py` (per-patient metrics, histogram, tissue breakdown), `pdf_report.py` (PDF report and cohort charts) and `volume_export.py` (NIfTI export).

## Stage-by-Stage Overview

1. **DICOM discovery & parallel loading (`pipeline/step1_io.py`)**
   - Discovers matching `(pCT_<id>, sCT_<id>)` folder pairs and filters out hidden / macOS `._*` sidecar files up front.
   - Decodes DICOM slices concurrently across worker threads using thread-local SimpleITK `GDCMImageIO` readers directly into `float32` Hounsfield Units (HU).
   - Projects each slice's physical origin onto the slice normal to sort slices (supporting oblique scans), computes median Z-spacing, and stacks them into 3D SimpleITK volumes.

2. **Automatic ROI detection & cropping (`pipeline/step2_cropping.py`)**
   - Finds the non-air sCT footprint (`HU > -990`) to ignore `-1000 HU` padding borders.
   - Detects the primary contiguous changed region (`|sCT - pCT| > 50 HU`) using fast 1D axis projections over zero-copy NumPy views (taking the longest active Z run so isolated noise slices do not widen the crop).
   - Crops `fixed_pct` via `sitk.RegionOfInterest` with a `10 mm` context margin, and crops `moving_sct` with an extra `25 mm` margin (when on the same voxel grid; otherwise keeps `moving_sct` uncropped) so rigid shifts never pull boundary slices outside the moving FOV into background air. This typically reduces the voxel count by **7×–80×**.

3. **4-stage 3D rigid registration (`pipeline/step3_registration.py`)**
   - Optimizes a single 6-DOF `VersorRigid3DTransform` (3D translation + rotation, no deformation) pivoted at the ROI center, refining it in place through four stages (*Hybrid #34*, selected via Optuna on 32 synthetic ground-truth cases + the 5 task patients):
     1. **Bone-centroid initialization:** shifts `moving_sct` to match the center of mass of bone (`HU > 200`) inside the shared FOV (falls back to zero shift if bone is scarce).
     2. **Bone-surface alignment:** computes clamped (`±30 mm`) signed Maurer distance maps of the fixed/moving bone masks and minimizes Mean Squares across a 2-level pyramid (`shrink=(2, 1)`). Because it aligns bone geometry rather than raw intensities, HU calibration bias cannot mislead it.
     3. **Body Mattes Mutual Information:** refines alignment on raw HU inside body masks (`HU > -500`, excluding air and lungs) with 48-bin Mattes MI, conjugate-gradient line search, Jacobian parameter scaling, and a tight `~0.174 mm` step cap so deformed soft tissue cannot pull the rigid skeleton off target.
     4. **Fine correlation polish:** runs a full-resolution Normalized Correlation pass (`0.25 mm` step cap) to lock in sub-millimetre alignment.
   - Resamples `moving_sct` onto `fixed_pct`'s exact physical grid via linear interpolation (`-1000 HU` outside).
   - For the full parameter table, Optuna evidence, and caveats, see [`docs/methodology/registration_parameters.md`](../methodology/registration_parameters.md).

4. **HU difference map & quantitative metrics (`pipeline/step4_metrics.py`)**
   - Computes `HU_diff = registered_sCT - pCT` in `float32` and builds a union body mask `(pCT > -500) | (sCT > -500)` so background air is excluded while shifted tissue boundaries remain scored.
   - **Image & HU similarity:** computes MAE, Bias (signed mean error), Std, RMSE, P95 `|HU|`, PSNR (over the standard `4000 HU` range `[-1000, 3000]`), vectorized `float32` 3D SSIM (`7×7×7` separable box filters), per-tissue MAE inside the wider `-950 HU` union mask (`Lung: < -100`, `Soft tissue: -100..+150`, `Bone: ≥ +150 HU`), and a summary verdict (`Excellent` / `Good` / `Moderate` / `Needs review`).
   - **Geometric alignment:** computes AAPM TG-132 bone surface Mean Distance to Agreement (`MDA`, mm) and volumetric Dice (`DSC`) at `HU > 150`.

5. **Visualization, concurrency & reporting (`pipeline/step5_visualize.py`, `pipeline/reporting.py`, `pipeline/run.py`)**
   - **Diagnostic heatmaps (`step5_visualize.py`):** automatically picks the axial and coronal slices with the largest total body-masked HU error and saves a 2×3 PNG containing pCT, registered sCT, axial & coronal diverging (`RdBu_r`) HU difference maps, a Green/Magenta RGB overlay, and a body HU error histogram with metrics callout.
   - **Reporting (`reporting.py`):** computes cohort `MEAN` metrics, prints the terminal Image/HU and Registration Accuracy tables, and exports `outputs/metrics_summary.csv`. Unless `--no-report` is passed, it also writes `tissue_breakdown.csv`, `cohort_summary.png`, `hu_error_histograms.png` and the multi-page `sct_validation_summary.pdf`, built from per-case summaries (`case_summary.py`) by `pdf_report.py`, the same generator the viewer's **Export PDF** uses.
   - **Optional NIfTI export (`volume_export.py`):** with `--save-volumes`, writes each patient's cropped pCT, registered sCT, HU difference and body mask to `outputs/volumes/patient_<N>/`.

## Concurrency & Shared Modules

- **Threading model (`pipeline/run.py`, `pipeline/concurrency.py`):** Steps 1–4 run concurrently across patients in a `ThreadPoolExecutor` (capped at 3 workers by default to bound peak RAM to ~2–3 GB per worker, splitting SimpleITK threads evenly across workers) because SimpleITK and NumPy release the GIL. Step 5 (Matplotlib) always runs on the main thread for macOS/Windows safety.
- **Shared constants (`pipeline/constants.py`):** centralizes HU thresholds (`BODY_THRESHOLD_HU = -500`, `TISSUE_MASK_THRESHOLD_HU = -950`, tissue cutoffs) and DICOM physical-grid tolerances (`same_physical_grid`, `validate_matching_grid`) shared by both `pipeline/` and `viewer/`.
