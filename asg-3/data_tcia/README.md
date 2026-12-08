# `asg-3/data_tcia/`: public TCIA dataset (not in git)

Download location for *NSCLC-Radiomics-Interobserver1* (22 patients, about 3 GB), the source of the task's pCTs. Download it from the [TCIA collection page](https://www.cancerimagingarchive.net/collection/nsclc-radiomics-interobserver1/) into this layout:

```
asg-3/data_tcia/
├── README.md                                  # this file (the only tracked file here)
└── NSCLC-Radiomics-Interobserver1/
    ├── series_index.json
    └── interobs<NN>/{CT,RTSTRUCT,SEG}_<SeriesInstanceUID>/*.dcm
```

Details, licence and citation: [`../EXTERNAL_DATASET.md`](../EXTERNAL_DATASET.md).
