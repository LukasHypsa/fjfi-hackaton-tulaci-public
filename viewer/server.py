"""Lightweight stdlib HTTP + SSE server powering the standalone sCT viewer.

Routes (JSON unless noted):

* ``GET /`` and ``GET /static/<path>``: the offline front end.
* ``GET /api/info``: versions and the auto-detected dataset folders.
* ``GET /api/cases``: summaries of the current session's cases.
* ``GET /api/cases/<id>``: one finished case's full metadata.
* ``GET /api/cases/<id>/volumes/<name>``: a cached NIfTI volume (gzip).
* ``GET /api/cases/<id>/heatmap.png``: the diagnostic heatmap download.
* ``GET /api/runs/<id>/events``: Server-Sent Events progress stream.
* ``GET /api/export/csv`` and ``GET /api/export/pdf``: cohort downloads.
* ``POST /api/pick-folder``, ``/api/autofill-root``, ``/api/discover-cohort``,
  ``/api/discover-pair``, ``/api/runs``, ``/api/shutdown``.
"""

from __future__ import annotations

import json
import mimetypes
import os
import queue
import shutil
import threading
import time
import traceback
import urllib.parse
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pipeline.pdf_report import build_summary_pdf
from pipeline.run import PIPELINE_VERSION, ComputedPatient
from viewer import __version__ as VIEWER_VERSION
from viewer.analysis import (
    build_cohort_csv,
    cached_heatmap_path,
    ensure_heatmap_png,
    format_terminal_summary,
    run_validation,
    serialize_computed_case,
)
from viewer.cache import (
    case_cache_dir,
    compute_cache_key,
    read_cached_meta,
    resolve_volume_file,
)
from viewer.discovery import (
    ScanPair,
    build_single_pair,
    detect_root_subfolders,
    discover_cohort_pairs,
)
from viewer.paths import (
    FolderDialogUnavailableError,
    default_cache_dir,
    default_dataset_root,
    pick_directory,
    static_dir,
)

# Prevent Windows registry quirks from serving JS modules as text/plain.
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")

# Host names under which the browser may legitimately reach this loopback server.
_LOOPBACK_NAMES: tuple[str, ...] = ("127.0.0.1", "localhost", "[::1]")
# Largest rejected request body that is read and dropped before replying.
_MAX_DISCARD_BYTES: int = 1 << 20
# Seconds between SSE keep-alive comments while a run is quiet.
_SSE_KEEPALIVE_S: float = 15.0

# One Server-Sent Event: (event name, JSON payload).
SseFrame = tuple[str, dict[str, Any]]


@dataclass
class _CaseRuntime:
    """Mutable per-case progress and result record for the active session."""

    spec: ScanPair
    cache_key: str
    state: str = "queued"
    stage: str = "Queued"
    fraction: float | None = 0.0
    message: str | None = None
    started_at: float | None = None
    elapsed_s: float = 0.0
    error: str | None = None
    error_detail: str | None = None
    meta: dict[str, Any] | None = None


@dataclass
class _RunSession:
    """Tracks one active or completed background validation run and SSE clients.

    ``subscribers`` get every new frame; ``None`` tells them the run finished.
    """

    run_id: str
    started_at: float
    active: bool = True
    history: list[SseFrame] = field(default_factory=list)
    subscribers: list[queue.Queue[SseFrame | None]] = field(default_factory=list)


class ViewerState:
    """Thread-safe session state shared across HTTP handler threads."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir: Path = (cache_dir or default_cache_dir()).resolve()
        self.static_root: Path = static_dir().resolve()
        self.lock = threading.Lock()
        self.cases: dict[str, _CaseRuntime] = {}
        self.active_run: _RunSession | None = None
        self.runs: dict[str, _RunSession] = {}
        self.shutdown_callback: Callable[[], None] | None = None

    # --- SSE broadcasting -------------------------------------------------------

    def _emit(
        self, session: _RunSession, event_name: str, payload: dict[str, Any]
    ) -> None:
        frame = (event_name, payload)
        with self.lock:
            session.history.append(frame)
            for sub in session.subscribers:
                sub.put(frame)

    def _finish(self, session: _RunSession, payload: dict[str, Any]) -> None:
        frame = ("finished", payload)
        with self.lock:
            session.active = False
            session.history.append(frame)
            for sub in session.subscribers:
                sub.put(frame)
                sub.put(None)
            self.active_run = None

    # --- Case summaries ---------------------------------------------------------

    def summarize_case(self, rt: _CaseRuntime) -> dict[str, Any]:
        """Build the lightweight case summary used by the sidebar and overview."""
        meta = rt.meta
        elapsed = rt.elapsed_s
        if meta and not elapsed:
            elapsed = float(meta.get("compute_seconds", 0.0))
        return {
            "case_id": rt.spec.case_id,
            "label": rt.spec.label,
            "pct_dir": str(rt.spec.pct_dir),
            "sct_dir": str(rt.spec.sct_dir),
            "state": rt.state,
            "stage": rt.stage,
            "fraction": rt.fraction,
            "message": rt.message,
            "elapsed_s": round(elapsed, 2),
            "error": rt.error,
            "error_detail": rt.error_detail,
            "verdict": meta.get("verdict") if meta else None,
            "metrics": meta.get("metrics") if meta else None,
            "histogram": meta.get("histogram") if meta else None,
            "tissue_breakdown": meta.get("tissue_breakdown", []) if meta else [],
            "has_context": bool(meta.get("has_context")) if meta else False,
        }

    def completed_cases(self) -> list[_CaseRuntime]:
        """Return the current session's finished cases that have metadata."""
        with self.lock:
            return [
                rt
                for rt in self.cases.values()
                if rt.state == "done" and rt.meta is not None
            ]

    # --- Validation runs --------------------------------------------------------

    def start_run(self, specs: list[ScanPair], *, force: bool = False) -> str:
        """Launch a background validation run across *specs* and return ``run_id``.

        Cached cases are replayed immediately unless *force* is set.

        Raises:
            RuntimeError: If another run is still in progress.
        """
        with self.lock:
            if self.active_run is not None and self.active_run.active:
                raise RuntimeError("A validation run is already in progress.")

            run_id = uuid.uuid4().hex[:12]
            session = _RunSession(run_id=run_id, started_at=time.perf_counter())
            runtimes: dict[str, _CaseRuntime] = {}
            for spec in specs:
                key = compute_cache_key(spec.pct_dir, spec.sct_dir, PIPELINE_VERSION)
                runtimes[spec.case_id] = _CaseRuntime(spec=spec, cache_key=key)

            self.cases = runtimes
            self.active_run = session
            # Finished runs are only replayed to clients that reconnect while
            # they run; keeping them all would grow memory with every run.
            self.runs = {rid: s for rid, s in self.runs.items() if s.active}
            self.runs[run_id] = session

        threading.Thread(
            target=self._run_worker,
            args=(session, specs, runtimes, force),
            name=f"viewer-run-{run_id}",
            daemon=True,
        ).start()
        return run_id

    def _run_worker(
        self,
        session: _RunSession,
        specs: list[ScanPair],
        runtimes: dict[str, _CaseRuntime],
        force: bool,
    ) -> None:
        """Background thread body: replay cached cases, compute the rest, finish."""
        pending = (
            list(specs)
            if force
            else self._replay_cached_cases(session, specs, runtimes)
        )
        if pending:
            try:
                run_validation(
                    pending,
                    partial(self._record_progress, session, runtimes),
                    partial(self._record_case, session, runtimes),
                )
            except Exception as exc:
                # A crash outside the per-case error handler: keep the full
                # traceback so the Inspect view can show what went wrong.
                detail = traceback.format_exc()
                short = f"{type(exc).__name__}: {exc}".splitlines()[0]
                for spec in pending:
                    if runtimes[spec.case_id].state not in ("done", "failed"):
                        self._record_progress(
                            session,
                            runtimes,
                            spec.case_id,
                            "Failed",
                            None,
                            short,
                            detail,
                        )
        self._finish_run(session, runtimes, total=len(specs))

    def _replay_cached_cases(
        self,
        session: _RunSession,
        specs: list[ScanPair],
        runtimes: dict[str, _CaseRuntime],
    ) -> list[ScanPair]:
        """Mark cases with valid cached results as done; return the ones to compute."""
        pending: list[ScanPair] = []
        for spec in specs:
            rt = runtimes[spec.case_id]
            cached = read_cached_meta(self.cache_dir, rt.cache_key)
            if cached is None:
                pending.append(spec)
                continue
            # The cache is keyed by folder contents, so the same scans may have
            # been cached under another case ID or label.
            cached["case_id"] = spec.case_id
            cached["label"] = spec.label
            with self.lock:
                rt.state = "done"
                rt.stage = "Cached"
                rt.fraction = 1.0
                rt.meta = cached
                summary = self.summarize_case(rt)
            self._emit(session, "case", {"summary": summary})
        return pending

    def _record_progress(
        self,
        session: _RunSession,
        runtimes: dict[str, _CaseRuntime],
        case_id: str,
        stage: str,
        fraction: float | None,
        message: str | None,
        detail: str | None = None,
    ) -> None:
        """Update one case's progress (or failure) and broadcast it."""
        with self.lock:
            rt = runtimes.get(case_id)
            if rt is None:
                return
            now = time.perf_counter()
            if rt.started_at is None:
                rt.started_at = now
            rt.elapsed_s = now - rt.started_at
            if stage == "Failed":
                rt.state = "failed"
                rt.stage = "Failed"
                rt.fraction = None
                rt.error = message or "Validation failed."
                rt.error_detail = detail
            elif rt.state != "done":
                rt.state = "running"
                rt.stage = stage
                rt.fraction = fraction
                rt.message = message
            payload = {
                "case_id": case_id,
                "state": rt.state,
                "stage": rt.stage,
                "fraction": rt.fraction,
                "message": rt.message,
                "elapsed_s": round(rt.elapsed_s, 2),
                "error": rt.error,
                "error_detail": rt.error_detail,
            }
        self._emit(session, "progress", payload)

    def _record_case(
        self,
        session: _RunSession,
        runtimes: dict[str, _CaseRuntime],
        spec: ScanPair,
        computed: ComputedPatient,
    ) -> None:
        """Cache one computed case's results, mark it done, and broadcast it."""
        rt = runtimes[spec.case_id]
        out_dir = case_cache_dir(self.cache_dir, rt.cache_key)
        meta = serialize_computed_case(spec, computed, out_dir)
        with self.lock:
            now = time.perf_counter()
            if rt.started_at is not None:
                rt.elapsed_s = now - rt.started_at
            rt.state = "done"
            rt.stage = "Done"
            rt.fraction = 1.0
            rt.message = None
            rt.meta = meta
            summary = self.summarize_case(rt)
        self._emit(session, "case", {"summary": summary})

    def _finish_run(
        self, session: _RunSession, runtimes: dict[str, _CaseRuntime], *, total: int
    ) -> None:
        """Print the terminal summary and send the final ``finished`` event."""
        with self.lock:
            done_metas = [
                r.meta
                for r in runtimes.values()
                if r.state == "done" and r.meta is not None
            ]
            fail_count = sum(1 for r in runtimes.values() if r.state == "failed")
        elapsed_total = round(time.perf_counter() - session.started_at, 2)
        if done_metas:
            print(format_terminal_summary(done_metas, elapsed_total), flush=True)
        self._finish(
            session,
            {
                "run_id": session.run_id,
                "total": total,
                "completed": len(done_metas),
                "failed": fail_count,
                "elapsed_s": elapsed_total,
            },
        )


def _pair_to_dict(spec: ScanPair, cache_dir: Path) -> dict[str, Any]:
    """Serialize a :class:`ScanPair` along with its cached timestamp if available."""
    key = compute_cache_key(spec.pct_dir, spec.sct_dir, PIPELINE_VERSION)
    cached = read_cached_meta(cache_dir, key)
    return {
        "case_id": spec.case_id,
        "label": spec.label,
        "pct_dir": str(spec.pct_dir),
        "sct_dir": str(spec.sct_dir),
        "cached_at": cached.get("cached_at") if cached else None,
    }


def _match_segments(
    pattern: Sequence[str | None], parts: Sequence[str]
) -> list[str] | None:
    """Match URL *parts* against *pattern*, where ``None`` captures any segment.

    Returns the captured segments, or ``None`` if the path does not match.
    """
    if len(pattern) != len(parts):
        return None
    captured: list[str] = []
    for expected, actual in zip(pattern, parts, strict=True):
        if expected is None:
            captured.append(actual)
        elif expected != actual:
            return None
    return captured


class _RequestHandler(BaseHTTPRequestHandler):
    """Serves the static front end and the JSON/SSE API for one request."""

    protocol_version = "HTTP/1.1"
    server: _ViewerHTTPServer

    @property
    def state(self) -> ViewerState:
        """The session state shared by every request on this server."""
        return self.server.viewer_state

    def log_message(self, format: str, *args: Any) -> None:
        """Silence per-request console noise for a clean user terminal."""

    # --- Response helpers -------------------------------------------------------

    def _send_json(self, payload: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: HTTPStatus, message: str) -> None:
        self._send_json({"detail": message}, status=status)

    def _start_ok_response(
        self, content_type: str, length: int, download_name: str | None
    ) -> None:
        """Send a 200 status and headers, optionally marked as a file download."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        if download_name:
            self.send_header(
                "Content-Disposition", f'attachment; filename="{download_name}"'
            )
        self.end_headers()

    def _send_bytes(
        self, data: bytes, content_type: str, download_name: str | None = None
    ) -> None:
        """Send an in-memory response body (CSV or PDF exports)."""
        self._start_ok_response(content_type, len(data), download_name)
        self.wfile.write(data)

    def _send_file(
        self,
        path: Path,
        *,
        content_type: str | None = None,
        download_name: str | None = None,
    ) -> None:
        """Stream a file from disk without loading it into memory first."""
        if not path.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "File not found.")
            return
        ctype = (
            content_type
            or mimetypes.guess_type(str(path))[0]
            or "application/octet-stream"
        )
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype = f"{ctype}; charset=utf-8"
        with path.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            self._start_ok_response(ctype, size, download_name)
            shutil.copyfileobj(handle, self.wfile)

    # --- Request validation -----------------------------------------------------

    def _allowed_hosts(self) -> set[str]:
        port = self.server.server_address[1]
        return {f"{name}:{port}" for name in _LOOPBACK_NAMES}

    def _request_is_trusted(self, *, require_json: bool) -> bool:
        """Reject requests that did not come from this app's own page.

        * ``Host`` must name this loopback server, which blocks DNS-rebinding
          attacks from other websites.
        * ``Origin``, when the browser sends one, must be this server.
        * POST bodies must be declared JSON: browsers cannot send that type
          cross-site without a CORS preflight, which this server never
          grants, so other pages cannot trigger runs, dialogs, or shutdown.

        Sends a 403/415 response and returns False when the request is rejected.
        """
        allowed = self._allowed_hosts()
        rejection: tuple[HTTPStatus, str] | None = None

        host = (self.headers.get("Host") or "").strip().lower()
        origin = self.headers.get("Origin")
        if host not in allowed:
            rejection = (HTTPStatus.FORBIDDEN, "Untrusted Host header.")
        elif origin is not None:
            parsed = urllib.parse.urlsplit(origin.strip().lower())
            if parsed.scheme != "http" or parsed.netloc not in allowed:
                rejection = (HTTPStatus.FORBIDDEN, "Untrusted origin.")
        if rejection is None and require_json:
            ctype = (self.headers.get("Content-Type") or "").split(";")[0]
            if ctype.strip().lower() != "application/json":
                rejection = (
                    HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    "Requests must use Content-Type: application/json.",
                )

        if rejection is None:
            return True
        self._discard_request_body()
        self.close_connection = True
        self._send_error_json(*rejection)
        return False

    def _discard_request_body(self) -> None:
        """Read and drop a small rejected request body.

        Closing a socket with unread input makes Windows reset the connection,
        so the client would never see the error response.
        """
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return
        if 0 < length <= _MAX_DISCARD_BYTES:
            self.rfile.read(length)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object.")
        return parsed

    # --- Dispatch ---------------------------------------------------------------

    def do_GET(self) -> None:
        if not self._request_is_trusted(require_json=False):
            return
        path = urllib.parse.urlsplit(self.path).path

        exact_handler = _GET_ROUTES.get(path)
        if exact_handler is not None:
            exact_handler(self)
            return

        if path.startswith("/static/"):
            self._get_static(urllib.parse.unquote(path[len("/static/") :]))
            return

        parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/")]
        for pattern, segment_handler in _GET_SEGMENT_ROUTES:
            captured = _match_segments(pattern, parts)
            if captured is not None:
                segment_handler(self, *captured)
                return

        self._send_error_json(HTTPStatus.NOT_FOUND, f"Unknown route: {path}")

    def do_POST(self) -> None:
        if not self._request_is_trusted(require_json=True):
            return
        path = urllib.parse.urlsplit(self.path).path
        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_error_json(
                HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}"
            )
            return

        handler = _POST_ROUTES.get(path)
        if handler is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, f"Unknown route: {path}")
            return
        handler(self, body)

    # --- GET handlers -----------------------------------------------------------

    def _get_index(self) -> None:
        self._send_file(self.state.static_root / "index.html", content_type="text/html")

    def _get_static(self, rel_path: str) -> None:
        static_root = self.state.static_root
        target = (static_root / rel_path).resolve()
        if static_root not in target.parents:
            self._send_error_json(HTTPStatus.NOT_FOUND, "Not found.")
            return
        self._send_file(target)

    def _get_info(self) -> None:
        default_root = default_dataset_root()
        detected = (
            detect_root_subfolders(default_root) if default_root is not None else None
        )
        self._send_json(
            {
                "viewer_version": VIEWER_VERSION,
                "pipeline_version": PIPELINE_VERSION,
                "default_root": str(default_root) if default_root else "",
                "default_pct_dir": str(detected[0]) if detected else "",
                "default_sct_dir": str(detected[1]) if detected else "",
            }
        )

    def _get_cases(self) -> None:
        state = self.state
        with state.lock:
            active = state.active_run
            running = bool(active and active.active)
            summaries = [state.summarize_case(rt) for rt in state.cases.values()]
        self._send_json(
            {
                "running": running,
                "run_id": active.run_id if running and active else None,
                "cases": summaries,
            }
        )

    def _get_export_csv(self) -> None:
        done = self.state.completed_cases()
        if not done:
            self._send_error_json(
                HTTPStatus.BAD_REQUEST, "No completed cases available to export."
            )
            return
        csv_bytes = build_cohort_csv([rt.meta for rt in done]).encode("utf-8")
        self._send_bytes(
            csv_bytes,
            "text/csv; charset=utf-8",
            download_name="sct_metrics_summary.csv",
        )

    def _get_export_pdf(self) -> None:
        done = self.state.completed_cases()
        if not done:
            self._send_error_json(
                HTTPStatus.BAD_REQUEST, "No completed cases available to export."
            )
            return
        try:
            entries = [
                (
                    rt.meta,
                    cached_heatmap_path(
                        case_cache_dir(self.state.cache_dir, rt.cache_key), rt.meta
                    ),
                )
                for rt in done
            ]
            pdf_bytes = build_summary_pdf(entries)
        except Exception as exc:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Could not generate PDF report: {exc}",
            )
            return
        self._send_bytes(
            pdf_bytes,
            "application/pdf",
            download_name="sct_validation_summary.pdf",
        )

    def _serve_sse(self, run_id: str) -> None:
        state = self.state
        sub: queue.Queue[SseFrame | None] = queue.Queue()
        with state.lock:
            session = state.runs.get(run_id)
            if session is not None:
                snapshot = list(session.history)
                is_active = session.active
                if is_active:
                    session.subscribers.append(sub)
        if session is None:
            # Reply outside the lock: socket writes can block.
            self._send_error_json(HTTPStatus.NOT_FOUND, "Unknown run ID.")
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        try:
            for frame in snapshot:
                self._write_sse_frame(frame)
            self.wfile.flush()

            if not is_active:
                return

            while True:
                try:
                    item = sub.get(timeout=_SSE_KEEPALIVE_S)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                if item is None:
                    break
                self._write_sse_frame(item)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # The browser closed the stream; nothing left to send.
        finally:
            with state.lock:
                if sub in session.subscribers:
                    session.subscribers.remove(sub)

    def _write_sse_frame(self, frame: SseFrame) -> None:
        event_name, payload = frame
        self.wfile.write(
            f"event: {event_name}\ndata: {json.dumps(payload)}\n\n".encode()
        )

    def _serve_case_meta(self, case_id: str) -> None:
        with self.state.lock:
            rt = self.state.cases.get(case_id)
            meta = rt.meta if rt else None
        if rt is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, f"Case '{case_id}' not found.")
            return
        if meta is None:
            self._send_error_json(
                HTTPStatus.CONFLICT, f"Case '{case_id}' is still running."
            )
            return
        self._send_json(meta)

    def _serve_volume(self, case_id: str, volume_name: str) -> None:
        with self.state.lock:
            rt = self.state.cases.get(case_id)
        if rt is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, f"Case '{case_id}' not found.")
            return
        vol_path = resolve_volume_file(self.state.cache_dir, rt.cache_key, volume_name)
        if vol_path is None:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                f"Volume '{volume_name}' unavailable for case '{case_id}'.",
            )
            return
        self._send_file(vol_path, content_type="application/gzip")

    def _serve_heatmap(self, case_id: str) -> None:
        with self.state.lock:
            rt = self.state.cases.get(case_id)
            meta = rt.meta if rt else None
        if rt is None or meta is None:
            self._send_error_json(
                HTTPStatus.NOT_FOUND, f"Case '{case_id}' is not ready."
            )
            return
        try:
            out_dir = case_cache_dir(self.state.cache_dir, rt.cache_key)
            png_path = ensure_heatmap_png(out_dir, meta)
        except Exception as exc:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Could not render heatmap PNG: {exc}",
            )
            return
        safe_name = "".join(
            ch if ch.isalnum() or ch in ("-", "_") else "_"
            for ch in str(meta.get("label", case_id))
        ).strip("_")
        self._send_file(
            png_path,
            content_type="image/png",
            download_name=f"{safe_name or case_id}_heatmap.png",
        )

    # --- POST handlers ----------------------------------------------------------

    def _post_pick_folder(self, body: dict[str, Any]) -> None:
        title = str(body.get("title") or "Select folder")
        initial = str(body.get("initial_dir") or "").strip() or None
        try:
            chosen = pick_directory(title=title, initial_dir=initial)
        except FolderDialogUnavailableError as exc:
            self._send_error_json(HTTPStatus.SERVICE_UNAVAILABLE, str(exc))
            return
        self._send_json({"path": chosen})

    def _post_autofill_root(self, body: dict[str, Any]) -> None:
        root_str = str(body.get("root") or "").strip()
        if not root_str:
            self._send_error_json(
                HTTPStatus.BAD_REQUEST, "Root folder path is required."
            )
            return
        detected = detect_root_subfolders(Path(root_str))
        if detected is None:
            self._send_error_json(
                HTTPStatus.BAD_REQUEST,
                "Could not auto-detect pCT and sCT subfolders inside this "
                "folder. Please choose the pCT and sCT folders individually.",
            )
            return
        self._send_json({"pct_dir": str(detected[0]), "sct_dir": str(detected[1])})

    def _post_discover_cohort(self, body: dict[str, Any]) -> None:
        pct_str = str(body.get("pct_dir") or "").strip()
        sct_str = str(body.get("sct_dir") or "").strip()
        if not pct_str or not sct_str:
            self._send_error_json(
                HTTPStatus.BAD_REQUEST,
                "Select both the pCT folder and the sCT folder.",
            )
            return
        try:
            found = discover_cohort_pairs(Path(pct_str), Path(sct_str))
        except (FileNotFoundError, ValueError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._send_json(
            {
                "pairs": [_pair_to_dict(p, self.state.cache_dir) for p in found.pairs],
                "unmatched_pct": found.unmatched_pct,
                "unmatched_sct": found.unmatched_sct,
                "ambiguous": found.ambiguous,
            }
        )

    def _post_discover_pair(self, body: dict[str, Any]) -> None:
        pct_str = str(body.get("pct_dir") or "").strip()
        sct_str = str(body.get("sct_dir") or "").strip()
        label = str(body.get("label") or "").strip()
        if not pct_str or not sct_str:
            self._send_error_json(
                HTTPStatus.BAD_REQUEST,
                "Select both a pCT scan folder and an sCT scan folder.",
            )
            return
        try:
            pair = build_single_pair(Path(pct_str), Path(sct_str), label=label)
        except (FileNotFoundError, ValueError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._send_json({"pair": _pair_to_dict(pair, self.state.cache_dir)})

    def _post_runs(self, body: dict[str, Any]) -> None:
        raw_pairs = body.get("pairs")
        force = bool(body.get("force", False))
        if not isinstance(raw_pairs, list) or not raw_pairs:
            self._send_error_json(
                HTTPStatus.BAD_REQUEST,
                "At least one scan pair is required to start validation.",
            )
            return
        try:
            specs = [
                ScanPair(
                    case_id=str(item["case_id"]),
                    label=str(item["label"]),
                    pct_dir=Path(str(item["pct_dir"])),
                    sct_dir=Path(str(item["sct_dir"])),
                )
                for item in raw_pairs
            ]
            run_id = self.state.start_run(specs, force=force)
        except KeyError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, f"Missing pair field: {exc}")
            return
        except RuntimeError as exc:
            self._send_error_json(HTTPStatus.CONFLICT, str(exc))
            return
        self._send_json({"run_id": run_id})

    def _post_shutdown(self, body: dict[str, Any]) -> None:
        self._send_json({"status": "shutting_down"})
        callback = self.state.shutdown_callback
        if callback is not None:
            # shutdown() blocks until serve_forever exits, so it cannot run on
            # this request's own thread.
            threading.Thread(target=callback, daemon=True).start()


# Route tables: exact paths, then segment patterns where None captures a value.
_GET_ROUTES: dict[str, Callable[[_RequestHandler], None]] = {
    "/": _RequestHandler._get_index,
    "/api/info": _RequestHandler._get_info,
    "/api/cases": _RequestHandler._get_cases,
    "/api/export/csv": _RequestHandler._get_export_csv,
    "/api/export/pdf": _RequestHandler._get_export_pdf,
}
_GET_SEGMENT_ROUTES: tuple[tuple[tuple[str | None, ...], Callable[..., None]], ...] = (
    (("api", "runs", None, "events"), _RequestHandler._serve_sse),
    (("api", "cases", None), _RequestHandler._serve_case_meta),
    (("api", "cases", None, "volumes", None), _RequestHandler._serve_volume),
    (("api", "cases", None, "heatmap.png"), _RequestHandler._serve_heatmap),
)
_POST_ROUTES: dict[str, Callable[[_RequestHandler, dict[str, Any]], None]] = {
    "/api/pick-folder": _RequestHandler._post_pick_folder,
    "/api/autofill-root": _RequestHandler._post_autofill_root,
    "/api/discover-cohort": _RequestHandler._post_discover_cohort,
    "/api/discover-pair": _RequestHandler._post_discover_pair,
    "/api/runs": _RequestHandler._post_runs,
    "/api/shutdown": _RequestHandler._post_shutdown,
}


class _ViewerHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server that carries the shared :class:`ViewerState`."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], viewer_state: ViewerState) -> None:
        super().__init__(address, _RequestHandler)
        self.viewer_state = viewer_state


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    cache_dir: Path | None = None,
) -> tuple[ThreadingHTTPServer, ViewerState]:
    """Instantiate a local ``ThreadingHTTPServer`` bound strictly to *host*."""
    state = ViewerState(cache_dir=cache_dir)
    server = _ViewerHTTPServer((host, port), state)
    state.shutdown_callback = server.shutdown
    return server, state
