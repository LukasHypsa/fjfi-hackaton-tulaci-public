"""Shared worker sizing for cohort validation."""

from __future__ import annotations

import os

MAX_DEFAULT_WORKERS = 3
CPU_THREADS_PER_WORKER = 4


def resolve_worker_count(
    requested: int | None,
    patient_count: int,
) -> int:
    """Resolve the number of patient workers for a cohort."""
    if requested is not None and requested <= 0:
        raise ValueError(f"workers must be > 0, got {requested}")

    cpu_count = os.cpu_count() or 4
    default = min(
        MAX_DEFAULT_WORKERS,
        max(1, cpu_count // CPU_THREADS_PER_WORKER),
    )
    return min(max(0, patient_count), requested or default)


def resolve_itk_threads(worker_count: int) -> int:
    """Split available CPU threads across patient workers."""
    if worker_count <= 0:
        raise ValueError(f"worker_count must be > 0, got {worker_count}")
    return max(1, (os.cpu_count() or 4) // worker_count)
