"""Runtime path resolution (source & PyInstaller) and native OS folder picker."""

from __future__ import annotations

import contextlib
import os
import queue
import sys
import threading
from pathlib import Path


class FolderDialogUnavailableError(RuntimeError):
    """Raised when the native folder dialog cannot be shown (e.g. no Tk)."""


# A dialog reply is either the chosen path (None when cancelled) or the error
# that prevented the dialog from opening.
_DialogReply = str | None | FolderDialogUnavailableError

_DIALOG_QUEUE: queue.Queue[tuple[str, str | None, queue.Queue[_DialogReply]]] = (
    queue.Queue()
)
_DIALOG_THREAD_STARTED = False
_DIALOG_LOCK = threading.Lock()


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller standalone bundle."""
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def static_dir() -> Path:
    """Return the directory containing bundled front-end assets."""
    if is_frozen():
        bundle_root = Path(sys._MEIPASS)  # type: ignore[attr-defined]
        return bundle_root / "viewer" / "static"
    return Path(__file__).resolve().parent / "static"


def repo_root() -> Path:
    """Return the repository root when running from source, or executable parent."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def default_cache_dir() -> Path:
    """Return a persistent, writable cache directory outside any temporary bundle."""
    if is_frozen():
        if os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
            return base / "sCTValidator" / "cache"
        return Path.home() / ".cache" / "sct-validator"
    return repo_root() / "outputs" / "sct_viewer_cache"


def default_dataset_root() -> Path | None:
    """Return the local Task 3 dataset folder if present in the workspace."""
    root = repo_root()
    for candidate in (root / "asg-3" / "task3data", root / "task3data"):
        if candidate.is_dir():
            return candidate.resolve()
    return None


def _dialog_worker() -> None:
    """Run all tkinter folder dialogs on one dedicated OS thread.

    Tcl/Tk requires all UI calls to stay on the thread that initialized the
    interpreter; isolating it here keeps HTTP worker threads safe on Windows
    and macOS without spawning extra subprocesses inside a onefile executable.

    Every request gets a reply, even when Tk is missing or fails to start, so
    the waiting HTTP request never hangs.
    """
    requests = _DIALOG_QUEUE
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError as exc:
        message = (
            f"The native folder dialog is unavailable ({exc}). "
            "Type or paste the folder path instead."
        )
        while True:
            _, _, reply = requests.get()
            reply.put(FolderDialogUnavailableError(message))

    while True:
        title, initial_dir, reply = requests.get()
        result: _DialogReply = None
        root: tk.Tk | None = None
        try:
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            root.update_idletasks()
            kwargs: dict[str, object] = {"title": title, "mustexist": True}
            if initial_dir and Path(initial_dir).is_dir():
                kwargs["initialdir"] = initial_dir
            chosen = filedialog.askdirectory(**kwargs)  # type: ignore[arg-type]
            result = str(Path(chosen).resolve()) if chosen else None
        except Exception as exc:
            result = FolderDialogUnavailableError(
                f"Could not open the folder dialog ({type(exc).__name__}: {exc}). "
                "Type or paste the folder path instead."
            )
        finally:
            if root is not None:
                with contextlib.suppress(Exception):
                    root.destroy()
            reply.put(result)


def _ensure_dialog_worker() -> None:
    """Start the dedicated tkinter dialog thread once."""
    global _DIALOG_THREAD_STARTED
    with _DIALOG_LOCK:
        if not _DIALOG_THREAD_STARTED:
            thread = threading.Thread(
                target=_dialog_worker, name="viewer-tk-dialog", daemon=True
            )
            thread.start()
            _DIALOG_THREAD_STARTED = True


def pick_directory(
    title: str = "Select folder",
    initial_dir: str | Path | None = None,
) -> str | None:
    """Open a native OS folder selection dialog and return the chosen path.

    Args:
        title: Window title displayed on the OS folder chooser.
        initial_dir: Optional starting directory; falls back to the user's home
            or detected dataset root.

    Returns:
        Resolved folder path string, or ``None`` if the user cancelled.

    Raises:
        FolderDialogUnavailableError: If the dialog could not be shown.
    """
    _ensure_dialog_worker()
    start_path: str | None = None
    if initial_dir:
        candidate = Path(initial_dir).expanduser()
        if candidate.is_dir():
            start_path = str(candidate.resolve())
    if start_path is None:
        detected = default_dataset_root()
        start_path = str(detected) if detected is not None else str(Path.home())

    reply: queue.Queue[_DialogReply] = queue.Queue(maxsize=1)
    _DIALOG_QUEUE.put((title, start_path, reply))
    result = reply.get()
    if isinstance(result, FolderDialogUnavailableError):
        raise result
    return result
