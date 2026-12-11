import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np
from test_v6 import FakeAutomation


class SilhouetteTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"input.png"
        self.path.touch()
        self.mask=np.zeros((80,80),dtype=np.uint8)
        self.mask[20:60,20:60]=255
        self.rgb=np.repeat(self.mask[:,:,None],3,axis=2)
        self.alpha=np.full((80,80),255,dtype=np.uint8)
        self.loop={"role":"outer","points":[[20,20],[60,20],[60,60],[20,60]],"area_px":1600}
        self.deep=SimpleNamespace(mask=self.mask,topology_field=self.mask,topology_level=.5,confidence=1.,diagnostics=[],quality={"backend":"deep","pass":True,"checks":{}})
        self.sw._load_image=Mock(return_value=(self.rgb,self.alpha))
        self.sw._apply_projection_policy=Mock(return_value=(self.rgb,self.alpha,{"mode":"orthographic"},np.eye(3)))
        self.sw._extract_topology=Mock(return_value=[self.loop])
        self.sw._fit_loop_hybrid=Mock(return_value=([{"type":"circle","center":[0,0],"radius":2}],0.))
        self.sw._rasterize_fitted=Mock(return_value=(self.mask,[]))
        self.sw._mask_metrics=Mock(return_value={"iou":1.,"hausdorff_mm":0.})
        self.sw.create_parametric_sketch=Mock(return_value={"success":True,"data":{}})
        self.sw._save_overlay=Mock()
        self.sw._save_boundary_map=Mock()
        self.debug={"save_overlay":False,"save_boundary_map":False,"save_reference_raster":False,"save_vector_json":False}

    def run_image(self,**kwargs):
        options={"calibration":{"mode":"mm_per_pixel","value":.1},"debug":self.debug}
        options.update(kwargs)
        with patch("solidworks_mcp.automation.deep_vectorization.vectorize_region",return_value=self.deep):
            return self.sw.image_to_sketch(str(self.path),"Trace",**options)

    def reject(self,**kwargs):
        self.assertFalse(self.run_image(**kwargs)["success"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_preview(self):
        r=self.run_image(commit={"mode":"preview"})
        self.assertTrue(r["success"],r)
        self.assertFalse(r["data"]["committed"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_success(self):
        r=self.run_image()
        self.assertTrue(r["success"],r)
        self.assertTrue(r["data"]["committed"])
        self.sw.create_parametric_sketch.assert_called_once()

    def test_creation_failure(self):
        self.sw.create_parametric_sketch.return_value={"success":False,"data":{"error":{"document_restored":True}}}
        self.assertFalse(self.run_image()["success"])

    def test_low_iou(self):
        self.sw._mask_metrics.return_value={"iou":.5,"hausdorff_mm":0.}
        self.reject()

    def test_hausdorff(self):
        self.sw._mask_metrics.return_value={"iou":1.,"hausdorff_mm":2.}
        self.reject()

    def test_invalid_fit(self):
        for error in (-1,float("nan"),float("inf")):
            self.sw._fit_loop_hybrid.return_value=([{"type":"circle","center":[0,0],"radius":2}],error)
            self.reject()

    def test_segmentation_not_boolean(self):
        self.deep.quality["pass"]="false"
        self.reject()

    def test_segmentation_failed(self):
        self.deep.quality["pass"]=False
        self.reject()

    def test_force_acknowledged(self):
        self.deep.quality["pass"]=False
        r=self.run_image(commit={"mode":"force_commit","acknowledge_validation_failure":True})
        self.assertTrue(r["success"],r)
        self.assertTrue(r["data"]["committed"])

    def test_invalid_mode(self):
        self.reject(commit={"mode":"unknown"})

    def test_invalid_confidence(self):
        self.reject(commit={"min_confidence":float("nan")})

    def test_classical_requires_ack(self):
        self.reject(trace={"backend":"classical"})

    def test_unknown_backend(self):
        self.reject(trace={"backend":"unknown"})

    def test_no_foreground(self):
        self.deep.mask=np.zeros_like(self.mask)
        self.reject()

    def test_missing_image(self):
        self.path.unlink()
        self.reject()

    def test_small_image(self):
        self.sw._apply_projection_policy.return_value=(self.rgb[:32,:32],self.alpha[:32,:32],{},np.eye(3))
        self.reject()

    def test_uniform_image(self):
        self.sw._apply_projection_policy.return_value=(np.zeros_like(self.rgb),self.alpha,{},np.eye(3))
        self.reject()

    def test_backend_unavailable(self):
        self.sw._load_image.side_effect=RuntimeError("CUDA unavailable")
        self.reject()

    def test_runtime_error(self):
        self.sw._load_image.side_effect=RuntimeError("decode failed")
        self.reject()

    def test_permission_error(self):
        self.sw._load_image.side_effect=PermissionError("denied")
        self.reject()

    def test_holes_selection(self):
        r=self.run_image(trace={"mode":"silhouette_with_holes"},commit={"mode":"preview"})
        self.assertTrue(r["success"],r)
        self.assertEqual(self.sw._extract_topology.call_args.args[1]["mode"],"largest_external_with_holes")

    def test_all_boundaries_selection(self):
        r=self.run_image(trace={"mode":"all_region_boundaries"},commit={"mode":"preview"})
        self.assertTrue(r["success"],r)
        self.assertEqual(self.sw._extract_topology.call_args.args[1]["mode"],"all_region_boundaries")

    def test_reference_artifact(self):
        self.debug["save_reference_raster"]=True
        r=self.run_image(commit={"mode":"preview"})
        self.assertTrue(r["success"],r)
        self.assertTrue((self.path.parent/"Trace.reference-mask.png").is_file())

    def test_reference_write_failure(self):
        self.debug["save_reference_raster"]=True
        with patch("cv2.imwrite",return_value=False):
            self.reject()

    def test_vector_artifact(self):
        self.debug["save_vector_json"]=True
        r=self.run_image(commit={"mode":"preview"})
        self.assertTrue(r["success"],r)
        self.assertTrue((self.path.parent/"Trace.vector.json").is_file())
