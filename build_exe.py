"""Build a standalone single-file executable for the sCT Validation Viewer.

Usage:
    uv run --group build python build_exe.py

Outputs ``dist/sct-validator.exe`` on Windows (or ``dist/sct-validator`` on
macOS/Linux). The resulting binary bundles Python, SimpleITK, NumPy, SciPy,
Matplotlib, the ``pipeline`` and ``viewer`` packages, and the offline NiiVue
WebGL assets so non-technical users can run it without installing Python.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
ENTRY_SCRIPT = REPO_ROOT / "viewer" / "__main__.py"
STATIC_SRC = REPO_ROOT / "viewer" / "static"

# Exclude heavy dev/optional packages not used by the standalone viewer.
_EXCLUDES: tuple[str, ...] = (
    "fastapi",
    "uvicorn",
    "starlette",
    "pydantic",
    "optuna",
    "pytest",
    "alembic",
    "sqlalchemy",
    "IPython",
    "jupyter",
    "PyQt5",
    "PyQt6",
    "PySide6",
    "wx",
)

_HIDDEN_IMPORTS: tuple[str, ...] = (
    "tkinter",
    "tkinter.filedialog",
    "matplotlib.backends.backend_agg",
    "matplotlib.backends.backend_pdf",
    "scipy.ndimage",
    "scipy._cyutility",
)


def build_command() -> list[str]:
    """Assemble the PyInstaller CLI invocation for a clean onefile bundle."""
    add_data_arg = f"{STATIC_SRC}{os.pathsep}viewer/static"
    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--clean",
        "--noconfirm",
        "--name",
        "sct-validator",
        "--paths",
        str(REPO_ROOT),
        "--add-data",
        add_data_arg,
        "--collect-submodules",
        "pipeline",
        "--collect-submodules",
        "viewer",
        "--collect-binaries",
        "SimpleITK",
    ]
    for hidden in _HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", hidden])
    for excluded in _EXCLUDES:
        cmd.extend(["--exclude-module", excluded])
    cmd.append(str(ENTRY_SCRIPT))
    return cmd


def _clear_locked_output(out_path: Path) -> None:
    """Move an in-use Windows binary aside so PyInstaller can write the new build."""
    if not out_path.is_file():
        return
    try:
        out_path.unlink()
    except PermissionError:
        backup = out_path.with_name(f"{out_path.stem}.prev{out_path.suffix}")
        try:
            if backup.is_file():
                try:
                    backup.unlink()
                except PermissionError:
                    backup = out_path.with_name(
                        f"{out_path.stem}.prev_{int(time.time())}{out_path.suffix}"
                    )
            out_path.rename(backup)
            print(
                f"Note: existing {out_path.name} is currently running; "
                f"moved to {backup.name}."
            )
        except OSError as exc:
            raise SystemExit(
                f"Error: close the running {out_path.name} window before rebuilding."
            ) from exc


def main() -> None:
    """Invoke PyInstaller and report the built executable location and size."""
    if not STATIC_SRC.is_dir():
        raise SystemExit(f"Error: missing viewer static assets at {STATIC_SRC}")

    exe_name = "sct-validator.exe" if os.name == "nt" else "sct-validator"
    out_path = REPO_ROOT / "dist" / exe_name
    _clear_locked_output(out_path)

    cmd = build_command()
    print("Building standalone executable...")
    result = subprocess.run(cmd, cwd=REPO_ROOT, check=False)
    if result.returncode != 0:
        raise SystemExit(result.returncode)

    if not out_path.is_file():
        raise SystemExit(f"Build finished but expected binary not found: {out_path}")

    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"\nBuilt standalone executable: {out_path} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
