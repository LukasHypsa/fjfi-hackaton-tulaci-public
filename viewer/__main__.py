"""Entry point for running the sCT Validation Viewer from source or frozen exe."""

from __future__ import annotations

import argparse
import threading
import webbrowser
from pathlib import Path


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Launch the local sCT Validation Viewer in your web browser."
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Local TCP port to bind on 127.0.0.1 (default: automatic free port).",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Start the server without opening a browser tab automatically.",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Optional directory for caching processed NIfTI volumes and metrics.",
    )
    return parser.parse_args()


def _print_startup_banner(*, open_browser: bool) -> None:
    """Print immediate feedback before heavy imaging libraries finish loading."""
    print("sCT Validation Viewer")
    print("--------------------------------------------------")
    print("Loading and preparing the application, please wait...")
    if open_browser:
        print("Your browser will open automatically once it is ready.")
    print(flush=True)


def main() -> None:
    """Start the local server, open the user's browser, and wait until exit."""
    args = _parse_args()
    _print_startup_banner(open_browser=not args.no_browser)

    # Defer heavy SimpleITK/NumPy/Matplotlib imports until after the banner prints
    # so the terminal never looks frozen during standalone executable startup.
    from viewer.server import create_server

    server, state = create_server(port=args.port, cache_dir=args.cache_dir)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}"

    print(f"Ready! Running at {url}")
    print(f"Cache folder: {state.cache_dir}")
    print("Keep this window open while using the app.")
    print("Use the Quit button in the app or press Ctrl+C here to stop.", flush=True)

    if not args.no_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping sCT Validation Viewer...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
