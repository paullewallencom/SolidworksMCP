"""Transaction precondition and invariant regression tests."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from solidworks_mcp.automation import transactions as tx
import test_transaction_safety


class TransactionInvariantGuards(unittest.TestCase):
    def setUp(self):
        fixture = test_transaction_safety.TransactionSafetyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.sw = fixture.sw
        self.doc = fixture.doc
        self.snapshot = fixture.snapshot

    def test_successful_step_condition(self):
        self.assertTrue(self.sw._condition_matches({"step_success":0},
                                                    [{"success":True}]))

    def test_missing_active_document_blocks_condition(self):
        self.sw.get_active_doc = Mock(return_value=(None, {"success":False}))
        self.sw._transaction_snapshot = Mock()
        self.assertFalse(self.sw._condition_matches({"feature_exists":"Rail"}, []))
        self.sw._transaction_snapshot.assert_not_called()

    def test_missing_feature_condition(self):
        self.assertFalse(self.sw._condition_matches({"feature_exists":"Missing"}, []))

    def test_satisfied_invariants(self):
        before = copy.deepcopy(self.snapshot)
        before["features"] = []
        self.sw.analyze_sketch_dof = Mock(return_value={"success":True,
                                                       "data":{"status":"fully"}})
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"output"
            path.write_bytes(b"export")
            failures = self.sw._validate_invariants({
                "expected_new_features":["Rail"], "required_bodies":["Body1"],
                "required_files":[str(path)], "sketch_status":{"Sketch":"fully"},
                "solid_body_count":{"min":1,"max":1}},
                before,self.snapshot,[])
        self.assertEqual(failures, [])
        self.sw.analyze_sketch_dof.assert_called_once_with("Sketch",include_recommendations=False)

    def test_empty_name_prevents_mutation(self):
        result = self.sw.run_transaction("", [])
        self.assertFalse(result["success"])
        self.sw._create_checkpoint.assert_not_called()
        self.sw._call_operation.assert_not_called()

    def test_active_document_error_preserved(self):
        error = {"success":False,"message":"No document"}
        self.sw.get_active_doc = Mock(return_value=(None,error))
        self.assertIs(self.sw.run_transaction("test", []),error)
        self.sw._create_checkpoint.assert_not_called()

    def test_save_before_failure_prevents_mutation(self):
        error = {"success":False,"message":"Disk full"}
        self.sw.save_document.return_value = error
        self.assertIs(self.sw.run_transaction("test",[{"op":"shell"}],
                     save_policy={"save_before":True}),error)
        self.sw._create_checkpoint.assert_not_called()
        self.sw._call_operation.assert_not_called()

    def test_unsaved_document_save_failure_prevents_mutation(self):
        self.sw._get_doc_path = lambda doc: ""
        error = {"success":False,"message":"Save failed"}
        self.sw.save_document.return_value = error
        self.assertIs(self.sw.run_transaction("test",[{"op":"shell"}],
                     save_path="C:/parts/test.SLDPRT"),error)
        self.sw._create_checkpoint.assert_not_called()
        self.sw._call_operation.assert_not_called()


    def test_save_before_success(self):
        result = self.sw.run_transaction("test", [], save_policy={"save_before":True})
        self.assertTrue(result["success"])
        self.assertEqual(self.sw.save_document.call_count, 2)
        self.sw._create_checkpoint.assert_called_once()

    def test_retention_policy_forwarded(self):
        result = self.sw.run_transaction("test", [], checkpoint={"mode":"copy"},
                         save_policy={"keep_last_n_checkpoints":3})
        self.assertTrue(result["success"])
        self.assertEqual(self.sw._create_checkpoint.call_args.args[2],
                         {"mode":"copy","keep_last_n":3})

    def test_unsaved_document_saved_before_checkpoint(self):
        self.sw._get_doc_path = Mock(side_effect=["", "C:/parts/test.SLDPRT"])
        result = self.sw.run_transaction("test", [], save_path="C:/parts/test.SLDPRT")
        self.assertTrue(result["success"])
        self.assertEqual(self.sw.save_document.call_args_list[0].args,
                         ("C:/parts/test.SLDPRT",))
        self.sw._create_checkpoint.assert_called_once()
