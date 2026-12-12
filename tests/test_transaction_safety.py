import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.automation.transactions import TransactionOperations
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class TransactionSafetyTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.snapshot = {"features": [{"name": "Rail", "type": "Boss"}],
                         "bodies": [{"name": "Body1", "bbox_m": [0,0,0,1,1,1], "faces": 6}],
                         "feature_count": 1, "solid_body_count": 1,
                         "active_sketch": None, "path": None}
        self.sw._transaction_snapshot = lambda doc: copy.deepcopy(self.snapshot)
        self.sw._get_doc_path = lambda doc: "C:/parts/Part1.SLDPRT"
        self.sw._create_checkpoint = Mock(return_value={"success": True, "path": None})
        self.sw._rollback_transaction = Mock(return_value={"rolled_back": True, "document_restored": True})
        self.sw.save_document = Mock(return_value={"success": True})
        self.sw._call_operation = Mock(return_value={"success": True, "data": {"value": 12}})
        self.modal = patch("solidworks_mcp.automation.transactions.detect_modal_dialog", return_value={"modal": False})
        self.modal.start()
        self.addCleanup(self.modal.stop)

    def run_tx(self, operations=None, **kwargs):
        return self.sw.run_transaction("test", operations if operations is not None else [], **kwargs)

    def test_commit_and_save(self):
        result = self.run_tx([{"op":"shell"}])
        self.assertTrue(result["success"], result)
        self.assertTrue(result["data"]["committed"])
        self.sw.save_document.assert_called_once()
        self.assertIsNone(self.sw._runtime.active_transaction_id)

    def test_save_failure(self):
        self.sw.save_document.return_value = {"success": False}
        self.assertFalse(self.run_tx()["success"])
        self.assertIsNone(self.sw._runtime.active_transaction_id)

    def test_checkpoint_exception(self):
        self.sw._create_checkpoint.side_effect = OSError("disk full")
        self.assertFalse(self.run_tx()["success"])
        self.assertIsNone(self.sw._runtime.active_transaction_id)
        self.sw._call_operation.assert_not_called()

    def test_checkpoint_rejection(self):
        self.sw._create_checkpoint.return_value = {"success": False}
        self.assertFalse(self.run_tx()["success"])
        self.assertIsNone(self.sw._runtime.active_transaction_id)

    def test_failed_step_rolls_back(self):
        self.sw._call_operation.return_value = {"success":False, "data":{}}
        self.assertFalse(self.run_tx([{"op":"shell"}])["success"])
        self.sw._rollback_transaction.assert_called_once()

    def test_exception_respects_leave_partial(self):
        self.sw._call_operation.side_effect = RuntimeError("COM")
        self.assertFalse(self.run_tx([{"op":"shell"}], on_failure="leave_partial")["success"])
        self.sw._rollback_transaction.assert_not_called()

    def test_zero_budget(self):
        self.assertFalse(self.run_tx([{"op":"shell"}], budget={"max_elapsed_sec":0})["success"])
        self.sw._call_operation.assert_not_called()

    def test_invalid_operation(self):
        self.assertFalse(self.run_tx([{}])["success"])
        self.sw._call_operation.assert_not_called()

    def test_invalid_plan_size(self):
        self.assertFalse(self.run_tx([{}]*101)["success"])

    def test_unsaved_document(self):
        self.sw._get_doc_path = lambda doc: ""
        self.assertFalse(self.run_tx()["success"])
        self.sw._create_checkpoint.assert_not_called()

    def test_step_references(self):
        result = self.run_tx([{"op":"shell"}, {"op":"shell","args":{"thickness":"$steps.0.data.value"}}])
        self.assertTrue(result["success"], result)
        self.sw._call_operation.assert_called_with("shell", {"thickness":12})

    def test_negative_step_reference(self):
        with self.assertRaises(ValueError):
            self.sw._resolve_step_refs("$steps.-1.data", [{"data":1}])

    def test_conditions(self):
        self.assertFalse(self.sw._condition_matches({"step_success":-1}, [{"success":True}]))
        self.assertFalse(self.sw._condition_matches({"step_success":0}, [{"success":True,"skipped":True}]))
        self.assertTrue(self.sw._condition_matches({"body_exists":"Body1","feature_exists":"Rail"}, []))
        self.assertFalse(self.sw._condition_matches({"body_exists":"Missing"}, []))
        with self.assertRaises(ValueError):
            self.sw._condition_matches({"arbitrary":True}, [])

    def test_invariant_failure(self):
        self.assertFalse(self.run_tx(invariants={"required_bodies":["Missing"]})["success"])
        self.sw._rollback_transaction.assert_called_once()

    def test_invariant_ranges(self):
        for expected in (0, {"min":2}, {"max":0}):
            self.assertTrue(self.sw._validate_invariants({"solid_body_count":expected}, self.snapshot, self.snapshot, []))
        self.assertFalse(self.sw._validate_invariants({"solid_body_count":1}, self.snapshot, self.snapshot, []))

    def test_snapshot_geometry_changes(self):
        for field, value in (("faces", 8), ("bbox_m",[0,0,0,2,1,1])):
            after = copy.deepcopy(self.snapshot)
            after["bodies"][0][field] = value
            self.assertFalse(self.sw._snapshots_equivalent(self.snapshot, after))
        self.assertTrue(self.sw._snapshots_equivalent(self.snapshot, copy.deepcopy(self.snapshot)))

    def test_existing_checkpoint_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"original.SLDPRT"
            path.write_bytes(b"original")
            self.assertFalse(self.sw._save_copy(self.doc, str(path))["success"])
            self.assertEqual(path.read_bytes(), b"original")

    def test_retention_preserves_unrelated_parts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            unrelated = root/"unrelated.SLDPRT"
            unrelated.write_bytes(b"original")
            old = root/"old.SLDPRT"
            old.write_bytes(b"old")
            Path(str(old)+".manifest.json").write_text(json.dumps({
                "schema":"solidworks-mcp/checkpoint/v1","checkpoint":{"path":str(old)}}), encoding="utf-8")
            new = root/"new.SLDPRT"
            def save(doc, path):
                Path(path).write_bytes(b"new")
                return {"success":True,"path":path}
            self.sw._save_copy = save
            result = TransactionOperations._create_checkpoint(self.sw, self.doc, "test",
                {"path":str(new),"keep_last_n":1}, self.snapshot)
            self.assertTrue(result["success"])
            self.assertTrue(new.exists())
            self.assertTrue(unrelated.exists())
            self.assertEqual(old.read_bytes(), b"old")
            self.assertTrue(Path(str(old)+".manifest.json").exists())
            self.assertTrue(result["retention_deferred"])

    def test_plan_does_not_mutate_input(self):
        operations = [{"op":"shell","args":{"thickness":2}}]
        original = copy.deepcopy(operations)
        self.sw.run_transaction = Mock(return_value={"success":True})
        self.sw.execute_cad_plan("plan", operations, unit="mm")
        self.assertEqual(operations, original)
        self.assertEqual(self.sw.run_transaction.call_args.kwargs["operations"][0]["args"]["unit"], "mm")

    def test_whitelist(self):
        self.assertFalse(TransactionOperations._call_operation(self.sw,"execute_python",{})["success"])

    def test_graph_dependency_order(self):
        result = self.sw.sync_model_graph("graph", [
            {"id":"b","depends_on":["a"],"op":"shell"},
            {"id":"a","op":"shell"}], mode="plan")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["order"], ["a","b"])

    def test_graph_invalid_dependencies(self):
        for nodes in ([{"id":"a","depends_on":["a"]}],
                      [{"id":"a","depends_on":["missing"]}],
                      [{"id":"a"},{"id":"a"}]):
            self.assertFalse(self.sw.sync_model_graph("graph",nodes,mode="plan")["success"])

    def test_idempotent_replay(self):
        first = self.run_tx(idempotency_key="tx-safety-test")
        self.assertTrue(first["success"], first)
        second = self.run_tx(idempotency_key="tx-safety-test")
        self.assertTrue(second["data"]["idempotent_replay"])
        self.sw.save_document.assert_called_once()
