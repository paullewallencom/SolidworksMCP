"""
Launcher
--------
Starts the local HTTP server on a private port and opens a desktop window on
it.

The window is a real native window rather than a browser tab because this is
an application that sits next to SOLIDWORKS on the taskbar; the fact that its
interface is HTML is an implementation detail. When no webview runtime is
available the same interface opens in the default browser instead, which is
the difference between a degraded start and no start at all.

Run with:
    python -m solidworks_mcp_app
"""

import argparse
import logging
import socket
import sys
import threading
import time
from typing import Optional

import uvicorn

from . import APP_NAME, __version__

WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 860
MIN_WINDOW = (900, 600)
BACKGROUND = "#12141a"
SERVER_START_TIMEOUT = 20.0


def _free_port() -> int:
    """A port nobody is using, taken from the operating system."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class BackgroundServer:
    """Uvicorn on a daemon thread, with a way to know when it is up."""

    def __init__(self, port: int, log_level: str = "warning"):
        from .server import app

        self.port = port
        config = uvicorn.Config(app, host="127.0.0.1", port=port,
                                log_level=log_level, access_log=False)
        self._server = uvicorn.Server(config)
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._server.run,
                                        name="http", daemon=True)
        self._thread.start()

    def wait_until_ready(self, timeout: float = SERVER_START_TIMEOUT) -> bool:
        """
        Block until the server answers.

        Starting the server also starts the MCP child process and attaches to
        SOLIDWORKS, so the wait is measured in seconds, not milliseconds. The
        window is not opened until the page behind it will actually load.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if getattr(self._server, "started", False):
                return True
            if self._thread and not self._thread.is_alive():
                return False
            time.sleep(0.1)
        return False

    def stop(self) -> None:
        self._server.should_exit = True
        if self._thread:
            self._thread.join(timeout=15)


def _open_window(url: str, debug: bool) -> bool:
    """Open the desktop window. False when there is no webview to open."""
    try:
        import webview
    except ImportError:
        return False

    webview.create_window(f"{APP_NAME}", url,
                          width=WINDOW_WIDTH, height=WINDOW_HEIGHT,
                          min_size=MIN_WINDOW, background_color=BACKGROUND,
                          text_select=True, zoomable=True)
    webview.start(debug=debug)
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="solidworks_mcp_app",
                                     description=f"{APP_NAME} {__version__}")
    parser.add_argument("--port", type=int, default=0,
                        help="Port for the local server (default: any free)")
    parser.add_argument("--browser", action="store_true",
                        help="Open in the default browser instead of a "
                             "desktop window")
    parser.add_argument("--no-window", action="store_true",
                        help="Serve only; open nothing")
    parser.add_argument("--debug", action="store_true",
                        help="Verbose logs and web inspector")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    port = args.port or _free_port()
    server = BackgroundServer(port, "debug" if args.debug else "warning")
    server.start()
    if not server.wait_until_ready():
        print("The local server did not start.", file=sys.stderr)
        return 1

    url = f"http://127.0.0.1:{port}/"
    print(f"{APP_NAME} {__version__} listening on {url}")

    try:
        if args.no_window:
            while True:
                time.sleep(1)
        elif args.browser or not _open_window(url, args.debug):
            import webbrowser

            webbrowser.open(url)
            print("Opened in the browser. Press Ctrl+C to stop.")
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
