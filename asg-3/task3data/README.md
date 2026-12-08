# `asg-3/task3data/`: organisers' Task 3 data (not in git)

Put the hackathon's Task 3 data here: the 5 pCT/sCT pairs from the organisers (`task3data.zip`, about 1.1 GB). Unzip it so that this folder contains `pCT_Data/` and `sCT_data (deformed)/` directly:

```
asg-3/task3data/
├── README.md                     # this file (the only tracked file here)
├── pCT_Data/
│   └── pCT_<1..5>/<date>-CT-<n>/*.dcm                     # planning CT, 178 slices
│       ├── 1-ARIA RadOnc Structure Sets-<n>/*.dcm         # RTSTRUCT (not for pCT_4)
│       └── 1-Segmentation-<n>/*.dcm                       # SEG, about 57 MB
└── sCT_data (deformed)/
    └── sCT_<1..5>/*.dcm                                   # synthetic CT, same voxel grid as its pCT
```

Every tool reads this path by default: `exp/` (via `exp/common.py`), `pipeline/` (`uv run validate-sct`) and `view_data.py`. To use another location, pass `--data-root`.

- The `._*` files are macOS metadata. They are git-ignored and must be skipped when listing `*.dcm`.
- The pCTs are TCIA patients `interobs05, 06, 08, 09, 10`; see [`../EXTERNAL_DATASET.md`](../EXTERNAL_DATASET.md).
