# Synthetic sCTs with ground truth

Each sCT folder here is **one synthetic CT (sCT)** made from a real planning CT (pCT) of the TCIA collection *NSCLC-Radiomics-Interobserver1*. It is made the same way as the organisers' Task 3 sCTs: one or more organs are warped smoothly and non-rigidly, the result is resampled with linear interpolation and cropped to a box. Because we made the warp, every folder also contains the **ground truth**, so a validation pipeline can be scored against it.

This folder is git-ignored except this README, so each collaborator generates the sCTs locally (see [Rebuilding the set](#rebuilding-the-set)).

## Scenario subfolders

sCTs are grouped by **warp scenario**: which organ(s) were warped. Most scenarios warp one organ, as in the organisers' 5 cases; the `multi_*` ones warp several organs at once. Each scenario holds 2–3 sCTs from different patients, and every sCT draws its own parameters (see [Variation](#variation-between-scts)).

```
data_synthetic/
├── README.md                       [git]
├── index.csv                       one row per sCT in every scenario folder: organs, peaks, rigid offset, MAE levels, ...
├── _segmentations/<patient>/       cached TotalSegmentator organ masks (input for the generator, not sCTs)
├── single_liver/                   3 sCTs
├── single_bowel/                   3 sCTs   (colon + small bowel + duodenum)
├── single_stomach/                 2
├── single_heart/                   2
├── single_kidneys/                 2        (both kidneys)
├── single_spleen/                  2
├── single_bladder/                 2
├── single_jaw/                     2        (mandible)
├── single_lungs_varied/            2
├── multi_lungs+liver/              2
├── multi_heart+stomach/            2
├── multi_kidneys+spleen+bowel/     2
└── single_lungs_fixed_8mm/         17 older sCTs (generator v1.2): lungs only, peak always 8 mm, no rigid offset
```

Read `index.csv` first to pick sCTs; it summarises every `metadata.json`.

### Organ groups

| Group | Mask source |
|---|---|
| `lungs` | HU threshold inside the body mask (no model needed); total volume must be 1–9 L |
| `liver`, `stomach`, `heart`, `spleen` | TotalSegmentator `total` task (`--fast`) |
| `bowel` | TotalSegmentator: colon + small_bowel + duodenum |
| `kidneys` | TotalSegmentator: kidney_left + kidney_right |
| `bladder` | TotalSegmentator: urinary_bladder |
| `jaw` | TotalSegmentator `craniofacial_structures` task: mandible |

An organ is used only if its mask has at least 10 mL inside the scan. If a patient lacks an organ, the batch script moves on to the next patient. The TCIA scans cover the head to the pelvis, so in practice every organ group is present.

### Variation between sCTs

`make_synthetic_set.py` draws for every sCT, from a fixed master seed (so the whole set is reproducible):

| Parameter | Range |
|---|---|
| Peak displacement per organ (`max_mm`) | 4–9 mm, drawn separately for each organ |
| Field smoothness (`sigma_mm`) | 15–45 mm |
| Soft edge of the organ mask | 3–8 mm (widened automatically if the field would fold tissue) |
| Crop-box margin around the changed region | 15–60 mm |
| Global rigid offset | in about 30% of sCTs: 0.5–3 mm translation and 0.2–1.5° rotation, about the body centre |
| Patient | random among the 17 TCIA patients that are not task patients |

The organisers' sCTs have no rigid offset. The rigid cases are there to test that the registration step actually works, not just that identity is close enough.

## The pCT is not copied

The pCT exists only once, in the downloaded dataset: `asg-3/data_tcia/NSCLC-Radiomics-Interobserver1/` in the repo. See `asg-3/EXTERNAL_DATASET.md` for how to download it.

Each sCT folder links to its pCT in three ways:

| Where | What |
|---|---|
| `metadata.json` → `source_pct` | TCIA `patient_id`, `study_instance_uid`, `series_instance_uid`, `frame_of_reference_uid`, `path_in_collection`, `repo_relative_path`, collection name, DOI and licence |
| `metadata.json` → `source_pct.pixel_sha256_int16_zyx` | SHA-256 of the pCT voxel array (int16, z-y-x order), to confirm you loaded the right pCT |
| sCT DICOM headers | `DerivationDescription (0008,2111)` and `ImageComments (0020,4000)` name the source patient and series |

The sCT and pCT share the same voxel grid: size, spacing, origin and direction are all identical.

## Folder layout of one sCT

```
<scenario>/<patient>_<organs>_seed<seed>/      e.g. multi_heart+stomach/interobs21_heart+stomach_seed1100
├── sCT/                                       sCT DICOM series (int16 HU, intercept 0), new UIDs
├── ground_truth/
│   ├── displacement_field.mha                 d: sCT point x -> pCT point x + d(x)   (rigid offset + organ warp)
│   ├── displacement_field_inverse.mha         v: pCT point y -> sCT point y + v(y)
│   ├── organ_deformation_field.mha            only when a rigid offset was applied: the organ warp alone (pCT frame)
│   ├── organ_mask.nii.gz                      label image (pCT grid): 1, 2, ... = the warped organs, see metadata
│   └── changed_region_mask.nii.gz             voxels moved by more than 0.5 mm by the organ warp, inside the crop box
├── metadata.json                              link to the pCT, generation parameters, ground truth, reference metrics, checks
└── preview.png                                pCT / sCT / difference / |u|
```

- **Coordinates:** DICOM patient coordinates (LPS), in mm.
- **Field vectors:** components in (x, y, z) order.
- **Field grid:** the fields are stored on a coarser grid (4× fewer points in x and y). `sitk.DisplacementFieldTransform` interpolates them, and this is exactly how the sCT was generated.
- **Organ mask labels:** `metadata.json` → `ground_truth.organ_mask.labels`, for example `{"1": "heart", "2": "stomach"}`. Use `> 0` for the union.

## Ground truth in `metadata.json`

| Key | Use it to evaluate |
|---|---|
| `ground_truth.changed_region` | **Cropping:** the region "where the change is visible" (index and mm bounds, plus the mask file). Compare your crop with it, for example by how much of the region it covers and its Dice score. With several organs it can be split into separate blobs. |
| `ground_truth.global_rigid_offset` | **Registration:** `applied: false` means the true rigid offset is the identity. With `applied: true` it gives the offset in both directions (`fixed_pct_to_moving_sct` uses the SimpleITK fixed = pCT, moving = sCT convention): translation in mm, Euler angles, matrix and centre. A rigid registration should recover it. |
| `ground_truth.ideal_rigid_for_changed_region` | **Registration:** the best rigid fit of the true total transform over the changed region, and the mean, p95 and max displacement that no rigid transform can remove. |
| `ground_truth.deformation` | **Registration error in mm:** the files and conventions; the organ warp's peak (`organ_warp_max_mm`), its mean and p95 within the changed region; `total_max_mm` including the rigid offset; and the smallest Jacobian determinant (must be above 0, meaning no tissue folding). |
| `ground_truth.reference_metrics` | **Metric sanity checks:** MAE, ME, SD, RMSE and max HU error in the box body and the changed region, for no registration, ideal rigid, a perfect inverse warp and, with a rigid offset, the true rigid offset alone (`true_global_rigid`). |
| `generation` | Seed, all parameters, and per organ in `generation.organs`: label, volume in mL, peak `max_mm`, soft edge used and peak point. Also a hash of the generator script and software versions. |
| `verification` | Self-checks: the stored field reproduces the sCT exactly, the DICOM reads back identical, and the folder holds no pCT files. |

The 17 sCTs in `single_lungs_fixed_8mm/` were made with generator v1.2. Their metadata has `generation.organ` (one organ) instead of `generation.organs`, and `deformation.max_mm` / `mean_mm_in_changed_region` instead of the `organ_warp_*` keys. `index.csv` handles both.

### Registration error (TRE) against the ground truth

```python
import numpy as np, SimpleITK as sitk
v = sitk.DisplacementFieldTransform(sitk.ReadImage("ground_truth/displacement_field_inverse.mha"))
mask = sitk.ReadImage("ground_truth/changed_region_mask.nii.gz")
idx = np.argwhere(sitk.GetArrayFromImage(mask) > 0)[::50]          # sample changed voxels (z, y, x)
pts = [mask.TransformIndexToPhysicalPoint([int(i) for i in p[::-1]]) for p in idx]
# est = your transform with fixed = pCT, moving = sCT (it maps pCT points to sCT points)
tre = [np.linalg.norm(np.subtract(est.TransformPoint(p), v.TransformPoint(p))) for p in pts]
print(f"TRE mean {np.mean(tre):.2f} mm, p95 {np.percentile(tre, 95):.2f} mm")
```

## What the ground truth shows

- **Without a rigid offset, rigid registration has almost nothing to fix.** The best rigid fit is under about 0.6 mm and 0.5°. Even applying that "ideal" rigid transform can make the HU error worse: small rotations resample the whole volume across the 5 mm slices. Identity is close to the best rigid answer, as in the organisers' data.
- **Even a perfect correction leaves an HU-error floor.** Applying the true inverse warp still leaves roughly 40–55 HU MAE in the changed region of a lung warp, mostly from motion along z being averaged over 5 mm slices. Soft-tissue organs have far less contrast, so their numbers are much lower:
  - **Liver, spleen, kidneys, bladder:** raw MAE in the changed region is about 17–37 HU, with a floor of 11–17 HU. These are the hardest cases to detect.
  - **Bowel:** about 36–60 HU, because of the gas.
  - **Jaw (bone):** about 250–336 HU, with a floor of 48–78 HU. Compare your MAE against `reference_metrics`, not against 0.
- **Body mask used:** HU > −500 in the pCT or the sCT, excluding 3 voxels at the box border.

## Rebuilding the set

Run from the repo root. It needs the TCIA data (`asg-3/data_tcia/`, see `asg-3/EXTERNAL_DATASET.md`).

1. **Organ masks (TotalSegmentator).** TotalSegmentator is not a project dependency, so it runs in its own environment, outside the repo:

   ```
   python -m venv ../.venv_totalseg
   ../.venv_totalseg/Scripts/python -m pip install TotalSegmentator SimpleITK
   ../.venv_totalseg/Scripts/python scripts/segment_organs.py                                  # "total" task, all patients, ~1.5 min each on CPU
   ../.venv_totalseg/Scripts/python scripts/segment_organs.py <patients> --task craniofacial_structures   # mandible, only for "jaw"
   ```

   Masks are cached in `_segmentations/<patient>/<class>.nii.gz`, and patients already done are skipped. `craniofacial_structures` has no fast mode, so it takes about 14 minutes per patient on CPU. The script switches TotalSegmentator's anonymous usage statistics off. The first run downloads the model weights (a few hundred MB, to `~/.totalsegmentator/`). Both tasks are openly licensed and need no licence key.

2. **The sCT set:**

   ```
   python scripts/make_synthetic_set.py --ts-python ../.venv_totalseg/Scripts/python.exe
   ```

   It runs step 1 itself for any patient whose masks are missing, and skips sCTs that already exist. `--only single_liver,multi_heart+stomach` rebuilds only those scenarios (delete their folders first). It ends by rewriting `index.csv`. The 26 sCTs take about 3.4 GB and about 10 minutes to generate. Segmentation comes on top: about 25 minutes for all patients, plus about 30 minutes for the two jaw patients.

3. **One sCT by hand:**

   ```
   python scripts/generate_sct.py asg-3/data_tcia/NSCLC-Radiomics-Interobserver1/<patient>/CT_<SeriesInstanceUID> \
       --organs heart,stomach --max-mm 7,5 [--sigma-mm 30] [--soft-edge-mm 5] [--margin-mm 40] \
       [--rigid-mm 2 --rigid-deg 1] [--scenario my_test] --seed <n>
   ```

   The same pCT, arguments and `--seed` give an identical sCT. `python scripts/generate_sct.py -h` lists all options.
