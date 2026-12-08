"""Re-score the best Optuna candidates on unchanged-anatomy alignment.

The search objective (``search_best_rir_strategy.py``) measured ground-truth error
only inside each synthetic case's *changed* region. A strategy can lower that by
nudging the whole body toward the warped organ, which misaligns the unchanged
anatomy (seen on Patient 5's skull). This script re-runs a shortlist of
candidates and adds, from the same ground-truth fields:

* **unchanged-anatomy error**: mean distance to the true position over body
  points the organ warp did not move (truth = global rigid offset or identity);
* **whole-body error** over all body points;
* the original changed-region error, rigid-offset error and the 5-patient HU metrics.

Usage::

    python -m scripts.rescore_strategies --study-db results/full/study.db \
        --cache-dir cache --output-dir outputs/strategy_search --workers 8
"""

from __future__ import annotations

import argparse
import csv
import json
import multiprocessing as mp
import sqlite3
import time
from pathlib import Path
from typing import Any

import numpy as np

from scripts.ground_truth_cases import (
    body_errors,
    ground_truth_errors,
    load_ground_truth_cache,
)
from scripts.search_best_rir_strategy import (
    IntensitySettings,
    StrategyConfig,
    _configure_threads,
    evaluate_patient,
    family_of,
    load_cache,
    register_with_strategy,
)

STUDIES = {"phase1_strategy_search": 1, "phase2_winner_polish": 2}
REGISTRATION_BUDGET_S = 180.0
_STATE: dict[str, Any] = {}


def config_from_flat(flat: dict[str, Any]) -> StrategyConfig:
    """Inverse of :meth:`StrategyConfig.to_flat`."""
    intensity = None
    if flat["intensity_mode"] == "intensity":
        fields = set(IntensitySettings.__dataclass_fields__)
        values = {key: value for key, value in flat.items() if key in fields}
        values["shrink_factors"] = tuple(values["shrink_factors"])
        values["smoothing_sigmas"] = tuple(values["smoothing_sigmas"])
        intensity = IntensitySettings(**values)
    return StrategyConfig(
        flat["center_mode"], flat["contour_mode"], intensity, flat["fine_refine_mode"]
    )


def _finished_trials(db_path: Path) -> list[dict[str, Any]]:
    """Read completed gate-passing trials with their search-time scores."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    trials = []
    query = """select s.study_name, t.number, t.trial_id from trials t
               join studies s on s.study_id = t.study_id where t.state = 'COMPLETE'"""
    for study, number, trial_id in con.execute(query):
        attrs = {
            key: json.loads(value)
            for key, value in con.execute(
                "select key, value_json from trial_user_attributes where trial_id=?",
                (trial_id,),
            )
        }
        if not attrs.get("passes_gate") or "gt_mean_tre_mm" not in attrs:
            continue
        flat = json.loads(attrs["config_json"])
        trials.append(
            {
                "phase": STUDIES[study],
                "number": number,
                "label": attrs.get("anchor_label") or "",
                "family": family_of(flat),
                "config_json": attrs["config_json"],
                "search_tre_mm": attrs["gt_mean_tre_mm"],
            }
        )
    return trials


def select_candidates(
    db_path: Path, top_n: int, per_family: int
) -> list[dict[str, Any]]:
    """All gate-passing anchors, the *top_n* overall and *per_family* per family."""
    trials = sorted(_finished_trials(db_path), key=lambda t: t["search_tre_mm"])
    chosen = [t for t in trials if t["label"]] + trials[:top_n]
    for family in {t["family"] for t in trials}:
        chosen += [t for t in trials if t["family"] == family][:per_family]
    unique: dict[str, dict[str, Any]] = {}
    for trial in chosen:
        unique.setdefault(trial["config_json"], trial)
    return list(unique.values())


def _init_worker(cache_dir: Path, threads: int) -> None:
    _configure_threads(threads)
    _STATE["cache_dir"] = cache_dir
    _STATE["patients"], _ = load_cache(cache_dir)
    _STATE["gt"] = load_ground_truth_cache(cache_dir)


def score_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    """Re-run one candidate on all ground-truth cases and the 5 patients."""
    config = config_from_flat(json.loads(candidate["config_json"]))
    per_case = []
    gt_seconds = 0.0
    for case in _STATE["gt"]:
        run = register_with_strategy(
            case.fixed, case.moving, config, REGISTRATION_BUDGET_S
        )
        gt_seconds += run.seconds
        changed, rigid = ground_truth_errors(case, run.transform)
        unchanged, body = body_errors(_STATE["cache_dir"], case.name, run.transform)
        per_case.append((changed, rigid, unchanged, body))
    errors = np.asarray(per_case)

    patient: dict[str, float] = {}
    patient_seconds = 0.0
    for patient_id, case in sorted(_STATE["patients"].items()):
        start = time.perf_counter()
        metrics, _ = evaluate_patient(case, config, REGISTRATION_BUDGET_S)
        patient_seconds += time.perf_counter() - start
        patient[f"p{patient_id}_rmse_hu"] = metrics.rmse_hu
        patient[f"p{patient_id}_mae_hu"] = metrics.mae_hu

    return {
        "phase": candidate["phase"],
        "number": candidate["number"],
        "label": candidate["label"],
        "family": candidate["family"],
        "changed_region_tre_mm": float(errors[:, 0].mean()),
        "unchanged_anatomy_error_mm": float(errors[:, 2].mean()),
        "unchanged_anatomy_worst_case_mm": float(errors[:, 2].max()),
        "whole_body_error_mm": float(errors[:, 3].mean()),
        "rigid_offset_error_mm": float(errors[:, 1].mean()),
        "mean_rmse_hu": float(np.mean([v for k, v in patient.items() if "rmse" in k])),
        "mean_mae_hu": float(np.mean([v for k, v in patient.items() if "mae" in k])),
        **patient,
        "time_5_patients_s": patient_seconds,
        "time_per_gt_case_s": gt_seconds / len(errors),
        "config_json": candidate["config_json"],
    }


def write_outputs(rows: list[dict[str, Any]], output_dir: Path) -> None:
    """Write the CSV and a Markdown summary sorted by unchanged-anatomy error."""
    rows = sorted(rows, key=lambda r: r["unchanged_anatomy_error_mm"])
    with (output_dir / "rescore_unchanged_anatomy.csv").open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    header = (
        "| Candidate | Family | Unchanged anatomy (mm) | Worst case (mm) | "
        "Changed region (mm) | Whole body (mm) | Rigid offset (mm) | RMSE (HU) | "
        "MAE (HU) | P5 MAE (HU) | Time 5 patients (s) |"
    )
    lines = [
        "# Re-score: unchanged-anatomy alignment (ground truth, 32 cases)",
        "",
        header,
        "|---" * 11 + "|",
    ]
    for row in rows:
        name = row["label"] or f"Phase {row['phase']} #{row['number']}"
        lines.append(
            f"| {name} | {row['family']} | {row['unchanged_anatomy_error_mm']:.3f} | "
            f"{row['unchanged_anatomy_worst_case_mm']:.2f} | "
            f"{row['changed_region_tre_mm']:.3f} | {row['whole_body_error_mm']:.3f} | "
            f"{row['rigid_offset_error_mm']:.3f} | {row['mean_rmse_hu']:.2f} | "
            f"{row['mean_mae_hu']:.2f} | {row['p5_mae_hu']:.1f} | "
            f"{row['time_5_patients_s']:.1f} |"
        )
    (output_dir / "rescore_unchanged_anatomy.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    print("\n".join(lines), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--study-db", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--top-n", type=int, default=12)
    parser.add_argument("--per-family", type=int, default=2)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--threads", type=int, default=32)
    args = parser.parse_args()

    candidates = select_candidates(args.study_db, args.top_n, args.per_family)
    print(f"Re-scoring {len(candidates)} candidates", flush=True)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    threads = max(1, args.threads // args.workers)
    context = mp.get_context("spawn")
    with context.Pool(
        args.workers, initializer=_init_worker, initargs=(args.cache_dir, threads)
    ) as pool:
        rows = []
        for row in pool.imap_unordered(score_candidate, candidates):
            rows.append(row)
            print(
                f"  done {len(rows)}/{len(candidates)}: {row['family']} "
                f"unchanged {row['unchanged_anatomy_error_mm']:.3f} mm",
                flush=True,
            )
    write_outputs(rows, args.output_dir)


if __name__ == "__main__":
    main()
