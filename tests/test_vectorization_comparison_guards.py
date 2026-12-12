import unittest
import warnings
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

    def assert_rejected_transform_before_rasterization(self, **kwargs):
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            result = self.compare(**kwargs)
        self.assertFalse(result["success"], result)
        self.assertEqual(result["data"]["error"]["code"], "IMAGE_LOW_CONFIDENCE")
        self.sw._reference_mask.assert_not_called()
        self.sw._rasterize_sketch_geometry.assert_not_called()

    def test_nonfinite_explicit_matrix_never_reaches_linear_algebra(self):
        with patch("numpy.linalg.det") as determinant, patch("numpy.linalg.inv") as inverse:
            for position in ((0, 0), (0, 2), (2, 1), (2, 2)):
                for value in (float("nan"), float("inf"), -float("inf")):
                    with self.subTest(position=position, value=value):
                        matrix = np.eye(3)
                        matrix[position] = value
                        self.assert_rejected_transform_before_rasterization(
                            transform={"mode": "explicit", "matrix": matrix.tolist()})
            determinant.assert_not_called()
            inverse.assert_not_called()

    def test_nonfinite_saved_calibration_is_rejected(self):
        matrix = np.eye(3)
        matrix[1, 2] = float("inf")
        self.sw._runtime.calibrations["Sketch1"] = {"pixel_to_sketch": matrix.tolist()}
        self.assert_rejected_transform_before_rasterization(transform={})

    def test_invalid_transform_shape_or_numeric_conversion(self):
        for matrix in (np.eye(2).tolist(), np.eye(4).tolist(), [],
                       [[1, 2], [3]], [["not-a-number"]], [[10**400]]):
            with self.subTest(matrix=matrix):
                self.assert_rejected_transform_before_rasterization(
                    transform={"mode": "explicit", "matrix": matrix})

    def test_zero_metric_scale_is_rejected(self):
        matrix = np.diag([1., 0., 1.])
        self.assert_rejected_transform_before_rasterization(
            transform={"mode": "explicit", "matrix": matrix.tolist()})

    def test_singular_full_matrix_with_valid_metric_scale_is_rejected(self):
        matrix = np.diag([1., 1., 0.])
        self.assert_rejected_transform_before_rasterization(
            transform={"mode": "explicit", "matrix": matrix.tolist()})

    def test_finite_transform_with_overflowing_determinant_is_rejected(self):
        matrix = np.diag([1e300, 1e300, 1.])
        self.assert_rejected_transform_before_rasterization(
            transform={"mode": "explicit", "matrix": matrix.tolist()})

    def test_nonfinite_inverse_return_is_rejected(self):
        inverse = np.eye(3)
        inverse[0, 2] = float("nan")
        with patch("numpy.linalg.inv", return_value=inverse):
            self.assert_rejected_transform_before_rasterization()

    def test_valid_scaled_and_mirrored_transforms_preserve_metrics(self):
        for sy in (3., -3.):
            with self.subTest(sy=sy):
                matrix = np.array([[2., 0., 4.], [0., sy, 5.], [0., 0., 1.]])
                with warnings.catch_warnings():
                    warnings.simplefilter("error", RuntimeWarning)
                    result = self.compare(
                        transform={"mode": "explicit", "matrix": matrix.tolist()})
                self.assertTrue(result["success"], result)
                metrics = result["data"]["metrics"]
                self.assertAlmostEqual(metrics["area_reference_mm2"], 384.)
                self.assertAlmostEqual(metrics["area_candidate_mm2"], 384.)
                self.assertEqual(metrics["p95_mm"], 0.)
                np.testing.assert_allclose(
                    self.sw._rasterize_sketch_geometry.call_args.args[1],
                    np.linalg.inv(matrix))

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

    def assert_missing_boundary_metrics(self, metrics):
        for key in ("mean_mm", "p95_mm", "hausdorff_mm", "max_mm"):
            self.assertEqual(metrics[key], float("inf"), key)

    def test_empty_mask_metrics(self):
        blank = np.zeros_like(self.mask)
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            metrics = self.sw._mask_metrics(blank, blank, 1.)
        self.assertEqual(metrics["iou"], 0.)
        self.assert_missing_boundary_metrics(metrics)
        self.assertEqual(metrics["area_reference_mm2"], 0.)
        self.assertEqual(metrics["area_candidate_mm2"], 0.)

    def test_one_empty_mask_has_no_boundary_correspondence(self):
        blank = np.zeros_like(self.mask)
        for reference, candidate, areas in (
                (blank, self.mask, (0., 64.)),
                (self.mask, blank, (64., 0.))):
            with self.subTest(areas=areas), warnings.catch_warnings():
                warnings.simplefilter("error", RuntimeWarning)
                metrics = self.sw._mask_metrics(reference, candidate, 1.)
                self.assertEqual(metrics["iou"], 0.)
                self.assert_missing_boundary_metrics(metrics)
                self.assertEqual(
                    (metrics["area_reference_mm2"],
                     metrics["area_candidate_mm2"]), areas)

    def test_full_frame_has_no_detectable_boundary(self):
        full = np.full_like(self.mask, 255)
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            metrics = self.sw._mask_metrics(full, full, 1.)
        self.assertEqual(metrics["iou"], 1.)
        self.assert_missing_boundary_metrics(metrics)
        self.assertEqual(metrics["area_reference_mm2"], 400.)

    def test_identical_silhouette_preserves_geometry_metrics(self):
        metrics = self.sw._mask_metrics(self.mask, self.mask, 2.)
        self.assertEqual(metrics["iou"], 1.)
        for key in ("mean_mm", "p95_mm", "hausdorff_mm", "max_mm",
                    "area_delta_percent", "perimeter_delta_percent"):
            self.assertEqual(metrics[key], 0., key)
        for key in ("area_reference_mm2", "area_candidate_mm2"):
            self.assertEqual(metrics[key], 256., key)
        for key in ("perimeter_reference_mm", "perimeter_candidate_mm"):
            self.assertEqual(metrics[key], 56., key)

    def test_offset_silhouette_preserves_distance_interpolation(self):
        reference = np.zeros_like(self.mask)
        candidate = np.zeros_like(self.mask)
        reference[8, 8] = candidate[8, 9] = 255
        metrics = self.sw._mask_metrics(reference, candidate, 2.)
        # Each gradient is a 3x3 edge region. Three pixels in each
        # region are one pixel from the other; the remaining six coincide.
        self.assertAlmostEqual(metrics["mean_mm"], 2. / 3.)
        self.assertEqual(metrics["p95_mm"], 2.)
        self.assertEqual(metrics["hausdorff_mm"], 2.)
        self.assertEqual(metrics["max_mm"], 2.)
        self.assertEqual(metrics["area_reference_mm2"], 4.)
        self.assertEqual(metrics["area_candidate_mm2"], 4.)

    def test_blank_comparison_fails_with_defined_diagnostics(self):
        blank = np.zeros_like(self.mask)
        rgb, _, confidence, metadata = self.sw._reference_mask.return_value
        self.sw._reference_mask.return_value = (rgb, blank, confidence, metadata)
        _, entities, rasterization = self.sw._rasterize_sketch_geometry.return_value
        self.sw._rasterize_sketch_geometry.return_value = (blank, entities, rasterization)
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            result = self.compare()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["error"]["code"], "REFERENCE_MISMATCH")
        self.assert_missing_boundary_metrics(result["data"]["metrics"])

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
