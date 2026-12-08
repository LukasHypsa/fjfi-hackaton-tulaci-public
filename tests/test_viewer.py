"""Unit and HTTP smoke tests for the standalone sCT validation viewer."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest

from pipeline.case_summary import (
    build_tissue_mask,
    compute_histogram,
    compute_tissue_breakdown,
)
from pipeline.pdf_report import build_summary_pdf
from viewer.analysis import (
    build_cohort_csv,
    ensure_heatmap_png,
    format_terminal_summary,
    run_validation,
)
from viewer.cache import compute_cache_key, read_cached_meta
from viewer.discovery import (
    ScanPair,
    build_single_pair,
    detect_root_subfolders,
    discover_cohort_pairs,
    resolve_dicom_dir,
)
from viewer.server import ViewerState, create_server


def _touch_dicoms(folder: Path, count: int = 3) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        (folder / f"IMG{i:04d}.dcm").write_bytes(b"DICM")
    return folder


def test_discover_cohort_pairs_matches_separate_folders_and_nested_series(
    tmp_path: Path,
) -> None:
    pct_root = tmp_path / "planning_scans"
    sct_root = tmp_path / "synthetic_scans"

    _touch_dicoms(pct_root / "pCT_2" / "series_uid_abc")
    _touch_dicoms(pct_root / "pCT_10" / "series_uid_xyz")
    _touch_dicoms(pct_root / "pCT_99" / "series_only_pct")

    _touch_dicoms(sct_root / "sCT_2")
    _touch_dicoms(sct_root / "sCT_10")
    _touch_dicoms(sct_root / "sCT_77")

    found = discover_cohort_pairs(pct_root, sct_root)

    assert [p.case_id for p in found.pairs] == ["2", "10"]
    assert [p.label for p in found.pairs] == ["Patient 2", "Patient 10"]
    assert found.pairs[0].pct_dir.name == "series_uid_abc"
    assert found.pairs[0].sct_dir.name == "sCT_2"
    assert found.unmatched_pct == ["pCT_99"]
    assert found.unmatched_sct == ["sCT_77"]


def test_discover_cohort_pairs_reports_duplicate_ids_instead_of_guessing(
    tmp_path: Path,
) -> None:
    pct_root = tmp_path / "pct"
    sct_root = tmp_path / "sct"
    _touch_dicoms(pct_root / "pCT_1")
    _touch_dicoms(pct_root / "pCT_2")
    _touch_dicoms(pct_root / "pCT_02")
    _touch_dicoms(pct_root / "pCT_3")
    _touch_dicoms(sct_root / "sCT_1")
    _touch_dicoms(sct_root / "sCT_01")
    _touch_dicoms(sct_root / "sCT_2")
    _touch_dicoms(sct_root / "sCT_3")

    found = discover_cohort_pairs(pct_root, sct_root)

    assert [p.case_id for p in found.pairs] == ["3"]
    assert found.unmatched_pct == []
    assert found.unmatched_sct == []
    assert len(found.ambiguous) == 2
    assert "sCT_01" in found.ambiguous[0] and "sCT_1" in found.ambiguous[0]
    assert "pCT_02" in found.ambiguous[1] and "pCT_2" in found.ambiguous[1]


def test_discover_cohort_pairs_falls_back_to_folder_name_matching(
    tmp_path: Path,
) -> None:
    pct_root = tmp_path / "ref"
    sct_root = tmp_path / "eval"
    _touch_dicoms(pct_root / "alpha")
    _touch_dicoms(sct_root / "ALPHA")

    found = discover_cohort_pairs(pct_root, sct_root)
    assert len(found.pairs) == 1
    assert found.pairs[0].label == "alpha"


def test_build_single_pair_resolves_nested_dicom_series(tmp_path: Path) -> None:
    pct = tmp_path / "caseA_pct"
    sct = tmp_path / "caseA_sct"
    _touch_dicoms(pct / "deep" / "series")
    _touch_dicoms(sct)

    pair = build_single_pair(pct, sct, label="Case A")
    assert pair.label == "Case A"
    assert pair.pct_dir == (pct / "deep" / "series").resolve()
    assert pair.sct_dir == sct.resolve()


def test_resolve_dicom_dir_rejects_empty_folder(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(FileNotFoundError):
        resolve_dicom_dir(empty)


def test_detect_root_subfolders_handles_canonical_and_custom_names(
    tmp_path: Path,
) -> None:
    canonical = tmp_path / "canon"
    (canonical / "pCT_Data").mkdir(parents=True)
    (canonical / "sCT_data (deformed)").mkdir(parents=True)
    assert detect_root_subfolders(canonical) == (
        (canonical / "pCT_Data").resolve(),
        (canonical / "sCT_data (deformed)").resolve(),
    )

    custom = tmp_path / "custom"
    (custom / "My_pCT_Set").mkdir(parents=True)
    (custom / "Generated_sCT").mkdir(parents=True)
    assert detect_root_subfolders(custom) == (
        (custom / "My_pCT_Set").resolve(),
        (custom / "Generated_sCT").resolve(),
    )


def test_tissue_breakdown_and_histogram_metrics() -> None:
    pct = np.array([[[-300.0, 20.0, 400.0, -1000.0]]], dtype=np.float32)
    diff = np.array([[[10.0, -20.0, 50.0, 0.0]]], dtype=np.float32)
    body = pct > -500.0

    tissue_mask = build_tissue_mask(pct, pct + diff)
    tissues = {t["key"]: t for t in compute_tissue_breakdown(pct, diff, tissue_mask)}
    assert tissues["lung"]["mae_hu"] == pytest.approx(10.0)
    assert tissues["soft_tissue"]["mae_hu"] == pytest.approx(20.0)
    assert tissues["soft_tissue"]["mean_error_hu"] == pytest.approx(-20.0)
    assert tissues["bone"]["mae_hu"] == pytest.approx(50.0)

    hist = compute_histogram(diff[body])
    assert sum(hist["counts"]) == 3


def test_tissue_breakdown_keeps_lung_and_partitions_mask() -> None:
    # Lung parenchyma (~-850 HU) sits below the -500 HU body threshold but must
    # still count in the lung band; outside air (-1000 HU) must not.
    pct = np.array([[[-850.0, -700.0, -1000.0, 40.0, 300.0]]], dtype=np.float32)
    sct = np.array([[[-830.0, -650.0, -1000.0, 60.0, 280.0]]], dtype=np.float32)
    diff = sct - pct

    mask = build_tissue_mask(pct, sct)
    tissues = {t["key"]: t for t in compute_tissue_breakdown(pct, diff, mask)}

    assert tissues["lung"]["voxel_count"] == 2
    assert tissues["lung"]["mae_hu"] == pytest.approx(35.0)
    assert sum(t["voxel_count"] for t in tissues.values()) == int(mask.sum())
    assert sum(t["share_pct"] for t in tissues.values()) == pytest.approx(100.0)


def test_build_cohort_csv_includes_mean_row() -> None:
    sample = [
        {
            "label": "Patient 1",
            "verdict": {"label": "Good"},
            "metrics": {
                "mae_hu": 40.0,
                "mean_error_hu": -2.0,
                "std_hu": 50.0,
                "rmse_hu": 60.0,
                "p95_abs_hu": 120.0,
                "psnr_db": 35.0,
                "ssim": 0.90,
                "translation_norm_mm": 1.5,
                "rotation_max_deg": 0.5,
                "roi_volume_pct": 20.0,
            },
            "tissue_breakdown": [
                {"key": "lung", "mae_hu": 60.0},
                {"key": "soft_tissue", "mae_hu": 25.0},
                {"key": "bone", "mae_hu": 80.0},
            ],
        },
        {
            "label": "Patient 2",
            "verdict": {"label": "Excellent"},
            "metrics": {
                "mae_hu": 20.0,
                "mean_error_hu": 2.0,
                "std_hu": 30.0,
                "rmse_hu": 40.0,
                "p95_abs_hu": 80.0,
                "psnr_db": 39.0,
                "ssim": 0.94,
                "translation_norm_mm": 0.5,
                "rotation_max_deg": 0.1,
                "roi_volume_pct": 30.0,
            },
            "tissue_breakdown": [
                {"key": "lung", "mae_hu": 40.0},
                {"key": "soft_tissue", "mae_hu": 15.0},
                {"key": "bone", "mae_hu": 60.0},
            ],
        },
    ]
    csv_text = build_cohort_csv(sample)
    lines = [line.strip() for line in csv_text.strip().splitlines()]
    assert len(lines) == 4
    assert lines[0].startswith("case,mae_hu,")
    assert lines[3].startswith("Cohort Mean,30.0,0.0,")

    pdf_bytes = build_summary_pdf([(sample[0], None), (sample[1], None)])
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 5_000

    summary_txt = format_terminal_summary(sample, 4.2)
    assert "Cohort Mean" in summary_txt
    assert "Best match: Patient 2" in summary_txt
    assert "Quality guide:" in summary_txt


def test_cache_key_changes_when_files_change(tmp_path: Path) -> None:
    pct = _touch_dicoms(tmp_path / "p")
    sct = _touch_dicoms(tmp_path / "s")
    key1 = compute_cache_key(pct, sct, "0.1.0")
    assert read_cached_meta(tmp_path / "cache", key1) is None

    (sct / "IMG9999.dcm").write_bytes(b"DICM")
    key2 = compute_cache_key(pct, sct, "0.1.0")
    assert key1 != key2


def test_cache_key_changes_when_file_replaced_with_same_count_and_mtime(
    tmp_path: Path,
) -> None:
    import os

    pct = _touch_dicoms(tmp_path / "p")
    sct = _touch_dicoms(tmp_path / "s")
    slice_path = sct / "IMG0001.dcm"
    stat = slice_path.stat()
    key1 = compute_cache_key(pct, sct, "0.1.0")

    # Same file count and timestamps, different content size.
    slice_path.write_bytes(b"DICM-replaced-slice")
    os.utime(slice_path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert compute_cache_key(pct, sct, "0.1.0") != key1


def test_http_server_smoke(tmp_path: Path) -> None:
    pct_root = tmp_path / "pCT"
    sct_root = tmp_path / "sCT"
    _touch_dicoms(pct_root / "pCT_1" / "series")
    _touch_dicoms(sct_root / "sCT_1")

    server, _ = create_server(port=0, cache_dir=tmp_path / "cache")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/") as resp:
            assert resp.status == 200
            assert b"sCT Validation" in resp.read()

        with urllib.request.urlopen(f"{base}/api/info") as resp:
            info = json.loads(resp.read().decode("utf-8"))
            assert "pipeline_version" in info

        req = urllib.request.Request(
            f"{base}/api/discover-cohort",
            data=json.dumps(
                {"pct_dir": str(pct_root), "sct_dir": str(sct_root)}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            discovered = json.loads(resp.read().decode("utf-8"))
            assert len(discovered["pairs"]) == 1
            assert discovered["pairs"][0]["label"] == "Patient 1"

        req_pair = urllib.request.Request(
            f"{base}/api/discover-pair",
            data=json.dumps(
                {
                    "pct_dir": str(pct_root / "pCT_1"),
                    "sct_dir": str(sct_root / "sCT_1"),
                    "label": "Solo Check",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_pair) as resp:
            pair_resp = json.loads(resp.read().decode("utf-8"))
            assert pair_resp["pair"]["label"] == "Solo Check"

        # Cross-site requests must be refused before any action runs.
        rejected = [
            # "Simple" cross-site POST without a JSON content type.
            urllib.request.Request(
                f"{base}/api/shutdown",
                data=b"{}",
                headers={"Content-Type": "text/plain"},
                method="POST",
            ),
            # Foreign Origin.
            urllib.request.Request(
                f"{base}/api/shutdown",
                data=b"{}",
                headers={
                    "Content-Type": "application/json",
                    "Origin": "http://evil.example",
                },
                method="POST",
            ),
            # DNS-rebinding style Host header.
            urllib.request.Request(
                f"{base}/api/cases", headers={"Host": f"evil.example:{port}"}
            ),
        ]
        for bad in rejected:
            with pytest.raises(urllib.error.HTTPError) as excinfo:
                urllib.request.urlopen(bad)
            assert excinfo.value.code in (403, 415)

        # Same-origin requests still work after the rejections.
        with urllib.request.urlopen(
            urllib.request.Request(
                f"{base}/api/cases", headers={"Origin": f"http://127.0.0.1:{port}"}
            )
        ) as resp:
            assert resp.status == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)


@contextmanager
def _serving(tmp_path: Path) -> Iterator[tuple[str, ViewerState]]:
    """Run a viewer server on a free port; yield its base URL and state."""
    srv, state = create_server(port=0, cache_dir=tmp_path / "cache")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}", state
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=3.0)


def _post(base: str, path: str, body: bytes) -> urllib.request.Request:
    return urllib.request.Request(
        f"{base}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/api/nope", None, 404),
        ("/static/%2e%2e/server.py", None, 404),
        ("/api/cases/missing", None, 404),
        ("/api/cases/missing/volumes/reference", None, 404),
        ("/api/cases/missing/heatmap.png", None, 404),
        ("/api/runs/missing/events", None, 404),
        ("/api/export/csv", None, 400),
        ("/api/export/pdf", None, 400),
        ("/api/nope", b"{}", 404),
        ("/api/runs", b"{", 400),
        ("/api/runs", b"[1]", 400),
        ("/api/runs", b'{"pairs": []}', 400),
        ("/api/runs", b'{"pairs": [{"case_id": "1"}]}', 400),
        ("/api/autofill-root", b"{}", 400),
        ("/api/discover-cohort", b"{}", 400),
        ("/api/discover-pair", b"{}", 400),
    ],
)
def test_server_routes_reply_with_json_errors(
    tmp_path: Path, path: str, body: bytes | None, status: int
) -> None:
    with _serving(tmp_path) as (base, _):
        req = urllib.request.Request(f"{base}{path}")
        if body is not None:
            req = _post(base, path, body)
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(req, timeout=5.0)
        assert excinfo.value.code == status
        assert json.loads(excinfo.value.read())["detail"]


def test_server_serves_static_files_with_charset(tmp_path: Path) -> None:
    with _serving(tmp_path) as (base, _):
        url = f"{base}/static/js/state.js"
        with urllib.request.urlopen(url, timeout=5.0) as resp:
            assert resp.status == 200
            assert "charset=utf-8" in resp.headers["Content-Type"]
            assert b"export function escapeHtml" in resp.read()


def test_run_events_replay_history_after_the_run_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from viewer import server

    def _fail_every_case(specs, on_progress, _on_case) -> None:
        for spec in specs:
            on_progress(spec.case_id, "Failed", None, "boom", "Traceback: boom")

    monkeypatch.setattr(server, "run_validation", _fail_every_case)
    pair = {
        "case_id": "1",
        "label": "Patient 1",
        "pct_dir": str(tmp_path / "p"),
        "sct_dir": str(tmp_path / "s"),
    }
    with _serving(tmp_path) as (base, state):
        body = json.dumps({"pairs": [pair]}).encode("utf-8")
        with urllib.request.urlopen(
            _post(base, "/api/runs", body), timeout=5.0
        ) as resp:
            run_id = json.loads(resp.read())["run_id"]
        _wait_for_run(state, run_id)

        events_url = f"{base}/api/runs/{run_id}/events"
        with urllib.request.urlopen(events_url, timeout=5.0) as resp:
            assert resp.headers["Content-Type"].startswith("text/event-stream")
            stream = resp.read().decode("utf-8")
        assert "event: progress" in stream
        assert '"state": "failed"' in stream
        assert stream.rstrip().splitlines()[-2] == "event: finished"

        with urllib.request.urlopen(f"{base}/api/cases", timeout=5.0) as resp:
            cases = json.loads(resp.read())
        assert cases["running"] is False
        assert cases["cases"][0]["error"] == "boom"


def test_shutdown_route_answers_then_calls_the_shutdown_callback(
    tmp_path: Path,
) -> None:
    with _serving(tmp_path) as (base, state):
        called = threading.Event()
        state.shutdown_callback = called.set
        with urllib.request.urlopen(
            _post(base, "/api/shutdown", b"{}"), timeout=5.0
        ) as resp:
            assert json.loads(resp.read()) == {"status": "shutting_down"}
        assert called.wait(timeout=5.0)


def test_pick_directory_reports_missing_tkinter_instead_of_hanging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import queue
    import sys

    from viewer import paths

    # A private request queue and a fresh worker thread for this test only.
    monkeypatch.setattr(paths, "_DIALOG_QUEUE", queue.Queue())
    monkeypatch.setattr(paths, "_DIALOG_THREAD_STARTED", False)
    monkeypatch.setitem(sys.modules, "tkinter", None)  # import now fails

    result: dict[str, object] = {}

    def _call() -> None:
        try:
            result["path"] = paths.pick_directory("Pick", None)
        except paths.FolderDialogUnavailableError as exc:
            result["error"] = exc

    caller = threading.Thread(target=_call, daemon=True)
    caller.start()
    caller.join(timeout=5.0)
    assert not caller.is_alive(), "pick_directory hung without tkinter"
    assert "unavailable" in str(result["error"])


def test_pick_folder_endpoint_returns_error_when_dialog_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from viewer import paths, server

    def _unavailable(**_: object) -> None:
        raise paths.FolderDialogUnavailableError("No dialog here.")

    monkeypatch.setattr(server, "pick_directory", _unavailable)
    srv, _ = create_server(port=0, cache_dir=tmp_path / "cache")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{srv.server_address[1]}/api/pick-folder",
            data=b'{"title": "Pick"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(req, timeout=5.0)
        assert excinfo.value.code == 503
        assert json.loads(excinfo.value.read())["detail"] == "No dialog here."
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=3.0)


def _wait_for_run(state: ViewerState, run_id: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while state.runs[run_id].active:
        assert time.monotonic() < deadline, "validation run did not finish"
        time.sleep(0.02)


def test_run_crash_keeps_traceback_and_prunes_finished_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from viewer import server

    def _crash(*_: object, **__: object) -> None:
        raise RuntimeError("pipeline exploded")

    monkeypatch.setattr(server, "run_validation", _crash)
    state = ViewerState(cache_dir=tmp_path / "cache")
    spec = ScanPair(
        case_id="1", label="Patient 1", pct_dir=tmp_path / "p", sct_dir=tmp_path / "s"
    )

    first = state.start_run([spec])
    _wait_for_run(state, first)
    case = state.summarize_case(state.cases["1"])
    assert case["state"] == "failed"
    assert case["error"] == "RuntimeError: pipeline exploded"
    assert "Traceback" in case["error_detail"]
    assert "pipeline exploded" in case["error_detail"]

    second = state.start_run([spec])
    _wait_for_run(state, second)
    assert list(state.runs) == [second]


def test_run_validation_isolates_a_case_whose_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from viewer import analysis

    def _fake_iter_computed(patient_pairs, **_: object):
        for pair in patient_pairs:
            yield SimpleNamespace(patient_id=pair.patient_id)

    monkeypatch.setattr(analysis, "iter_computed", _fake_iter_computed)
    specs = [
        ScanPair(case_id=str(i), label=f"P{i}", pct_dir=tmp_path, sct_dir=tmp_path)
        for i in (1, 2, 3)
    ]
    progress: list[tuple[str, str]] = []
    saved: list[str] = []

    def _on_case(spec: ScanPair, _computed: object) -> None:
        if spec.case_id == "2":
            raise OSError("disk full")
        saved.append(spec.case_id)

    run_validation(
        specs,
        lambda case_id, stage, *_: progress.append((case_id, stage)),
        _on_case,
    )

    assert saved == ["1", "3"]
    assert progress == [("2", "Failed")]


def test_ensure_heatmap_png_regenerates_when_stale(tmp_path: Path) -> None:
    import os

    import SimpleITK as sitk

    case_dir = tmp_path / "case_1"
    case_dir.mkdir()
    arr = np.full((6, 16, 16), -1000.0, dtype=np.float32)
    arr[:, 4:12, 4:12] = 50.0
    img = sitk.GetImageFromArray(arr)
    for name in ("reference.nii.gz", "evaluated.nii.gz", "difference.nii.gz"):
        sitk.WriteImage(img, str(case_dir / name))

    meta = {
        "case_id": "1",
        "metrics": {
            "mae_hu": 10.0,
            "mean_error_hu": 0.0,
            "std_hu": 12.0,
            "rmse_hu": 12.0,
            "p95_abs_hu": 20.0,
            "psnr_db": 40.0,
            "ssim": 0.95,
            "body_voxels": 384,
        },
    }
    meta_path = case_dir / "meta.json"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    # Create a fake stale PNG with an older mtime than meta.json
    png_path = case_dir / "heatmap.png"
    png_path.write_bytes(b"STALE")
    older_time = meta_path.stat().st_mtime - 60.0
    os.utime(png_path, (older_time, older_time))

    regenerated = ensure_heatmap_png(case_dir, meta)
    assert regenerated == png_path
    assert png_path.read_bytes().startswith(b"\x89PNG")
