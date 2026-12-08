# sCT Validation Viewer Guide

The local **sCT Validation Viewer** lets you select any DICOM data folders, monitor live registration progress, review cohort HU similarity and AAPM TG-132 registration accuracy metrics (`MDA`, `DSC`), inspect 2D/3D slices with live HU cursor readouts, and export reports (**CSV / PDF / PNG**).

## Launching the Viewer

### For non-technical users

- **Windows (no install):** Download and double-click **`sct-validator.exe`** (available from GitHub Releases or built locally into `dist/sct-validator.exe`) — your default browser opens automatically with no Python required.
- **Windows (from source):** Double-click `start.bat` in the project folder. If `uv` is not installed yet, `start.bat` installs it automatically and opens the viewer in your default browser.
- **macOS:** Right-click `start.command` → **Open** (first time only, to allow running an unsigned local script), then confirm **Open**. On later runs, double-click `start.command`.
- **Linux:** Open a terminal in the project folder and run `./start.sh` (or double-click `start.sh` if your file manager runs shell scripts).

### From the command line

```bash
uv run python -m viewer
```

Optional CLI flags:

- `--port <N>` — bind a specific local TCP port on `127.0.0.1` (default: automatic free port).
- `--no-browser` — start the server without automatically opening a browser tab.
- `--cache-dir <path>` — override the directory used for cached NIfTI volumes and metrics.

## Step-by-Step Walkthrough

1. **Select data:** Choose **Cohort** to compare multiple patients or **Single Pair** for one patient. Use **Browse** to select the Planning CT (pCT) and Synthetic CT (sCT) folders, or choose **Auto-fill from dataset root** when both folders share a parent folder. In Cohort mode, click **Scan pairs**, review the matched patients, then click **Run validation**. In Single Pair mode, click **Verify pair**, then **Run validation**. Expand **Expected folder structure** only if you need help finding the right folders.

2. **Watch live progress:** Each patient advances through Loading, Cropping, Registering, and Evaluating in real time. You can open any finished patient from the sidebar while others are still running.

   ![Live progress overview](../img/viewer_2_progress.png)

3. **Review cohort results:** Once finished, sort the **Image & HU Similarity** and **Registration Accuracy (MDA, DSC)** tables by any metric, compare cohort means, and scan the tissue-type breakdown and body-masked HU difference histograms below.

   ![Cohort results overview](../img/viewer_3_overview.png)

4. **Inspect slices side by side:** Click any patient to open **Compare** mode (Planning CT, registered Synthetic CT, and HU Difference with linked crosshairs, CT window presets, and exact hover HU readouts).

   ![Patient compare view](../img/viewer_4_compare.png)

5. **Explore in 3D and export:** Switch to **Explore / 3D Quad** mode for a 2×2 multiplanar + 3D view with adjustable difference overlay opacity, or export your results (**Export CSV / PDF / Heatmap PNG**). The command line `uv run validate-sct` writes the same PDF report, charts and heatmaps to `outputs/` without opening the viewer (see the [CLI guide](cli.md)).

   ![Patient explore 3D view](../img/viewer_5_explore.png)
