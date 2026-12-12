"""Remaining transaction state, checkpoint metadata and recovery regressions."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp.automation import transactions as tx
from solidworks_mcp.automation import deep_vectorization
import test_transaction_safety


class TransactionCompletionGuards(unittest.TestCase):
    def setUp(self):
        fixture = test_transaction_safety.TransactionSafetyTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.sw = fixture.sw
        self.doc = fixture.doc
        self.snapshot = fixture.snapshot

    def checkpoint(self, root, name="test", checkpoint=None, snapshot=None,
                   arguments=None):
        def save(doc, path):
            self.assertIs(doc, self.doc)
            destination = Path(path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"checkpoint")
            return {"success": True, "path": str(destination)}
        self.sw._save_copy = Mock(side_effect=save)
        return tx.TransactionOperations._create_checkpoint(
            self.sw, self.doc, name, checkpoint,
            self.snapshot if snapshot is None else snapshot, arguments)

    def test_snapshot_without_active_sketch_preserves_saved_file_metadata(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "part.SLDPRT"
            source.write_bytes(b"source")
            doc = NS(FirstFeature=None, GetBodies2=Mock(return_value=[]),
                     SketchManager=NS(ActiveSketch=None))
            self.sw._get_doc_path = Mock(return_value=str(source))
            self.sw._get_doc_title = Mock(return_value="part.SLDPRT")
            result = tx.TransactionOperations._transaction_snapshot(self.sw, doc)
            self.assertIsNone(result["active_sketch"])
            self.assertEqual(result["path"], str(source))
            self.assertEqual(result["saved_mtime"], source.stat().st_mtime)
            self.assertEqual(result["feature_count"], 0)
            self.assertEqual(result["solid_body_count"], 0)
            doc.GetBodies2.assert_called_once_with(0, False)
            self.sw._get_doc_path.assert_called_once_with(doc)

    def test_default_checkpoint_name_is_sanitized_and_manifest_tracks_source(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "original.SLDPRT"
            source.write_bytes(b"original")
            before = copy.deepcopy(self.snapshot)
            before["path"] = str(source)
            arguments = {"operations": [{"op": "shell"}]}
            self.sw._sw_app = NS(RevisionNumber="34.5.2")
            count = self.sw._runtime.metrics["checkpoints_created"]
            with patch.object(tx, "default_state_dir", return_value=root):
                result = self.checkpoint(root, name="../unsafe name!/job",
                                         snapshot=before, arguments=arguments)
            self.assertTrue(result["success"], result)
            path = Path(result["path"])
            self.assertEqual(path.parent, root / "checkpoints")
            self.assertTrue(path.name.endswith(".._unsafe_name_job.SLDPRT"),
                            path.name)
            self.assertEqual(path.read_bytes(), b"checkpoint")
            self.assertEqual(source.read_bytes(), b"original")
            manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["source"], {
                "path": str(source),
                "sha256": hashlib.sha256(b"original").hexdigest()})
            self.assertEqual(manifest["solidworks_version"], "34.5.2")
            self.assertEqual(manifest["arguments"], arguments)
            self.assertEqual(manifest["features"], before["features"])
            self.assertEqual(self.sw._runtime.metrics["checkpoints_created"], count + 1)

    def test_unprintable_revision_does_not_invalidate_checkpoint(self):
        class BrokenRevision:
            def __str__(self):
                raise RuntimeError("revision conversion failed")

        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "new.SLDPRT"
            self.sw._sw_app = NS(RevisionNumber=BrokenRevision())
            result = self.checkpoint(root, checkpoint={"path": str(path)})
            self.assertTrue(result["success"], result)
            manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["solidworks_version"], "unknown")
            self.assertEqual(path.read_bytes(), b"checkpoint")

    def test_retention_handles_sidecar_removed_after_ownership_check(self):
        with tempfile.TemporaryDirectory() as root:
            old = Path(root) / "old.SLDPRT"
            old.write_bytes(b"old")
            sidecar = Path(str(old) + ".manifest.json")
            sidecar.write_text(json.dumps({
                "schema": "solidworks-mcp/checkpoint/v1",
                "checkpoint": {"path": str(old)}}), encoding="utf-8")
            new = Path(root) / "new.SLDPRT"
            original_unlink = Path.unlink

            def unlink(path, *args, **kwargs):
                if path == old:
                    # Simulate the sidecar disappearing after retention has
                    # already validated ownership, but before its cleanup.
                    original_unlink(sidecar)
                return original_unlink(path, *args, **kwargs)

            with patch.object(Path, "unlink", unlink):
                result = self.checkpoint(root, checkpoint={
                    "path": str(new), "keep_last_n": 1})
            self.assertTrue(result["success"], result)
            self.assertEqual(result["retention_removed"], [str(old)])
            self.assertFalse(old.exists())
            self.assertFalse(sidecar.exists())
            self.assertEqual(new.read_bytes(), b"checkpoint")
            self.assertTrue(Path(result["manifest"]).is_file())

    def test_skipped_steps_do_not_dispatch_or_satisfy_step_success_condition(self):
        result = self.sw.run_transaction("conditional", [
            {"op": "shell", "when": {"body_exists": "Missing"}},
            {"op": "fillet_edges", "when": {"step_success": 0}},
            {"op": "shell", "args": {"thickness": 2}},
        ], save_policy={"save_after_success": False})
        self.assertTrue(result["success"], result)
        steps = result["data"]["steps"]
        self.assertEqual(len(steps), 3)
        for step in steps[:2]:
            self.assertTrue(step["skipped"])
            self.assertEqual(step["message"], "condition did not match")
        self.assertEqual(steps[2]["data"]["step_index"], 2)
        self.sw._call_operation.assert_called_once_with("shell", {"thickness": 2})
        self.sw.save_document.assert_not_called()
        self.sw._rollback_transaction.assert_not_called()
        self.assertIsNone(self.sw._runtime.active_transaction_id)

    def test_bodyless_save_does_not_report_a_new_saved_body(self):
        self.snapshot["bodies"] = []
        self.snapshot["solid_body_count"] = 0
        count = self.sw._runtime.metrics["files_saved"]
        self.sw._runtime.last_saved_body_at = 123.0
        result = self.sw.run_transaction("bodyless", [])
        self.assertTrue(result["success"], result)
        self.sw.save_document.assert_called_once_with()
        self.assertEqual(self.sw._runtime.metrics["files_saved"], count + 1)
        self.assertEqual(self.sw._runtime.last_saved_body_at, 123.0)

    def test_plan_without_unit_preserves_operation_arguments_and_policy(self):
        original = [{"op": "shell", "args": {"thickness": 2, "unit": "in"}}]
        saved = copy.deepcopy(original)
        marker = {"success": True}
        self.sw.run_transaction = Mock(return_value=marker)
        result = self.sw.execute_cad_plan(
            "plan", original,
            transaction={"checkpoint_before": False, "rollback_on_failure": False},
            budget={"max_elapsed_sec": 2}, allow_unsaved_document=True)
        self.assertIs(result, marker)
        self.assertEqual(original, saved)
        self.sw.run_transaction.assert_called_once_with(
            name="plan", operations=saved, checkpoint={"mode": "none"},
            invariants=None, on_failure="leave_partial", idempotency_key="plan",
            budget={"max_elapsed_sec": 2}, allow_unsaved_document=True, save_path=None)
        self.assertIsNot(self.sw.run_transaction.call_args.kwargs["operations"], original)

    def test_session_metrics_are_returned_as_detached_snapshot(self):
        self.sw._runtime.increment("files_saved")
        self.sw._runtime.active_transaction_id = "current-transaction"
        result = self.sw.get_session_metrics()
        self.assertTrue(result["success"], result)
        data = result["data"]
        self.assertEqual(data["active_transaction_id"], "current-transaction")
        count = self.sw._runtime.metrics["files_saved"]
        self.assertEqual(data["files_saved"], count)
        data["files_saved"] = -999
        self.assertEqual(self.sw.get_session_metrics()["data"]["files_saved"], count)
        self.sw._call_operation.assert_not_called()
        self.sw.save_document.assert_not_called()

    def test_connected_capabilities_report_revision_and_actual_dependency_flags(self):
        self.sw._sw_app = NS(RevisionNumber="34.5.2")
        backend = {"available": True, "backend": "test"}
        with patch.object(tx.importlib.util, "find_spec",
                          side_effect=lambda name: object() if name in {"numpy", "shapely"} else None), \
             patch.object(deep_vectorization, "capability_report", return_value=backend), \
             patch.object(tx, "get_typed_module", return_value=object()):
            result = self.sw.get_capabilities()
        self.assertTrue(result["success"], result)
        data = result["data"]
        self.assertEqual(data["solidworks_version"], "34.5.2")
        self.assertTrue(data["typed_interfaces"])
        self.assertEqual(data["geometry_backend"], {"shapely": True, "scipy": False})
        self.assertTrue(data["image_backend"]["numpy"])
        self.assertFalse(data["image_backend"]["cv2"])
        self.assertEqual(data["deep_vectorization"], backend)
        self.assertIn("run_transaction", data["operations"])

    def test_capabilities_reports_optional_backend_failure_without_com_mutation(self):
        self.sw._sw_app = None
        with patch.object(tx.importlib.util, "find_spec", return_value=None), \
             patch.object(deep_vectorization, "capability_report",
                          side_effect=RuntimeError("backend unavailable")), \
             patch.object(tx, "get_typed_module", return_value=None):
            result = self.sw.get_capabilities()
        self.assertTrue(result["success"], result)
        data = result["data"]
        self.assertEqual(data["solidworks_version"], "not connected")
        self.assertEqual(data["deep_vectorization"], {
            "available": False, "error": "backend unavailable"})
        self.assertFalse(data["typed_interfaces"])
        self.sw._call_operation.assert_not_called()

    def test_recovery_returns_active_document_error_without_retry(self):
        error = {"success": False, "message": "No active document"}
        self.sw.get_active_doc = Mock(return_value=(None, error))
        self.sw.ensure_features_not_frozen = Mock()
        result = self.sw.recover_environment({"op": "shell"})
        self.assertIs(result, error)
        self.sw.ensure_features_not_frozen.assert_not_called()
        self.sw._call_operation.assert_not_called()

    def test_recovery_does_not_claim_selection_was_cleared_on_exception(self):
        doc = NS(ClearSelection2=Mock(side_effect=RuntimeError("selection unavailable")),
                 SketchManager=NS(ActiveSketch=None, InsertSketch=Mock()))
        self.sw.get_active_doc = Mock(return_value=(doc, None))
        self.sw.ensure_features_not_frozen = Mock(return_value={})
        result = self.sw.recover_environment()
        self.assertEqual(result["data"]["actions"], ["freeze_bar_checked"])
        self.assertIsNone(result["data"]["retry"])
        doc.ClearSelection2.assert_called_once_with(True)
        doc.SketchManager.InsertSketch.assert_not_called()
        self.sw.ensure_features_not_frozen.assert_called_once_with(doc)
        self.sw._call_operation.assert_not_called()

    def test_recovery_does_not_claim_sketch_exit_on_exception(self):
        doc = NS(ClearSelection2=Mock(),
                 SketchManager=NS(ActiveSketch=object(),
                                  InsertSketch=Mock(side_effect=RuntimeError("edit failed"))))
        self.sw.get_active_doc = Mock(return_value=(doc, None))
        self.sw.ensure_features_not_frozen = Mock(return_value={})
        result = self.sw.recover_environment()
        self.assertEqual(result["data"]["actions"],
                         ["selection_cleared", "freeze_bar_checked"])
        doc.SketchManager.InsertSketch.assert_called_once_with(True)
        self.sw._call_operation.assert_not_called()

    def test_recovery_zero_retry_budget_does_not_dispatch_operation(self):
        doc = NS(ClearSelection2=Mock(),
                 SketchManager=NS(ActiveSketch=None, InsertSketch=Mock()))
        self.sw.get_active_doc = Mock(return_value=(doc, None))
        self.sw.ensure_features_not_frozen = Mock(return_value={})
        result = self.sw.recover_environment({"op": "shell"}, max_retries=-1)
        self.assertTrue(result["success"], result)
        self.assertIsNone(result["data"]["retry"])
        doc.SketchManager.InsertSketch.assert_not_called()
        self.sw._call_operation.assert_not_called()

    def test_graph_invalid_mode_never_reads_or_mutates_document(self):
        self.sw.get_active_doc = Mock()
        self.sw._transaction_snapshot = Mock()
        self.sw.execute_cad_plan = Mock()
        result = self.sw.sync_model_graph("graph", [], mode="delete")
        self.assertFalse(result["success"], result)
        self.assertEqual(result["data"]["error"]["code"], "INVALID_PLAN")
        self.sw.get_active_doc.assert_not_called()
        self.sw._transaction_snapshot.assert_not_called()
        self.sw.execute_cad_plan.assert_not_called()

    def test_graph_missing_document_preserves_error_and_cached_graph(self):
        error = {"success": False, "message": "No active document"}
        self.sw.get_active_doc = Mock(return_value=(None, error))
        self.sw._transaction_snapshot = Mock()
        self.sw.execute_cad_plan = Mock()
        before = copy.deepcopy(self.sw._runtime.model_graphs)
        result = self.sw.sync_model_graph("graph", [{"id": "a", "op": "shell"}])
        self.assertIs(result, error)
        self.assertEqual(self.sw._runtime.model_graphs, before)
        self.sw._transaction_snapshot.assert_not_called()
        self.sw.execute_cad_plan.assert_not_called()


if __name__ == "__main__":
    unittest.main()
