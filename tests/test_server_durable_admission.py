"""Exercise durable admission at the real MCP dispatch boundary."""
import unittest
from unittest.mock import patch

import test_server_dispatch as fixtures
from solidworks_mcp import server
from solidworks_mcp.automation import recovery_admission
from solidworks_mcp.automation.jobs import Job, JobManager


class ServerDurableAdmissionTests(unittest.TestCase):
    invoke = fixtures.ServerDispatchTests.invoke

    def setUp(self):
        fixtures.ServerDispatchTests.setUp(self)
        self.manager = JobManager()
        swap = patch.object(server, "job_manager", self.manager)
        swap.start()
        self.addCleanup(swap.stop)
        self.sw.list_bodies.return_value = {"success": True, "message": "Listed"}

    def record(self):
        return self.admission.inventory()["record"]

    def assert_blocked(self, name="list_bodies", arguments=None):
        header, data = self.invoke(name, arguments or {})
        self.assertIn("[ERROR]", header)
        self.assertEqual(data["error"]["code"], "CAD_OUTCOME_UNCERTAIN")
        self.assertFalse(data["error"]["recoverable"])
        self.assertTrue(data["error"]["details"]["recovery_required"])
        return data["error"]["details"]

    def assert_no_cad(self):
        self.sw._document_snapshot.assert_not_called()
        self.sw.ui_preflight.assert_not_called()
        self.sw.ui_postflight.assert_not_called()
        self.runtime.begin_tool.assert_not_called()

    def test_claim_precedes_every_cad_stage_and_releases_after_success(self):
        observed = []

        def check():
            record = self.record()
            self.assertEqual(record["state"], "in_flight")
            self.assertEqual(record["tool"], "list_bodies")
            observed.append(record["admission_id"])

        def snapshot():
            check()
            return {"solid_body_count": 1}

        def preflight(*args, **kwargs):
            check()

        def operation(*args):
            check()
            return {"success": True, "message": "Listed"}

        def postflight(name, result, mutating):
            check()
            return result

        self.sw._document_snapshot.side_effect = snapshot
        self.sw.ui_preflight.side_effect = preflight
        self.sw.list_bodies.side_effect = operation
        self.sw.ui_postflight.side_effect = postflight
        self.assertIn("[SUCCESS]", self.invoke("list_bodies", {})[0])
        self.assertEqual(len(observed), 5)
        self.assertEqual(len(set(observed)), 1)
        self.assertFalse(self.admission.inventory()["blocks_cad_access"])
        self.assertIn("[SUCCESS]", self.invoke("list_bodies", {})[0])
        self.assertNotEqual(observed[0], observed[-1])

    def test_inventory_available_during_existing_claim_and_dispatch_lock(self):
        self.admission.acquire("run_transaction")
        self.assertTrue(server._cad_dispatch_lock.acquire(blocking=False))
        try:
            header, data = self.invoke("get_recovery_inventory", {"typo": 1})
            self.assertIn("[SUCCESS]", header)
            self.assertTrue(data["blocks_cad_access"])
            self.assertEqual(data["record"]["tool"], "run_transaction")
            self.assertEqual(data["warnings"][0]["code"], "IGNORED_ARGUMENTS")
        finally:
            server._cad_dispatch_lock.release()
        self.assert_no_cad()

    def test_restart_blocks_all_cad_routes_without_com(self):
        other = recovery_admission.RecoveryAdmission(self.admission.root)
        prior = other.acquire("run_transaction")
        for name, args in (("list_bodies", {}), ("create_new_part", {}),
                           ("recover_environment", {}),
                           ("execute_python", {"code": "pass"}),
                           ("execute_python_async", {"code": "pass"}),
                           ("run_transaction", {"idempotency_key": "new"})):
            with self.subTest(name=name):
                details = self.assert_blocked(name, args)
                self.assertEqual(details["inventory"]["record"], prior)
        self.assert_no_cad()

    def test_explicit_uncertainty_persists_metadata_and_blocks_next_call(self):
        self.sw.run_transaction.return_value = self.sw._error(
            "FEATURE_DEAD", "Original failure", recoverable=True,
            details={"recovery_required": True, "transaction_id": "tx",
                     "checkpoint": {"path": "part.SLDPRT", "manifest": "manifest.json"}})
        header, data = self.invoke("run_transaction", {"idempotency_key": "first"})
        self.assertIn("Original failure", header)
        self.assertTrue(data["recovery_required"])
        self.assertFalse(data["error"]["recoverable"])
        record = self.record()
        self.assertEqual(record["state"], "recovery_required")
        self.assertEqual(record["error_code"], "FEATURE_DEAD")
        self.assertEqual(record["transaction_id"], "tx")
        self.assertEqual(record["checkpoint_path"], "part.SLDPRT")
        self.assertEqual(record["checkpoint_manifest"], "manifest.json")
        self.sw.reset_mock()
        restart = recovery_admission.RecoveryAdmission(self.admission.root)
        with patch.object(server, "_recovery_admission", restart):
            self.assert_blocked("run_transaction", {"idempotency_key": "different"})
        self.assert_no_cad()

    def test_nominal_success_with_unresolved_checkpoint_is_failure(self):
        self.sw.list_bodies.return_value = {
            "success": True, "data": {"transaction_id": "tx", "checkpoint": {
                "journal": {"state": "recovery_required"}, "path": "p"}}}
        details = self.assert_blocked()
        self.assertTrue(details["operation_result"]["success"])
        self.assertEqual(self.record()["state"], "recovery_required")
        self.assertEqual(self.record()["transaction_id"], "tx")
        self.sw.ui_postflight.assert_not_called()
        self.sw._document_snapshot.assert_called_once()

    def test_completed_checkpoint_not_latched_and_invalid_optional_metadata(self):
        for checkpoint in ({"journal": None}, {"journal": {"state": "completed_saved"}},
                           "legacy"):
            self.sw.list_bodies.return_value = {
                "success": True, "message": "Listed", "data": {"checkpoint": checkpoint}}
            self.assertIn("[SUCCESS]", self.invoke("list_bodies", {})[0])
            self.assertFalse(self.admission.inventory()["blocks_cad_access"])

    def test_recovery_wrapper_cannot_hide_unresolved_retry(self):
        retry = self.sw._error("FEATURE_DEAD", "Unsafe retry", recoverable=True,
                               details={"recovery_required": True, "transaction_id": "child"})
        self.sw.recover_environment.return_value = {
            "success": True, "message": "Environment recovered", "data": {"retry": retry}}
        details = self.assert_blocked("recover_environment")
        self.assertEqual(details["operation_result"]["data"]["retry"]["message"], "Unsafe retry")
        self.assertEqual(self.record()["transaction_id"], "child")
        self.sw.ui_postflight.assert_not_called()

    def test_successful_recovery_wrapper_is_not_latched(self):
        self.sw.recover_environment.return_value = {
            "success": True, "message": "Reported recovery",
            "data": {"retry": {"success": True, "message": "Completed"}}}
        self.assertIn("[SUCCESS]", self.invoke("recover_environment", {})[0])
        self.assertFalse(self.admission.inventory()["blocks_cad_access"])

    def test_reported_prepared_checkpoint_is_unresolved(self):
        self.sw.run_transaction.return_value = {
            "success": True, "message": "Reported completion",
            "data": {"checkpoint": {"journal": {"state": "prepared"}}}}
        self.assert_blocked("run_transaction")
        self.assertEqual(self.record()["state"], "recovery_required")
        self.sw.ui_postflight.assert_not_called()

    def test_uncheckpointed_transaction_with_continued_failure_latches(self):
        self.sw.run_transaction.return_value = {
            "success": True, "message": "Committed", "data": {"transaction_id": "tx",
                "checkpoint": {"path": None}, "steps": [{"success": True}, {"success": False}]}}
        self.assert_blocked("run_transaction")
        self.assertEqual(self.record()["transaction_id"], "tx")
        self.sw.ui_postflight.assert_not_called()

    def test_transaction_only_successful_steps_do_not_latch(self):
        for steps in ([{"success": True}, {"success": True, "skipped": True}], []):
            self.sw.run_transaction.return_value = {
                "success": True, "message": "Committed",
                "data": {"transaction_id": "tx", "steps": steps}}
            self.assertIn("[SUCCESS]", self.invoke("run_transaction", {})[0])
            self.assertFalse(self.admission.inventory()["blocks_cad_access"])

    def test_automatic_recovery_itself_can_report_uncertainty_without_retry(self):
        self.sw.PLAN_OPERATIONS = {"list_bodies"}
        self.sw.list_bodies.return_value = self.sw._error("FAILED", "Original failure", recoverable=True)
        self.sw.recover_environment.return_value = self.sw._error(
            "FAILED", "Recovery failed", details={"recovery_required": True})
        header, data = self.invoke("list_bodies", {"recovery": {"auto_recover": True}})
        self.assertIn("Original failure", header)
        self.assertTrue(data["recovery_required"])
        self.assertTrue(data["automatic_recovery"]["attempted"])
        self.assertEqual(self.record()["state"], "recovery_required")
        self.sw.ui_postflight.assert_not_called()

    def test_failed_implicit_save_is_unresolved(self):
        self.sw.save_document.return_value = self.sw._error("SAVE_FAILED", "Failed")
        self.invoke("create_sketch", {"save_path": "part.SLDPRT"})
        self.assertEqual(self.record()["reason"], "implicit_save_failed")
        self.sw.create_sketch.assert_not_called()
        self.sw._document_snapshot.assert_called_once()

    def test_preflight_rejection_releases_marker(self):
        self.sw.ui_preflight.return_value = self.sw._error("BLOCKED", "Dialog")
        self.invoke("list_bodies", {})
        self.assertFalse(self.admission.inventory()["blocks_cad_access"])
        self.sw.list_bodies.assert_not_called()

    def test_failed_script_preserves_recovery_required(self):
        with patch.object(server, "_execute_python_fixed",
                          return_value=self.sw._error("SCRIPT_ERROR", "Failed")):
            _, data = self.invoke("execute_python", {"code": "raise RuntimeError"})
        self.assertTrue(data["recovery_required"])
        self.assertEqual(self.record()["state"], "recovery_required")
        self.sw._document_snapshot.assert_called_once()
        self.sw.ui_postflight.assert_not_called()

    def test_postflight_failure_skips_further_cad_read(self):
        self.sw.create_new_part.return_value = {"success": True}
        self.sw.ui_postflight.side_effect = None
        self.sw.ui_postflight.return_value = self.sw._error(
            "BLOCKED", "Uncertain after operation", stage="postflight")
        _, data = self.invoke("create_new_part", {})
        self.assertTrue(data["recovery_required"])
        self.assertTrue(data["cad_postflight_deferred"])
        self.sw._document_snapshot.assert_called_once()
        self.assertEqual(self.record()["state"], "recovery_required")

    def test_storage_failure_before_dispatch_blocks_every_cad_stage(self):
        with patch.object(recovery_admission, "atomic_json_write", side_effect=OSError("disk full")):
            details = self.assert_blocked()
        self.assertIn("disk full", details["storage_error"])
        self.assert_no_cad()
        self.assertTrue(self.admission.inventory()["blocks_cad_access"])

    def test_storage_failure_after_dispatch_preserves_marker_and_reported_result(self):
        with patch.object(self.admission, "release", side_effect=OSError("denied")):
            details = self.assert_blocked()
        self.assertIn("denied", details["storage_error"])
        self.assertTrue(details["operation_result"]["success"])
        self.assertEqual(self.record()["state"], "in_flight")

    def test_interrupted_dispatch_leaves_evidence_for_restart(self):
        self.sw.list_bodies.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.invoke("list_bodies", {})
        self.assertEqual(self.record()["state"], "in_flight")
        self.assertFalse(server._cad_dispatch_lock.locked())
        self.assert_blocked()

    def test_unexpected_predispatch_exception_is_preserved(self):
        self.sw.ui_preflight.side_effect = RuntimeError("preflight failed")
        _, data = self.invoke("list_bodies", {})
        self.assertTrue(data["recovery_required"])
        self.assertEqual(self.record()["reason"], "pre_dispatch_exception")

    def test_unexpected_dispatch_exception_is_preserved(self):
        self.sw.list_bodies.side_effect = RuntimeError("dispatch failed")
        _, data = self.invoke("list_bodies", {})
        self.assertTrue(data["recovery_required"])
        self.assertEqual(self.record()["reason"], "dispatch_exception")

    def submit(self, result):
        with patch.object(server, "_execute_python_async", return_value=result):
            return self.invoke("execute_python_async", {"code": "pass"})

    def test_async_admission_links_worker_and_only_settles_next_dispatch(self):
        job = Job("job1", "pass")
        header, _ = self.submit({"success": True, "message": "Submitted", "data": job.activity()})
        self.manager._jobs[job.id] = job
        self.assertIn("[SUCCESS]", header)
        self.assertEqual(self.record()["state"], "async_pending")
        self.assertEqual(self.record()["job_id"], job.id)
        job.status = "done"
        job.worker_dispatched = True
        job.worker_finished_at = 1
        _, data = self.invoke("get_recovery_inventory", {})
        self.assertTrue(data["blocks_cad_access"])
        self.assertEqual(data["record"]["state"], "async_pending")
        self.assertIn("[SUCCESS]", self.invoke("list_bodies", {})[0])
        self.assertFalse(self.admission.inventory()["blocks_cad_access"])

    def test_async_missing_identity_latches(self):
        header, data = self.submit({"success": True, "data": {}})
        self.assertIn("[ERROR]", header)
        self.assertEqual(data["error"]["code"], "CAD_OUTCOME_UNCERTAIN")
        self.assertEqual(self.record()["reason"], "async_job_identity_unavailable")

    def test_async_manager_busy_releases_without_job_link(self):
        header, data = self.submit(self.sw._error("BUSY", "Rejected"))
        self.assertIn("[ERROR]", header)
        self.assertEqual(data["error"]["code"], "BUSY")
        self.assertFalse(self.admission.inventory()["blocks_cad_access"])

    def test_async_cleanup_error_preserves_evidence(self):
        job = Job("job1", "pass")
        job.worker_cleanup_error = "cleanup"
        self.submit({"success": False, "message": "Cleanup failed",
                     "error_code": 1, "error_name": "CAD_OUTCOME_UNCERTAIN",
                     "data": job.activity()})
        self.assertEqual(self.record()["state"], "recovery_required")
        self.assertEqual(self.record()["job_id"], job.id)

    def test_local_job_reconciliation_failure_blocks_before_com(self):
        with patch.object(self.admission, "settle_local_job", side_effect=OSError("denied")):
            details = self.assert_blocked()
        self.assertIn("denied", details["storage_error"])
        self.assert_no_cad()
