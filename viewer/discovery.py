"""Flexible DICOM pair discovery for both two-folder cohorts and single pairs."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

_NUMERIC_ID_RE = re.compile(r"(\d+)(?!.*\d)")
_SLUG_RE = re.compile(r"[^a-zA-Z0-9]+")


@dataclass(frozen=True, slots=True)
class ScanPair:
    """Resolved planning CT and synthetic CT DICOM folder pair."""

    case_id: str
    label: str
    pct_dir: Path
    sct_dir: Path


@dataclass(frozen=True, slots=True)
class CohortDiscovery:
    """Matched pairs plus any unmatched folder names from two-folder scanning.

    ``ambiguous`` lists groups of folders that share one patient ID on either
    side and were therefore not paired.
    """

    pairs: list[ScanPair]
    unmatched_pct: list[str]
    unmatched_sct: list[str]
    ambiguous: list[str] = field(default_factory=list)


def _is_visible_dir(path: Path) -> bool:
    """Return True for non-hidden directories (skips macOS metadata dirs)."""
    return path.is_dir() and not path.name.startswith(".")


def _count_dicom_candidates(folder: Path) -> int:
    """Count candidate DICOM slice files directly inside *folder*."""
    count = 0
    try:
        for entry in folder.iterdir():
            if (
                entry.is_file()
                and not entry.name.startswith(".")
                and entry.suffix.lower() in ("", ".dcm")
            ):
                count += 1
    except OSError:
        return 0
    return count


def resolve_dicom_dir(folder: Path, *, max_depth: int = 4) -> Path:
    """Locate the directory directly containing DICOM slices inside *folder*.

    Handles both flat DICOM folders (e.g. ``sCT_1/*.dcm``) and nested series
    folders (e.g. ``pCT_1/<series-uid>/*.dcm``). When multiple subfolders exist,
    picks the leaf directory with the highest DICOM slice count.

    Raises:
        FileNotFoundError: If *folder* does not exist or contains no DICOM files.
    """
    resolved = folder.expanduser().resolve()
    if not resolved.is_dir():
        raise FileNotFoundError(f"Folder does not exist: {resolved}")

    if _count_dicom_candidates(resolved) > 0:
        return resolved

    best_dir: Path | None = None
    best_count = 0
    # Breadth-first search, so shallower series folders are found first.
    queue: deque[tuple[Path, int]] = deque([(resolved, 0)])
    while queue:
        current, depth = queue.popleft()
        if depth >= max_depth:
            continue
        try:
            subdirs = sorted(
                (child for child in current.iterdir() if _is_visible_dir(child)),
                key=lambda p: p.name.casefold(),
            )
        except OSError:
            continue
        for sub in subdirs:
            count = _count_dicom_candidates(sub)
            if count > best_count:
                best_count = count
                best_dir = sub
            elif count == 0:
                queue.append((sub, depth + 1))

    if best_dir is None:
        raise FileNotFoundError(f"No DICOM slice files (.dcm) found inside {resolved}.")
    return best_dir


def _extract_match_key(folder_name: str) -> tuple[str, int | str]:
    """Build a pairing key preferring trailing numeric IDs, else normalized name."""
    match = _NUMERIC_ID_RE.search(folder_name)
    if match:
        return ("num", int(match.group(1)))
    return ("name", folder_name.strip().casefold())


def _key_sort_order(key: tuple[str, int | str]) -> tuple[int, int | str]:
    """Sort numeric IDs naturally first, then name-based keys alphabetically."""
    kind, val = key
    return (0, val) if kind == "num" else (1, str(val))


def _describe_key(key: tuple[str, int | str]) -> str:
    """Human-readable description of a pairing key for warnings."""
    kind, val = key
    return f"number {val}" if kind == "num" else f"name '{val}'"


def _group_by_key(base: Path) -> dict[tuple[str, int | str], list[Path]]:
    """Group the visible subfolders of *base* by their pairing key."""
    groups: dict[tuple[str, int | str], list[Path]] = {}
    subs = sorted(
        (p for p in base.iterdir() if _is_visible_dir(p)),
        key=lambda p: p.name.casefold(),
    )
    for sub in subs:
        groups.setdefault(_extract_match_key(sub.name), []).append(sub)
    return groups


def _make_label(key: tuple[str, int | str], pct_name: str) -> tuple[str, str]:
    """Return ``(case_id, display_label)`` for a matched folder pair."""
    kind, val = key
    if kind == "num":
        return str(val), f"Patient {val}"
    slug = _SLUG_RE.sub("_", pct_name).strip("_").lower() or "case"
    return slug, pct_name


def detect_root_subfolders(root: Path) -> tuple[Path, Path] | None:
    """Auto-detect ``(pct_folder, sct_folder)`` inside a dataset root directory.

    Checks the canonical Task 3 folder names first (``pCT_Data`` and
    ``sCT_data (deformed)``), then falls back to case-insensitive ``pct`` /
    ``sct`` subfolder name heuristics.
    """
    resolved = root.expanduser().resolve()
    if not resolved.is_dir():
        return None

    canonical_pct = resolved / "pCT_Data"
    canonical_sct = resolved / "sCT_data (deformed)"
    if canonical_pct.is_dir() and canonical_sct.is_dir():
        return canonical_pct, canonical_sct

    subdirs = [p for p in sorted(resolved.iterdir()) if _is_visible_dir(p)]
    pct_candidates = [p for p in subdirs if "pct" in p.name.casefold()]
    sct_candidates = [p for p in subdirs if "sct" in p.name.casefold()]
    if len(pct_candidates) == 1 and len(sct_candidates) == 1:
        return pct_candidates[0], sct_candidates[0]
    return None


def discover_cohort_pairs(pct_root: Path, sct_root: Path) -> CohortDiscovery:
    """Match patient subfolders across separate *pct_root* and *sct_root* directories.

    Args:
        pct_root: Directory containing one subfolder per planning CT patient.
        sct_root: Directory containing one subfolder per synthetic CT patient.

    Returns:
        :class:`CohortDiscovery` containing matched pairs sorted naturally plus
        any unmatched subfolder names.

    Raises:
        FileNotFoundError: If either directory does not exist.
        ValueError: If no matching pairs can be found.
    """
    pct_base = pct_root.expanduser().resolve()
    sct_base = sct_root.expanduser().resolve()
    if not pct_base.is_dir():
        raise FileNotFoundError(f"pCT folder does not exist: {pct_base}")
    if not sct_base.is_dir():
        raise FileNotFoundError(f"sCT folder does not exist: {sct_base}")

    pct_by_key = _group_by_key(pct_base)
    sct_by_key = _group_by_key(sct_base)

    unmatched_pct: list[str] = []
    unmatched_sct: list[str] = []
    ambiguous: list[str] = []
    raw_matches: list[tuple[tuple[str, int | str], Path, Path]] = []

    for key in sorted(set(pct_by_key) | set(sct_by_key), key=_key_sort_order):
        pct_group = pct_by_key.get(key, [])
        sct_group = sct_by_key.get(key, [])
        if not sct_group:
            unmatched_pct.extend(p.name for p in pct_group)
        elif not pct_group:
            unmatched_sct.extend(s.name for s in sct_group)
        elif len(pct_group) == 1 and len(sct_group) == 1:
            raw_matches.append((key, pct_group[0], sct_group[0]))
        else:
            # Several folders share one ID (e.g. sCT_1 and sCT_01): pairing any
            # of them would be a guess, so report them instead.
            names = ", ".join(p.name for p in (*pct_group, *sct_group))
            ambiguous.append(f"{names} (same {_describe_key(key)})")

    pairs: list[ScanPair] = []
    used_ids: set[str] = set()
    for key, pct_sub, sct_sub in raw_matches:
        case_id, label = _make_label(key, pct_sub.name)
        unique_id = case_id
        suffix = 2
        while unique_id in used_ids:
            unique_id = f"{case_id}_{suffix}"
            suffix += 1
        used_ids.add(unique_id)

        pct_dicom = resolve_dicom_dir(pct_sub)
        sct_dicom = resolve_dicom_dir(sct_sub)
        pairs.append(
            ScanPair(
                case_id=unique_id,
                label=label,
                pct_dir=pct_dicom,
                sct_dir=sct_dicom,
            )
        )

    if not pairs:
        hint = f" Ambiguous folders: {'; '.join(ambiguous)}." if ambiguous else ""
        raise ValueError(
            "No matching pCT/sCT patient subfolders found. "
            "Check that both folders contain patient subfolders with matching "
            "numbers or names (e.g. pCT_1 and sCT_1), or switch to Single Pair mode."
            + hint
        )

    return CohortDiscovery(
        pairs=pairs,
        unmatched_pct=unmatched_pct,
        unmatched_sct=unmatched_sct,
        ambiguous=ambiguous,
    )


def build_single_pair(
    pct_folder: Path,
    sct_folder: Path,
    *,
    label: str = "",
) -> ScanPair:
    """Validate and resolve a single user-selected pCT/sCT DICOM pair."""
    pct_dicom = resolve_dicom_dir(pct_folder)
    sct_dicom = resolve_dicom_dir(sct_folder)
    clean_label = label.strip() or f"{pct_folder.name} vs {sct_folder.name}"
    slug = _SLUG_RE.sub("_", clean_label).strip("_").lower() or "pair"
    return ScanPair(
        case_id=f"pair_{slug[:32]}",
        label=clean_label,
        pct_dir=pct_dicom,
        sct_dir=sct_dicom,
    )
