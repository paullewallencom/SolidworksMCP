import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from test_v6 import FakeAutomation


class OfflineCommitTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"vector.json"
        self.entity={"id":"a","type":"line","start":[0,0],"end":[1,0]}
        self.payload={"schema":"solidworks-mcp/image-vector/v1","validation_pass":True,"confidence":.99,"loops":[{"role":"outer","closed":False,"entities":[self.entity]}],"approximation":{"output_mode":"locked_trace"}}
        self.analysis={"success":True,"data":{"vector_json":str(self.path)}}
        self.sw.create_parametric_sketch=Mock(return_value={"success":True,"data":{}})
        self.sw._validate_committed_geometry=Mock(return_value={"pass":True})
        self.sw._rollback_named_sketch=Mock(return_value=True)

    def run_commit(self,**kwargs):
        self.path.write_text(json.dumps(self.payload),encoding="utf-8")
        return self.sw.commit_vector_analysis(self.analysis,"Trace",**kwargs)

    def reject_before_mutation(self,**kwargs):
        self.assertFalse(self.run_commit(**kwargs)["success"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_success(self):
        result=self.run_commit()
        self.assertTrue(result["success"],result)
        self.assertTrue(result["data"]["committed"])
        self.sw._validate_committed_geometry.assert_called_once()
        self.sw._rollback_named_sketch.assert_not_called()

    def test_empty_loops(self):
        self.payload["loops"]=[]
        self.reject_before_mutation()

    def test_empty_entities(self):
        self.payload["loops"][0]["entities"]=[]
        self.reject_before_mutation()

    def test_entity_budget(self):
        self.payload["approximation"]["max_entities"]=0
        self.reject_before_mutation()

    def test_duplicate_ids(self):
        self.payload["loops"][0]["entities"].append(dict(self.entity))
        self.reject_before_mutation()

    def test_missing_id(self):
        self.entity.pop("id")
        self.reject_before_mutation()

    def test_invalid_type(self):
        self.entity["type"]="unknown"
        self.reject_before_mutation()

    def spline(self):
        self.entity.update(type="b_spline",order=4,control_points=[[0,0],[1,0],[2,0],[3,0]],knots=[0]*4+[1]*4)

    def test_invalid_knots(self):
        self.spline()
        self.entity["knots"]=[]
        self.reject_before_mutation()

    def test_control_budget(self):
        self.spline()
        self.payload["approximation"]["max_total_control_points"]=3
        self.reject_before_mutation()

    def test_per_spline_budget(self):
        self.spline()
        self.payload["approximation"]["max_control_points_per_spline"]=3
        self.reject_before_mutation()

    def test_fit_point_budget(self):
        self.entity.update(type="spline",fit_points=[[0,0],[1,0],[2,0],[3,0]])
        self.payload["approximation"]["max_total_fit_points"]=2
        self.reject_before_mutation()

    def test_invalid_budget(self):
        for value in (0,-1,float("nan"),-float("inf")):
            self.reject_before_mutation(budget={"max_elapsed_sec":value})

    def test_estimated_budget(self):
        with patch.object(self.sw,"_estimate_vector_commit_seconds",return_value=100):
            self.reject_before_mutation(budget={"max_elapsed_sec":1})

    def test_creation_failure(self):
        self.sw.create_parametric_sketch.return_value={"success":False,"data":{"error":{"document_restored":True}}}
        self.assertFalse(self.run_commit()["success"])
        self.sw._validate_committed_geometry.assert_not_called()

    def test_validation_failure(self):
        self.sw._validate_committed_geometry.return_value={"pass":False}
        self.assertFalse(self.run_commit()["success"])
        self.sw._rollback_named_sketch.assert_called_once_with("Trace")

    def test_validation_exception(self):
        self.sw._validate_committed_geometry.side_effect=RuntimeError("export failed")
        self.assertFalse(self.run_commit()["success"])
        self.sw._rollback_named_sketch.assert_called_once_with("Trace")

    def test_validation_timeout(self):
        self.sw._validate_committed_geometry.side_effect=TimeoutError("deadline")
        self.assertFalse(self.run_commit()["success"])
        self.sw._rollback_named_sketch.assert_called_once_with("Trace")

    def test_invalid_validation_result(self):
        self.sw._validate_committed_geometry.return_value=None
        self.assertFalse(self.run_commit()["success"])
        self.sw._rollback_named_sketch.assert_called_once_with("Trace")

    def test_nonboolean_pass(self):
        self.sw._validate_committed_geometry.return_value={"pass":"false"}
        self.assertFalse(self.run_commit()["success"])
        self.sw._rollback_named_sketch.assert_called_once_with("Trace")

    def test_rollback_disabled(self):
        self.sw._validate_committed_geometry.return_value={"pass":False}
        self.assertFalse(self.run_commit(commit={"rollback_on_failure":False})["success"])
        self.sw._rollback_named_sketch.assert_not_called()

    def test_rollback_unsuccessful(self):
        self.sw._validate_committed_geometry.return_value={"pass":False}
        self.sw._rollback_named_sketch.return_value=False
        self.assertFalse(self.run_commit()["success"])
        self.sw._rollback_named_sketch.assert_called_once_with("Trace")

    def test_force_acknowledged(self):
        self.payload["validation_pass"]=False
        self.assertTrue(self.run_commit(commit={"mode":"force_commit","acknowledge_validation_failure":True})["success"])

    def test_idempotent_replay(self):
        first=self.run_commit(idempotency_key="offline-test")
        self.assertTrue(first["success"])
        second=self.run_commit(idempotency_key="offline-test")
        self.assertTrue(second["success"])
        self.assertTrue(second["data"]["idempotent_replay"])
        self.sw.create_parametric_sketch.assert_called_once()
