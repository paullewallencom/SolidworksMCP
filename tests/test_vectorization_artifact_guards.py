import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from PIL import Image
from solidworks_mcp.automation.vectorization import ImageSketchOperations
from solidworks_mcp.automation.parametric import ParametricSketchOperations
from solidworks_mcp.automation.base import SolidWorksAutomation


class Harness(ImageSketchOperations, ParametricSketchOperations, SolidWorksAutomation):
    pass


class VectorizationArtifactGuards(unittest.TestCase):
    def setUp(self):
        self.sw=Harness()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=str(Path(tmp.name)/"input.png")
        self.mask=np.zeros((100,100),dtype=np.uint8)
        self.mask[20:80,20:80]=255
        Image.fromarray(self.mask).convert("RGB").save(self.path)
        self.line={"type":"line","start":[0,0],"end":[1,0],"fit_error_mm":0.}

    def analyze(self, quality=None, entities=None, debug=None, **kwargs):
        quality=dict(quality or {"backend":"sam2_vitmatte","pass":True,
            "alpha":self.mask.astype(float)/255,"trimap":self.mask.copy()})
        result=SimpleNamespace(mask=self.mask,topology_field=self.mask,
            topology_level=.5,confidence=1.,diagnostics=[],quality=quality)
        options={"trace":{"backend":"deep","mode":"all_region_boundaries"},
            "contour_selection":{"roi_px":[0,0,100,100],"min_area_px":10},
            "calibration":{"mode":"mm_per_pixel","value":.1},
            "commit":{"mode":"analyze_only"},
            "debug":debug or {}}
        options.update(kwargs)
        with patch("solidworks_mcp.automation.deep_vectorization.vectorize_region",return_value=result) as segment, patch.object(self.sw,"_fit_loop_hybrid",return_value=(entities if entities is not None else [self.line],0.)):
            response=self.sw.image_to_sketch(self.path,"Sketch1",**options)
        return response,segment

    def test_alpha_write_failure(self):
        with patch("cv2.imwrite",return_value=False):
            result,_=self.analyze()
        self.assertFalse(result["success"])
        self.assertIn("alpha artifact",result["message"])

    def test_trimap_write_failure(self):
        with patch("cv2.imwrite",side_effect=[True,False]):
            result,_=self.analyze()
        self.assertFalse(result["success"])
        self.assertIn("trimap artifact",result["message"])

    def test_segmentation_artifacts_disabled(self):
        result,segment=self.analyze(debug={"save_segmentation_artifacts":False,"save_overlay":False,"save_boundary_map":False,"save_reference_raster":False,"save_vector_json":False})
        self.assertTrue(segment.called)
        trace=segment.call_args.kwargs["trace"]
        self.assertEqual(trace["roi_px"],[0,0,100,100])
        self.assertEqual(trace["min_area_px"],10)
        self.assertFalse(Path(self.path).with_name("Sketch1.alpha.png").exists())

    def test_entity_budget_exceeded(self):
        result,_=self.analyze(entities=[self.line]*100,approximation={"max_entities":1})
        self.assertFalse(result["success"])
        self.assertIn("limit=",result["message"])

    def test_reference_raster_write_failure(self):
        with patch("cv2.imwrite",return_value=False):
            result,_=self.analyze(quality={"backend":"deep","pass":True},debug={"save_overlay":False,"save_boundary_map":False})
        self.assertFalse(result["success"])
        self.assertIn("reference raster",result["message"])

    def test_regularized_refinement_continues(self):
        points=np.column_stack([np.arange(30.),np.sin(np.arange(30.))])
        result=self.sw._regularized_spline(points,1e-12,max_fit_points=12,target_segment_length=100.)
        self.assertGreater(len(result),4)
        self.assertEqual(result[0],points[0].tolist())
        self.assertEqual(result[-1],points[-1].tolist())
