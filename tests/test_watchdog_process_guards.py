import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from solidworks_mcp.automation import jobs, runtime, com_utils


class WatchdogProcessGuards(unittest.TestCase):
    def setUp(self):
        self.manager = jobs.JobManager()
        self.job = jobs.Job("test", "")

    def test_readiness_timeout(self):
        with tempfile.TemporaryDirectory() as root:
            process = Mock()
            process.poll.return_value = None
            with patch.object(runtime, "default_state_dir", return_value=Path(root)), patch.object(jobs.subprocess, "Popen", return_value=process), patch.object(jobs.time, "time", side_effect=[0, 6, 7]):
                self.manager._watchdog_isolated(self.job, {})
            self.assertEqual(self.job.status, "blocked")
            self.assertIn("readiness timed out", self.job.error)
            process.terminate.assert_called_once()

    def test_running_process_exit(self):
        with tempfile.TemporaryDirectory() as root:
            process = Mock()
            process.poll.return_value = 9
            process.returncode = 9
            def spawn(*args, **kwargs):
                (Path(root)/"watchdog-jobs"/"test"/"ready.json").touch()
                return process
            with patch.object(runtime, "default_state_dir", return_value=Path(root)), patch.object(jobs.subprocess, "Popen", side_effect=spawn):
                self.manager._watchdog_isolated(self.job, {})
            self.assertEqual(self.job.status, "blocked")
            self.assertIn("code 9", self.job.error)
            process.terminate.assert_not_called()

    def test_event_after_readiness(self):
        with tempfile.TemporaryDirectory() as root:
            process = Mock()
            process.poll.return_value = None
            folder = Path(root)/"watchdog-jobs"/"test"
            def spawn(*args, **kwargs):
                (folder/"ready.json").touch()
                return process
            def publish(*args):
                (folder/"event.json").write_text(json.dumps({
                    "state":"TIMEOUT", "event":{"code":"BUDGET_EXCEEDED"}}), encoding="utf-8")
            with patch.object(runtime, "default_state_dir", return_value=Path(root)), patch.object(jobs.subprocess, "Popen", side_effect=spawn), patch.object(jobs.time, "sleep", side_effect=publish):
                self.manager._watchdog_isolated(self.job, {})
            self.assertEqual(self.job.status, "timeout")
            self.assertEqual(json.loads(self.job.error)["code"], "BUDGET_EXCEEDED")
            process.terminate.assert_called_once()

    def test_detailed_modal_confirmation(self):
        basic = {"modal":True,"inspection_level":"basic","detected_at":123}
        detailed = {"modal":True,"window_details":[{"classification":"unknown"}]}
        with patch.object(com_utils, "detect_modal_dialog", side_effect=[basic,detailed]) as detect:
            self.manager._watchdog(self.job, {"capture_screenshot":False})
        self.assertEqual(self.job.status, "blocked")
        self.assertEqual(detailed["detected_at"],123)
        self.assertEqual(detect.call_count,2)

    def test_empty_modal_grace_period(self):
        def finish(*args):
            self.job.status = "done"
        with patch.object(com_utils, "detect_modal_dialog", return_value={"modal":True}), patch.object(jobs.time, "sleep", side_effect=finish):
            self.manager._watchdog(self.job, {"capture_screenshot":False})
        self.assertEqual(self.job.status, "done")
        self.assertIsNone(self.job.watchdog)
