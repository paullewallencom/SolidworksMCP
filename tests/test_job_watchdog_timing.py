"""Deterministic watchdog timing and blocking-event contracts."""
import json
import unittest
from unittest.mock import patch

from solidworks_mcp.automation import jobs, com_utils


class WatchdogTimingTests(unittest.TestCase):
    def setUp(self):
        self.manager = jobs.JobManager()
        self.job = jobs.Job("test", "")
        self.job.status = "running"
        self.job.started_at = 100
        self.job.last_progress_at = 100

    def test_timeout_without_readiness_event(self):
        with patch.object(jobs.time, "time", return_value=110), patch.object(com_utils, "detect_modal_dialog") as detect:
            self.manager._watchdog(self.job, {"max_runtime_sec": 5})
        self.assertEqual(self.job.status, "timeout")
        self.assertEqual(self.job.finished_at, 110)
        event = json.loads(self.job.error)
        self.assertEqual(event["code"], "BUDGET_EXCEEDED")
        self.assertEqual(event["actual"], 10)
        detect.assert_not_called()

    def test_persistent_modal_without_details_blocks_after_grace(self):
        clock = [100.0]
        def advance(seconds):
            clock[0] += seconds
        with patch.object(jobs.time, "time", side_effect=lambda: clock[0]), patch.object(jobs.time, "sleep", side_effect=advance), patch.object(com_utils, "detect_modal_dialog", return_value={"modal": True}) as detect:
            self.manager._watchdog(self.job, {"capture_screenshot": False, "interval_sec": .25})
        self.assertEqual(self.job.status, "blocked")
        self.assertEqual(detect.call_count, 3)
        self.assertEqual(clock[0], 100.5)
        self.assertEqual(json.loads(self.job.error)["dialog"], [])

    def test_modal_timing_uses_matching_com_start(self):
        self.job.last_com_method = "EditRebuild3"
        self.job.last_com_started_at = 101.0
        ui = {"modal": True, "detected_at": 101.25,
              "window_details": [{"classification": "unknown"}]}
        with patch.object(jobs.time, "time", return_value=100.0), patch.object(com_utils, "detect_modal_dialog", return_value=ui):
            self.manager._watchdog(self.job, {"capture_screenshot": False,
                "caused_by": {"com_method": "EditRebuild3"}})
        self.assertEqual(self.job.status, "blocked")
        event = self.job.watchdog["last_event"]
        self.assertEqual(event["detected_within_ms"], 250)
        self.assertEqual(event["detection_reference"]["com_call_started_at"], 101.0)
        self.assertEqual(event["detection_reference"]["com_method"], "EditRebuild3")
