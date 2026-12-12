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
# The HTTP lifespan can wait up to 60 seconds for MCP startup and another
# 120 seconds for the SOLIDWORKS attachment. Leave headroom for scheduling
# and HTTP startup; ready sessions still return immediately.
SERVER_START_TIMEOUT = 190.0
logger = logging.getLogger(__name__)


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
        thread = threading.Thread(target=self._server.run,
                                  name="http", daemon=True)
        thread.start()
        # A failed Thread.start() leaves an unstarted thread that cannot be
        # joined; publish the reference only after the start succeeds.
        self._thread = thread

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def wait_until_ready(self, timeout: float = SERVER_START_TIMEOUT) -> bool:
        """
        Block until the server answers.

        Starting the server also starts the MCP child process and attaches to
        SOLIDWORKS, so the wait is measured in seconds, not milliseconds. The
        window is not opened until the page behind it will actually load.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._thread is not None and not self.is_alive():
                return False
            if getattr(self._server, "started", False):
                return True
            time.sleep(0.1)
        return False

    def stop(self) -> None:
        self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=15)
            if self.is_alive():
                logger.warning("HTTP server did not stop within 15 seconds; "
                               "shutdown may still be in progress")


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
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    port = args.port or _free_port()
    server = BackgroundServer(port, "debug" if args.debug else "warning")
    ready = False
    try:
        server.start()
        ready = server.wait_until_ready()
        if not ready:
            print("The local server did not start.", file=sys.stderr)
            return 1

        url = f"http://127.0.0.1:{port}/"
        print(f"{APP_NAME} {__version__} listening on {url}")

        if not args.no_window:
            if not args.browser and _open_window(url, args.debug):
                return 0
            import webbrowser

            if webbrowser.open(url):
                print("Opened in the browser. Press Ctrl+C to stop.")
            else:
                print(f"Could not open the browser. Open {url} manually. "
                      "Press Ctrl+C to stop.")

        # Headless and browser sessions have no native window loop. Do not
        # keep telling the user the app is running if the HTTP thread died.
        while server.is_alive():
            time.sleep(1)
        print("The local server stopped unexpectedly.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0 if ready else 130
    finally:
        server.stop()


if __name__ == "__main__":
    raise SystemExit(main())
