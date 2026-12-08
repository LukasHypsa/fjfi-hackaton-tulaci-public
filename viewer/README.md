# `viewer/` — Standalone sCT Validation App

Lightweight local web application (Python stdlib HTTP/SSE server + native OS folder dialogs + offline NiiVue 2D/3D WebGL viewer) designed to run directly from source or as a single standalone executable (`dist/sct-validator.exe`).

## Quick Start

### Standalone executable (no Python required)
1. Build once on a dev machine:
   ```bash
   uv run --group build python build_exe.py
   ```
2. Double-click `dist/sct-validator.exe`. Your browser opens automatically.

### Running from source
```bash
uv run python -m viewer
```

## How It Works (End-to-End Flow)

1. `__main__.py` starts a local `127.0.0.1` HTTP server (`server.py`) and opens the browser.
2. On the **Data** screen, the user picks a two-folder cohort or single pCT/sCT pair via native OS dialogs (`paths.py`); `discovery.py` matches subfolders and locates nested DICOM series.
3. When validation starts, `server.py` checks `cache.py` for an existing SHA-1 hit; uncached cases run through `pipeline.run.iter_computed` via `analysis.py` while streaming live stage/iteration updates over Server-Sent Events (SSE).
4. `analysis.py` serializes compressed NIfTI volumes, metrics, histograms, and tissue breakdowns to disk; the frontend (`static/js/`) renders the **Results** dashboard, interactive **Inspect** NiiVue 2D/3D views, and on-demand CSV/PNG/PDF exports (`pipeline/pdf_report.py`).

## Module Breakdown

### Backend (Python)

- **`__main__.py` — CLI Entry Point**
  Parses `--port`, `--no-browser`, and `--cache-dir`, prints an immediate startup banner before heavy imaging libraries load, starts the local HTTP server, and opens the browser tab.

- **`server.py` — HTTP + SSE Server**
  Zero-dependency `ThreadingHTTPServer` serving the static frontend, REST endpoints (folder picker, cohort/pair discovery, validation run start, cached NIfTI volume streaming, CSV/PDF/PNG exports, shutdown), and a live SSE progress stream. The module docstring lists every route.
  Only the app's own page can use the API: every request must carry this loopback server's `Host` (blocks DNS rebinding), any `Origin` header must match it, and POST bodies must be `Content-Type: application/json` (which other websites cannot send without a CORS preflight). Rejected requests get `403` or `415`.

- **`paths.py` — Runtime Paths & Native Folder Picker**
  Resolves static asset paths in both source and PyInstaller (`_MEIPASS`) builds, manages the writable local cache directory, and runs a dedicated Tkinter thread for native OS folder selection dialogs.

- **`discovery.py` — DICOM Cohort & Pair Discovery**
  Scans two-folder cohorts (matching pCT/sCT subfolders by numeric ID or slug, flagging unmatched or ambiguous folders) and single pairs, automatically descending into nested DICOM series folders.

- **`analysis.py` — Pipeline Bridge, Serialization & Exports**
  Adapts `ScanPair` objects to `pipeline.run.iter_computed`, writes compressed `int16` NIfTI volumes (`reference`, `evaluated`, `difference`, `mask`, and downsampled `context`, via `pipeline/volume_export.py`) plus `meta.json` (metrics, histogram and tissue breakdown from `pipeline/case_summary.py`), regenerates cached 2×3 heatmap PNGs on demand, and builds cohort CSV and terminal summaries.

- **`cache.py` — SHA-1 Disk Cache**
  Fingerprints DICOM folders (file names, sizes, mtimes) plus `PIPELINE_VERSION` and `CACHE_SCHEMA_VERSION` into a deterministic cache key, validates cached `meta.json` and required NIfTI files, and resolves whitelisted volume paths safely.

- **PDF report (`pipeline/pdf_report.py`)**
  The **Export PDF** button uses the shared pipeline generator (also used by `uv run validate-sct`): Page 1 has the HU similarity table, AAPM TG-132 bone alignment table (MDA/DSC), and MAE/SSIM/tissue bar charts; subsequent pages embed each patient's 2×3 diagnostic heatmap and registration/tissue breakdown footer.

### Frontend (`static/`)

- **`index.html` & `style.css`** — App shell and styling for the three-tab layout (**Data**, **Results**, **Inspect**) and collapsible sidebars.
- **`static/vendor/niivue.umd.js`** — Vendored offline NiiVue WebGL2 medical image viewer.
- **`static/js/main.js`** — App bootstrap, tab navigation, keyboard shortcuts (Inspect view: ↑/↓ step slices, `1`/`2`/`3` switch to axial/coronal/sagittal), and global event wiring.
- **`static/js/state.js`** — Shared client state, metric column definitions, the `METRIC_THRESHOLDS` table that drives both cell coloring and the guide text, and number formatting helpers.
- **`static/js/components.js`** — Small shared building blocks: the left-sidebar toggle button and the verdict badge.
- **`static/js/api.js`** — Thin wrappers for backend REST endpoints and SSE validation progress subscriptions.
- **`static/js/data_view.js`** — Cohort / Single Pair folder picker UI, pair selection table (including unmatched and duplicate-ID warnings), and run buttons.
- **`static/js/results_view.js`** — Sortable cohort metrics & alignment tables, comparison charts, tissue breakdown, metric explainer, and CSV/PDF export triggers.
- **`static/js/inspect_view.js`** — Per-case Inspect page: toolbar (layout, plane, window presets, diff range/threshold, zoom/pan), metrics side panel with tissue breakdown, and the volume download that feeds the NiiVue controller.
- **`static/js/niivue_ctrl.js`** — NiiVue canvas controller managing 3-pane synced **Compare** mode, **3D Quad** volume rendering with difference overlay, CT windowing, cursor HU readout, and optional full-pCT ROI wireframe context.
- **`static/js/charts.js` & `icons.js`** — Lightweight SVG bar charts / error histograms and inline SVG icons.
