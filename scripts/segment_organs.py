"""Cache TotalSegmentator organ masks for TCIA patients, for scripts/generate_sct.py.

Run it with a Python environment that has TotalSegmentator installed (it is NOT a project dependency):
    python -m venv ../.venv_totalseg            # anywhere outside the repo
    ../.venv_totalseg/Scripts/python -m pip install TotalSegmentator SimpleITK
    ../.venv_totalseg/Scripts/python scripts/segment_organs.py interobs11 interobs12 [--task total]

Tasks used (both openly licensed, no licence key needed):
    total                    liver, colon, small_bowel, duodenum, stomach, heart, kidneys, spleen, urinary_bladder
                             (run with --fast: 3 mm model, about 1-2 min per patient on CPU)
    craniofacial_structures  mandible (only needed for the "jaw" organ group; slower)

Output: asg-3/data_synthetic/_segmentations/<PatientID>/<class>.nii.gz (git-ignored), only the classes in KEEP.
TotalSegmentator's anonymous usage statistics are switched OFF in its config before running.
"""
import argparse
import glob
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "asg-3")
DATA = os.path.join(HERE, "data_tcia", "NSCLC-Radiomics-Interobserver1")
OUT = os.path.join(HERE, "data_synthetic", "_segmentations")
KEEP = {
    "total": ["liver", "colon", "small_bowel", "duodenum", "stomach", "heart",
              "kidney_left", "kidney_right", "spleen", "urinary_bladder"],
    "craniofacial_structures": ["mandible"],
}


def disable_usage_stats():
    """Create/patch TotalSegmentator's config so it does not send usage statistics."""
    home = os.environ.get("TOTALSEG_HOME_DIR") or os.path.join(os.path.expanduser("~"), ".totalsegmentator")
    os.makedirs(home, exist_ok=True)
    path = os.path.join(home, "config.json")
    cfg = {"totalseg_id": "totalseg_local", "send_usage_stats": False, "prediction_counter": 0}
    if os.path.exists(path):
        with open(path) as f:
            cfg.update({k: v for k, v in json.load(f).items() if k != "send_usage_stats"})
    cfg["send_usage_stats"] = False
    with open(path, "w") as f:
        json.dump(cfg, f, indent=4)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("patients", nargs="*", help="PatientIDs (default: all in data_tcia)")
    ap.add_argument("--task", default="total", choices=sorted(KEEP))
    ap.add_argument("--data-root", default=DATA)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    disable_usage_stats()
    import SimpleITK as sitk
    from totalsegmentator.python_api import totalsegmentator

    patients = a.patients or sorted(os.listdir(a.data_root))
    patients = [p for p in patients if os.path.isdir(os.path.join(a.data_root, p))]
    for pid in patients:
        out_p = os.path.join(a.out, pid)
        if all(os.path.exists(os.path.join(out_p, f"{c}.nii.gz")) for c in KEEP[a.task]):
            print(f"{pid}: {a.task} already done", flush=True)
            continue
        ct_dirs = glob.glob(os.path.join(a.data_root, pid, "CT_*"))
        if not ct_dirs:
            print(f"{pid}: no CT folder, skipped", flush=True)
            continue
        t0 = time.time()
        os.makedirs(out_p, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            ids = sitk.ImageSeriesReader.GetGDCMSeriesIDs(ct_dirs[0])
            ct = sitk.ReadImage(sitk.ImageSeriesReader.GetGDCMSeriesFileNames(ct_dirs[0], ids[0]), sitk.sitkInt16)
            nii = os.path.join(tmp, "ct.nii.gz")
            sitk.WriteImage(ct, nii)
            seg_dir = os.path.join(tmp, "seg")
            totalsegmentator(nii, seg_dir, task=a.task, fast=(a.task == "total"), device="cpu", quiet=True)
            for c in KEEP[a.task]:
                src = os.path.join(seg_dir, f"{c}.nii.gz")
                if os.path.exists(src):
                    shutil.copy(src, os.path.join(out_p, f"{c}.nii.gz"))
        print(f"{pid}: {a.task} done in {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    sys.exit(main())
