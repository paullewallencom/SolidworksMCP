"""Checkpoint retention and rollback failure regression tests."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp.automation import transactions as tx
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class CheckpointFailureGuards(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.before = dict(features=[], bodies=[], solid_body_count=0,
                           feature_count=0, active_sketch=None, path=None)
        self.after = copy.deepcopy(self.before)
        self.after["features"] = [{"name": "New", "type": "Boss"}]

    def test_retention_never_attempts_to_unlink_unresolved_checkpoint(self):
        with tempfile.TemporaryDirectory() as root:
            old = Path(root)/"old.SLDPRT"
            old.write_bytes(b"old")
            sidecar = Path(str(old)+".manifest.json")
            sidecar.write_text(json.dumps({"schema":"solidworks-mcp/checkpoint/v1",
                "checkpoint":{"path":str(old)}}), encoding="utf-8")
            new = Path(root)/"new.SLDPRT"
            def save(doc, path):
                Path(path).write_bytes(b"new")
                return {"success":True,"path":path}
            self.sw._save_copy = save
            with patch.object(Path, "unlink", side_effect=AssertionError("unsafe deletion")) as unlink:
                result = self.sw._create_checkpoint(self.doc, "test",
                    {"path":str(new),"keep_last_n":1}, self.before)
            unlink.assert_not_called()
            self.assertTrue(result["success"])
            self.assertEqual(result["retention_removed"], [])
            self.assertEqual(old.read_bytes(), b"old")
            self.assertTrue(sidecar.exists())
            self.assertEqual(new.read_bytes(), b"new")

    def test_rollback_never_attempts_rebuild_or_records_a_rebuild(self):
        self.sw._transaction_snapshot = Mock()
        self.sw.delete_feature = Mock()
        self.sw.record_rebuild = Mock(side_effect=RuntimeError("metrics unavailable"))
        self.doc.EditRebuild3 = Mock()
        result = self.sw._rollback_transaction(self.doc, self.before, {}, self.after)
        self.assertFalse(result["document_restored"])
        self.assertTrue(result["automatic_rollback_deferred"])
        self.assertEqual(result["deleted_features"], [])
        self.sw.record_rebuild.assert_not_called()
        self.doc.EditRebuild3.assert_not_called()
        self.sw._transaction_snapshot.assert_not_called()

    def test_failed_checkpoint_open_never_reports_restored(self):
        self._assert_no_reopen(False)

    def test_successful_checkpoint_open_would_not_prove_original_restored(self):
        self._assert_no_reopen(True)

    def _assert_no_reopen(self, opened):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"copy.SLDPRT"
            path.write_bytes(b"copy")
            self.sw._transaction_snapshot = Mock()
            self.sw.delete_feature = Mock()
            self.sw._sw_app = NS(CloseDoc=Mock())
            self.sw.open_document = Mock(return_value={"success":opened})
            self.sw.get_active_doc = Mock(return_value=(None,{"success":False}))
            result = self.sw._rollback_transaction(
                self.doc, self.before, {"path": str(path)}, self.after)
            self.assertFalse(result["rolled_back"])
            self.assertFalse(result["document_restored"])
            self.assertFalse(result["checkpoint_reopened"])
            self.assertEqual(path.read_bytes(), b"copy")
            self.sw._sw_app.CloseDoc.assert_not_called()
            self.sw.open_document.assert_not_called()
            self.sw.get_active_doc.assert_not_called()
            self.sw.delete_feature.assert_not_called()
            self.sw._transaction_snapshot.assert_not_called()

    def test_existing_persistent_reference_is_not_deleted(self):
        before = dict(self.before, features=[{"name":"Old","persistent_id":"stable"}])
        after = dict(self.after, features=[{"name":"Renamed","persistent_id":"stable"}])
        self.sw.delete_feature = Mock()
        result = self.sw._rollback_transaction(self.doc, before, {}, after)
        self.assertFalse(result["document_restored"])
        self.assertEqual(result["deleted_features"], [])
        self.sw.delete_feature.assert_not_called()
