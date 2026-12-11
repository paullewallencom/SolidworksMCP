import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp import server


class ServerWorkerTests(unittest.TestCase):
    def setUp(self):
        self.sw = Mock()
        self.sw._error.side_effect = lambda code,message,**kw: {
            "success":False,"message":message,"data":{"error":{"code":code,**kw}}}
        self.geometry = {"entities":[{"id":1}],"contours":[]}

    def worker(self, args=None, name="image_to_sketch"):
        return server._dispatch_offline_worker(self.sw,name,args or {})

    def assert_error(self,result,code):
        self.assertFalse(result["success"],result)
        self.assertEqual(result["data"]["error"]["code"],code)

    def response(self, payload):
        def run(command,**kwargs):
            request = json.loads(Path(command[-2]).read_text(encoding="utf-8"))
            self.assertEqual(request["name"],"image_to_sketch")
            Path(command[-1]).write_text(payload,encoding="utf-8")
            return SimpleNamespace(returncode=0,stdout="",stderr="")
        return run

    def test_worker_success(self):
        with patch.object(server.subprocess,"run",side_effect=self.response('{"success":true,"data":{"count":1}}')):
            self.assertEqual(self.worker()["data"]["count"],1)

    def test_worker_unsupported(self):
        self.assert_error(self.worker(name="unknown"),"CAPABILITY_UNAVAILABLE")

    def test_worker_invalid_budget(self):
        for value in ("bad",None):
            self.assert_error(self.worker({"budget":{"max_elapsed_sec":value}}),"INVALID_PLAN")

    def test_worker_exhausted_budget(self):
        for value in (0,-1,float("nan"),float("inf")):
            self.assert_error(self.worker({"budget":{"max_elapsed_sec":value}}),"BUDGET_EXCEEDED")

    def test_worker_timeout(self):
        with patch.object(server.subprocess,"run",side_effect=subprocess.TimeoutExpired("worker",1)):
            self.assert_error(self.worker(),"BUDGET_EXCEEDED")

    def test_worker_startup_error(self):
        with patch.object(server.subprocess,"run",side_effect=OSError("missing executable")):
            self.assert_error(self.worker(),"CAPABILITY_UNAVAILABLE")

    def test_worker_nonzero_exit(self):
        with patch.object(server.subprocess,"run",return_value=SimpleNamespace(returncode=1,stdout="out",stderr="err")):
            self.assert_error(self.worker(),"IMAGE_LOW_CONFIDENCE")

    def test_worker_missing_response(self):
        with patch.object(server.subprocess,"run",return_value=SimpleNamespace(returncode=0,stdout="",stderr="")):
            self.assert_error(self.worker(),"IMAGE_LOW_CONFIDENCE")

    def test_worker_malformed_response(self):
        for payload in ("not json","[]","{}",'{"success":"yes"}'):
            with patch.object(server.subprocess,"run",side_effect=self.response(payload)):
                self.assert_error(self.worker(),"IMAGE_LOW_CONFIDENCE")

    def test_sketch_comparison_missing_name(self):
        self.assert_error(server._dispatch_two_phase_sketch_comparison(self.sw,{}),"INVALID_PLAN")

    def test_sketch_comparison_zero_budget(self):
        self.assert_error(server._dispatch_two_phase_sketch_comparison(self.sw,{"sketch_name":"A","budget":{"max_elapsed_sec":0}}),"BUDGET_EXCEEDED")

    def test_sketch_comparison_export_failure(self):
        failure={"success":False}
        self.sw._load_geometry_payload.return_value=(failure,None)
        self.assertIs(server._dispatch_two_phase_sketch_comparison(self.sw,{"sketch_name":"A"}),failure)

    def test_sketch_comparison_handoff(self):
        self.sw._load_geometry_payload.return_value=({"success":True},self.geometry)
        args={"sketch_name":"A","image_path":"reference.png"}
        with patch.object(server,"_dispatch_offline_worker",return_value={"success":True}) as worker:
            result=server._dispatch_two_phase_sketch_comparison(self.sw,args)
        sent=worker.call_args.args[2]
        self.assertEqual(sent["reference_image"],"reference.png")
        self.assertEqual(sent["geometry_payload"],self.geometry)
        self.assertIn("image_path",args)
        self.assertEqual(result["data"]["geometry_export"]["entity_count"],1)

    def test_sketch_comparison_export_budget(self):
        self.sw._load_geometry_payload.return_value=({"success":True},self.geometry)
        with patch.object(server.time,"monotonic",side_effect=[0,2]):
            result=server._dispatch_two_phase_sketch_comparison(self.sw,{"sketch_name":"A","budget":{"max_elapsed_sec":1}})
        self.assert_error(result,"BUDGET_EXCEEDED")

    def test_direct_sketch_comparison_reuses_export(self):
        self.sw._load_geometry_payload.return_value=({"success":True},self.geometry)
        with patch.object(server,"_dispatch_offline_worker",return_value={"success":True}) as worker:
            result=server._dispatch_two_phase_sketches_comparison(self.sw,{"reference_sketch":"A","candidate_sketch":"A"})
        self.sw._load_geometry_payload.assert_called_once()
        self.assertTrue(result["data"]["geometry_export"]["same_sketch_export_reused"])
        sent=worker.call_args.args[2]
        self.assertEqual(sent["reference_geometry"],sent["candidate_geometry"])
        self.assertIsNot(sent["reference_geometry"],sent["candidate_geometry"])

    def test_direct_sketch_candidate_failure(self):
        failure={"success":False}
        self.sw._load_geometry_payload.side_effect=[({"success":True},self.geometry),(failure,None)]
        self.assertIs(server._dispatch_two_phase_sketches_comparison(self.sw,{"reference_sketch":"A","candidate_sketch":"B"}),failure)

    def test_direct_sketch_missing_names(self):
        self.assert_error(server._dispatch_two_phase_sketches_comparison(self.sw,{}),"INVALID_PLAN")

    def test_vector_analysis_failure_prevents_commit(self):
        failure={"success":False}
        with patch.object(server,"_dispatch_offline_worker",return_value=failure):
            self.assertIs(server._dispatch_two_phase_vector_commit(self.sw,{}),failure)
        self.sw.commit_vector_analysis.assert_not_called()

    def test_vector_analysis_commit_handoff(self):
        self.sw.commit_vector_analysis.return_value={"success":True}
        args={"sketch_name":"A","idempotency_key":"key","commit":{"mode":"commit_if_confident"}}
        with patch.object(server,"_dispatch_offline_worker",return_value={"success":True}) as worker:
            result=server._dispatch_two_phase_vector_commit(self.sw,args)
        sent=worker.call_args.args[2]
        self.assertEqual(sent["commit"]["mode"],"analyze_only")
        self.assertNotIn("idempotency_key",sent)
        self.assertEqual(self.sw.commit_vector_analysis.call_args.kwargs["idempotency_key"],"key")
        self.assertTrue(result["success"])

    def test_vector_analysis_exhausted_budget(self):
        with patch.object(server,"_dispatch_offline_worker",return_value={"success":True}), patch.object(server.time,"monotonic",side_effect=[0,2]):
            result=server._dispatch_two_phase_vector_commit(self.sw,{"budget":{"max_elapsed_sec":1}})
        self.assert_error(result,"BUDGET_EXCEEDED")
        self.sw.commit_vector_analysis.assert_not_called()

    def test_body_comparison_validation(self):
        self.assert_error(server._dispatch_two_phase_body_comparison(self.sw,{}),"INVALID_PLAN")
        args={"reference_image":"ref.png","screenshot_path":"shot.png"}
        self.assert_error(server._dispatch_two_phase_body_comparison(self.sw,{**args,"candidate_source":"bad"}),"INVALID_PLAN")
        self.assert_error(server._dispatch_two_phase_body_comparison(self.sw,{**args,"budget":{"max_elapsed_sec":0}}),"BUDGET_EXCEEDED")

    def test_body_screenshot_failure(self):
        self.sw.take_screenshot.return_value={"success":False}
        result=server._dispatch_two_phase_body_comparison(self.sw,{"reference_image":"ref.png","screenshot_path":"shot.png","candidate_source":"screenshot_segmentation"})
        self.assert_error(result,"IMAGE_LOW_CONFIDENCE")

    def test_body_screenshot_handoff(self):
        self.sw.take_screenshot.return_value={"success":True,"data":{}}
        with patch.object(server,"_dispatch_offline_worker",return_value={"success":True}) as worker:
            result=server._dispatch_two_phase_body_comparison(self.sw,{"reference_image":"ref.png","screenshot_path":"shot.png","candidate_source":"screenshot_segmentation"})
        self.assertTrue(result["success"])
        self.assertFalse(worker.call_args.args[2]["capture_screenshot"])

    def test_effective_mutation(self):
        self.assertFalse(server._is_effectively_mutating("delete_feature",{"dry_run":True}))
        self.assertFalse(server._is_effectively_mutating("image_to_sketch",{"commit":{"mode":"preview"}}))
        self.assertTrue(server._is_effectively_mutating("delete_feature",{}))
