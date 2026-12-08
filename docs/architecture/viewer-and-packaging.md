# Local Viewer & Standalone Packaging (`viewer/`, `build_exe.py`)

The local **sCT Validation Viewer** is a zero-framework web application built directly on top of `pipeline/` using Python's standard library HTTP server and an offline-bundled NiiVue WebGL frontend.

## Backend Modules (`viewer/`)

- **Entry point (`viewer/__main__.py`):** parses `--port`, `--no-browser`, and `--cache-dir`, prints an immediate startup banner before importing heavy imaging libraries (so frozen executable startup never looks hung), starts the loopback HTTP server, and opens the default browser.
- **HTTP + SSE server (`viewer/server.py`):** a Python stdlib `ThreadingHTTPServer` bound to `127.0.0.1`. Exposes JSON endpoints for discovery, case metadata, volume streaming, and exports, plus a Server-Sent Events stream (`/api/runs/<id>/events`) for live per-stage progress updates.
  - `GET /` and `GET /static/<path>` — offline frontend assets.
  - `GET /api/info`, `/api/cases`, `/api/cases/<id>`, `/api/cases/<id>/volumes/<name>`, `/api/cases/<id>/heatmap.png`.
  - `GET /api/runs/<id>/events` — live SSE progress stream.
  - `GET /api/export/csv`, `/api/export/pdf` — cohort report downloads.
  - `POST /api/pick-folder`, `/api/autofill-root`, `/api/discover-cohort`, `/api/discover-pair`, `/api/runs`, `/api/shutdown`.
- **Paths & native OS dialogs (`viewer/paths.py`):** resolves asset, dataset, and cache paths transparently in both source and PyInstaller frozen modes (`sys._MEIPASS`). Isolates all `tkinter.filedialog` calls onto one dedicated OS thread so Tcl/Tk stays thread-safe across HTTP worker threads.
- **Flexible DICOM discovery (`viewer/discovery.py`):** supports both two-folder Cohort mode (matching patient IDs across arbitrary folder names and nested series directories via BFS) and Single Pair mode, reporting unmatched or ambiguous folders.
- **Pipeline bridge (`viewer/analysis.py`):** calls `pipeline.run.iter_computed(..., include_context=True)`, takes the HU error histogram and lung-preserving tissue breakdown from `pipeline/case_summary.py`, writes compressed `int16` NIfTI volumes via `pipeline/volume_export.py`, and builds CSV exports. Because these modules live in `pipeline/`, `uv run validate-sct` writes the same tissue numbers, charts and PDF as the viewer.
- **SHA-1 disk cache (`viewer/cache.py`):** caches `meta.json`, `reference.nii.gz`, `evaluated.nii.gz`, `difference.nii.gz`, `mask.nii.gz`, and a downsampled full-CT `context.nii.gz` under `outputs/sct_viewer_cache/` (or `%LOCALAPPDATA%\sCTValidator\cache` when frozen). Cache keys hash `CACHE_SCHEMA_VERSION`, `PIPELINE_VERSION`, and every slice file's name, size, and mtime.
- **PDF report generator (`pipeline/pdf_report.py`, shared with the `validate-sct` CLI):** builds multi-page landscape A4 clinical summary PDFs using Matplotlib `PdfPages`, combining cohort tables, tissue charts, and per-patient diagnostic heatmaps.

## Offline Frontend (`viewer/static/`)

- **Shell & styling:** `index.html` and `style.css`.
- **Vendored WebGL viewer:** `vendor/niivue.umd.js` (bundled locally so the app works completely offline).
- **ES modules (`viewer/static/js/`):**
  - `main.js` — application shell, sidebar navigation, keyboard shortcuts (`1`/`2`/`3` for planes), and SSE subscription.
  - `api.js` & `state.js` — HTTP/SSE client wrappers and client-side state/formatting helpers.
  - `data_view.js` — folder pickers, Cohort vs. Single Pair discovery, and run launch.
  - `results_view.js` — live progress view, sortable HU Similarity and Registration Accuracy tables, tissue charts, and histograms.
  - `inspect_view.js` — synchronized NiiVue 2D Compare and 3D Quad views with linked crosshairs, CT window presets, and hover HU readouts.
  - `components.js` & `icons.js` — reusable UI helpers and inline SVG icons.

## Standalone Executable (`build_exe.py`)

`build_exe.py` invokes PyInstaller (`--onefile`) to bundle `viewer/__main__.py`, `pipeline/`, `viewer/`, `viewer/static/`, and compiled SimpleITK/NumPy/SciPy/Matplotlib binaries into `dist/sct-validator.exe` (Windows) or `dist/sct-validator` (macOS/Linux), while excluding dev-only packages (`pytest`, `optuna`, etc.).
