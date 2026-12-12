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

    def test_retention_unlink_failure_preserves_checkpoint(self):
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
            original = Path.unlink
            def unlink(path, *args, **kwargs):
                if path == old:
                    raise PermissionError("locked checkpoint")
                return original(path, *args, **kwargs)
            with patch.object(Path, "unlink", unlink):
                result = self.sw._create_checkpoint(self.doc, "test",
                    {"path":str(new),"keep_last_n":1}, self.before)
            self.assertTrue(result["success"])
            self.assertEqual(result["retention_removed"], [])
            self.assertEqual(old.read_bytes(), b"old")
            self.assertTrue(sidecar.exists())
            self.assertEqual(new.read_bytes(), b"new")

    def test_rollback_rebuild_record_failure_does_not_skip_verification(self):
        self.sw._transaction_snapshot = Mock(side_effect=[self.after,self.before])
        self.sw.delete_feature = Mock(return_value={"success":True})
        self.sw.record_rebuild = Mock(side_effect=RuntimeError("metrics unavailable"))
        result = self.sw._rollback_transaction(self.doc,self.before,None)
        self.assertTrue(result["document_restored"])
        self.assertEqual(result["deleted_features"], ["New"])
        self.assertEqual(self.sw._transaction_snapshot.call_count,2)

    def test_failed_checkpoint_open_never_reports_restored(self):
        self._failed_reopen(False)

    def test_failed_active_document_lookup_never_reports_restored(self):
        self._failed_reopen(True)

    def _failed_reopen(self, opened):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"copy.SLDPRT"
            path.write_bytes(b"copy")
            self.sw._transaction_snapshot = Mock(return_value=self.after)
            self.sw.delete_feature = Mock(return_value={"success":False})
            self.sw._sw_app = NS(CloseDoc=Mock())
            self.sw._get_doc_title = lambda doc: "Part"
            self.sw.open_document = Mock(return_value={"success":opened})
            self.sw.get_active_doc = Mock(return_value=(None,{"success":False}))
            result = self.sw._rollback_transaction(self.doc,self.before,str(path))
            self.assertFalse(result["rolled_back"])
            self.assertFalse(result["document_restored"])
            self.assertEqual(result["delete_failures"], ["New"])
            self.assertEqual(self.sw._transaction_snapshot.call_count,2)
            self.assertEqual(path.read_bytes(), b"copy")
            self.assertEqual(self.sw.get_active_doc.call_count,int(opened))

    def test_existing_persistent_reference_is_not_deleted(self):
        before = {"features":[{"name":"Old","persistent_id":"stable"}]}
        after = {"features":[{"name":"Renamed","persistent_id":"stable"}]}
        self.sw.delete_feature = Mock()
        self.assertEqual(self.sw._delete_created_features(self.doc,before,after),([],[]))
        self.sw.delete_feature.assert_not_called()
