"""Desktop launcher lifecycle regressions without a GUI, HTTP listener or CAD."""

import contextlib
import io
import os
import runpy
import sys
import tempfile
import unittest
import webbrowser
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solidworks_mcp_app import __main__ as launcher

# The launcher imports the application lazily; isolate even its initial
# settings read when this file runs by itself.
with tempfile.TemporaryDirectory() as settings_home:
    with patch.dict(os.environ, {"LOCALAPPDATA": settings_home}):
        from solidworks_mcp_app import server as http_server


class BackgroundServerTests(unittest.TestCase):
    def setUp(self):
        self.worker = SimpleNamespace(run=Mock(), started=False, should_exit=False)
        with patch.object(launcher.uvicorn, "Config") as config:
            with patch.object(launcher.uvicorn, "Server", return_value=self.worker) as factory:
                self.server = launcher.BackgroundServer(12345, "debug")
        self.config = config
        self.factory = factory
        self.thread = Mock()
        self.thread.is_alive.return_value = True

    def _start(self):
        with patch.object(launcher.threading, "Thread", return_value=self.thread) as thread_factory:
            self.server.start()
        return thread_factory

    def test_configuration_binds_only_to_ipv4_loopback(self):
        self.config.assert_called_once_with(
            http_server.app, host="127.0.0.1", port=12345,
            log_level="debug", access_log=False)
        self.factory.assert_called_once_with(self.config.return_value)
        self.assertEqual(self.server.port, 12345)
        self.assertFalse(self.server.is_alive())

    def test_free_port_is_requested_on_loopback_and_socket_is_closed(self):
        sock = Mock()
        sock.getsockname.return_value = ("127.0.0.1", 43210)
        # Observe the context-manager exit as well as the port request.
        manager = MagicMock()
        manager.__enter__.return_value = sock
        with patch.object(launcher.socket, "socket", return_value=manager) as factory:
            port = launcher._free_port()
        factory.assert_called_once_with(launcher.socket.AF_INET, launcher.socket.SOCK_STREAM)
        sock.bind.assert_called_once_with(("127.0.0.1", 0))
        self.assertEqual(port, 43210)
        manager.__exit__.assert_called_once_with(None, None, None)

    def test_start_runs_uvicorn_on_named_daemon_thread(self):
        factory = self._start()
        factory.assert_called_once_with(
            target=self.worker.run, name="http", daemon=True)
        self.thread.start.assert_called_once_with()
        self.assertIs(self.server._thread, self.thread)
        self.assertTrue(self.server.is_alive())

    def test_failed_thread_start_does_not_leave_unjoinable_thread(self):
        self.thread.start.side_effect = RuntimeError("thread start failed")
        with self.assertRaisesRegex(RuntimeError, "thread start failed"):
            self._start()
        self.assertIsNone(self.server._thread)
        self.server.stop()
        self.assertTrue(self.worker.should_exit)
        self.thread.join.assert_not_called()

    def test_running_ready_server_returns_without_sleeping(self):
        self._start()
        self.worker.started = True
        with patch.object(launcher.time, "sleep") as sleep:
            self.assertTrue(self.server.wait_until_ready())
        sleep.assert_not_called()

    def test_readiness_polls_until_http_server_started(self):
        self._start()
        with patch.object(launcher.time, "monotonic", side_effect=[10, 10, 10.1]):
            with patch.object(launcher.time, "sleep",
                              side_effect=lambda _: setattr(self.worker, "started", True)) as sleep:
                self.assertTrue(self.server.wait_until_ready(timeout=1))
        sleep.assert_called_once_with(0.1)

    def test_dead_thread_is_not_ready_even_if_started_flag_is_stale(self):
        self._start()
        self.worker.started = True
        self.thread.is_alive.return_value = False
        with patch.object(launcher.time, "sleep") as sleep:
            self.assertFalse(self.server.wait_until_ready())
        sleep.assert_not_called()
        self.assertFalse(self.server.is_alive())

    def test_readiness_timeout_without_worker_does_not_poll_forever(self):
        with patch.object(launcher.time, "monotonic", side_effect=[10, 10, 11]):
            with patch.object(launcher.time, "sleep") as sleep:
                self.assertFalse(self.server.wait_until_ready(timeout=1))
        sleep.assert_called_once_with(0.1)

    def test_zero_startup_budget_does_not_wait(self):
        with patch.object(launcher.time, "monotonic", return_value=1):
            with patch.object(launcher.time, "sleep") as sleep:
                self.assertFalse(self.server.wait_until_ready(timeout=0))
        sleep.assert_not_called()

    def test_startup_allowance_includes_mcp_start_and_attachment(self):
        from solidworks_mcp_app.mcp_client import STARTUP_TIMEOUT

        self.assertGreater(launcher.SERVER_START_TIMEOUT, STARTUP_TIMEOUT + 120)

    def test_stop_without_thread_still_signals_exit(self):
        self.server.stop()
        self.assertTrue(self.worker.should_exit)

    def test_stop_signals_exit_before_joining_worker(self):
        self._start()

        def join(timeout):
            self.assertTrue(self.worker.should_exit)
            self.assertEqual(timeout, 15)
            self.thread.is_alive.return_value = False

        self.thread.join.side_effect = join
        self.server.stop()
        self.thread.join.assert_called_once_with(timeout=15)
        self.assertFalse(self.server.is_alive())

    def test_join_timeout_reports_shutdown_is_not_confirmed(self):
        self._start()
        with self.assertLogs(launcher.logger, level="WARNING") as captured:
            self.server.stop()
        self.thread.join.assert_called_once_with(timeout=15)
        self.assertTrue(self.worker.should_exit)
        self.assertTrue(self.server.is_alive())
        self.assertIn("did not stop within 15 seconds", "\n".join(captured.output))


class NativeWindowTests(unittest.TestCase):
    def test_missing_webview_returns_false_without_opening_window(self):
        with patch.dict(sys.modules, {"webview": None}):
            self.assertFalse(launcher._open_window("http://127.0.0.1:12345/", False))

    def test_native_window_uses_configured_geometry_and_debug_flag(self):
        webview = SimpleNamespace(create_window=Mock(), start=Mock())
        url = "http://127.0.0.1:12345/"
        with patch.dict(sys.modules, {"webview": webview}):
            self.assertTrue(launcher._open_window(url, True))
        webview.create_window.assert_called_once_with(
            launcher.APP_NAME, url,
            width=launcher.WINDOW_WIDTH, height=launcher.WINDOW_HEIGHT,
            min_size=launcher.MIN_WINDOW, background_color=launcher.BACKGROUND,
            text_select=True, zoomable=True)
        webview.start.assert_called_once_with(debug=True)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.server = Mock()
        self.server.wait_until_ready.return_value = True
        self.server.is_alive.return_value = True
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        self.factory = self._patch(launcher, "BackgroundServer", return_value=self.server)
        self.free_port = self._patch(launcher, "_free_port", return_value=45678)
        self.window = self._patch(launcher, "_open_window", return_value=True)
        self.browser = self._patch(webbrowser, "open", return_value=True)
        self.sleep = self._patch(launcher.time, "sleep", side_effect=KeyboardInterrupt)
        self.log_config = self._patch(launcher.logging, "basicConfig")

    def _patch(self, obj, name, **kwargs):
        patcher = patch.object(obj, name, **kwargs)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def _main(self, *argv):
        with contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            return launcher.main(list(argv))

    def test_default_port_opens_native_window_then_stops(self):
        self.assertEqual(self._main(), 0)
        self.free_port.assert_called_once_with()
        self.factory.assert_called_once_with(45678, "warning")
        self.server.start.assert_called_once_with()
        self.server.wait_until_ready.assert_called_once_with()
        self.window.assert_called_once_with("http://127.0.0.1:45678/", False)
        self.server.stop.assert_called_once_with()
        self.browser.assert_not_called()
        self.assertIn("listening on http://127.0.0.1:45678/", self.stdout.getvalue())
        self.assertEqual(self.log_config.call_args.kwargs["level"], launcher.logging.INFO)

    def test_explicit_port_debug_and_no_window_do_not_launch_ui(self):
        self.assertEqual(self._main("--port", "23456", "--debug", "--no-window", "--browser"), 0)
        self.factory.assert_called_once_with(23456, "debug")
        self.assertEqual(self.log_config.call_args.kwargs["level"], launcher.logging.DEBUG)
        self.free_port.assert_not_called()
        self.window.assert_not_called()
        self.browser.assert_not_called()
        self.sleep.assert_called_once_with(1)
        self.server.stop.assert_called_once_with()

    def test_startup_timeout_stops_server_and_never_opens_window(self):
        self.server.wait_until_ready.return_value = False
        self.assertEqual(self._main(), 1)
        self.server.stop.assert_called_once_with()
        self.window.assert_not_called()
        self.browser.assert_not_called()
        self.assertIn("did not start", self.stderr.getvalue())
        self.assertNotIn("listening", self.stdout.getvalue())

    def test_interrupt_during_startup_stops_server_and_returns_130(self):
        self.server.wait_until_ready.side_effect = KeyboardInterrupt
        self.assertEqual(self._main(), 130)
        self.server.stop.assert_called_once_with()
        self.window.assert_not_called()

    def test_thread_start_exception_still_requests_shutdown(self):
        self.server.start.side_effect = RuntimeError("start broken")
        with self.assertRaisesRegex(RuntimeError, "start broken"):
            self._main()
        self.server.stop.assert_called_once_with()
        self.server.wait_until_ready.assert_not_called()
        self.window.assert_not_called()

    def test_readiness_exception_still_requests_shutdown(self):
        self.server.wait_until_ready.side_effect = RuntimeError("ready broken")
        with self.assertRaisesRegex(RuntimeError, "ready broken"):
            self._main()
        self.server.stop.assert_called_once_with()
        self.window.assert_not_called()

    def test_browser_override_skips_native_window(self):
        self.assertEqual(self._main("--browser"), 0)
        self.window.assert_not_called()
        self.browser.assert_called_once_with("http://127.0.0.1:45678/")
        self.assertIn("Opened in the browser", self.stdout.getvalue())
        self.server.stop.assert_called_once_with()

    def test_unavailable_native_window_and_failed_browser_launch_report_manual_url(self):
        self.window.return_value = False
        self.browser.return_value = False
        self.assertEqual(self._main(), 0)
        self.browser.assert_called_once_with("http://127.0.0.1:45678/")
        self.assertIn("Open http://127.0.0.1:45678/ manually", self.stdout.getvalue())
        self.assertNotIn("Opened in the browser", self.stdout.getvalue())
        self.server.stop.assert_called_once_with()

    def test_headless_server_death_is_reported_as_failure(self):
        self.server.is_alive.side_effect = [True, False]
        self.sleep.side_effect = None
        self.assertEqual(self._main("--no-window"), 1)
        self.sleep.assert_called_once_with(1)
        self.assertIn("stopped unexpectedly", self.stderr.getvalue())
        self.server.stop.assert_called_once_with()

    def test_browser_session_also_terminates_if_server_dies(self):
        self.server.is_alive.return_value = False
        self.assertEqual(self._main("--browser"), 1)
        self.browser.assert_called_once()
        self.sleep.assert_not_called()
        self.assertIn("stopped unexpectedly", self.stderr.getvalue())
        self.server.stop.assert_called_once_with()

    def test_native_window_exception_still_stops_server(self):
        self.window.side_effect = RuntimeError("window failed")
        with self.assertRaisesRegex(RuntimeError, "window failed"):
            self._main()
        self.server.stop.assert_called_once_with()
        self.browser.assert_not_called()

    def test_browser_exception_still_stops_server(self):
        self.browser.side_effect = webbrowser.Error("browser failed")
        with self.assertRaisesRegex(webbrowser.Error, "browser failed"):
            self._main("--browser")
        self.server.stop.assert_called_once_with()

    def test_invalid_port_is_rejected_before_server_start(self):
        for port in ("-1", "65536"):
            with self.subTest(port=port):
                with self.assertRaises(SystemExit) as error:
                    self._main("--port", port)
                self.assertEqual(error.exception.code, 2)
        self.assertIn("--port must be between 0 and 65535", self.stderr.getvalue())
        self.factory.assert_not_called()
        self.free_port.assert_not_called()
        self.server.start.assert_not_called()


class ModuleEntrypointTests(unittest.TestCase):
    def test_python_module_invocation_returns_native_window_exit_code(self):
        worker = SimpleNamespace(run=Mock(), started=True, should_exit=False)
        thread = Mock()
        thread.is_alive.side_effect = [True, False]
        webview = SimpleNamespace(create_window=Mock(), start=Mock())
        stdout = io.StringIO()
        # run_module executes the real module as __main__; remove the cached
        # import only inside this test to avoid runpy's duplicate-module warning.
        with patch.dict(sys.modules, {"webview": webview}):
            sys.modules.pop("solidworks_mcp_app.__main__", None)
            with patch.object(sys, "argv", ["solidworks_mcp_app", "--port", "34567"]):
                with patch.object(launcher.uvicorn, "Config") as config:
                    with patch.object(launcher.uvicorn, "Server", return_value=worker):
                        with patch.object(launcher.threading, "Thread", return_value=thread):
                            with patch.object(launcher.logging, "basicConfig"):
                                with contextlib.redirect_stdout(stdout):
                                    with self.assertRaises(SystemExit) as error:
                                        runpy.run_module("solidworks_mcp_app.__main__", run_name="__main__")
        self.assertEqual(error.exception.code, 0)
        config.assert_called_once_with(
            http_server.app, host="127.0.0.1", port=34567,
            log_level="warning", access_log=False)
        webview.start.assert_called_once_with(debug=False)
        thread.join.assert_called_once_with(timeout=15)
        self.assertTrue(worker.should_exit)
        self.assertIn("listening on http://127.0.0.1:34567/", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
