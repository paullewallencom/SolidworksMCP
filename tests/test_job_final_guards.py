import ctypes
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from PIL import Image, ImageGrab
from solidworks_mcp.automation import jobs, runtime, com_utils


class JobFinalGuards(unittest.TestCase):
    def test_deferred_rgb_capture_with_dpi_failure(self):
        gui = NS(ShowWindow=Mock(), BringWindowToTop=Mock(),
                 GetWindowRect=lambda hwnd: (0, 0, 10, 10))
        dpi = Mock(side_effect=OSError("DPI unavailable"))
        with tempfile.TemporaryDirectory() as root:
            path = str(Path(root)/"frame.png")
            with patch.dict(sys.modules, {"win32gui":gui, "win32con":NS(SW_SHOW=5)}), patch.object(ctypes, "windll", NS(user32=NS(SetThreadDpiAwarenessContext=dpi)), create=True), patch.object(ImageGrab, "grab", return_value=Image.new("RGBA", (10,10))), patch.object(jobs.time, "sleep"):
                result = jobs.capture_ui_problem_screenshot({"main_window_hwnd":1,"window_details":[{"hwnd":2}]}, "test", path, defer_save=True)
            self.assertTrue(result["captured"])
            self.assertEqual(result["_deferred_image"].mode, "RGB")
            gui.BringWindowToTop.assert_any_call(2)
            self.assertFalse(Path(path).exists())
            jobs.persist_ui_problem_screenshot(result)
            self.assertTrue(Path(path).is_file())

    def test_dpi_restore_failure_preserves_capture(self):
        gui = NS(ShowWindow=Mock(), BringWindowToTop=Mock(),
                 GetWindowRect=lambda hwnd: (0,0,10,10))
        dpi = Mock(side_effect=[123, OSError("restore failed")])
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(sys.modules, {"win32gui":gui,"win32con":NS(SW_SHOW=5)}), patch.object(ctypes,"windll",NS(user32=NS(SetThreadDpiAwarenessContext=dpi)),create=True), patch.object(ImageGrab,"grab",return_value=Image.new("RGB",(10,10))), patch.object(jobs.time,"sleep"):
                result = jobs.capture_ui_problem_screenshot({"main_window_hwnd":1},"test",str(Path(root)/"frame.png"),defer_save=True)
            self.assertTrue(result["captured"])
            self.assertEqual(dpi.call_count,2)
            self.assertEqual(dpi.call_args.args,(123,))

    def test_preflight_wait_then_blocked_event(self):
        manager, job = jobs.JobManager(), jobs.Job("test","")
        process = Mock()
        process.poll.return_value = None
        with tempfile.TemporaryDirectory() as root:
            def publish(*args):
                (Path(root)/"watchdog-jobs"/"test"/"event.json").write_text(json.dumps({"event":{"code":"MODAL_DIALOG_BLOCKING"}}),encoding="utf-8")
            with patch.object(runtime,"default_state_dir",return_value=Path(root)), patch.object(jobs.subprocess,"Popen",return_value=process), patch.object(jobs.time,"sleep",side_effect=publish):
                manager._watchdog_isolated(job,{})
            self.assertEqual(job.status,"blocked")
            self.assertEqual(json.loads(job.error)["code"],"MODAL_DIALOG_BLOCKING")
            process.terminate.assert_called_once()

    def test_late_script_failure_preserves_timeout_status(self):
        manager, job = jobs.JobManager(), jobs.Job("test","publish(); raise ValueError('late failure')")
        com = NS(CoInitialize=Mock(),CoUninitialize=Mock())
        def publish():
            event = {"code": "BUDGET_EXCEEDED"}
            job.record_watchdog("TIMEOUT", [event], event, "timeout", 123)
        with patch.dict(sys.modules,{"pythoncom":com}):
            manager._run(job,lambda: {"publish": publish})
        self.assertEqual(job.status,"timeout")
        self.assertEqual(job.finished_at,123)
        self.assertEqual(json.loads(job.error)["code"], "BUDGET_EXCEEDED")
        self.assertIn("ValueError: late failure", job.worker_error)
        self.assertTrue(job.activity()["recovery_required"])
        com.CoUninitialize.assert_called_once()
