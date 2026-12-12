import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np
from solidworks_mcp.automation.vectorization import ImageSketchOperations
from solidworks_mcp.automation.parametric import ParametricSketchOperations
from solidworks_mcp.automation.base import SolidWorksAutomation


class ComparisonHarness(ImageSketchOperations, ParametricSketchOperations, SolidWorksAutomation):
    pass


class VectorizationComparisonGuards(unittest.TestCase):
    def setUp(self):
        self.sw=ComparisonHarness()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"reference.png"
        from PIL import Image
        Image.new("RGB",(20,20)).save(self.path)
        self.mask=np.zeros((20,20),dtype=np.uint8)
        self.mask[4:12,4:12]=255
        self.sw._reference_mask=Mock(return_value=(np.zeros((20,20,3),dtype=np.uint8),self.mask,1.,[]))
        self.sw._rasterize_sketch_geometry=Mock(return_value=(self.mask,[{"entity_id":"a","pixels":[[4,4],[11,4]]}],{"disconnected_closed_contours":[]}))
        self.sw._runtime=SimpleNamespace(calibrations={},increment=Mock())

    def compare(self, **kwargs):
        options={"sketch_name":"Sketch1","reference_image":str(self.path),"transform":{"mode":"explicit","matrix":np.eye(3).tolist()},"geometry_payload":{"entities":[]}}
        options.update(kwargs)
        return self.sw.compare_sketch_to_reference(**options)

    def test_missing_reference(self):
        self.assertFalse(self.compare(reference_image=str(self.path)+".missing")["success"])

    def test_export_failure(self):
        result={"success":False,"message":"export failed"}
        with patch.object(self.sw,"_load_geometry_payload",return_value=(result,None)):
            self.assertIs(self.compare(geometry_payload=None),result)

    def test_invalid_geometry(self):
        for geometry in ([],{},{"entities":None}):
            with self.subTest(geometry=geometry):
                self.assertFalse(self.compare(geometry_payload=geometry)["success"])

    def test_missing_calibration(self):
        self.assertFalse(self.compare(transform={})["success"])

    def test_saved_calibration(self):
        self.sw._runtime.calibrations["Sketch1"]={"pixel_to_sketch":np.eye(3).tolist()}
        result=self.compare(transform={})
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["transform"]["source"],"saved_calibration")

    def test_empty_samples(self):
        self.sw._rasterize_sketch_geometry.return_value=(self.mask,[],{})
        self.assertFalse(self.compare()["success"])

    def test_invalid_metric_scale(self):
        matrix=np.eye(3)
        matrix[0,0]=float("nan")
        self.assertFalse(self.compare(transform={"mode":"explicit","matrix":matrix.tolist()})["success"])

    def test_unknown_profile(self):
        self.assertFalse(self.compare(tolerance={"profile":"unknown"})["success"])

    def test_line_comparison(self):
        result=self.compare(image_mode="lineart")
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["metrics"]["balanced_support"],1.)

    def test_disconnected_contour(self):
        self.sw._rasterize_sketch_geometry.return_value=(self.mask,[{"entity_id":"a","pixels":[[4,4],[11,4]]}],{"disconnected_closed_contours":["a"]})
        result=self.compare()
        self.assertFalse(result["success"])
        self.assertIn("error",result["data"])

    def test_low_segmentation_confidence(self):
        self.sw._reference_mask.return_value=(np.zeros((20,20,3),dtype=np.uint8),self.mask,.1,[])
        self.assertFalse(self.compare()["success"])

    def test_report_and_overlay(self):
        import json
        import xml.etree.ElementTree as ET
        outputs={key:str(Path(self.tmp.name)/name) for key,name in [("png_preview","preview.png"),("svg_overlay","overlay.svg"),("report","report.json")]}
        result=self.compare(outputs=outputs)
        self.assertTrue(result["success"],result)
        self.assertTrue(Path(outputs["png_preview"]).is_file())
        ET.parse(outputs["svg_overlay"])
        self.assertTrue(json.loads(Path(outputs["report"]).read_text(encoding="utf-8"))["pass"])

    def test_alias_image_path(self):
        with patch.object(self.sw,"compare_sketch_to_reference",return_value={"success":True}) as compare:
            self.sw.compare_sketch_to_image(image_path="x",sketch_name="s")
            compare.assert_called_once_with(reference_image="x",sketch_name="s")

    def test_alias_reference_preferred(self):
        with patch.object(self.sw,"compare_sketch_to_reference") as compare:
            self.sw.compare_sketch_to_image(reference_image="x")
            compare.assert_called_once_with(reference_image="x")

    def test_empty_mask_metrics(self):
        blank=np.zeros_like(self.mask)
        metrics=self.sw._mask_metrics(blank,blank,1.)
        self.assertEqual(metrics["iou"],0.)
        self.assertTrue(np.isinf(metrics["max_mm"]))

    def test_attribution_empty_samples(self):
        errors,zones,report=self.sw._deviation_attribution(self.mask,[{"entity_id":"a","pixels":[]}],1.)
        self.assertEqual((errors,zones),([],[]))
        self.assertEqual(report["candidate_samples"],0)

    def test_attribution_empty_reference(self):
        errors,zones,report=self.sw._deviation_attribution(np.zeros_like(self.mask),[{"entity_id":"a","pixels":[[1,1]]}],1.)
        self.assertEqual((errors,zones),([],[]))
        self.assertEqual(report["reference_edge_pixels"],0)

    def test_attribution_exact_edges(self):
        import cv2
        edge=cv2.morphologyEx((self.mask>0).astype(np.uint8),cv2.MORPH_GRADIENT,np.ones((3,3),np.uint8))
        points=np.column_stack(np.nonzero(edge))[:,::-1].tolist()
        errors,zones,_=self.sw._deviation_attribution(self.mask,[{"entity_id":"a","pixels":points}],1.)
        self.assertEqual(errors[0]["max_mm"],0.)
        self.assertEqual(zones,[])

    def test_svg_skips_short_entities(self):
        import xml.etree.ElementTree as ET
        path=Path(self.tmp.name)/"short.svg"
        self.sw._save_sketch_vector_overlay(str(self.path),(20,20),[{"entity_id":"a","pixels":[[1,1]]}],[],str(path))
        root=ET.parse(path).getroot()
        self.assertEqual(root.findall(".//{http://www.w3.org/2000/svg}path"),[])
