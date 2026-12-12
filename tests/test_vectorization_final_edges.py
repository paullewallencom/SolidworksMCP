import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
import numpy as np
from PIL import Image
from solidworks_mcp.automation.vectorization import ImageSketchOperations
from solidworks_mcp.automation.parametric import ParametricSketchOperations
from solidworks_mcp.automation.base import SolidWorksAutomation


class Harness(ImageSketchOperations, ParametricSketchOperations, SolidWorksAutomation):
    pass


class VectorizationFinalEdges(unittest.TestCase):
    def setUp(self):
        self.sw=Harness()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name)/"input.png")
        rgb=np.zeros((100,100,3),dtype=np.uint8)
        rgb[20:80,20:80]=255
        Image.fromarray(rgb).save(self.path)

    def test_dependency_failure_propagated(self):
        failure={"success":False,"message":"missing dependency"}
        with patch.object(self.sw,"_image_dependencies",return_value=failure):
            self.assertIs(self.sw.image_to_sketch(self.path,"Sketch1"),failure)

    def test_unknown_backend(self):
        result=self.sw.image_to_sketch(self.path,"Sketch1",trace={"backend":"unknown"},commit={"mode":"analyze_only"})
        self.assertFalse(result["success"])

    def test_rectified_image_write_failure(self):
        rgb=np.zeros((100,100,3),dtype=np.uint8)
        alpha=np.full((100,100),255,dtype=np.uint8)
        with patch.object(self.sw,"_apply_projection_policy",return_value=(rgb,alpha,{"mode":"homography"},np.eye(3))),patch("cv2.imwrite",return_value=False):
            result=self.sw.image_to_sketch(self.path,"Sketch1",commit={"mode":"analyze_only"})
        self.assertFalse(result["success"])

    def test_nested_topology_and_unrelated_root(self):
        mask=np.zeros((100,100),dtype=np.uint8)
        mask[5:70,5:70]=255
        mask[15:60,15:60]=0
        mask[25:50,25:50]=255
        mask[80:90,80:90]=255
        loops=self.sw._extract_topology(mask,{"mode":"largest_external_with_holes"},1)
        self.assertEqual([loop["depth"] for loop in loops],[0,1,2])
        for loop in loops:
            self.assertEqual(self.sw._signed_area(loop["points"])>0,loop["role"]=="outer")

    def test_positive_arc_sampling(self):
        points=self.sw._sample_fitted_entity({"type":"arc","center":[0,0],"start":[1,0],"end":[0,1],"direction":1})
        np.testing.assert_allclose(points[-1],[0,1],atol=1e-10)
        self.assertTrue(np.all(points[:,1]>=-1e-10))

    def test_committed_two_points_not_filled(self):
        actual={"id":"a","type":"line","evaluation_points":[[1,1],[5,1]]}
        source={"id":"a","type":"line","start":[1,1],"end":[5,1]}
        mask,report=self.sw._rasterize_committed_geometry({"entities":[actual]},[{"entities":[source],"role":"outer"}],np.eye(3),(20,20),False)
        self.assertEqual(mask.sum(),0)
        self.assertEqual(report["sampled_entities"],1)

    def test_geometry_contour_inference(self):
        with patch.object(self.sw,"_sample_geometry_entities",return_value=[]),patch.object(self.sw,"_contours_from_entities",return_value=[]) as infer:
            mask,_,_=self.sw._rasterize_sketch_geometry({"entities":[]},np.eye(3),(20,20),.1)
        infer.assert_called_once_with([])
        self.assertEqual(mask.sum(),0)

    def test_deviation_zone_suppression(self):
        mask=np.zeros((20,20),dtype=np.uint8)
        mask[4:12,4:12]=255
        errors,zones,report=self.sw._deviation_attribution(mask,[{"entity_id":"a","pixels":[[0,0],[0,1],[1,0]]}],1.,max_zones=100)
        self.assertTrue(errors)
        self.assertGreater(len(zones),0)
        for i,a in enumerate(zones):
            for b in zones[i+1:]:
                self.assertGreaterEqual(np.linalg.norm(np.array(a["pixel"])-b["pixel"]),4.)

    def test_regularized_closed_acceptance(self):
        angles=np.linspace(0,2*np.pi,20)
        points=np.column_stack([np.cos(angles),np.sin(angles)])
        result=self.sw._regularized_spline(points,10.,closed=True)
        self.assertEqual(result[0],result[-1])

    def test_regularized_open_acceptance(self):
        points=np.column_stack([np.arange(20.),np.zeros(20)])
        result=self.sw._regularized_spline(points,10.,closed=False)
        self.assertEqual(result[0],[0.,0.])
        self.assertEqual(result[-1],[19.,0.])
