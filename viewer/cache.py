"""SHA-1 keyed disk cache for serialized NIfTI volumes, metrics, and heatmaps."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

# v4: tissue breakdown uses the lung-preserving mask; folder signature hashes
# file names, sizes, and mtimes; tre_mm removed from alignment metrics.
CACHE_SCHEMA_VERSION: int = 4

_REQUIRED_FILES: tuple[str, ...] = (
    "meta.json",
    "reference.nii.gz",
    "evaluated.nii.gz",
    "difference.nii.gz",
    "mask.nii.gz",
)

_ALLOWED_VOLUMES: dict[str, str] = {
    "reference": "reference.nii.gz",
    "evaluated": "evaluated.nii.gz",
    "difference": "difference.nii.gz",
    "mask": "mask.nii.gz",
    "context": "context.nii.gz",
}


def _folder_signature(folder: Path) -> str:
    """Fingerprint every visible file's name, size, and mtime for cache invalidation.

    Reading the DICOM contents would be too slow for large series, but hashing
    each file's metadata catches renamed, replaced, or resized slices even when
    the file count and newest timestamp stay the same.
    """
    resolved = folder.resolve()
    digest = hashlib.sha1()
    count = 0
    try:
        entries = sorted(resolved.iterdir(), key=lambda p: p.name)
        for entry in entries:
            if entry.name.startswith(".") or not entry.is_file():
                continue
            stat = entry.stat()
            digest.update(f"{entry.name}|{stat.st_size}|{stat.st_mtime_ns}\n".encode())
            count += 1
    except OSError:
        return f"{resolved}|missing"
    return f"{resolved}|{count}|{digest.hexdigest()}"


def compute_cache_key(pct_dir: Path, sct_dir: Path, pipeline_version: str) -> str:
    """Return a deterministic SHA-1 cache key for a DICOM pair and pipeline version."""
    payload = "\n".join(
        (
            f"schema={CACHE_SCHEMA_VERSION}",
            f"pipeline={pipeline_version}",
            f"pct={_folder_signature(pct_dir)}",
            f"sct={_folder_signature(sct_dir)}",
        )
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def case_cache_dir(cache_root: Path, cache_key: str) -> Path:
    """Return the subdirectory storing one cached validation case."""
    return cache_root / cache_key


def read_cached_meta(cache_root: Path, cache_key: str) -> dict[str, Any] | None:
    """Load cached ``meta.json`` when all required NIfTI files exist."""
    directory = case_cache_dir(cache_root, cache_key)
    if not all((directory / name).is_file() for name in _REQUIRED_FILES):
        return None
    try:
        data: dict[str, Any] = json.loads(
            (directory / "meta.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("schema_version") != CACHE_SCHEMA_VERSION:
        return None
    return data


def resolve_volume_file(
    cache_root: Path, cache_key: str, volume_name: str
) -> Path | None:
    """Resolve an allowed volume key to its cached ``.nii.gz`` file path."""
    filename = _ALLOWED_VOLUMES.get(volume_name)
    if filename is None:
        return None
    path = case_cache_dir(cache_root, cache_key) / filename
    return path if path.is_file() else None
