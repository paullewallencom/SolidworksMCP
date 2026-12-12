"""Transaction recovery tests using isolated COM substitutes."""
import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp.automation import transactions as tx
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class TransactionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.before = dict(features=[dict(name="Base", type="Boss")],
                           bodies=[], solid_body_count=0, feature_count=1,
                           active_sketch=None, path=None)
        self.after = copy.deepcopy(self.before)
        self.after["features"].append(dict(name="New", type="Cut"))
        self.after["feature_count"] = 2

    def test_negative_budget(self):
        with self.assertRaises(ValueError):
            self.sw._elapsed_budget_exceeded(0, {"max_elapsed_sec": -1})

    def test_budget_boundary(self):
        with patch.object(tx.time, "monotonic", return_value=15):
            self.assertTrue(self.sw._elapsed_budget_exceeded(10, {"max_elapsed_sec": 5}))
            self.assertFalse(self.sw._elapsed_budget_exceeded(10, {"max_elapsed_sec": 6}))

    def test_persistent_reference_bytes(self):
        doc = NS(Extension=NS(GetPersistReference3=lambda obj: [0, 255]))
        self.assertEqual(self.sw._persist_reference(doc, object()), "AP8=")

    def test_persistent_reference_empty(self):
        doc = NS(Extension=NS(GetPersistReference3=lambda obj: []))
        self.assertIsNone(self.sw._persist_reference(doc, object()))

    def test_persistent_reference_exception(self):
        doc = NS(Extension=NS(GetPersistReference3=Mock(side_effect=RuntimeError("COM"))))
        self.assertIsNone(self.sw._persist_reference(doc, object()))

    def test_snapshot_with_persistent_ids(self):
        feat = NS(Name="Base", GetTypeName2=lambda: "Boss", GetNextFeature=lambda: None)
        body = NS(Name="Body", GetBodyBox=lambda: (0,0,0,1,1,1), GetFaces=lambda: [1,2])
        doc = NS(FirstFeature=lambda: feat, GetBodies2=lambda *a: [body],
                 SketchManager=NS(ActiveSketch=NS(GetFeature=lambda: feat)))
        self.sw._get_doc_path = lambda d: ""
        self.sw._get_doc_title = lambda d: "Part"
        self.sw._persist_reference = Mock(return_value="id")
        result = self.sw._transaction_snapshot(doc, include_persistent_ids=True)
        self.assertEqual(result["features"][0]["persistent_id"], "id")
        self.assertEqual(result["bodies"][0]["persistent_id"], "id")
        self.assertEqual(result["bodies"][0]["faces"], 2)
        self.assertEqual(result["active_sketch"], "Base")
        self.assertEqual(self.sw._persist_reference.call_count, 2)

    def test_snapshot_body_and_sketch_errors(self):
        doc = NS(FirstFeature=None, GetBodies2=Mock(side_effect=RuntimeError("COM")))
        self.sw._get_doc_path = lambda d: ""
        self.sw._get_doc_title = lambda d: "Part"
        result = self.sw._transaction_snapshot(doc)
        self.assertEqual(result["bodies"], [])
        self.assertIsNone(result["active_sketch"])

    def test_sha256_missing_and_existing(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "part"
            self.assertIsNone(self.sw._sha256(str(path)))
            path.write_bytes(b"checkpoint")
            self.assertEqual(self.sw._sha256(str(path)), hashlib.sha256(b"checkpoint").hexdigest())

    def test_save_copy_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "copy.SLDPRT"
            def save(filename, *args):
                Path(filename).write_bytes(b"copy")
                return True
            doc = NS(Extension=NS(SaveAs=Mock(side_effect=RuntimeError("COM"))),
                     SaveAs3=Mock(side_effect=save))
            with patch.object(tx, "out_i4", side_effect=lambda: NS(value=0)), patch.object(tx, "null_dispatch", return_value=None):
                result = self.sw._save_copy(doc, str(path))
            self.assertTrue(result["success"])
            self.assertEqual(result["size_bytes"], 4)
            doc.SaveAs3.assert_called_once()

    def test_save_copy_both_methods_fail(self):
        with tempfile.TemporaryDirectory() as root:
            doc = NS(Extension=NS(SaveAs=Mock(side_effect=RuntimeError("COM"))),
                     SaveAs3=Mock(side_effect=RuntimeError("COM")))
            with patch.object(tx, "out_i4", side_effect=lambda: NS(value=0)), patch.object(tx, "null_dispatch", return_value=None):
                result = self.sw._save_copy(doc, str(Path(root)/"copy.SLDPRT"))
            self.assertFalse(result["success"])
            self.assertEqual(result["size_bytes"], 0)

    def test_checkpoint_disabled(self):
        self.sw._save_copy = Mock()
        result = self.sw._create_checkpoint(self.doc, "test", {"mode":"none"}, self.before)
        self.assertTrue(result["success"])
        self.assertIsNone(result["path"])
        self.sw._save_copy.assert_not_called()

    def test_checkpoint_save_failure(self):
        self.sw._save_copy = Mock(return_value={"success":False})
        with patch.object(tx, "atomic_json_write") as write:
            result = self.sw._create_checkpoint(self.doc, "test", {"path":"unused"}, self.before)
        self.assertFalse(result["success"])
        write.assert_not_called()

    def test_rollback_never_deletes_features_based_on_names_or_ids(self):
        after = copy.deepcopy(self.after)
        after["features"].append({"name": "Later", "persistent_id": "new-id"})
        self.sw.delete_feature = Mock()
        result = self.sw._rollback_transaction(self.doc, self.before, {}, after)
        self.assertFalse(result["rolled_back"])
        self.assertTrue(result["recovery_required"])
        self.assertEqual(result["deleted_features"], [])
        self.sw.delete_feature.assert_not_called()

    def test_matching_snapshots_do_not_prove_restoration(self):
        self.sw._transaction_snapshot = Mock()
        self.sw.delete_feature = Mock()
        self.sw.record_rebuild = Mock()
        result = self.sw._rollback_transaction(self.doc, self.before, {}, self.before)
        self.assertTrue(result["snapshot_matches"])
        self.assertFalse(result["rolled_back"])
        self.assertFalse(result["document_restored"])
        self.assertFalse(result["checkpoint_reopened"])
        self.sw.delete_feature.assert_not_called()
        self.sw.record_rebuild.assert_not_called()
        self.sw._transaction_snapshot.assert_not_called()

    def test_rollback_unrestored_without_checkpoint(self):
        self.sw._transaction_snapshot = Mock()
        self.sw.delete_feature = Mock()
        result = self.sw._rollback_transaction(self.doc, self.before, {}, self.after)
        self.assertFalse(result["document_restored"])
        self.assertFalse(result["snapshot_matches"])
        self.assertEqual(result["checkpoint_evidence"]["status"], "not_available")
        self.sw.delete_feature.assert_not_called()
        self.sw._transaction_snapshot.assert_not_called()

    def test_rollback_preserves_original_and_unverified_checkpoint(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"copy.SLDPRT"
            path.write_bytes(b"copy")
            self.sw._transaction_snapshot = Mock()
            self.sw.delete_feature = Mock()
            self.sw._sw_app = NS(CloseDoc=Mock())
            self.sw.open_document = Mock(return_value={"success": True})
            result = self.sw._rollback_transaction(
                self.doc, self.before, {"path": str(path)}, self.after)
            self.assertFalse(result["document_restored"])
            self.assertFalse(result["checkpoint_reopened"])
            self.assertEqual(result["checkpoint_evidence"]["status"], "unverified")
            self.sw._sw_app.CloseDoc.assert_not_called()
            self.sw.open_document.assert_not_called()
            self.sw.delete_feature.assert_not_called()
            self.sw._transaction_snapshot.assert_not_called()
            self.assertEqual(path.read_bytes(), b"copy")

    def test_rollback_does_not_attempt_close_even_if_close_would_fail(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"copy.SLDPRT"
            path.touch()
            self.sw._sw_app = NS(CloseDoc=Mock(side_effect=RuntimeError("close failed")))
            result = self.sw._rollback_transaction(
                self.doc, self.before, {"path": str(path)}, self.after)
            self.assertFalse(result["document_restored"])
            self.assertIn("deferred", result["fallback_error"])
            self.sw._sw_app.CloseDoc.assert_not_called()

    def test_dispatch_visibility(self):
        self.sw.set_body_visibility = Mock(return_value={"success":True})
        for op, visible in (("show_body",True),("hide_body",False)):
            self.assertTrue(self.sw._call_operation(op,{"name":"Body"})["success"])
            self.sw.set_body_visibility.assert_called_with("Body",visible)

    def test_dispatch_unavailable(self):
        self.sw.shell = None
        self.assertFalse(self.sw._call_operation("shell",{})["success"])

    def test_dispatch_filters_arguments(self):
        def shell(thickness):
            return {"success":True,"value":thickness}
        self.sw.shell = shell
        result = self.sw._call_operation("shell",{"thickness":2,"budget":{},"extra":3})
        self.assertEqual(result["value"],2)

    def test_dispatch_exception(self):
        def shell():
            raise RuntimeError("COM failure")
        self.sw.shell = shell
        self.assertFalse(self.sw._call_operation("shell",{})["success"])

    def test_nested_step_references(self):
        self.assertEqual(self.sw._resolve_step_refs({"items":["$steps.0.data.x",3]},
                         [{"data":{"x":7}}]), {"items":[7,3]})

    def test_invariants_files_and_sketch(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"output"
            self.sw.analyze_sketch_dof = Mock(return_value={"data":{"status":"under"}})
            with patch.object(tx,"detect_modal_dialog",return_value={"modal":True}):
                failures = self.sw._validate_invariants(
                    {"required_files":[str(path)],"sketch_status":{"Sketch":"full"},
                     "expected_new_features":["Base"]},self.before,self.after,[])
            self.assertEqual(len(failures),4)

    def test_recovery_blocks_modal(self):
        with patch.object(tx,"detect_modal_dialog",return_value={"modal":True}):
            self.sw.get_active_doc = Mock()
            self.assertFalse(self.sw.recover_environment()["success"])
            self.sw.get_active_doc.assert_not_called()

    def test_recovery_retry_is_bounded(self):
        doc = NS(ClearSelection2=Mock(),SketchManager=NS(ActiveSketch=object(),InsertSketch=Mock()))
        self.sw.get_active_doc = Mock(return_value=(doc,None))
        self.sw.ensure_features_not_frozen = Mock(return_value={})
        self.sw._call_operation = Mock(return_value={"success":True})
        with patch.object(tx,"detect_modal_dialog",return_value={"modal":False}):
            result = self.sw.recover_environment({"op":"shell","args":{}},max_retries=9)
        self.assertTrue(result["success"])
        doc.ClearSelection2.assert_called_once_with(True)
        doc.SketchManager.InsertSketch.assert_called_once_with(True)
        self.sw._call_operation.assert_called_once_with("shell",{})

    def test_graph_apply_records_successful_digest(self):
        self.sw._transaction_snapshot = Mock(return_value=self.before)
        self.sw.execute_cad_plan = Mock(return_value={"success":True,"data":{}})
        nodes = [{"id":"a","op":"shell","expected_feature":"Base"}]
        result = self.sw.sync_model_graph("graph",nodes)
        self.assertTrue(result["success"])
        self.assertIn("a",self.sw._runtime.model_graphs["graph"])
        plan = self.sw.sync_model_graph("graph",nodes,mode="plan")
        self.assertEqual(plan["data"]["operations"],[])

    def test_graph_failure_does_not_record_digest(self):
        self.sw._transaction_snapshot = Mock(return_value=self.before)
        self.sw.execute_cad_plan = Mock(return_value={"success":False})
        self.assertFalse(self.sw.sync_model_graph("graph",[{"id":"a","op":"shell"}])["success"])
        self.assertNotIn("graph",self.sw._runtime.model_graphs)
