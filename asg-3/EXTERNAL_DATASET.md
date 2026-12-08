# External dataset: NSCLC-Radiomics-Interobserver1 (TCIA)

The 5 planning CTs (pCTs) in `asg-3/task3data/` come from a public dataset. You can download it in full (22 patients) to get more test data.

| | |
|---|---|
| **Name** | NSCLC-Radiomics-Interobserver1 |
| **Source** | The Cancer Imaging Archive (TCIA) |
| **Page** | https://www.cancerimagingarchive.net/collection/nsclc-radiomics-interobserver1/ |
| **DOI** | https://doi.org/10.7937/tcia.2019.cwvlpd26 |
| **Contents** | 22 lung-cancer (NSCLC) patients: 22 CT series (3,844 slices), 21 RTSTRUCT, 21 SEG. About 3.2 GB (3.0 GiB). |
| **Licence** | CC BY-NC 3.0 (non-commercial, attribution required) |
| **Local path** | `asg-3/data_tcia/NSCLC-Radiomics-Interobserver1/` (git-ignored) |

**Cite as:** Wee, L., Aerts, H. J. W. L., Kalendralis, P., & Dekker, A. (2019). *NSCLC-Radiomics-Interobserver1* [Data set]. The Cancer Imaging Archive. https://doi.org/10.7937/tcia.2019.cwvlpd26

## Licence of files derived from this data

The repository's code is under the MIT License (see [`../LICENSE`](../LICENSE)). The MIT License does not cover the imaging data. Files in this repository that show or contain CT data, such as the heatmaps and charts in `outputs/`, the screenshots in `docs/img/`, the PDF reports and `writeup.pdf`, are derived from NSCLC-Radiomics-Interobserver1. Their use stays subject to the dataset's CC BY-NC 3.0 licence: credit the dataset as cited above, and do not use them commercially.

## Download

Download the collection from its TCIA page (link above). The scripts in `scripts/` expect the layout below.

## Layout

```
asg-3/data_tcia/NSCLC-Radiomics-Interobserver1/
├── series_index.json                       # metadata for all 64 series (UIDs, image counts, sizes)
└── interobs05/                              # one folder per patient (PatientID)
    ├── CT_<SeriesInstanceUID>/*.dcm         # the CT: 178 slices (154 for interobs20, 22, 29)
    ├── RTSTRUCT_<SeriesInstanceUID>/*.dcm   # tumour contours (GTV-1auto-1..5, suv2,5, ...)
    └── SEG_<SeriesInstanceUID>/*.dcm        # DICOM SEG, about 57 MB each: don't load by accident
```

Each series folder also has a `LICENSE` text file from TCIA, so select files by `*.dcm`. `interobs09` has no RTSTRUCT or SEG.

## How it maps to the task data

The task pCTs are pixel-identical to these patients:

| Task folder | TCIA patient |
|---|---|
| `pCT_1` | `interobs05` |
| `pCT_2` | `interobs06` |
| `pCT_3` | `interobs08` |
| `pCT_4` | `interobs09` |
| `pCT_5` | `interobs10` |

The other **17 patients are new**: `interobs11–15, 18–22, 27–29, 31–34`.

**TCIA has only pCTs.** The organisers made the sCTs themselves, so they aren't online. In each sCT, one organ (lungs, liver, bowel or jaw) is warped smoothly and non-rigidly, by 4–9 mm at most. The pCT is then resampled with linear interpolation and cropped to a box set to −1000 HU outside. There is no rigid offset and no HU change. To use the new patients as test pairs, generate sCTs with that model, which also gives you the true warp for each one:

```
python scripts/make_synthetic_set.py --ts-python <TotalSegmentator venv python>     # varied set: 12 scenarios, 26 sCTs
python scripts/generate_sct.py asg-3/data_tcia/NSCLC-Radiomics-Interobserver1/interobs11/CT_<SeriesInstanceUID> --organs liver --seed 11
```

The second command writes `asg-3/data_synthetic/interobs11_liver_seed11/` (git-ignored): the sCT plus its ground truth. The pCT is linked, not copied. Organs other than the lungs need TotalSegmentator masks first. See [`data_synthetic/README.md`](data_synthetic/README.md) for both.
