# Documentation Index

All project documentation is grouped into three sections:

## User Guide (`docs/user-guide/`)
- **[Viewer Guide](user-guide/viewer.md)** — launching `sct-validator.exe` or `start.*` scripts, 5-step UI walkthrough with screenshots, 2D/3D inspection, and CSV/PDF/PNG exports.
- **[CLI Pipeline Guide](user-guide/cli.md)** — `uv sync`, dataset setup, `validate-sct` flags (`--no-report`, `--save-volumes`), standalone stage commands, terminal tables, and every `outputs/` file (metrics & tissue CSVs, heatmaps, cohort charts, PDF report), mapped to the assignment deliverables.

## Architecture & Development (`docs/architecture/`)
- **[Validation Pipeline (`pipeline/`)](architecture/pipeline.md)** — deep-dive into Steps 1–5, ROI cropping, 4-stage rigid registration, metrics, heatmaps, threading, and the report files shared with the viewer.
- **[Viewer & Packaging (`viewer/`, `build_exe.py`)](architecture/viewer-and-packaging.md)** — stdlib HTTP/SSE server, native folder dialogs, SHA-1 disk cache, offline NiiVue frontend, PDF export, and PyInstaller bundling.
- **[Development, Testing & Building](architecture/development.md)** — running `pytest` and `ruff`, rebuilding `dist/sct-validator.exe`, and reproducing the Optuna strategy search.

## Methodology (`docs/methodology/`)
- **[Registration Method & Parameters](methodology/registration_parameters.md)** — the 4-stage *Hybrid #34* rigid registration pipeline, Optuna benchmark evidence on 32 synthetic ground-truth cases + 5 task patients, metric definitions, and clinical caveats.

## Repository Reference
- **[Project Structure & Data Paths](../PROJECT_STRUCTURE.md)** — full folder layout, dataset download/generation instructions, and entry points.
