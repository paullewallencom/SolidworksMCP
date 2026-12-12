import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from test_v6 import FakeAutomation
from solidworks_mcp.automation.high_level import HighLevelOperations as Ops


class BodyTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.record = {"name": "Body", "face_count": 6,
                       "bbox": {"min": [0,0,0], "max": [1,2,3]}}
        self.sw.list_bodies = Mock(return_value={"success": True, "data": {"bodies": [self.record]}})
        self.sw.body_volume = Mock(return_value={"success": True, "data": {"bodies": [{"volume_exact": 6}]}})
        self.sw.rename_body = Mock(return_value={"success": True})

    def test_verify_success(self):
        self.assertTrue(self.sw.verify_named_body("Body", unit="mm")["success"])
        self.sw.body_volume.assert_called_once_with("Body", unit="mm")

    def test_listing_failure(self):
        failure = {"success": False}
        self.sw.list_bodies.return_value = failure
        self.assertIs(self.sw.verify_named_body("Body"), failure)
        self.assertIs(self.sw.rename_new_body([], "New"), failure)

    def test_missing_body(self):
        self.assertFalse(self.sw.verify_named_body("Other")["success"])
        self.sw.body_volume.assert_not_called()

    def test_no_faces(self):
        self.record["face_count"] = 0
        self.assertFalse(self.sw.verify_named_body("Body")["success"])

    def test_missing_bbox(self):
        self.record.pop("bbox")
        self.assertFalse(self.sw.verify_named_body("Body")["success"])

    def test_invalid_bounds(self):
        for bounds in ({"min": [0,0], "max": [1,2,3,4]},
                       {"min": [0,0,0], "max": [1,2,float("nan")]},
                       {"min": [2,0,0], "max": [1,2,3]}):
            with self.subTest(bounds=bounds):
                self.record["bbox"] = bounds
                self.assertFalse(self.sw.verify_named_body("Body")["success"])
        self.sw.body_volume.assert_not_called()

    def test_invalid_volume(self):
        for volume in (None, 0, -1, float("inf"), float("nan"), 1e-13):
            with self.subTest(volume=volume):
                self.sw.body_volume.return_value = {"success": True, "data": {"bodies": [{"volume_exact": volume}]}}
                self.assertFalse(self.sw.verify_named_body("Body")["success"])

    def test_mass_failure(self):
        self.sw.body_volume.return_value = {"success": False}
        self.assertFalse(self.sw.verify_named_body("Body")["success"])

    def test_volume_fallback(self):
        self.sw.body_volume.return_value = {"success": True, "data": {"bodies": [{"volume": 6}]}}
        self.assertTrue(self.sw.verify_named_body("Body")["success"])

    def test_rename_success(self):
        self.assertTrue(self.sw.rename_new_body([], "New")["success"])
        self.sw.rename_body.assert_called_once_with("Body", "New")

    def test_rename_no_new_body(self):
        self.assertFalse(self.sw.rename_new_body(["Body"], "New")["success"])
        self.sw.rename_body.assert_not_called()

    def test_rename_multiple_new_bodies(self):
        self.sw.list_bodies.return_value["data"]["bodies"].append({"name": "Other"})
        self.assertFalse(self.sw.rename_new_body([], "New")["success"])
        self.sw.rename_body.assert_not_called()

    def test_rename_failure(self):
        failure = {"success": False}
        self.sw.rename_body.return_value = failure
        self.assertIs(self.sw.rename_new_body([], "New"), failure)


class SweepTests(unittest.TestCase):
    def test_path_source_failure(self):
        sw = FakeAutomation()
        failure = {"success": False}
        sw._path_quality = Mock(return_value=(failure, None))
        self.assertIs(sw.validate_sweep_path("Path"), failure)

    def test_path_quality_failure(self):
        sw = FakeAutomation()
        sw._path_quality = Mock(return_value=({}, {"pass": False}))
        self.assertFalse(sw.validate_sweep_path("Path")["success"])

    def test_path_quality_success(self):
        sw = FakeAutomation()
        sw._path_quality = Mock(return_value=({}, {"pass": True}))
        self.assertTrue(sw.validate_sweep_path("Path", 3, "mm", True)["success"])
        sw._path_quality.assert_called_once_with("Path", 3, "mm", True)

    def test_no_segments(self):
        self.assertEqual(Ops._select_sweep_path_segments(None, SimpleNamespace()), 0)

    def test_segment_selection(self):
        selected = Mock(return_value=True)
        failed = Mock(side_effect=RuntimeError("COM failure"))
        construction = Mock()
        segments = [SimpleNamespace(ConstructionGeometry=True, Select4=construction),
                    SimpleNamespace(ConstructionGeometry=False, Select4=selected),
                    SimpleNamespace(ConstructionGeometry=False, Select4=failed),
                    SimpleNamespace(ConstructionGeometry=False, Select4=selected)]
        feature = SimpleNamespace(GetSpecificFeature2=lambda: SimpleNamespace(GetSketchSegments=lambda: segments))
        marker = object()
        with patch("solidworks_mcp.automation.high_level.create_select_data", return_value=marker):
            self.assertEqual(Ops._select_sweep_path_segments(None, feature), 2)
        construction.assert_not_called()
        self.assertEqual(selected.call_args_list[0].args, (False, marker))
        self.assertEqual(selected.call_args_list[1].args, (True, marker))


class MeshTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "mesh.stl"
        self.triangle = ((0,0,1), (0,0,0), (1,0,0), (0,1,0))

    def test_round_trip(self):
        for binary in (True, False):
            Ops()._write_stl(str(self.path), [self.triangle], binary, "test")
            np.testing.assert_allclose(Ops._load_stl_triangles(str(self.path)), [self.triangle[1:]])

    def test_triangle_budget(self):
        for binary in (True, False):
            Ops()._write_stl(str(self.path), [self.triangle], binary, "test")
            with self.assertRaisesRegex(ValueError, "exceeds"):
                Ops._load_stl_triangles(str(self.path), max_triangles=0)

    def test_short_file(self):
        self.path.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "too small"):
            Ops._load_stl_triangles(str(self.path))

    def test_empty_file(self):
        self.path.write_bytes(b" " * 100)
        with self.assertRaisesRegex(ValueError, "no triangles"):
            Ops._load_stl_triangles(str(self.path))

    def test_incomplete_ascii(self):
        self.path.write_bytes(b"vertex 0 0 0\n" + b" " * 100)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            Ops._load_stl_triangles(str(self.path))

    def test_nonfinite(self):
        triangle = ((0,0,1), (float("nan"),0,0), (1,0,0), (0,1,0))
        Ops()._write_stl(str(self.path), [triangle], True, "test")
        with self.assertRaisesRegex(ValueError, "invalid triangle"):
            Ops._load_stl_triangles(str(self.path))
