"""Checkpoint journal, nested ownership and non-destructive retention."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from solidworks_mcp.automation import transactions as tx
import test_transaction_safety


class CheckpointJournalTests(unittest.TestCase):
    def setUp(self):
        fixture = test_transaction_safety.TransactionSafetyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.sw = fixture.sw
        self.doc = fixture.doc
        self.snapshot = fixture.snapshot
        del self.sw._create_checkpoint
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "copy.SLDPRT"
        self.sw._save_copy = Mock(side_effect=self.save_copy)

    def save_copy(self, doc, path):
        self.assertIs(doc, self.doc)
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"checkpoint data")
        return {"success": True, "path": str(destination), "size_bytes": 15}

    def sidecar(self, path=None):
        return Path(str(self.path if path is None else path) + ".manifest.json")

    def manifest(self, path=None):
        return json.loads(self.sidecar(path).read_text(encoding="utf-8"))

    def mutate_manifest(self, change):
        manifest = self.manifest()
        change(manifest)
        self.sidecar().write_text(json.dumps(manifest), encoding="utf-8")

    def run_tx(self, operations=None, **kwargs):
        kwargs.setdefault("checkpoint", {"path": str(self.path), "keep_last_n": 1})
        return self.sw.run_transaction("journal test",
            [{"op": "shell"}] if operations is None else operations, **kwargs)

    def assert_state(self, state, path=None):
        manifest = self.manifest(path)
        self.assertEqual(manifest["journal"]["state"], state)
        self.assertEqual(manifest["checkpoint"]["sha256"],
                         hashlib.sha256(b"checkpoint data").hexdigest())
        return manifest["journal"]

    def test_prepared_manifest_durable_before_dispatch_and_final_save(self):
        original = self.root / "original.SLDPRT"
        original.write_bytes(b"original")
        self.snapshot["path"] = str(original)

        def operation(*args):
            journal = self.assert_state("prepared")
            self.assertEqual(journal["transaction_id"], self.sw._runtime.active_transaction_id)
            self.assertIsNone(journal["parent_transaction_id"])
            self.assertNotIn("finished_at", journal)
            self.assertEqual(self.manifest()["source"]["sha256"],
                             hashlib.sha256(b"original").hexdigest())
            return {"success": True, "data": {}}

        def save():
            self.assert_state("prepared")
            return {"success": True}

        self.sw._call_operation.side_effect = operation
        self.sw.save_document.side_effect = save
        result = self.run_tx()
        self.assertTrue(result["success"], result)
        journal = self.assert_state("completed_saved")
        self.assertEqual(journal["transaction_id"], result["data"]["transaction_id"])
        self.assertEqual(journal, result["data"]["checkpoint"]["journal"])
        self.assertIn("finished_at", journal)
        self.assertEqual(original.read_bytes(), b"original")
        self.assertIsNone(self.sw._runtime.active_transaction_id)

    def test_unsaved_completion_remains_distinct(self):
        result = self.run_tx(save_policy={"save_after_success": False})
        self.assertTrue(result["success"], result)
        self.assert_state("completed_unsaved")
        self.sw.save_document.assert_not_called()

    def test_failed_step_preserves_recovery_even_if_rollback_claims_success(self):
        self.sw._call_operation.return_value = {"success": False}
        result = self.run_tx()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["error"]["details"]["rolled_back"])
        self.assert_state("recovery_required")
        self.assertTrue(self.path.exists())

    def test_leave_partial_is_recovery_required(self):
        self.sw._call_operation.return_value = {"success": False}
        self.assertFalse(self.run_tx(on_failure="leave_partial")["success"])
        self.assert_state("recovery_required")
        self.sw._rollback_transaction.assert_not_called()

    def test_failed_final_save_is_recovery_required(self):
        self.sw.save_document.return_value = {"success": False}
        result = self.run_tx()
        self.assertFalse(result["success"])
        self.assert_state("recovery_required")
        self.sw._rollback_transaction.assert_not_called()

    def test_failed_invariant_is_recovery_required(self):
        self.assertFalse(self.run_tx(invariants={"required_bodies": ["missing"]})["success"])
        self.assert_state("recovery_required")

    def test_expired_budget_is_recovery_required(self):
        self.assertFalse(self.run_tx(budget={"max_elapsed_sec": 0})["success"])
        self.assert_state("recovery_required")
        self.sw._call_operation.assert_not_called()

    def test_operation_exception_is_recovery_required(self):
        self.sw._call_operation.side_effect = RuntimeError("COM failure")
        self.assertFalse(self.run_tx()["success"])
        self.assert_state("recovery_required")
        self.assertIsNone(self.sw._runtime.active_transaction_id)

    def test_continued_failed_step_is_not_recorded_as_clean_completion(self):
        self.sw._call_operation.side_effect = [{"success": False}, {"success": True}]
        result = self.run_tx([{"op": "shell", "continue_on_failure": True},
                              {"op": "shell"}])
        self.assertTrue(result["success"])
        self.assert_state("recovery_required")

    def test_skipped_step_does_not_make_saved_completion_uncertain(self):
        result = self.run_tx([{"op": "shell", "when": {"body_exists": "missing"}}])
        self.assertTrue(result["success"])
        self.assert_state("completed_saved")
        self.sw._call_operation.assert_not_called()

    def test_idempotent_replay_includes_persisted_outcome(self):
        initial = self.run_tx(idempotency_key="journal-key")
        replay = self.run_tx(idempotency_key="journal-key")
        self.assertTrue(replay["data"]["idempotent_replay"])
        self.assertEqual(initial["data"]["checkpoint"], replay["data"]["checkpoint"])
        self.assert_state("completed_saved")
        self.sw._call_operation.assert_called_once()

    def test_disabled_checkpoint_does_not_create_manifest(self):
        result = self.run_tx(checkpoint={"mode": "none"})
        self.assertTrue(result["success"])
        self.sw._save_copy.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_interrupt_restores_parent_and_records_uncertainty(self):
        self.sw._runtime.active_transaction_id = "parent"
        self.sw._call_operation.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_tx()
        self.assertEqual(self.sw._runtime.active_transaction_id, "parent")
        self.assertEqual(self.assert_state("recovery_required")["parent_transaction_id"], "parent")
        self.sw._rollback_transaction.assert_not_called()

    def test_nested_transaction_preserves_parent_prepared_manifest(self):
        child_path = self.root / "child.SLDPRT"
        parent_ids = []

        def nested(*args):
            parent_ids.append(self.sw._runtime.active_transaction_id)
            self.sw._call_operation.side_effect = None
            child = self.sw.run_transaction("child", [{"op": "shell"}],
                                             checkpoint={"path": str(child_path), "keep_last_n": 1})
            self.assertTrue(child["success"], child)
            self.assertEqual(self.sw._runtime.active_transaction_id, parent_ids[0])
            self.assertEqual(self.assert_state("prepared")["transaction_id"], parent_ids[0])
            self.assertEqual(self.assert_state("completed_saved", child_path)["parent_transaction_id"],
                             parent_ids[0])
            return child

        self.sw._call_operation.side_effect = nested
        result = self.run_tx()
        self.assertTrue(result["success"], result)
        self.assertEqual(self.assert_state("completed_saved")["transaction_id"], parent_ids[0])
        self.assertTrue(child_path.exists())
        self.assertIsNone(self.sw._runtime.active_transaction_id)

    def test_checkpoint_creation_failure_restores_parent(self):
        self.sw._runtime.active_transaction_id = "parent"
        self.sw._save_copy.side_effect = OSError("disk full")
        self.assertFalse(self.run_tx()["success"])
        self.assertEqual(self.sw._runtime.active_transaction_id, "parent")
        self.sw._call_operation.assert_not_called()

    def test_checkpoint_creation_interruption_restores_parent(self):
        self.sw._runtime.active_transaction_id = "parent"
        self.sw._save_copy.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_tx()
        self.assertEqual(self.sw._runtime.active_transaction_id, "parent")

    def test_failed_checkpoint_status_restores_parent(self):
        self.sw._runtime.active_transaction_id = "parent"
        self.sw._save_copy.side_effect = None
        self.sw._save_copy.return_value = {"success": False, "path": str(self.path)}
        self.assertFalse(self.run_tx()["success"])
        self.assertEqual(self.sw._runtime.active_transaction_id, "parent")

    def test_checkpoint_missing_after_reported_copy_success_stops_dispatch(self):
        self.sw._save_copy.side_effect = None
        self.sw._save_copy.return_value = {"success": True, "path": str(self.path)}
        result = self.run_tx()
        self.assertFalse(result["success"])
        self.sw._call_operation.assert_not_called()
        self.assertFalse(self.sidecar().exists())

    def test_orphan_manifest_is_not_overwritten(self):
        self.sidecar().write_bytes(b"old recovery evidence")
        result = self.run_tx()
        self.assertFalse(result["success"])
        self.sw._save_copy.assert_not_called()
        self.sw._call_operation.assert_not_called()
        self.assertEqual(self.sidecar().read_bytes(), b"old recovery evidence")

    def test_prepare_write_failure_preserves_copy_and_blocks_dispatch(self):
        with patch.object(tx, "atomic_json_write", side_effect=OSError("disk full")):
            result = self.run_tx()
        self.assertFalse(result["success"])
        details = result["data"]["error"]["details"]
        self.assertEqual(details["path"], str(self.path))
        self.assertIn("disk full", details["journal_error"])
        self.assertEqual(self.path.read_bytes(), b"checkpoint data")
        self.sw._call_operation.assert_not_called()
        self.sw._rollback_transaction.assert_not_called()

    def test_outcome_write_failure_never_retries_cad_or_rolls_back(self):
        write = tx.atomic_json_write

        def fail_outcome(path, manifest):
            if manifest["journal"]["state"] != "prepared":
                raise PermissionError("outcome write denied")
            return write(path, manifest)

        with patch.object(tx, "atomic_json_write", side_effect=fail_outcome):
            result = self.run_tx(idempotency_key="write-failure")
        self.assertFalse(result["success"], result)
        self.assert_state("prepared")
        error = result["data"]["error"]
        self.assertEqual(error["code"], "TRANSACTION_JOURNAL_FAILED")
        self.assertFalse(error["recoverable"])
        self.assertTrue(error["details"]["committed"])
        checkpoint = error["details"]["checkpoint"]
        self.assertEqual(checkpoint["journal"]["state"], "prepared")
        self.assertIn("denied", checkpoint["journal_error"])
        self.sw._call_operation.assert_called_once()
        self.sw.save_document.assert_called_once()
        self.sw._rollback_transaction.assert_not_called()
        replay = self.run_tx(idempotency_key="write-failure")
        self.assertFalse(replay["success"])
        self.assertTrue(replay["data"]["idempotent_replay"])
        self.assertEqual(replay["data"]["error"]["details"]["checkpoint"], checkpoint)

    def assert_changed_manifest_preserved(self, change):
        def operation(*args):
            self.mutate_manifest(change)
            return {"success": True}

        self.sw._call_operation.side_effect = operation
        result = self.run_tx()
        self.assertFalse(result["success"], result)
        self.assertIn("ownership changed", result["data"]["error"]["details"]["checkpoint"]["journal_error"])
        self.assertEqual(self.manifest()["journal"]["state"], "prepared")
        self.sw._rollback_transaction.assert_not_called()

    def test_outcome_refuses_changed_schema(self):
        self.assert_changed_manifest_preserved(lambda m: m.update(schema="other"))

    def test_outcome_refuses_changed_transaction_owner(self):
        self.assert_changed_manifest_preserved(lambda m: m["journal"].update(transaction_id="other"))

    def test_outcome_refuses_changed_checkpoint_path(self):
        self.assert_changed_manifest_preserved(lambda m: m["checkpoint"].update(path="other"))

    def test_outcome_refuses_changed_checkpoint_digest(self):
        self.assert_changed_manifest_preserved(lambda m: m["checkpoint"].update(sha256="other"))

    def test_outcome_refuses_changed_checkpoint_bytes(self):
        def operation(*args):
            self.path.write_bytes(b"modified")
            return {"success": True}

        self.sw._call_operation.side_effect = operation
        result = self.run_tx()
        self.assertFalse(result["success"])
        self.assertIn("content changed", result["data"]["error"]["details"]["checkpoint"]["journal_error"])
        self.assertEqual(self.manifest()["journal"]["state"], "prepared")
        self.assertEqual(self.path.read_bytes(), b"modified")
        self.sw._rollback_transaction.assert_not_called()

    def test_outcome_failure_does_not_replace_primary_operation_failure(self):
        self.sw._call_operation.return_value = {"success": False}
        self.sw._rollback_transaction.side_effect = lambda *args: {
            "rolled_back": False, "document_restored": False}
        write = tx.atomic_json_write

        def fail_outcome(path, manifest):
            if manifest["journal"]["state"] != "prepared":
                raise OSError("disk full")
            return write(path, manifest)

        with patch.object(tx, "atomic_json_write", side_effect=fail_outcome):
            result = self.run_tx()
        self.assertFalse(result["success"])
        error = result["data"]["error"]
        self.assertEqual(error["code"], "INVARIANT_FAILED")
        self.assertIn("disk full", error["details"]["checkpoint"]["journal_error"])
        self.assert_state("prepared")
        self.sw._rollback_transaction.assert_called_once()

    def test_missing_manifest_is_not_recreated_after_dispatch(self):
        def operation(*args):
            self.sidecar().unlink()
            return {"success": True}

        self.sw._call_operation.side_effect = operation
        result = self.run_tx()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["error"]["code"], "TRANSACTION_JOURNAL_FAILED")
        self.assertFalse(self.sidecar().exists())
        self.assertTrue(self.path.exists())
        self.sw._rollback_transaction.assert_not_called()

    def test_malformed_manifest_is_not_overwritten_after_dispatch(self):
        def operation(*args):
            self.sidecar().write_bytes(b"{")
            return {"success": True}

        self.sw._call_operation.side_effect = operation
        result = self.run_tx()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["error"]["code"], "TRANSACTION_JOURNAL_FAILED")
        self.assertEqual(self.sidecar().read_bytes(), b"{")
        self.assertTrue(self.path.exists())

    def test_retention_keeps_all_historical_states_and_unknown_artifacts(self):
        for i, state in enumerate(("prepared", "completed_saved", "completed_unsaved",
                                    "recovery_required", "unknown", None)):
            path = self.root / f"old-{i}.SLDPRT"
            path.write_bytes(b"historical copy")
            if state is not None:
                self.sidecar(path).write_text(json.dumps({
                    "schema": "solidworks-mcp/checkpoint/v1",
                    "journal": {"state": state},
                    "checkpoint": {"path": str(path)}
                }), encoding="utf-8")
        malformed = self.root / "malformed.SLDPRT"
        malformed.write_bytes(b"unknown copy")
        self.sidecar(malformed).write_text("{", encoding="utf-8")
        previous = {p: p.read_bytes() for p in self.root.iterdir()}
        result = self.run_tx()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["checkpoint"]["retention_removed"], [])
        self.assertTrue(result["data"]["checkpoint"]["retention_deferred"])
        for path, content in previous.items():
            self.assertEqual(path.read_bytes(), content)

    def test_default_names_unique_at_same_clock_tick(self):
        with patch.object(tx, "default_state_dir", return_value=self.root), \
             patch.object(tx.time, "time", return_value=1.0):
            a = self.sw._create_checkpoint(self.doc, "same", None, self.snapshot)
            b = self.sw._create_checkpoint(self.doc, "same", None, self.snapshot)
        self.assertNotEqual(a["path"], b["path"])
        self.assertNotEqual(a["journal"]["transaction_id"], b["journal"]["transaction_id"])
        for record in (a, b):
            self.assert_state("prepared", Path(record["path"]))
            self.assertTrue(Path(record["path"]).is_file())


if __name__ == "__main__":
    unittest.main()
