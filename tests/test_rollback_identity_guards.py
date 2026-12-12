"""Fail-closed rollback diagnostics for original-document and checkpoint identity."""
import copy
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp.automation import transactions as tx
import test_checkpoint_journal


class RollbackIdentityGuards(unittest.TestCase):
    def setUp(self):
        fixture = test_checkpoint_journal.CheckpointJournalTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.sw, self.doc = fixture.sw, fixture.doc
        self.snapshot, self.path = fixture.snapshot, fixture.path
        self.original = fixture.root / "original.SLDPRT"
        self.original.write_bytes(b"original CAD bytes")
        self.doc.GetPathName = lambda: str(self.original)
        self.doc.ConfigurationManager = NS(ActiveConfiguration=NS(Name="Default"))
        self.snapshot["path"] = str(self.original)
        self.sw._get_doc_path = lambda doc: str(self.original)
        self.sw._sw_app.ActiveDoc = self.doc
        self.sw._sw_app.CloseDoc = Mock()
        self.sw.delete_feature = Mock()
        self.sw.open_document = Mock()
        self.sw.record_rebuild = Mock()
        self.doc.EditRebuild3 = Mock()
        self.sw._transaction_snapshot = Mock(side_effect=lambda doc: copy.deepcopy(self.snapshot))
        del self.sw._rollback_transaction
        self.ui = Mock(return_value={"state": "UI_READY", "modal": False})
        ui = patch.object(tx, "detect_modal_dialog", self.ui)
        ui.start()
        self.addCleanup(ui.stop)
        self.fixture = fixture

    def run_tx(self, **kwargs):
        return self.fixture.run_tx(**kwargs)

    def before(self):
        return dict(copy.deepcopy(self.snapshot),
                    identity=self.sw._transaction_identity(self.doc))

    def assert_preserved(self):
        self.sw.delete_feature.assert_not_called()
        self.sw._sw_app.CloseDoc.assert_not_called()
        self.sw.open_document.assert_not_called()
        self.doc.EditRebuild3.assert_not_called()
        self.sw.record_rebuild.assert_not_called()
        self.assertEqual(self.original.read_bytes(), b"original CAD bytes")

    def error_details(self, result):
        self.assertFalse(result["success"], result)
        error = result["data"]["error"]
        self.assertFalse(error["recoverable"])
        self.assertTrue(error["details"]["recovery_required"])
        return error["details"]

    def test_failed_step_retains_original_without_more_geometry_calls(self):
        self.sw._call_operation.return_value = {"success": False, "data": {
            "error": {"code": "FEATURE_DEAD", "recoverable": True}}}
        result = self.run_tx()
        self.assertEqual(result["data"]["error"]["code"], "FEATURE_DEAD")
        details = self.error_details(result)
        rollback = details["rollback"]
        self.assertFalse(rollback["rolled_back"])
        self.assertFalse(rollback["document_restored"])
        self.assertTrue(rollback["automatic_rollback_deferred"])
        self.assertIsNone(rollback["snapshot_matches"])
        self.assertIsNone(details["changed_objects"])
        self.assertEqual(rollback["identity"]["status"], "observed_match")
        self.assertEqual(rollback["checkpoint_evidence"]["status"], "hash_matches")
        self.assertEqual(self.fixture.manifest()["journal"]["state"], "recovery_required")
        self.assertEqual(self.fixture.manifest()["source_identity"], self.before()["identity"])
        self.assertEqual(self.sw._runtime.metrics["rollbacks"], 0)
        self.assertEqual(self.sw._runtime.metrics["transaction_recoveries_deferred"], 1)
        self.sw._transaction_snapshot.assert_called_once_with(self.doc)
        self.sw.save_document.assert_not_called()
        self.assert_preserved()

    def test_execution_exception_does_not_resnapshot_or_attempt_rollback_mutation(self):
        self.sw._call_operation.side_effect = RuntimeError("COM unavailable")
        details = self.error_details(self.run_tx())
        self.assertIsNone(details["rollback"]["current"])
        self.sw._transaction_snapshot.assert_called_once_with(self.doc)
        self.sw.save_document.assert_not_called()
        self.assert_preserved()

    def test_invariant_failure_can_compare_existing_snapshot_but_never_claim_restore(self):
        details = self.error_details(self.run_tx(invariants={"required_bodies": ["missing"]}))
        self.assertTrue(details["rollback"]["snapshot_matches"])
        self.assertFalse(details["rollback"]["document_restored"])
        self.assertEqual(details["changed_objects"]["features_created"], [])
        self.assertEqual(self.sw._transaction_snapshot.call_count, 2)
        self.sw.save_document.assert_not_called()
        self.assert_preserved()

    def test_failed_post_operation_snapshot_does_not_retry_snapshot(self):
        self.sw._transaction_snapshot.side_effect = [
            copy.deepcopy(self.snapshot), RuntimeError("snapshot read blocked")]
        details = self.error_details(self.run_tx())
        self.assertIsNone(details["rollback"]["current"])
        self.assertEqual(self.sw._transaction_snapshot.call_count, 2)
        self.sw.save_document.assert_not_called()
        self.assert_preserved()

    def test_leave_partial_reports_unresolved_without_recovery_probe(self):
        self.sw._call_operation.return_value = {"success": False}
        details = self.error_details(self.run_tx(on_failure="leave_partial"))
        self.assertTrue(details["rollback"]["automatic_rollback_deferred"])
        self.assertNotIn("identity", details["rollback"])
        self.ui.assert_not_called()
        self.sw._transaction_snapshot.assert_called_once()
        self.assert_preserved()

    def test_final_save_failure_explicitly_requires_recovery(self):
        self.sw.save_document.return_value = {"success": False}
        details = self.error_details(self.run_tx())
        self.assertTrue(details["model_changed"])
        self.assertFalse(details["committed"])
        self.assertEqual(self.fixture.manifest()["journal"]["state"], "recovery_required")
        self.assert_preserved()

    def test_replay_of_unresolved_failure_does_not_dispatch_again(self):
        self.sw._call_operation.return_value = {"success": False}
        first = self.run_tx(idempotency_key="unresolved")
        details = self.error_details(first)
        replay = self.run_tx(idempotency_key="unresolved")
        self.assertEqual(self.error_details(replay), details)
        self.assertTrue(replay["data"]["idempotent_replay"])
        self.sw._call_operation.assert_called_once()
        self.sw._transaction_snapshot.assert_called_once()
        self.sw._save_copy.assert_called_once()
        self.assert_preserved()

    def test_failed_save_replay_does_not_save_or_dispatch_again(self):
        self.sw.save_document.return_value = {"success": False}
        first = self.run_tx(idempotency_key="failed-save")
        replay = self.run_tx(idempotency_key="failed-save")
        self.assertEqual(self.error_details(first), self.error_details(replay))
        self.assertTrue(replay["data"]["idempotent_replay"])
        self.sw._call_operation.assert_called_once()
        self.sw.save_document.assert_called_once()
        self.assert_preserved()

    def test_missing_or_incomplete_original_metadata_prevents_probe(self):
        for value in (None, {}, {"path": str(self.original), "title": "",
                                 "configuration": "Default", "document_type": 1},
                      dict(self.before()["identity"], path=None),
                      dict(self.before()["identity"], document_type=True),
                      dict(self.before()["identity"], document_type=3),
                      dict(self.before()["identity"], configuration=None)):
            with self.subTest(identity=value):
                before = dict(self.before(), identity=value)
                result = self.sw._inspect_recovery_identity(self.doc, before)
                self.assertEqual(result["status"], "original_identity_unavailable")
                self.assertIsNone(result["observed"])
        self.ui.assert_not_called()

    def test_inconsistent_initial_snapshot_path_prevents_probe(self):
        before = dict(self.before(), path="different.SLDPRT")
        result = self.sw._inspect_recovery_identity(self.doc, before)
        self.assertEqual(result["status"], "original_identity_unavailable")
        self.ui.assert_not_called()

    def test_modal_blocks_identity_read(self):
        self.ui.return_value = {"state": "UI_BLOCKED", "modal": True}
        before = self.before()
        with patch.object(tx, "com_get") as read:
            result = self.sw._inspect_recovery_identity(self.doc, before)
        self.assertEqual(result["status"], "modal_blocked")
        read.assert_not_called()

    def test_unknown_ui_state_blocks_identity_read(self):
        self.ui.return_value = {"state": "UI_UNKNOWN", "modal": False}
        before = self.before()
        with patch.object(tx, "com_get") as read:
            result = self.sw._inspect_recovery_identity(self.doc, before)
        self.assertEqual(result["status"], "ui_state_unknown")
        read.assert_not_called()

    def test_no_active_document_does_not_reconnect(self):
        before = self.before()
        self.sw._sw_app.ActiveDoc = None
        self.sw.get_active_doc = Mock()
        result = self.sw._inspect_recovery_identity(self.doc, before)
        self.assertEqual(result["status"], "active_document_unavailable")
        self.sw.get_active_doc.assert_not_called()

    def test_unreadable_active_configuration_is_not_a_match(self):
        before = self.before()
        self.doc.ConfigurationManager = None
        result = self.sw._inspect_recovery_identity(self.doc, before)
        self.assertEqual(result["status"], "active_identity_unavailable")

    def document_with(self, **updates):
        identity = dict(self.before()["identity"], **updates)
        return NS(GetPathName=identity["path"], GetTitle=identity["title"],
                  GetType=identity["document_type"],
                  ConfigurationManager=NS(ActiveConfiguration=NS(Name=identity["configuration"])))

    def test_same_wrapper_and_changed_configuration_is_not_a_match(self):
        before = self.before()
        self.doc.ConfigurationManager.ActiveConfiguration.Name = "Other"
        result = self.sw._inspect_recovery_identity(self.doc, before)
        self.assertEqual(result["status"], "identity_mismatch")
        self.assertEqual(result["observed"]["configuration"], "Other")

    def test_different_path_title_or_type_is_not_a_match(self):
        before = self.before()
        for update in ({"path": "Other.SLDPRT"}, {"title": "Other"}, {"document_type": 2}):
            with self.subTest(update=update):
                self.sw._sw_app.ActiveDoc = self.document_with(**update)
                result = self.sw._inspect_recovery_identity(self.doc, before)
                self.assertEqual(result["status"], "identity_mismatch")

    def test_matching_metadata_from_different_wrapper_is_unconfirmed(self):
        before = self.before()
        self.sw._sw_app.ActiveDoc = self.document_with()
        result = self.sw._rollback_transaction(self.doc, before, {}, before)
        self.assertEqual(result["identity"]["status"], "wrapper_unconfirmed")
        self.assertTrue(result["snapshot_matches"])
        self.assertFalse(result["document_restored"])
        self.assert_preserved()

    def test_readback_exception_is_diagnostic_only(self):
        before = self.before()
        self.ui.side_effect = RuntimeError("UI probe failed")
        result = self.sw._inspect_recovery_identity(self.doc, before)
        self.assertEqual(result["status"], "inspection_failed")
        self.assertIn("UI probe failed", result["error"])
        self.assert_preserved()

    def fail_with_change(self, change):
        def operation(*args):
            change()
            return {"success": False}
        self.sw._call_operation.side_effect = operation
        return self.error_details(self.run_tx())["rollback"]

    def test_corrupt_checkpoint_never_reopened(self):
        rollback = self.fail_with_change(lambda: self.path.write_bytes(b"corrupted"))
        self.assertEqual(rollback["checkpoint_evidence"]["status"], "invalid")
        self.assertIn("content changed", rollback["checkpoint_evidence"]["error"])
        self.assertEqual(self.path.read_bytes(), b"corrupted")
        self.assertEqual(self.fixture.manifest()["journal"]["state"], "prepared")
        self.assert_preserved()

    def test_changed_manifest_source_identity_is_never_overwritten(self):
        rollback = self.fail_with_change(lambda: self.fixture.mutate_manifest(
            lambda manifest: manifest["source_identity"].update(configuration="Other")))
        self.assertEqual(rollback["checkpoint_evidence"]["status"], "invalid")
        self.assertEqual(self.fixture.manifest()["source_identity"]["configuration"], "Other")
        self.assertEqual(self.fixture.manifest()["journal"]["state"], "prepared")
        self.assert_preserved()

    def test_changed_manifest_source_path_is_never_overwritten(self):
        rollback = self.fail_with_change(lambda: self.fixture.mutate_manifest(
            lambda manifest: manifest["source"].update(path="other.SLDPRT")))
        self.assertEqual(rollback["checkpoint_evidence"]["status"], "invalid")
        self.assertEqual(self.fixture.manifest()["source"]["path"], "other.SLDPRT")
        self.assert_preserved()

    def test_checkpoint_associated_with_different_original_metadata_is_invalid(self):
        before = self.before()
        checkpoint = self.sw._create_checkpoint(self.doc, "test",
                                               {"path": str(self.path)}, before)
        different = dict(before, identity=dict(before["identity"], configuration="Other"))
        result = self.sw._inspect_recovery_checkpoint(checkpoint, different)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("source identity changed", result["error"])

    def test_checkpoint_associated_with_different_snapshot_path_is_invalid(self):
        before = self.before()
        checkpoint = self.sw._create_checkpoint(self.doc, "test",
                                               {"path": str(self.path)}, before)
        result = self.sw._inspect_recovery_checkpoint(checkpoint, dict(before, path="other"))
        self.assertEqual(result["status"], "invalid")

    def test_invalid_comparison_evidence_is_not_a_second_recovery_attempt(self):
        before = self.before()
        result = self.sw._rollback_transaction(self.doc, before, {}, {})
        self.assertIsNone(result["snapshot_matches"])
        self.assertTrue(result["snapshot_error"])
        self.assertTrue(result["recovery_required"])
        self.assert_preserved()

    def test_checkpoint_disabled_failure_still_requires_recovery(self):
        self.sw._call_operation.return_value = {"success": False}
        details = self.error_details(self.run_tx(checkpoint={"mode": "none"}))
        self.assertEqual(details["rollback"]["checkpoint_evidence"]["status"], "not_available")
        self.assertFalse(self.path.exists())
        self.assert_preserved()


if __name__ == "__main__":
    unittest.main()
