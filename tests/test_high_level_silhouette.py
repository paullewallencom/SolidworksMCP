import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np
from test_v6 import FakeAutomation
import test_high_level_bundle as bundle
from solidworks_mcp.automation.high_level import HighLevelOperations as Ops


class SilhouetteTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shot = self.root / "shot.png"
        self.shot.touch()
        self.mask = np.zeros((32, 32), dtype=np.uint8)
        self.mask[5:20, 5:20] = 255
        self.sw._reference_mask = Mock(return_value=(np.zeros((32,32,3), dtype=np.uint8), self.mask, 1.0, {}))
        self.sw._mask_metrics = Mock(return_value={"iou": 1.0, "hausdorff_mm": 0.0})
        self.sw._mask_deviation_zones = Mock(return_value=[])
        self.sw._save_overlay = Mock()
        self.sw.take_screenshot = Mock(return_value={"success": True, "data": {}})
        self.sw._load_projected_mesh = Mock(return_value=(
            np.array([[[5.,5.],[19.,5.],[5.,19.]]]),
            {"projected_bbox_model_mm": {"min": [5,5], "max": [19,19]}}))

    def compare(self, **kwargs):
        args = dict(reference_image="reference.png", screenshot_path=str(self.shot),
                    capture_screenshot=False,
                    transform={"candidate_to_reference": np.eye(3).tolist(), "mm_per_pixel": 1})
        args.update(kwargs)
        return self.sw.compare_body_silhouette_to_image(**args)

    def test_invalid_source(self):
        self.assertFalse(self.compare(candidate_source="unknown")["success"])

    def test_missing_screenshot(self):
        self.shot.unlink()
        self.assertFalse(self.compare()["success"])

    def test_capture_failure(self):
        self.sw.take_screenshot.return_value = {"success": False}
        self.assertFalse(self.compare(capture_screenshot=True)["success"])

    def test_unreadable_capture(self):
        self.sw.take_screenshot.return_value = {"success": True, "data": {"frame_unreadable": True}}
        self.assertFalse(self.compare(capture_screenshot=True)["success"])

    def test_missing_transform(self):
        self.assertFalse(self.compare(transform={})["success"])

    def test_invalid_matrix(self):
        for matrix in ([[1]], [[0]*3]*3, [["bad"]], [[1,2],[3]],
                       [[1,0,0],[0,1,0],[0,0,float("nan")]]):
            with self.subTest(matrix=matrix):
                self.assertFalse(self.compare(transform={"candidate_to_reference": matrix, "mm_per_pixel": 1})["success"])

    def test_missing_calibration(self):
        self.assertFalse(self.compare(transform={"candidate_to_reference": np.eye(3).tolist()})["success"])

    def test_invalid_calibration(self):
        for value in (0, -1, float("nan"), "bad", None):
            with self.subTest(value=value):
                self.assertFalse(self.compare(transform={"candidate_to_reference": np.eye(3).tolist(), "mm_per_pixel": value})["success"])

    def test_screenshot_success(self):
        self.assertTrue(self.compare()["success"])

    def test_screenshot_bbox_fit(self):
        self.assertTrue(self.compare(transform={"allow_bbox_fit": True, "mm_per_pixel": 1})["success"])

    def test_native_bbox_fit(self):
        self.assertTrue(self.compare(candidate_source="native_mesh",
            transform={"allow_bbox_fit": True, "mm_per_pixel": 1})["success"])

    def test_native_success(self):
        self.assertTrue(self.compare(candidate_source="native_mesh")["success"])

    def test_native_load_failure(self):
        self.sw._load_projected_mesh.side_effect = ValueError("bad mesh")
        self.assertFalse(self.compare(candidate_source="native_mesh")["success"])

    def test_native_nonaffine(self):
        self.assertFalse(self.compare(candidate_source="native_mesh",
            transform={"candidate_to_reference": [[1,0,0],[0,1,0],[.1,0,1]], "mm_per_pixel": 1})["success"])

    def test_native_scale_mismatch(self):
        self.assertFalse(self.compare(candidate_source="native_mesh",
            transform={"candidate_to_reference": np.eye(3).tolist(), "mm_per_pixel": 2})["success"])

    def test_invalid_scale_tolerance(self):
        for value in (-1, float("nan"), float("inf")):
            self.assertFalse(self.compare(candidate_source="native_mesh",
                transform={"candidate_to_reference": np.eye(3).tolist(), "mm_per_pixel": 1,
                           "max_scale_relative_error": value})["success"])

    def test_native_projection_failure(self):
        self.sw._rasterize_projected_mesh = Mock(side_effect=ValueError("outside"))
        self.assertFalse(self.compare(candidate_source="native_mesh")["success"])

    def test_invalid_profile(self):
        self.assertFalse(self.compare(tolerance={"profile": "unknown"})["success"])

    def test_invalid_thresholds(self):
        for tolerance in ({"min_iou": -1}, {"min_iou": 2}, {"max_hausdorff_mm": -1},
                          {"min_segmentation_confidence": 2}, {"min_iou": float("nan")}):
            self.assertFalse(self.compare(tolerance=tolerance)["success"])

    def test_mismatch(self):
        self.sw._mask_metrics.return_value = {"iou": .1, "hausdorff_mm": 10}
        self.assertFalse(self.compare()["success"])

    def test_artifacts(self):
        report = self.root / "report.json"
        overlay = self.root / "overlay.png"
        self.assertTrue(self.compare(outputs={"report": str(report), "overlay": str(overlay)})["success"])
        self.assertTrue(report.is_file())
        self.sw._save_overlay.assert_called_once()

    def test_raster_union(self):
        triangle = np.array([[[1.,1.],[8.,1.],[1.,8.]]])
        first, _ = Ops._rasterize_projected_mesh(triangle, np.eye(3), (16,16))
        second, _ = Ops._rasterize_projected_mesh(np.concatenate([triangle,triangle]), np.eye(3), (16,16))
        np.testing.assert_array_equal(first, second)

    def test_raster_infinity(self):
        with self.assertRaisesRegex(ValueError, "infinity"):
            Ops._rasterize_projected_mesh(np.zeros((1,3,2)), np.zeros((3,3)), (16,16))

    def test_raster_outside(self):
        with self.assertRaisesRegex(ValueError, "empty"):
            Ops._rasterize_projected_mesh(np.array([[[50.,50.],[60.,50.],[50.,60.]]]), np.eye(3), (16,16))


class ManifestTests(unittest.TestCase):
    def test_source_collision(self):
        fixture = bundle.BundleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.source = fixture.root / "manifest.json"
        fixture.source.write_bytes(b"original")
        fixture.sw._get_doc_path.return_value = str(fixture.source)
        self.assertFalse(fixture.run_bundle(overwrite=True)["success"])
        self.assertFalse(fixture.part.exists())

    def test_target_collision(self):
        fixture = bundle.BundleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.assertFalse(fixture.run_bundle(step_path=str(fixture.root / "manifest.json"), overwrite=True)["success"])
        self.assertFalse(fixture.part.exists())

    def test_existing_manifest_preserved(self):
        fixture = bundle.BundleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manifest = fixture.root / "manifest.json"
        manifest.write_bytes(b"old")
        self.assertTrue(fixture.run_bundle()["success"])
        self.assertEqual(manifest.read_bytes(), b"old")
        self.assertEqual(len(list(fixture.root.glob("manifest-*.json"))), 1)
