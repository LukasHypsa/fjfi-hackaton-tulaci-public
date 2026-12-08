# CLI Validation Pipeline Guide

The command-line pipeline (`pipeline/`) runs the full 5-step validation workflow across all patients or a single case, printing summary tables to the terminal and saving CSV and PNG outputs.

## Prerequisites & Dataset Setup

Install [`uv`](https://docs.astral.sh/uv/) (Python 3.11+ is managed automatically), then sync dependencies from the repository root:

```bash
uv sync
```

Place the DICOM dataset in `asg-3/task3data/` (containing `pCT_Data/` and `sCT_data (deformed)/`), or pass `--data-root <path>` if your dataset lives elsewhere (see [`PROJECT_STRUCTURE.md`](../../PROJECT_STRUCTURE.md) for full data layout details).

## Running the Pipeline

Run end-to-end validation across all discovered patients:

```bash
uv run validate-sct
```

Common flags:

```bash
uv run validate-sct --patient 1                # run a single patient
uv run validate-sct --data-root task3data      # use a custom DICOM folder
uv run validate-sct --output-dir outputs       # choose where all output files are saved
uv run validate-sct --no-report                # skip PDF, cohort charts & tissue CSV (fastest)
uv run validate-sct --save-volumes             # also write NIfTI volumes for 3D Slicer
```

Each individual stage can also be executed standalone for debugging or inspection:

```bash
uv run python -m pipeline.step1_io --patient 1
uv run python -m pipeline.step2_cropping --patient 1
uv run python -m pipeline.step3_registration --patient 1
uv run python -m pipeline.step4_metrics --patient 1
uv run python -m pipeline.step5_visualize --patient 1
```

## Outputs

The CLI produces the same metrics and report files as the local Viewer's exports:

- **Terminal tables** (per-patient rows + cohort `MEAN`):
  1. **Image & HU Similarity** (body mask `HU > -500`): `ROI%`, `MAE`, `Bias`, `Std`, `RMSE`, `P95`, `PSNR`, `SSIM`, `Verdict`, and runtime.
  2. **Registration Accuracy (AAPM TG-132) & Tissue MAE**: bone `MDA (mm)`, bone `DSC`, applied rigid shift norm & `(x, y, z)` vector (mm), max rotation (°), plus per-tissue MAE (`Lung`, `Soft`, `Bone`).
- **Files saved in `outputs/`** (or `--output-dir`):
  - `outputs/metrics_summary.csv` — full per-patient and cohort `MEAN` table (all HU, registration accuracy, pose, and tissue-MAE columns).
  - `outputs/patient_<N>_heatmap.png` — diagnostic 2×3 PNG containing axial pCT, registered sCT, axial & coronal HU-difference heatmaps, an RGB alignment overlay, and a body HU error histogram.
  - `outputs/tissue_breakdown.csv` — per patient and tissue band (lung, soft tissue, bone): voxel count, volume share, MAE, bias, Std and P95, plus `MEAN` rows.
  - `outputs/cohort_summary.png` — HU similarity and registration accuracy tables with MAE, SSIM and per-tissue MAE comparison bar charts (the same page the Viewer's PDF starts with).
  - `outputs/hu_error_histograms.png` — body-masked HU difference histogram for each patient (the Viewer's histogram panel).
  - `outputs/sct_validation_summary.pdf` — multi-page report: the cohort overview page plus one page per patient with its heatmap, tissue breakdown and registration details (identical to the Viewer's **Export PDF**).
  - `outputs/volumes/patient_<N>/*.nii.gz` — only with `--save-volumes`: cropped pCT (`reference`), registered sCT (`evaluated`), HU difference and body mask, for inspection in 3D Slicer.

The four report files are skipped with `--no-report`; `metrics_summary.csv` and the heatmaps are always written. Writing the reports adds about 2–4 s to a full 5-patient run (about 17 s without them).

### Assignment deliverables

| Deliverable | Produced by `uv run validate-sct` |
| --- | --- |
| 1. One command, end-to-end on all patient pairs | `uv run validate-sct` (the terminal tables print each patient's verdict) |
| 2. Qualitative output: pCT, registered sCT, HU difference map per patient | `patient_<N>_heatmap.png`, also one page per patient in `sct_validation_summary.pdf` |
| 3. Quantitative output: HU statistics, PSNR, SSIM per patient + average | `metrics_summary.csv` (`MEAN` row), `tissue_breakdown.csv`, `cohort_summary.png` |

### Example output (committed in `outputs/`)

[`cohort_summary.png`](../../outputs/cohort_summary.png): cohort tables and comparison charts. Patient 4 has the lowest MAE and highest SSIM; bone has the largest per-tissue error.

![Cohort summary](../../outputs/cohort_summary.png)

[`hu_error_histograms.png`](../../outputs/hu_error_histograms.png): body-masked HU difference histogram per patient.

![HU error histograms](../../outputs/hu_error_histograms.png)

The full report is [`outputs/sct_validation_summary.pdf`](../../outputs/sct_validation_summary.pdf).

For definitions of each metric and how verdicts are assigned, see [`docs/methodology/registration_parameters.md`](../methodology/registration_parameters.md).
