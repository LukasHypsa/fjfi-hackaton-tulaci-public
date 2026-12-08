"""End-to-end synthetic CT validation pipeline orchestrator.

Executes all 5 stages in order for one patient or the entire cohort:
    1. Load DICOM volumes as float32 SimpleITK images      (pipeline.step1_io)
    2. Detect changed ROI and crop via SimpleITK           (pipeline.step2_cropping)
    3. Rigidly register sCT onto pCT via SimpleITK         (pipeline.step3_registration)
    4. Compute HU difference map & quantitative metrics    (pipeline.step4_metrics)
    5. Render HU difference heatmaps                       (pipeline.step5_visualize)
then prints the terminal tables and writes the report files (pipeline.reporting):
    metrics_summary.csv, tissue_breakdown.csv, cohort_summary.png,
    hu_error_histograms.png and sct_validation_summary.pdf.

Threading model: Steps 1-4 release the GIL inside SimpleITK/NumPy, so several
patients run concurrently on worker threads. Step 5 (Matplotlib) always runs on
the main thread, because Matplotlib is not thread-safe on macOS/Windows.

Usage:
    uv run validate-sct                  # run all patients, write every output
    uv run validate-sct --patient 2      # run a single patient
    uv run validate-sct --no-report      # only metrics CSV + heatmaps (fastest)
    uv run validate-sct --save-volumes   # also write NIfTI volumes per patient
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import SimpleITK as sitk

from pipeline.case_summary import build_case_summary
from pipeline.concurrency import resolve_itk_threads, resolve_worker_count
from pipeline.constants import PIPELINE_VERSION
from pipeline.reporting import (
    CSV_FIELDNAMES,
    CohortAverages,
    PatientReport,
    compute_cohort_averages,
    print_summary,
    save_csv_summary,
    write_cohort_reports,
)
from pipeline.step1_io import (
    DEFAULT_IO_WORKERS,
    PatientPair,
    build_patient_arg_parser,
    discover_patients,
    find_patient,
    load_patient_pair,
)
from pipeline.step2_cropping import CropResult, crop_changed_roi
from pipeline.step3_registration import RegistrationResult, register_rigid
from pipeline.step4_metrics import (
    BODY_THRESHOLD_HU,
    ValidationMetrics,
    build_body_mask,
    evaluate_sct,
)
from pipeline.step5_visualize import save_difference_heatmap
from pipeline.volume_export import write_case_volumes

__all__ = [
    "CSV_FIELDNAMES",
    "PIPELINE_VERSION",
    "CohortAverages",
    "ComputedPatient",
    "ErrorCallback",
    "PatientReport",
    "ProgressCallback",
    "compute_cohort_averages",
    "compute_patient",
    "iter_computed",
    "main",
    "print_summary",
    "run_cohort",
    "run_patient",
    "save_csv_summary",
]


ProgressCallback = Callable[[int, str, float | None, str | None], None]
"""``progress(patient_id, stage, fraction_done | None, message | None)``."""

ErrorCallback = Callable[[PatientPair, BaseException], None]

# Fraction of a patient's progress bar reached when each stage *starts*.
# Registration dominates runtime, so it spans 0.35 -> 0.85 with per-iteration ticks.
_PROGRESS_LOAD = 0.05
_PROGRESS_CROP = 0.25
_PROGRESS_REGISTER_START = 0.35
_PROGRESS_REGISTER_SPAN = 0.50
_PROGRESS_EVALUATE = 0.88


# Peak RAM per patient is ~2-3 GB, so concurrency is capped regardless of CPU count.
@dataclass(frozen=True, slots=True)
class ComputedPatient:
    """Intermediate Steps 1-4 outputs handed to the main thread or viewer adapter.

    Attributes:
        stage_timings_s: Wall-clock seconds per stage (``load``, ``crop``,
            ``register``, ``evaluate``).
        full_pct: Uncropped pCT, only populated when ``include_context=True`` (the
            web viewer uses it to show the ROI inside the whole scan).
    """

    patient_id: int
    crop: CropResult
    registration: RegistrationResult
    hu_diff: sitk.Image
    metrics: ValidationMetrics
    compute_seconds: float
    stage_timings_s: dict[str, float] = field(default_factory=dict)
    full_pct: sitk.Image | None = None


@contextmanager
def _timed(timings: dict[str, float], stage: str) -> Iterator[None]:
    """Record the wall-clock duration of the ``with`` block into ``timings[stage]``."""
    start = time.perf_counter()
    try:
        yield
    finally:
        timings[stage] = round(time.perf_counter() - start, 3)


@contextmanager
def _itk_thread_limit(threads: int) -> Iterator[None]:
    """Temporarily cap SimpleITK's global thread pool across concurrent patients."""
    previous = sitk.ProcessObject.GetGlobalDefaultNumberOfThreads()
    sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(threads)
    try:
        yield
    finally:
        sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(previous)


def _registration_progress(
    patient_id: int, progress: ProgressCallback | None
) -> Callable[[int, int], None] | None:
    """Adapt *progress* into the ``(done, total)`` hook used by ``register_rigid``."""
    if progress is None:
        return None

    def on_iteration(done: int, total: int) -> None:
        fraction = _PROGRESS_REGISTER_START + _PROGRESS_REGISTER_SPAN * min(
            1.0, done / max(1, total)
        )
        progress(patient_id, "Registering", fraction, f"Iteration {done} of {total}")

    return on_iteration


def compute_patient(
    pair: PatientPair,
    *,
    io_workers: int = DEFAULT_IO_WORKERS,
    progress: ProgressCallback | None = None,
    include_context: bool = False,
) -> ComputedPatient:
    """Run Steps 1-4 (load, crop, register, metrics) for one patient.

    Args:
        pair: DICOM folders of the patient to process.
        io_workers: Threads used to decode DICOM slices in Step 1.
        progress: Optional callback receiving stage updates (see ``ProgressCallback``).
        include_context: Also return the uncropped pCT in ``ComputedPatient.full_pct``.

    Returns:
        A :class:`ComputedPatient` ready for Step 5 visualization.
    """

    def emit(stage: str, fraction: float, message: str | None) -> None:
        if progress is not None:
            progress(pair.patient_id, stage, fraction, message)

    start_time = time.perf_counter()
    timings: dict[str, float] = {}

    emit("Loading", _PROGRESS_LOAD, "Reading DICOM series")
    with _timed(timings, "load"):
        pct, sct = load_patient_pair(pair, max_workers=io_workers)

    emit("Cropping", _PROGRESS_CROP, "Detecting changed ROI")
    with _timed(timings, "crop"):
        crop = crop_changed_roi(pct, sct)

    emit("Registering", _PROGRESS_REGISTER_START, "Aligning sCT to pCT")
    with _timed(timings, "register"):
        registration = register_rigid(
            crop.fixed_pct,
            crop.moving_sct,
            on_iteration=_registration_progress(pair.patient_id, progress),
        )

    emit("Evaluating", _PROGRESS_EVALUATE, "Computing HU difference and metrics")
    with _timed(timings, "evaluate"):
        hu_diff, metrics = evaluate_sct(crop.fixed_pct, registration.registered_sct)

    emit("Done", 1.0, None)
    return ComputedPatient(
        patient_id=pair.patient_id,
        crop=crop,
        registration=registration,
        hu_diff=hu_diff,
        metrics=metrics,
        compute_seconds=time.perf_counter() - start_time,
        stage_timings_s=timings,
        full_pct=pct if include_context else None,
    )


def _save_patient_volumes(computed: ComputedPatient, output_dir: Path) -> Path:
    """Write the patient's cropped pCT, registered sCT, HU diff and body mask NIfTI."""
    out_dir = output_dir / "volumes" / f"patient_{computed.patient_id}"
    pct_zyx = sitk.GetArrayViewFromImage(computed.crop.fixed_pct)
    sct_zyx = sitk.GetArrayViewFromImage(computed.registration.registered_sct)
    write_case_volumes(
        out_dir,
        fixed_pct=computed.crop.fixed_pct,
        registered_sct=computed.registration.registered_sct,
        hu_diff=computed.hu_diff,
        body_mask_zyx=build_body_mask(
            pct_zyx, sct_zyx, body_threshold_hu=BODY_THRESHOLD_HU
        ),
    )
    return out_dir


def _finalize_patient(
    computed: ComputedPatient,
    output_dir: Path,
    *,
    save_volumes: bool = False,
) -> PatientReport:
    """Render the Step 5 heatmap (main thread only) and assemble a PatientReport.

    Also builds the case summary used by the PDF / chart / tissue CSV reports and,
    with *save_volumes*, writes the NIfTI volumes.
    """
    viz_start = time.perf_counter()
    heatmap_path = save_difference_heatmap(
        computed.crop.fixed_pct,
        computed.registration.registered_sct,
        computed.hu_diff,
        computed.metrics,
        output_dir / f"patient_{computed.patient_id}_heatmap.png",
        patient_id=computed.patient_id,
    )
    case_summary = build_case_summary(
        computed,
        case_id=str(computed.patient_id),
        label=f"Patient {computed.patient_id}",
    )
    if save_volumes:
        _save_patient_volumes(computed, output_dir)
    viz_seconds = time.perf_counter() - viz_start

    return PatientReport(
        patient_id=computed.patient_id,
        roi_volume_fraction=computed.crop.volume_fraction,
        translation_mm=computed.registration.translation_mm,
        rotation_deg=computed.registration.rotation_deg,
        metrics=computed.metrics,
        heatmap_path=heatmap_path,
        elapsed_seconds=computed.compute_seconds + viz_seconds,
        case_summary=case_summary,
    )


def run_patient(
    pair: PatientPair,
    output_dir: Path,
    *,
    io_workers: int = DEFAULT_IO_WORKERS,
    save_volumes: bool = False,
) -> PatientReport:
    """Execute the complete 5-step validation pipeline for a single patient."""
    computed = compute_patient(pair, io_workers=io_workers)
    return _finalize_patient(computed, output_dir, save_volumes=save_volumes)


def _resolve_worker_count(requested: int | None, patient_count: int) -> int:
    """Pick how many patients to process concurrently.

    Default: one worker per 4 CPU threads, capped at 3 to bound peak RAM
    (3 on 12+ thread CPUs, 2 on 8-thread CPUs, 1 on smaller hosts).
    """
    return resolve_worker_count(requested, patient_count)


def _yield_results(
    jobs: Iterable[tuple[PatientPair, Callable[[], ComputedPatient]]],
    on_error: ErrorCallback | None,
) -> Iterator[ComputedPatient]:
    """Yield each job's result; route failures to *on_error* or re-raise."""
    for pair, get_result in jobs:
        try:
            yield get_result()
        except Exception as exc:
            if on_error is None:
                raise
            on_error(pair, exc)


def iter_computed(
    pairs: list[PatientPair],
    *,
    workers: int | None = None,
    progress: ProgressCallback | None = None,
    include_context: bool = False,
    on_error: ErrorCallback | None = None,
) -> Iterator[ComputedPatient]:
    """Run Steps 1-4 across *pairs*, yielding each patient as soon as it finishes.

    With one worker, patients run lazily in order. With several, they run on a
    thread pool and are yielded in completion order (not input order).

    Args:
        pairs: Patients to process.
        workers: Concurrent patients (default: auto, see ``_resolve_worker_count``).
        progress: Optional per-stage progress callback.
        include_context: Keep the uncropped pCT on each result.
        on_error: If given, failed patients are reported here and skipped;
            otherwise the first failure is raised.
    """
    worker_count = _resolve_worker_count(workers, len(pairs))
    if worker_count == 0:
        return

    run = partial(compute_patient, progress=progress, include_context=include_context)

    if worker_count == 1:
        yield from _yield_results(
            ((pair, partial(run, pair)) for pair in pairs), on_error
        )
        return

    # Split CPU threads between concurrent patients for both ITK filters and DICOM IO.
    threads_per_worker = resolve_itk_threads(worker_count)
    with (
        _itk_thread_limit(threads_per_worker),
        ThreadPoolExecutor(max_workers=worker_count) as pool,
    ):
        future_to_pair = {
            pool.submit(run, pair, io_workers=threads_per_worker): pair
            for pair in pairs
        }
        jobs = (
            (future_to_pair[future], future.result)
            for future in as_completed(future_to_pair)
        )
        yield from _yield_results(jobs, on_error)


def run_cohort(
    pairs: list[PatientPair],
    output_dir: Path,
    *,
    workers: int | None = None,
    save_volumes: bool = False,
) -> list[PatientReport]:
    """Validate all *pairs* and return their reports sorted by patient ID.

    Each heatmap is rendered on the main thread as soon as that patient's Steps
    1-4 complete, so plotting overlaps with the remaining patients' compute.
    With *save_volumes*, NIfTI volumes go to ``output_dir/volumes/patient_<N>/``.
    """
    reports = [
        _finalize_patient(computed, output_dir, save_volumes=save_volumes)
        for computed in iter_computed(pairs, workers=workers)
    ]
    return sorted(reports, key=lambda report: report.patient_id)


def _parse_args() -> argparse.Namespace:
    parser = build_patient_arg_parser(
        "Run the end-to-end sCT validation pipeline.", default_patient=None
    )
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Concurrent worker threads (default: auto; use 1 for sequential).",
    )
    parser.add_argument(
        "--no-report",
        action="store_true",
        help=(
            "Skip the PDF report, cohort charts and tissue CSV "
            "(metrics_summary.csv and heatmaps are still written)."
        ),
    )
    parser.add_argument(
        "--save-volumes",
        action="store_true",
        help=(
            "Also write NIfTI volumes (cropped pCT, registered sCT, HU difference, "
            "body mask) to <output-dir>/volumes/patient_<N>/."
        ),
    )
    return parser.parse_args()


def main() -> None:
    """CLI entry point for end-to-end synthetic CT quality validation."""
    args = _parse_args()
    start_time = time.perf_counter()
    try:
        pairs = (
            [find_patient(args.patient, args.data_root)]
            if args.patient is not None
            else discover_patients(args.data_root)
        )
        reports = run_cohort(
            pairs,
            args.output_dir,
            workers=args.workers,
            save_volumes=args.save_volumes,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"Error: {exc}") from exc
    total_seconds = time.perf_counter() - start_time

    print_summary(reports, total_seconds)
    csv_path = save_csv_summary(reports, args.output_dir / "metrics_summary.csv")
    print(f"CSV summary:     {csv_path}")
    print(f"Heatmaps dir:    {args.output_dir}")
    if args.save_volumes:
        print(f"NIfTI volumes:   {args.output_dir / 'volumes'}")
    if args.no_report:
        return

    report_start = time.perf_counter()
    written = write_cohort_reports(reports, args.output_dir)
    report_seconds = time.perf_counter() - report_start
    print(f"Tissue CSV:      {written['tissue_csv']}")
    print(f"Cohort charts:   {written['cohort_summary_png']}")
    print(f"HU histograms:   {written['histograms_png']}")
    print(f"PDF report:      {written['pdf']}  ({report_seconds:.1f}s)")


if __name__ == "__main__":
    main()
