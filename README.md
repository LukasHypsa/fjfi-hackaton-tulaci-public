# Tuláci: Validating Synthetic CT Quality

## What it does

Recent advancements in AI have enabled synthetic creation of CT images from other forms of imaging like MRI. Doing that can reduce the need for an extra CT scan, which can be quite helpful for very busy hospitals (which is basically almost every single one nowadays). The issue is that as in any medical field, the data has to be as correct as possible since incorrect data can easily lead to incorrect conclusions.

This app solves that by quantifying how shifted or biased are the synthetic CT scans compared to the ground truth ones. By being able to evaluate the differences, we can then evaluate how good or bad the generator of synthetic data is on real patients and thus conclude if it can be used in clinical practice

## Quick start

### Option 1: Standalone Windows app (no Python required)

Double-click **`sct-validator.exe`** in `dist/`. Your default browser opens automatically with the **sCT Validation Viewer**.

### Option 2: One-click launchers (from source)

- **Windows:** double-click `start.bat` (auto-installs `uv` if needed)
- **macOS:** right-click `start.command` → **Open** (first time), then double-click
- **Linux:** run `./start.sh`

### Option 3: Command line (`uv`)

Install [`uv`](https://docs.astral.sh/uv/) (Python 3.11+ is managed automatically) and run:

```bash
uv sync                                        # install dependencies
uv run validate-sct --data-root path/to/data   # run the pipeline: terminal tables, CSVs, heatmaps, charts, PDF report
uv run python -m viewer                        # launch the local 2D/3D web viewer
```

## How the app looks

![Cohort results overview](docs/img/viewer_5_explore.png)

## Architecture at a glance

The repository is organized into two cooperating Python packages plus a PyInstaller build script:

- **`pipeline/`** — 5-step SimpleITK validation engine (`validate-sct`):
  1. `step1_io.py` — parallel GDCM DICOM loading into `float32` HU volumes.
  2. `step2_cropping.py` — automatic changed-ROI detection and cropping (7×–80× fewer voxels).
  3. `step3_registration.py` — 4-stage 6-DOF rigid registration (_Hybrid #34_: bone centroid → bone distance-map → body Mattes MI → full-res correlation polish).
  4. `step4_metrics.py` — body-masked HU statistics, PSNR, 3D SSIM, per-tissue MAE, and AAPM TG-132 bone `MDA`/`DSC`.
  5. `step5_visualize.py`, `reporting.py`, `run.py` — multi-threaded execution, 2×3 diagnostic heatmaps, terminal tables, and CSV export.
  - `case_summary.py`, `pdf_report.py`, `volume_export.py` — per-tissue breakdown, cohort charts, multi-page PDF report and optional NIfTI export, shared with the viewer so both produce the same files.
- **`viewer/`** — zero-framework local web UI (`ThreadingHTTPServer` + SSE progress + native OS folder pickers + SHA-1 NIfTI disk cache + offline NiiVue 2D/3D WebGL viewer + CSV/PDF/PNG exports).
- **`build_exe.py`** — bundles Python, scientific libraries, `pipeline/`, `viewer/`, and offline NiiVue assets into `dist/sct-validator.exe`.

## Documentation

| Topic                                              | Document                                                                                     |
| -------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| **Methodology & results write-up (PDF)**           | [`writeup.pdf`](writeup.pdf) ([LaTeX source](writeup.tex))                                   |
| **All docs index**                                 | [`docs/README.md`](docs/README.md)                                                           |
| **Outputs & strategy-search evidence**             | [`outputs/README.md`](outputs/README.md)                                                     |
| **Viewer walkthrough & launchers**                 | [`docs/user-guide/viewer.md`](docs/user-guide/viewer.md)                                     |
| **CLI flags, tables & outputs**                    | [`docs/user-guide/cli.md`](docs/user-guide/cli.md)                                           |
| **Pipeline architecture (`pipeline/`)**            | [`docs/architecture/pipeline.md`](docs/architecture/pipeline.md)                             |
| **Viewer & packaging (`viewer/`, `build_exe.py`)** | [`docs/architecture/viewer-and-packaging.md`](docs/architecture/viewer-and-packaging.md)     |
| **Development, tests (`pytest`/`ruff`) & build**   | [`docs/architecture/development.md`](docs/architecture/development.md)                       |
| **Registration method, metrics & caveats**         | [`docs/methodology/registration_parameters.md`](docs/methodology/registration_parameters.md) |
| **Folder layout & data setup**                     | [`PROJECT_STRUCTURE.md`](PROJECT_STRUCTURE.md)                                               |
| **External dataset, licence & citation**           | [`asg-3/EXTERNAL_DATASET.md`](asg-3/EXTERNAL_DATASET.md)                                     |

## Data and licence

The code is released under the [MIT License](LICENSE). The CT scans come from the public TCIA collection *NSCLC-Radiomics-Interobserver1*, which is licensed under CC BY-NC 3.0. The MIT License does not cover the imaging data, and the images and reports in this repository that show CT data stay under the dataset's non-commercial licence. The DICOM scans themselves are not in the repository: see [`PROJECT_STRUCTURE.md`](PROJECT_STRUCTURE.md) for where to get them.

> Wee, L., Aerts, H. J. W. L., Kalendralis, P., & Dekker, A. (2019). *NSCLC-Radiomics-Interobserver1* [Data set]. The Cancer Imaging Archive. https://doi.org/10.7937/tcia.2019.cwvlpd26
