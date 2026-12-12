import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp.automation import jobs, runtime, com_utils


class WatchdogCleanupGuards(unittest.TestCase):
    def setUp(self):
        self.manager = jobs.JobManager()
        self.job = jobs.Job("test", "")

    def test_cleanup_failures_preserve_primary_error(self):
        with tempfile.TemporaryDirectory() as root:
            process = Mock()
            process.poll.return_value = None
            process.terminate.side_effect = OSError("terminate failed")
            log = Mock()
            log.close.side_effect = OSError("close failed")
            def spawn(*args, **kwargs):
                (Path(root)/"watchdog-jobs"/"test"/"event.json").write_text(
                    json.dumps({"event":{"code":"MODAL_DIALOG_BLOCKING"}}), encoding="utf-8")
                return process
            with patch.object(runtime, "default_state_dir", return_value=Path(root)), patch.object(jobs.subprocess, "Popen", side_effect=spawn), patch.object(jobs, "open", return_value=log, create=True), patch.object(Path, "touch", side_effect=OSError("stop failed")):
                self.manager._watchdog_isolated(self.job, {})
            self.assertEqual(self.job.status, "blocked")
            self.assertEqual(json.loads(self.job.error)["code"], "MODAL_DIALOG_BLOCKING")
            self.assertIn("terminate failed", self.job.watchdog_cleanup_error)
            self.assertTrue(self.job.activity()["recovery_required"])
            process.terminate.assert_called_once()
            log.close.assert_called_once()

    def test_log_open_failure_does_not_spawn(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.object(runtime, "default_state_dir", return_value=Path(root)), patch.object(jobs, "open", side_effect=OSError("log unavailable"), create=True), patch.object(jobs.subprocess, "Popen") as spawn:
                self.manager._watchdog_isolated(self.job, {})
            self.assertEqual(self.job.status, "blocked")
            self.assertIn("log unavailable", self.job.error)
            spawn.assert_not_called()

    def test_screenshot_failure_returns_error(self):
        gui = NS(ShowWindow=Mock(side_effect=OSError("show failed")),
                 BringWindowToTop=Mock(), GetWindowRect=Mock(side_effect=OSError("bounds failed")))
        with patch.dict(sys.modules, {"win32gui":gui, "win32con":NS(SW_SHOW=5)}), patch.object(jobs.time, "sleep"):
            result = jobs.capture_ui_problem_screenshot({"main_window_hwnd":1}, "test")
        self.assertFalse(result["captured"])
        self.assertIn("bounds failed", result["error"])

    def test_deferred_screenshot_is_persisted_after_dialog_resolution(self):
        ui = {"modal":True,"window_details":[{"classification":"dimension_modify"}]}
        capture = {"captured":True,"_deferred_image":Mock(),"path":"frame.png"}
        persisted = {"captured":True,"path":"frame.png"}
        def finish(*args):
            self.job.status = "done"
        with patch.object(com_utils, "detect_modal_dialog", return_value=ui), patch.object(com_utils, "resolve_known_dialog", return_value={"resolved":True}), patch.object(jobs, "capture_ui_problem_screenshot", return_value=capture) as grab, patch.object(jobs, "persist_ui_problem_screenshot", return_value=persisted) as save, patch.object(jobs.time, "sleep", side_effect=finish):
            self.manager._watchdog(self.job, {"auto_resolve_known":["dimension_modify"]})
        grab.assert_called_once_with(ui, self.job.id, None, defer_save=True)
        save.assert_called_once_with(capture)
        self.assertEqual(self.job.watchdog["last_event"]["screenshot_capture"], persisted)
        self.assertEqual(self.job.watchdog["state"], "UI_RECOVERED")
