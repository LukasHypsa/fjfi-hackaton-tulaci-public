"""Build a varied set of synthetic sCTs: one subfolder per warp scenario, 2-3 sCTs each.

Most scenarios warp ONE organ (as in the organisers' 5 cases); a few warp several organs at once.
Every sCT draws its own parameters (peak displacement 4-9 mm per organ, field smoothness, soft edge,
crop margin, and in ~30% of cases a small global rigid offset) from a fixed master seed, so the whole
set is reproducible. Patients are chosen at random among the TCIA patients that are not task patients
and that actually contain the organ(s).

Usage (from the repo root):
    python scripts/make_synthetic_set.py [--ts-python ../.venv_totalseg/Scripts/python.exe] [--only liver,jaw]
--ts-python: interpreter with TotalSegmentator, used to segment patients whose masks are not cached yet
(see scripts/segment_organs.py). Without it, only patients with cached masks are used.

Writes asg-3/data_synthetic/<scenario>/<sCT id>/ (see data_synthetic/README.md) and refreshes
asg-3/data_synthetic/index.csv, a table of ALL sCTs in data_synthetic (also older sets).
"""
import argparse
import csv
import glob
import json
import os
import subprocess
import sys

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(REPO, "asg-3")
DATA = os.path.join(HERE, "data_tcia", "NSCLC-Radiomics-Interobserver1")
OUT = os.path.join(HERE, "data_synthetic")
SEG = os.path.join(OUT, "_segmentations")
TASK_PATIENTS = {"interobs05", "interobs06", "interobs08", "interobs09", "interobs10"}  # = task pCT_1..5
MASTER_SEED = 2026

# scenario folder, organ groups, number of sCTs
SCENARIOS = [
    ("single_liver", ["liver"], 3),
    ("single_bowel", ["bowel"], 3),
    ("single_stomach", ["stomach"], 2),
    ("single_heart", ["heart"], 2),
    ("single_kidneys", ["kidneys"], 2),
    ("single_spleen", ["spleen"], 2),
    ("single_bladder", ["bladder"], 2),
    ("single_jaw", ["jaw"], 2),
    ("single_lungs_varied", ["lungs"], 2),
    ("multi_lungs+liver", ["lungs", "liver"], 2),
    ("multi_heart+stomach", ["heart", "stomach"], 2),
    ("multi_kidneys+spleen+bowel", ["kidneys", "spleen", "bowel"], 2),
]
TS_TASK = {"jaw": "craniofacial_structures"}  # all other non-lung organs come from the "total" task
TS_CLASSES = {"liver": ["liver"], "bowel": ["colon", "small_bowel", "duodenum"], "stomach": ["stomach"],
              "heart": ["heart"], "kidneys": ["kidney_left", "kidney_right"], "spleen": ["spleen"],
              "bladder": ["urinary_bladder"], "jaw": ["mandible"]}


def draw_params(rng, n_organs):
    rigid = rng.random() < 0.3
    return dict(
        max_mm=[round(float(rng.uniform(4, 9)), 1) for _ in range(n_organs)],
        sigma_mm=round(float(rng.uniform(15, 45))),
        soft_edge_mm=round(float(rng.uniform(3, 8)), 1),
        margin_mm=round(float(rng.uniform(15, 60))),
        rigid_mm=round(float(rng.uniform(0.5, 3)), 1) if rigid else 0.0,
        rigid_deg=round(float(rng.uniform(0.2, 1.5)), 2) if rigid else 0.0,
    )


def ensure_masks(pid, organs, ts_python):
    """True if every needed TotalSegmentator mask is cached for this patient (segmenting it if possible)."""
    for org in organs:
        if org == "lungs":
            continue
        if all(os.path.exists(os.path.join(SEG, pid, f"{c}.nii.gz")) for c in TS_CLASSES[org]):
            continue
        if not ts_python:
            return False
        task = TS_TASK.get(org, "total")
        print(f"    segmenting {pid} ({task}) ...", flush=True)
        subprocess.run([ts_python, os.path.join(REPO, "scripts", "segment_organs.py"), pid, "--task", task], check=False)
        if not all(os.path.exists(os.path.join(SEG, pid, f"{c}.nii.gz")) for c in TS_CLASSES[org]):
            return False
    return True


def write_index():
    rows = []
    for meta_path in sorted(glob.glob(os.path.join(OUT, "*", "*", "metadata.json"))):
        m = json.load(open(meta_path))
        g, gen = m["ground_truth"], m["generation"]
        organs = gen.get("organs") or [dict(organ=gen.get("organ", "lungs"), max_mm=gen.get("max_mm"))]
        d = g["deformation"]
        ref = g["reference_metrics"]
        rows.append(dict(
            folder=os.path.relpath(os.path.dirname(meta_path), REPO).replace("\\", "/"),
            scenario=os.path.basename(os.path.dirname(os.path.dirname(meta_path))),
            source_patient=m["source_pct"]["patient_id"],
            organs="+".join(o["organ"] for o in organs),
            n_organs=len(organs),
            peak_mm_per_organ="/".join(f"{o['max_mm']:g}" for o in organs),
            sigma_mm=gen.get("sigma_mm"),
            rigid_mm=gen.get("rigid_mm", 0), rigid_deg=gen.get("rigid_deg", 0),
            warp_mean_mm=d.get("organ_warp_mean_mm_in_changed_region", d.get("mean_mm_in_changed_region")),
            min_jacobian=d["min_jacobian_determinant"],
            mae_box_raw=ref["no_registration"]["sct_box_body"]["mae_hu"],
            mae_changed_raw=ref["no_registration"]["changed_region_body"]["mae_hu"],
            mae_changed_floor=ref["perfect_inverse_warp"]["changed_region_body"]["mae_hu"],
            generator_version=gen["generator_version"], seed=gen["seed"],
            verified=all(v in (True, 0) for v in m["verification"].values()),
        ))
    with open(os.path.join(OUT, "index.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ts-python", default=os.environ.get("TOTALSEG_PYTHON"))
    ap.add_argument("--only", default="", help="comma list of scenario folders to (re)build")
    a = ap.parse_args()
    only = {s for s in a.only.split(",") if s}
    patients = sorted(p for p in os.listdir(DATA) if os.path.isdir(os.path.join(DATA, p)) and p not in TASK_PATIENTS)

    for si, (scenario, organs, n) in enumerate(SCENARIOS):
        if only and scenario not in only:
            continue
        rng = np.random.default_rng([MASTER_SEED, si])
        candidates = list(rng.permutation(patients))
        made = 0
        print(f"== {scenario}: {'+'.join(organs)} x {n}", flush=True)
        while made < n and candidates:
            pid = candidates.pop(0)
            p = draw_params(rng, len(organs))
            seed = 1000 + 10 * si + made
            existing = glob.glob(os.path.join(OUT, scenario, f"{pid}_*_seed{seed}"))
            if existing:
                print(f"  {pid}: exists, kept", flush=True); made += 1; continue
            if not ensure_masks(pid, organs, a.ts_python):
                print(f"  {pid}: masks unavailable, skipped", flush=True); continue
            ct = glob.glob(os.path.join(DATA, pid, "CT_*"))[0]
            cmd = [sys.executable, os.path.join(REPO, "scripts", "generate_sct.py"), ct, OUT, "--scenario", scenario,
                   "--organs", ",".join(organs), "--max-mm", ",".join(map(str, p["max_mm"])),
                   "--sigma-mm", str(p["sigma_mm"]), "--soft-edge-mm", str(p["soft_edge_mm"]),
                   "--margin-mm", str(p["margin_mm"]), "--rigid-mm", str(p["rigid_mm"]),
                   "--rigid-deg", str(p["rigid_deg"]), "--seed", str(seed)]
            r = subprocess.run(cmd, capture_output=True, text=True)
            lines = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and "WARNING" not in l]
            if r.returncode != 0:
                print(f"  {pid}: skipped - {lines[-1] if lines else 'error'}", flush=True)
                continue
            print("\n".join("  " + l for l in lines), flush=True)
            made += 1
        if made < n:
            print(f"  only {made}/{n} made for {scenario}", flush=True)

    rows = write_index()
    print(f"index.csv: {len(rows)} sCTs in {len({r['scenario'] for r in rows})} scenario folders")


if __name__ == "__main__":
    main()
