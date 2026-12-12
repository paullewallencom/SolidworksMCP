"""Deterministic job lifecycle and watchdog failure-path tests."""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp.automation import jobs, runtime, com_utils


class JobLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.manager = jobs.JobManager(max_jobs=2)
        self.job = jobs.Job("test", "result = 42")

    def test_pending_serialization(self):
        data = self.job.to_dict()
        self.assertEqual(data["status"], "pending")
        self.assertIsNone(data["runtime_sec"])
        self.assertNotIn("code", data)
        self.assertEqual(self.job.to_dict(True)["code"], self.job.code)

    def test_finished_runtime(self):
        self.job.started_at = 10
        self.job.finished_at = 12.345
        self.assertEqual(self.job.to_dict()["runtime_sec"], 2.35)

    def test_running_runtime(self):
        self.job.started_at = 10
        with patch.object(jobs.time, "time", return_value=13):
            self.assertEqual(self.job.to_dict()["runtime_sec"], 3)

    def test_missing_job(self):
        self.assertIsNone(self.manager.get("missing"))
        self.assertIsNone(self.manager.wait("missing", 1))

    def test_wait_joins_running_job(self):
        self.job.status = "running"
        self.job.thread = Mock()
        self.manager._jobs[self.job.id] = self.job
        self.assertIs(self.manager.wait(self.job.id, .1), self.job)
        self.job.thread.join.assert_called_once_with(.1)

    def test_wait_does_not_join_finished_job(self):
        self.job.status = "done"
        self.job.thread = Mock()
        self.job.thread.is_alive.return_value = False
        self.manager._jobs[self.job.id] = self.job
        self.manager.wait(self.job.id, 1)
        self.job.thread.join.assert_not_called()

    def test_list_excludes_source(self):
        self.manager._jobs[self.job.id] = self.job
        self.assertEqual(self.manager.list()[0]["job_id"], self.job.id)
        self.assertNotIn("code", self.manager.list()[0])

    def test_prune_oldest_finished_preserves_active(self):
        old = jobs.Job("old", "")
        old.status, old.finished_at = "error", 1
        recent = jobs.Job("recent", "")
        recent.status, recent.finished_at = "timeout", 2
        self.manager._jobs = {j.id:j for j in (old, recent, self.job)}
        self.manager._prune_locked()
        self.assertEqual(list(self.manager._jobs), [self.job.id])

    def test_prune_under_capacity(self):
        self.job.status = "done"
        self.manager._jobs[self.job.id] = self.job
        self.manager._prune_locked()
        self.assertIs(self.manager.get(self.job.id), self.job)

    def test_submit_without_watchdog(self):
        with patch.object(jobs.threading, "Thread") as thread:
            job = self.manager.submit("pass", dict, watchdog=False)
        self.assertIs(self.manager.get(job.id), job)
        thread.return_value.start.assert_called_once()
        self.assertIsNone(job.watchdog_thread)

    def test_submit_watchdog_startup_timeout(self):
        with patch.object(jobs.threading, "Thread") as thread, patch.object(jobs.threading, "Event") as event:
            event.return_value.wait.return_value = False
            worker, monitor = Mock(), Mock()
            thread.side_effect = [worker, monitor]
            job = self.manager.submit("pass", dict)
        self.assertEqual(job.status, "blocked")
        self.assertEqual(json.loads(job.error)["code"], "WATCHDOG_STARTUP_TIMEOUT")
        worker.start.assert_not_called()
        monitor.start.assert_called_once()

    def test_submit_blocked_preflight_never_starts_worker(self):
        worker, monitor = Mock(), Mock()
        def make_thread(*args, **kwargs):
            if kwargs["target"] == self.manager._run:
                return worker
            job = kwargs["args"][0]
            monitor.start.side_effect = lambda: setattr(job, "status", "blocked")
            return monitor
        with patch.object(jobs.threading,"Thread",side_effect=make_thread), patch.object(jobs.threading,"Event") as event:
            event.return_value.wait.return_value = True
            job = self.manager.submit("pass",dict)
        self.assertEqual(job.status,"blocked")
        worker.start.assert_not_called()

    def test_run_captures_output_and_balances_com(self):
        self.job.code = "import sys; print('out'); print('err', file=sys.stderr); result = 42"
        com = NS(CoInitialize=Mock(), CoUninitialize=Mock())
        stdout, stderr = sys.stdout, sys.stderr
        with patch.dict(sys.modules, {"pythoncom":com}):
            self.manager._run(self.job, dict)
        self.assertEqual(self.job.status,"done")
        self.assertEqual(self.job.result,"42")
        self.assertEqual(self.job.stdout,"out\n")
        self.assertEqual(self.job.stderr,"err\n")
        self.assertIs(sys.stdout,stdout)
        self.assertIs(sys.stderr,stderr)
        com.CoInitialize.assert_called_once()
        com.CoUninitialize.assert_called_once()

    def test_run_com_initialization_failure(self):
        com = NS(CoInitialize=Mock(side_effect=RuntimeError("COM init")), CoUninitialize=Mock())
        factory = Mock()
        with patch.dict(sys.modules,{"pythoncom":com}):
            self.manager._run(self.job,factory)
        self.assertEqual(self.job.status,"error")
        self.assertIn("COM init",self.job.error)
        factory.assert_not_called()
        com.CoUninitialize.assert_not_called()

    def test_run_context_failure_releases_com(self):
        com = NS(CoInitialize=Mock(),CoUninitialize=Mock())
        with patch.dict(sys.modules,{"pythoncom":com}):
            self.manager._run(self.job,Mock(side_effect=RuntimeError("context")))
        self.assertEqual(self.job.status,"error")
        com.CoUninitialize.assert_called_once()

    def test_run_script_failure_retains_output(self):
        self.job.code = "print('before'); raise ValueError('bad script')"
        com = NS(CoInitialize=Mock(),CoUninitialize=Mock())
        with patch.dict(sys.modules,{"pythoncom":com}):
            self.manager._run(self.job,dict)
        self.assertEqual(self.job.status,"error")
        self.assertEqual(self.job.stdout,"before\n")
        self.assertIn("ValueError: bad script",self.job.error)
        com.CoUninitialize.assert_called_once()

    def test_run_uninitialize_failure_still_finishes(self):
        com = NS(CoInitialize=Mock(),CoUninitialize=Mock(side_effect=RuntimeError("cleanup")))
        with patch.dict(sys.modules,{"pythoncom":com}):
            self.manager._run(self.job,dict)
        self.assertEqual(self.job.status,"done")
        self.assertIsNotNone(self.job.finished_at)
        self.assertIn("cleanup", self.job.worker_cleanup_error)
        self.assertTrue(self.job.activity()["recovery_required"])

    def test_run_observed_com_state_write_failure(self):
        self.job.code = "result = com_get(None, 'Read')"
        self.job.watchdog_com_state_path = "unused"
        self.job.watchdog_expected_com_method = "Read"
        com = NS(CoInitialize=Mock(),CoUninitialize=Mock())
        with patch.dict(sys.modules,{"pythoncom":com}), patch.object(runtime,"atomic_json_write",side_effect=OSError("disk")) as write:
            self.manager._run(self.job,lambda: {"com_get":lambda obj,name: 7})
        self.assertEqual(self.job.result,"7")
        self.assertEqual(self.job.last_com_method,"Read")
        write.assert_called_once()

    def test_run_preserves_timeout_status_and_finish_time(self):
        com = NS(CoInitialize=Mock(),CoUninitialize=Mock())
        def factory():
            self.job.status = "timeout"
            self.job.finished_at = 123
            return {}
        with patch.dict(sys.modules,{"pythoncom":com}):
            self.manager._run(self.job,factory)
        self.assertEqual(self.job.status,"timeout")
        self.assertEqual(self.job.finished_at,123)


class WatchdogFailureTests(unittest.TestCase):
    def setUp(self):
        self.manager = jobs.JobManager()
        self.job = jobs.Job("test","")

    def test_isolated_recovered_event_preserves_running_status(self):
        self.job.status = "running"
        with patch.object(jobs.time,"time",return_value=123):
            self.manager._set_isolated_event(self.job,{"state":"UI_RECOVERED","event":{"code":"UI_RECOVERED"}})
        self.assertEqual(self.job.status,"running")
        self.assertEqual(self.job.last_progress_at,123)
        self.assertIsNone(self.job.error)

    def test_isolated_timeout_event(self):
        self.manager._set_isolated_event(self.job,{"state":"TIMEOUT","event":{"code":"BUDGET_EXCEEDED"}})
        self.assertEqual(self.job.status,"timeout")
        self.assertEqual(json.loads(self.job.error)["code"],"BUDGET_EXCEEDED")

    def test_isolated_default_blocked_event(self):
        self.manager._set_isolated_event(self.job,{"code":"failure"})
        self.assertEqual(self.job.status,"blocked")
        self.assertEqual(self.job.watchdog["state"],"UI_RECOVERY_FAILED")

    def test_isolated_process_start_failure(self):
        with tempfile.TemporaryDirectory() as root:
            ready = threading.Event()
            with patch.object(runtime,"default_state_dir",return_value=Path(root)), patch.object(jobs.subprocess,"Popen",side_effect=OSError("spawn")):
                self.manager._watchdog_isolated(self.job,{},ready)
            self.assertTrue(ready.is_set())
            self.assertEqual(self.job.status,"blocked")
            self.assertEqual(json.loads(self.job.error)["code"],"WATCHDOG_PROCESS_FAILED")
            self.assertTrue((Path(root)/"watchdog-jobs"/"test"/"stop").exists())

    def test_isolated_preflight_event_terminates_process(self):
        with tempfile.TemporaryDirectory() as root:
            ready = threading.Event()
            process = Mock()
            process.poll.return_value = None
            def spawn(*args,**kwargs):
                path = Path(root)/"watchdog-jobs"/"test"/"event.json"
                path.write_text(json.dumps({"state":"UI_RECOVERY_FAILED","event":{"code":"MODAL_DIALOG_BLOCKING"}}),encoding="utf-8")
                return process
            with patch.object(runtime,"default_state_dir",return_value=Path(root)), patch.object(jobs.subprocess,"Popen",side_effect=spawn):
                self.manager._watchdog_isolated(self.job,{},ready)
            self.assertTrue(ready.is_set())
            self.assertEqual(self.job.status,"blocked")
            process.terminate.assert_called_once()
            process.wait.assert_called_once_with(timeout=1.0)

    def test_isolated_process_exits_before_ready(self):
        with tempfile.TemporaryDirectory() as root:
            process = Mock()
            process.poll.return_value = 3
            process.returncode = 3
            with patch.object(runtime,"default_state_dir",return_value=Path(root)), patch.object(jobs.subprocess,"Popen",return_value=process):
                self.manager._watchdog_isolated(self.job,{})
            self.assertEqual(self.job.status,"blocked")
            self.assertIn("code 3",self.job.error)
            process.terminate.assert_not_called()

    def test_isolated_ready_then_job_finishes(self):
        with tempfile.TemporaryDirectory() as root:
            ready = threading.Event()
            process = Mock()
            process.poll.return_value = None
            def spawn(*args,**kwargs):
                (Path(root)/"watchdog-jobs"/"test"/"ready.json").touch()
                self.job.status = "done"
                return process
            with patch.object(runtime,"default_state_dir",return_value=Path(root)), patch.object(jobs.subprocess,"Popen",side_effect=spawn):
                self.manager._watchdog_isolated(self.job,{},ready)
            self.assertTrue(ready.is_set())
            self.assertEqual(self.job.status,"done")
            process.terminate.assert_called_once()

    def test_watchdog_basic_modal_disappears(self):
        ready = threading.Event()
        def finish(*args):
            self.job.status = "done"
        with patch.object(com_utils,"detect_modal_dialog",side_effect=[{"modal":True,"inspection_level":"basic"},{"modal":False}]), patch.object(jobs.time,"sleep",side_effect=finish):
            self.manager._watchdog(self.job,{},ready)
        self.assertTrue(ready.is_set())
        self.assertIsNone(self.job.watchdog)

    def test_watchdog_known_dialog_resolution_failure(self):
        ui = {"modal":True,"window_details":[{"classification":"dimension_modify"}]}
        with patch.object(com_utils,"detect_modal_dialog",return_value=ui), patch.object(com_utils,"resolve_known_dialog",return_value={"resolved":False}) as resolve:
            self.manager._watchdog(self.job,{"auto_resolve_known":["dimension_modify"],"capture_screenshot":False})
        self.assertEqual(self.job.status,"blocked")
        self.assertTrue(self.job.watchdog["last_event"]["auto_recovery_attempted"])
        resolve.assert_called_once()

    def test_screenshot_missing_window(self):
        self.assertFalse(jobs.capture_ui_problem_screenshot({}, "test")["captured"])

    def test_screenshot_invalid_bounds(self):
        gui = NS(ShowWindow=Mock(),BringWindowToTop=Mock(),GetWindowRect=lambda hwnd:(1,1,1,2))
        with patch.dict(sys.modules,{"win32gui":gui,"win32con":NS(SW_SHOW=5)}), patch.object(jobs.time,"sleep"):
            result = jobs.capture_ui_problem_screenshot({"main_window_hwnd":1},"test")
        self.assertEqual(result["error"],"invalid_window_bounds")

    def test_screenshot_persistence_no_image(self):
        capture = {"captured":False}
        self.assertIs(jobs.persist_ui_problem_screenshot(capture),capture)

    def test_screenshot_persistence_failure_discards_image(self):
        image = Mock()
        image.save.side_effect = OSError("disk full")
        result = jobs.persist_ui_problem_screenshot({"captured":True,"path":"unused","_deferred_image":image})
        self.assertFalse(result["captured"])
        self.assertNotIn("_deferred_image",result)
        self.assertIn("disk full",result["error"])
