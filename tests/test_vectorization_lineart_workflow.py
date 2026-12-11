import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import numpy as np
from test_v6 import FakeAutomation
from solidworks_mcp.automation.vectorization import ImageSketchOperations as Ops


class LineArtWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.reference=np.zeros((32,32),dtype=np.uint8)
        self.reference[10,5:21]=255
        self.path={"role":"outer","closed":False,"length_px":15,"points":np.array([[5.,10.],[20.,10.]])}
        self.result=NS(reference=self.reference,paths=[self.path],confidence=1.,quality={"pass":True,"checks":{"topology":True}},diagnostics={})
        self.geometry=Ops._resolve_approximation({}, {})
        self.entity={"type":"line","start":[-7.5,0],"end":[7.5,0]}
        self.fit=Mock(return_value=([self.entity],0.))
        self.sw._fit_open_path_hybrid=self.fit
        self.sw._fit_loop_hybrid=Mock(return_value=([self.entity],0.))
        self.sw._rasterize_fitted_paths=Mock(return_value=(self.reference.copy(),[]))
        self.sw.create_parametric_sketch=Mock(return_value={"success":True})
        self.sw._save_overlay=Mock()
        self.sw._save_boundary_map=Mock()
        self.debug={"directory":self.tmp.name,"save_overlay":False,"save_boundary_map":False,"save_reference_raster":False,"save_vector_json":False}

    def run_workflow(self,mode="preview",commit=None,trace=None,validation=None,debug=None,projection=None):
        with patch("solidworks_mcp.automation.lineart_vectorization.vectorize_line_art",return_value=self.result):
            return self.sw._image_to_sketch_lineart_loaded(
                np.zeros((32,32,3),dtype=np.uint8),str(Path(self.tmp.name)/"source.png"),
                "Trace","Front","mm",trace or {},{"mode":"mm_per_pixel","value":1},
                {},self.geometry,validation or {},{"mode":mode,**(commit or {})},
                self.debug if debug is None else debug,{},None,time.perf_counter(),
                projection_report=projection)

    def test_preview(self):
        r=self.run_workflow()
        self.assertTrue(r["success"],r)
        self.assertTrue(r["data"]["validation_pass"])
        self.assertFalse(r["data"]["committed"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_analyze_only(self):
        self.assertTrue(self.run_workflow("analyze_only")["success"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_confident_commit(self):
        r=self.run_workflow("commit_if_confident")
        self.assertTrue(r["success"],r)
        self.assertTrue(r["data"]["committed"])
        self.assertEqual(self.sw.create_parametric_sketch.call_args.kwargs["entities"][0]["id"],"path_001_entity_001")
        self.assertIn("Trace",self.sw._runtime.calibrations)

    def test_low_confidence(self):
        self.result.confidence=.1
        self.assertFalse(self.run_workflow("commit_if_confident")["success"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_projection_cap(self):
        self.assertFalse(self.run_workflow("commit_if_confident",projection={"confidence_cap":.5})["success"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_failed_quality(self):
        self.result.quality={"pass":False,"checks":{"topology":False}}
        self.assertFalse(self.run_workflow("commit_if_confident")["success"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_reverse_failure(self):
        self.sw._rasterize_fitted_paths.return_value=(np.zeros_like(self.reference),[])
        self.assertFalse(self.run_workflow("commit_if_confident")["success"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_force_without_acknowledgment(self):
        self.result.quality["pass"]=False
        self.run_workflow("force_commit")
        self.sw.create_parametric_sketch.assert_not_called()

    def test_force_with_acknowledgment(self):
        self.result.quality["pass"]=False
        r=self.run_workflow("force_commit",commit={"acknowledge_validation_failure":True})
        self.assertTrue(r["data"]["committed"])
        self.assertFalse(r["data"]["validation_pass"])

    def test_commit_failure(self):
        self.sw.create_parametric_sketch.return_value={"success":False,"data":{"error":{"document_restored":True}}}
        self.assertFalse(self.run_workflow("commit_if_confident")["success"])
        self.assertNotIn("Trace",self.sw._runtime.calibrations)

    def test_invalid_mode(self):
        with self.assertRaisesRegex(ValueError,"commit mode"):
            self.run_workflow("unknown")
        self.sw.create_parametric_sketch.assert_not_called()

    def test_invalid_confidence(self):
        for value in (-1,2,float("nan"),float("inf")):
            with self.assertRaisesRegex(ValueError,"confidence"):
                self.run_workflow(commit={"min_confidence":value})

    def test_invalid_backend(self):
        with self.assertRaises(NotImplementedError):
            self.run_workflow(trace={"backend":"silhouette"})

    def test_empty_paths(self):
        self.result.paths=[]
        with self.assertRaisesRegex(ValueError,"no paths"):
            self.run_workflow()

    def test_fit_failure(self):
        self.fit.side_effect=RuntimeError("fit failed")
        with self.assertRaisesRegex(ValueError,"Line-art path 1"):
            self.run_workflow()

    def test_fit_error_gate(self):
        self.fit.return_value=([self.entity],1.)
        self.assertFalse(self.run_workflow("commit_if_confident")["success"])

    def test_entity_budget(self):
        self.geometry["max_entities"]=1
        self.fit.return_value=([self.entity,self.entity],0.)
        with self.assertRaisesRegex(ValueError,"max_entities"):
            self.run_workflow()

    def test_closed_path(self):
        self.path["closed"]=True
        self.path["points"]=np.array([[5+3*np.cos(a),10+3*np.sin(a)] for a in np.linspace(0,2*np.pi,10)])
        self.assertTrue(self.run_workflow()["success"])
        self.sw._fit_loop_hybrid.assert_called_once()

    def test_artifacts(self):
        r=self.run_workflow(debug={"directory":self.tmp.name})
        self.assertTrue(r["success"],r)
        self.sw._save_overlay.assert_called_once()
        self.sw._save_boundary_map.assert_called_once()
        self.assertTrue(Path(r["data"]["vector_json"]).is_file())
        self.assertTrue(Path(r["data"]["reference_raster"]).is_file())

    def test_reference_write_failure(self):
        with patch("cv2.imwrite",return_value=False):
            with self.assertRaisesRegex(RuntimeError,"reference raster"):
                self.run_workflow(debug={"directory":self.tmp.name})


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.loops=[{"points":[[0,0],[20,10]]}]

    def test_invalid_scale(self):
        for value in (0,-1,float("nan"),float("inf")):
            with self.assertRaises(ValueError):
                Ops._calibration_scale(self.loops,{"mode":"mm_per_pixel","value":value})

    def test_invalid_distance(self):
        for value in (0,-1,float("nan"),float("inf")):
            with self.assertRaises(ValueError):
                Ops._calibration_scale(self.loops,{"mode":"bbox_width","value":value})

    def test_bbox_scale(self):
        self.assertEqual(Ops._calibration_scale(self.loops,{"mode":"bbox_width","value":10}),.5)
        self.assertEqual(Ops._calibration_scale(self.loops,{"mode":"bbox_height","value":20}),2.)

    def test_two_points(self):
        self.assertEqual(Ops._calibration_scale(self.loops,{"mode":"two_points","pixel_points":[[0,0],[3,4]],"distance":10}),2.)

    def test_invalid_mode(self):
        with self.assertRaises(ValueError):
            Ops._calibration_scale(self.loops,{"mode":"unknown"})
