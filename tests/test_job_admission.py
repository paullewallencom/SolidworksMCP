"""Mutation admission and asynchronous recovery fencing regressions."""
import json
import sys
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp import server
from solidworks_mcp.automation import jobs
import test_server_dispatch as fixtures


class JobAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.manager = jobs.JobManager(max_jobs=1)
        self.job = jobs.Job("previous", "pass")
        self.manager._jobs[self.job.id] = self.job

    def set_thread(self, field, alive):
        thread = Mock()
        thread.is_alive.return_value = alive
        setattr(self.job, field, thread)
        return thread

    def test_pending_reservation_blocks_second_submit(self):
        with patch.object(jobs.threading, "Thread") as thread:
            with self.assertRaises(jobs.JobSubmissionBlocked) as blocked:
                self.manager.submit("pass", dict, watchdog=False)
        thread.assert_not_called()
        self.assertEqual(blocked.exception.blockers[0]["job_id"], self.job.id)
        self.assertTrue(blocked.exception.blockers[0]["blocks_cad_access"])
        self.assertFalse(blocked.exception.blockers[0]["recovery_required"])

    def test_done_status_with_live_worker_is_not_quiescent(self):
        self.job.status = "done"
        self.job.worker_dispatched = True
        self.set_thread("thread", True)
        self.assertTrue(self.manager.blocking_jobs()[0]["worker_alive"])
        self.manager._prune_locked()
        self.assertIs(self.manager.get(self.job.id), self.job)

    def test_live_watchdog_blocks_after_predispatch_failure(self):
        self.job.status = "blocked"
        self.set_thread("thread", False)
        self.set_thread("watchdog_thread", True)
        state = self.manager.blocking_jobs()[0]
        self.assertTrue(state["watchdog_alive"])
        self.assertFalse(state["worker_dispatched"])
        self.assertFalse(state["recovery_required"])
        self.manager._prune_locked()
        self.assertIs(self.manager.get(self.job.id), self.job)

    def test_quiescent_predispatch_failure_does_not_latch_recovery(self):
        self.job.status = "blocked"
        self.set_thread("thread", False)
        self.set_thread("watchdog_thread", False)
        self.assertEqual(self.manager.blocking_jobs(), [])
        self.manager._prune_locked()
        self.assertIsNone(self.manager.get(self.job.id))

    def test_dispatched_abnormal_terminal_states_remain_fenced(self):
        self.job.worker_dispatched = True
        self.set_thread("thread", False)
        for status in ("timeout", "blocked", "error"):
            with self.subTest(status=status):
                self.job.status = status
                self.job.worker_finished_at = 123.
                state = self.manager.blocking_jobs()[0]
                self.assertTrue(state["recovery_required"])
                self.assertFalse(state["worker_alive"])
                self.manager._prune_locked()
                self.assertIs(self.manager.get(self.job.id), self.job)
                with self.assertRaises(jobs.JobSubmissionBlocked):
                    self.manager.submit("pass", dict, watchdog=False)

    def test_normal_completion_allows_new_submit_and_pruning(self):
        self.job.status = "done"
        self.job.worker_dispatched = True
        self.job.worker_finished_at = 123.
        self.set_thread("thread", False)
        self.set_thread("watchdog_thread", False)
        self.assertEqual(self.manager.blocking_jobs(), [])
        with patch.object(jobs.threading, "Thread") as thread:
            new = self.manager.submit("pass", dict, watchdog=False)
        thread.return_value.start.assert_called_once()
        self.assertIsNone(self.manager.get(self.job.id))
        self.assertIs(self.manager.get(new.id), new)

    def test_cleanup_failures_latch_recovery_even_with_done_status(self):
        self.job.status = "done"
        self.job.worker_dispatched = True
        for field in ("worker_cleanup_error", "watchdog_cleanup_error"):
            with self.subTest(field=field):
                setattr(self.job, field, "cleanup failure")
                self.assertTrue(self.manager.blocking_jobs()[0]["recovery_required"])
                self.manager._prune_locked()
                self.assertIs(self.manager.get(self.job.id), self.job)
                setattr(self.job, field, None)

    def test_worker_start_failure_reports_error_without_dispatch(self):
        self.manager._jobs.clear()
        thread = Mock()
        thread.start.side_effect = RuntimeError("start failed")
        thread.is_alive.return_value = False
        with patch.object(jobs.threading, "Thread", return_value=thread):
            job = self.manager.submit("pass", dict, watchdog=False)
        self.assertEqual(job.status, "error")
        self.assertEqual(json.loads(job.error)["code"], "JOB_START_FAILED")
        self.assertFalse(job.worker_dispatched)
        self.assertEqual(self.manager.blocking_jobs(), [])

    def test_no_join_when_pending_worker_not_started(self):
        thread = self.set_thread("thread", False)
        self.assertIs(self.manager.wait(self.job.id, .1), self.job)
        thread.join.assert_not_called()

    def test_wait_can_join_worker_after_watchdog_terminal_status(self):
        self.job.status = "timeout"
        thread = self.set_thread("thread", True)
        self.assertIs(self.manager.wait(self.job.id, .1), self.job)
        thread.join.assert_called_once_with(.1)

    def test_terminal_preflight_before_worker_entry_never_calls_com(self):
        self.manager._set_isolated_event(
            self.job, {"state": "UI_RECOVERY_FAILED",
                       "event": {"code": "MODAL_DIALOG_BLOCKING"}})
        com = NS(CoInitialize=Mock(), CoUninitialize=Mock())
        factory = Mock()
        with patch.dict(sys.modules, {"pythoncom": com}):
            self.manager._run(self.job, factory)
        com.CoInitialize.assert_not_called()
        com.CoUninitialize.assert_not_called()
        factory.assert_not_called()
        self.assertFalse(self.job.worker_dispatched)
        self.assertFalse(self.job.script_dispatched)
        self.assertEqual(self.job.status, "blocked")

    def test_terminal_event_during_context_setup_prevents_script(self):
        effect = Mock()
        self.job.code = "effect()"
        com = NS(CoInitialize=Mock(), CoUninitialize=Mock())
        def factory():
            self.manager._set_isolated_event(
                self.job, {"state": "TIMEOUT", "event": {"code": "BUDGET_EXCEEDED"}})
            return {"effect": effect}
        with patch.dict(sys.modules, {"pythoncom": com}):
            self.manager._run(self.job, factory)
        effect.assert_not_called()
        com.CoUninitialize.assert_called_once()
        self.assertTrue(self.job.worker_dispatched)
        self.assertFalse(self.job.script_dispatched)
        state = self.manager.blocking_jobs()[0]
        self.assertTrue(state["recovery_required"])
        self.assertIsNotNone(state["worker_finished_at"])

    def test_late_watchdog_event_preserves_completion_but_latches_uncertainty(self):
        self.job.status = "done"
        self.job.worker_dispatched = True
        self.job.finished_at = 42.
        self.job.worker_finished_at = 42.
        self.manager._set_isolated_event(
            self.job, {"state": "TIMEOUT", "event": {"code": "BUDGET_EXCEEDED"}})
        self.assertEqual(self.job.status, "done")
        self.assertEqual(self.job.finished_at, 42.)
        self.assertIsNone(self.job.watchdog)
        self.assertIsNone(self.job.error)
        state = self.manager.blocking_jobs()[0]
        self.assertTrue(state["recovery_required"])
        self.assertEqual(state["late_watchdog_event"]["event"]["code"], "BUDGET_EXCEEDED")

    def test_late_recovery_event_does_not_reopen_or_replace_completed_job(self):
        self.job.status = "done"
        self.job.worker_dispatched = True
        self.job.finished_at = self.job.worker_finished_at = 42.
        self.manager._set_isolated_event(
            self.job, {"state": "UI_RECOVERED", "event": {"code": "UI_RECOVERED"}})
        self.assertEqual(self.job.status, "done")
        self.assertEqual(self.job.finished_at, 42.)
        self.assertIsNone(self.job.late_watchdog_event)
        self.assertEqual(self.manager.blocking_jobs(), [])

    def test_worker_that_disappears_without_cleanup_is_unreconciled(self):
        self.job.status = "running"
        self.job.worker_dispatched = True
        self.set_thread("thread", False)
        state = self.manager.blocking_jobs()[0]
        self.assertTrue(state["worker_lost"])
        self.assertTrue(state["recovery_required"])
        self.manager._prune_locked()
        self.assertIs(self.manager.get(self.job.id), self.job)

    def test_real_worker_timeout_remains_fenced_after_actual_exit(self):
        self.manager._jobs.clear()
        entered, release = threading.Event(), threading.Event()
        com = NS(CoInitialize=Mock(), CoUninitialize=Mock())
        with patch.dict(sys.modules, {"pythoncom": com}):
            job = self.manager.submit(
                "entered.set(); release.wait(10); result = 'late result'",
                lambda: {"entered": entered, "release": release}, watchdog=False)
            try:
                self.assertTrue(entered.wait(5.))
                self.manager._set_isolated_event(
                    job, {"state": "TIMEOUT", "event": {"code": "BUDGET_EXCEEDED"}})
                state = self.manager.blocking_jobs()[0]
                self.assertTrue(state["worker_alive"])
                self.assertTrue(state["script_dispatched"])
                self.assertTrue(state["recovery_required"])
                with self.assertRaises(jobs.JobSubmissionBlocked):
                    self.manager.submit("pass", dict, watchdog=False)
            finally:
                release.set()
                job.thread.join(10.)
        self.assertFalse(job.thread.is_alive())
        com.CoUninitialize.assert_called_once()
        state = self.manager.blocking_jobs()[0]
        self.assertTrue(state["recovery_required"])
        self.assertFalse(state["worker_alive"])
        self.assertEqual(job.status, "timeout")
        self.assertEqual(job.result, "late result")
        self.assertEqual(json.loads(job.error)["code"], "BUDGET_EXCEEDED")
        self.assertIsNotNone(state["worker_finished_at"])

    def test_worker_cleanup_is_part_of_active_admission(self):
        self.manager._jobs.clear()
        cleaning, release = threading.Event(), threading.Event()
        def cleanup():
            cleaning.set()
            release.wait(10.)
        com = NS(CoInitialize=Mock(), CoUninitialize=Mock(side_effect=cleanup))
        with patch.dict(sys.modules, {"pythoncom": com}):
            job = self.manager.submit("result = 42", dict, watchdog=False)
            try:
                self.assertTrue(cleaning.wait(5.))
                state = self.manager.blocking_jobs()[0]
                self.assertTrue(state["worker_alive"])
                self.assertEqual(state["status"], "running")
                self.assertIsNone(state["worker_finished_at"])
            finally:
                release.set()
                job.thread.join(10.)
        self.assertFalse(job.thread.is_alive())
        self.assertEqual(job.status, "done")
        self.assertEqual(self.manager.blocking_jobs(), [])

    def test_system_exit_is_a_dispatched_failure_not_a_stuck_running_job(self):
        self.job.code = "raise SystemExit(3)"
        com = NS(CoInitialize=Mock(), CoUninitialize=Mock())
        with patch.dict(sys.modules, {"pythoncom": com}):
            self.manager._run(self.job, dict)
        self.assertEqual(self.job.status, "error")
        self.assertIn("SystemExit: 3", self.job.worker_error)
        self.assertTrue(self.manager.blocking_jobs()[0]["recovery_required"])
        com.CoUninitialize.assert_called_once()


class ServerJobAdmissionTests(unittest.TestCase):
    def setUp(self):
        fixtures.ServerDispatchTests.setUp(self)
        self.manager = jobs.JobManager()
        self.job = jobs.Job("test-job", "pass")
        self.swap = patch.object(server, "job_manager", self.manager)
        self.swap.start()
        self.addCleanup(self.swap.stop)

    invoke = fixtures.ServerDispatchTests.invoke

    def register(self, status="running", dispatched=True):
        self.job.status = status
        self.job.worker_dispatched = dispatched
        self.manager._jobs[self.job.id] = self.job

    def assert_no_cad_admission(self):
        self.sw._document_snapshot.assert_not_called()
        self.sw.ui_preflight.assert_not_called()
        self.sw.ui_postflight.assert_not_called()
        self.runtime.begin_tool.assert_not_called()
        self.sw.recover_environment.assert_not_called()

    def test_active_job_blocks_mutations_reads_recovery_and_other_scripts(self):
        self.register()
        for name, arguments in (
                ("create_new_part", {}), ("list_bodies", {}),
                ("activate_document", {"title": "Part"}),
                ("recover_environment", {}), ("execute_python_async", {"code": "pass"}),
                ("execute_python", {"code": "pass"}), ("unknown-route", {})):
            with self.subTest(name=name):
                _, data = self.invoke(name, arguments)
                self.assertEqual(data["error"]["code"], "BUSY")
                details = data["error"]["details"]
                self.assertEqual(details["blocking_jobs"][0]["job_id"], self.job.id)
                self.assertFalse(details["recovery_required"])
        self.assert_no_cad_admission()
        self.sw.create_new_part.assert_not_called()
        self.sw.list_bodies.assert_not_called()

    def test_unresolved_job_blocks_even_after_worker_exit(self):
        self.register("timeout")
        _, data = self.invoke("run_transaction", {"name": "unsafe", "operations": []})
        self.assertEqual(data["error"]["code"], "CAD_OUTCOME_UNCERTAIN")
        self.assertTrue(data["error"]["details"]["recovery_required"])
        self.assertFalse(data["error"]["recoverable"])
        self.assert_no_cad_admission()
        self.sw.run_transaction.assert_not_called()

    def test_job_poll_and_list_are_available_without_com_or_runtime_preflight(self):
        self.register("timeout")
        self.job.error = "watchdog timeout"
        header, data = self.invoke("get_job_result", {"job_id": self.job.id, "typo": 1})
        self.assertIn("[ERROR]", header)
        self.assertEqual(data["status"], "timeout")
        self.assertTrue(data["recovery_required"])
        self.assertTrue(data["blocks_cad_access"])
        self.assertEqual(data["warnings"][0]["code"], "IGNORED_ARGUMENTS")
        header, data = self.invoke("list_jobs", {})
        self.assertIn("[SUCCESS]", header)
        self.assertEqual(data["jobs"][0]["job_id"], self.job.id)
        self.assertTrue(data["jobs"][0]["recovery_required"])
        self.assert_no_cad_admission()

    def test_dispatch_lock_blocks_conflicting_call_but_not_job_diagnostics(self):
        self.assertTrue(server._cad_dispatch_lock.acquire(blocking=False))
        try:
            _, data = self.invoke("create_new_part", {})
            self.assertEqual(data["error"]["code"], "BUSY")
            header, data = self.invoke("list_jobs", {})
            self.assertIn("[SUCCESS]", header)
            self.assertEqual(data["jobs"], [])
        finally:
            server._cad_dispatch_lock.release()
        self.assert_no_cad_admission()

    def test_normal_quiescent_job_does_not_block_cad(self):
        self.register("done")
        self.sw.list_bodies.return_value = {"success": True, "message": "Listed"}
        header, data = self.invoke("list_bodies", {})
        self.assertIn("[SUCCESS]", header)
        self.sw.list_bodies.assert_called_once()
        self.assertEqual(self.sw._document_snapshot.call_count, 2)

    def test_async_submission_does_not_perform_postdispatch_com_access(self):
        self.job.status = "running"
        with patch.object(self.manager, "submit", return_value=self.job) as submit:
            header, data = self.invoke("execute_python_async", {"code": "pass"})
        self.assertIn("[SUCCESS]", header)
        self.assertTrue(data["cad_postflight_deferred"])
        self.assertEqual(data["job_id"], self.job.id)
        submit.assert_called_once()
        self.assertEqual(self.sw._document_snapshot.call_count, 1)
        self.sw.ui_preflight.assert_called_once()
        self.sw.ui_postflight.assert_not_called()
        self.runtime.finish_tool.assert_called_once()

    def test_async_dispatch_exception_uses_preflight_snapshot_only(self):
        with patch.object(server, "_execute_python_async", side_effect=RuntimeError("after dispatch")):
            header, _ = self.invoke("execute_python_async", {"code": "pass"})
        self.assertIn("[ERROR]", header)
        self.assertEqual(self.sw._document_snapshot.call_count, 1)
        self.runtime.finish_tool.assert_called_once()
        self.assertFalse(server._cad_dispatch_lock.locked())

    def test_submit_race_reports_job_fence_failure(self):
        self.register("timeout")
        with patch.object(self.manager, "submit",
                          side_effect=jobs.JobSubmissionBlocked(self.manager.blocking_jobs())):
            result = server._execute_python_async("pass")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["error"]["code"], "CAD_OUTCOME_UNCERTAIN")
        self.assert_no_cad_admission()

    def test_submission_already_blocked_is_not_reported_as_success(self):
        self.job.status = "blocked"
        with patch.object(self.manager, "submit", return_value=self.job):
            result = server._execute_python_async("pass")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["status"], "blocked")
        self.assertFalse(result["data"]["worker_dispatched"])

    def test_done_job_with_failed_cleanup_is_not_reported_as_success(self):
        self.register("done")
        self.job.worker_cleanup_error = "COM release failed"
        result = server._get_job_result(self.job.id)
        self.assertFalse(result["success"])
        self.assertIn("recovery required", result["message"])
        self.assertTrue(result["data"]["recovery_required"])

    def test_async_submission_with_cleanup_error_is_not_reported_as_success(self):
        self.job.status = "done"
        self.job.worker_cleanup_error = "COM release failed"
        with patch.object(self.manager, "submit", return_value=self.job):
            result = server._execute_python_async("pass")
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["recovery_required"])
