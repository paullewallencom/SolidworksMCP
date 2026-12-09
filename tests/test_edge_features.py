"""Fillet, chamfer and shell contracts at the feature-manager boundary."""
import math
import unittest
from unittest.mock import Mock, patch

from solidworks_mcp.constants import SwErrors, SwSelectTypeCode
from test_v6 import FakeSolidAutomation, FakeSolidDoc, FakeSolidFeature


class EdgeFeatureTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.sw.ensure_features_not_frozen = Mock()
        self.fm = Mock(spec=["FeatureFillet3", "InsertFeatureChamfer"])
        self.feature = FakeSolidFeature("Edge1", faces=2)
        self.fm.FeatureFillet3.return_value = self.feature
        self.fm.InsertFeatureChamfer.return_value = self.feature
        self.doc.InsertFeatureShell = Mock()
        wrapper = patch("solidworks_mcp.automation.more_features.typed", return_value=self.fm)
        wrapper.start()
        self.addCleanup(wrapper.stop)
        self.ray = {"origin": [10, 20, 30], "direction": [0, 0, 2], "radius": 1}

    def test_fillet_options_and_radius(self):
        for tangent, keep, options in ((True, True, 195), (False, True, 194),
                                       (True, False, 67), (False, False, 66)):
            with self.subTest(tangent=tangent, keep=keep):
                result = self.sw.fillet_edges(radius=3, unit="mm", propagate_tangent=tangent,
                                              keep_features=keep)
                self.assertTrue(result["success"], result)
                args = self.fm.FeatureFillet3.call_args.args
                self.assertEqual(args[:2], (options, 0.003))
                self.assertEqual(result["data"]["face_count"], 2)

    def test_partial_selection_rejected_before_feature_creation(self):
        for method, keyword in ((self.sw.fillet_edges, "edge_rays"),
                                (self.sw.chamfer_edges, "edge_rays"),
                                (self.sw.shell, "face_rays")):
            with self.subTest(method=method.__name__), patch(
                    "solidworks_mcp.automation.more_features.select_by_ray", side_effect=[True, False]):
                result = method(**{keyword: [self.ray, self.ray]})
                self.assertEqual(result["error_code"], SwErrors.swSelectionError)
                self.assertEqual(result["data"], {"selected": 1, "requested": 2, "missed_indices": [1]})
        self.fm.FeatureFillet3.assert_not_called()
        self.fm.InsertFeatureChamfer.assert_not_called()
        self.doc.InsertFeatureShell.assert_not_called()

    def test_partial_fillet_appends_only_after_first_hit(self):
        with patch("solidworks_mcp.automation.more_features.select_by_ray",
                   side_effect=[False, True, True]) as select:
            result = self.sw.fillet_edges(edge_rays=[self.ray] * 3, unit="mm",
                                          require_all_selections=False)
        self.assertTrue(result["success"], result)
        self.assertEqual([c.kwargs["append"] for c in select.call_args_list], [False, False, True])
        args, kwargs = select.call_args
        self.assertEqual(args, (self.doc, (0.01, 0.02, 0.03), (0.0, 0.0, 1.0)))
        self.assertEqual(kwargs["radius_m"], 0.001)
        self.assertEqual(kwargs["sel_type"], int(SwSelectTypeCode.swSelEDGES))

    def test_all_rays_missed_even_when_partial_selection_allowed(self):
        with patch("solidworks_mcp.automation.more_features.select_by_ray", return_value=False):
            for method, key in ((self.sw.fillet_edges, "edge_rays"),
                                (self.sw.chamfer_edges, "edge_rays"),
                                (self.sw.shell, "face_rays")):
                with self.subTest(method=method.__name__):
                    result = method(**{key: [self.ray]}, require_all_selections=False)
                    self.assertEqual(result["error_code"], SwErrors.swSelectionError)
        self.fm.FeatureFillet3.assert_not_called()
        self.fm.InsertFeatureChamfer.assert_not_called()
        self.doc.InsertFeatureShell.assert_not_called()

    def test_chamfer_geometry_modes(self):
        for mode, second, expected in (
            ("angle_distance", None, (1, 0.002, math.pi / 6, 0)),
            ("equal_distance", None, (2, 0.002, 0, 0.002)),
            ("distance_distance", 3, (2, 0.002, 0, 0.003)),
        ):
            with self.subTest(mode=mode):
                result = self.sw.chamfer_edges(distance=2, angle=30, unit="mm", chamfer_type=mode,
                                               distance2=second, flip_direction=True,
                                               propagate_tangent=True, keep_features=True)
                self.assertTrue(result["success"], result)
                self.assertEqual(self.fm.InsertFeatureChamfer.call_args.args[:5], (6, *expected))

    def test_invalid_chamfer_parameters_do_not_create_feature(self):
        for mode, second in (("unknown", None), ("distance_distance", None), ("equal_distance", 2)):
            with self.subTest(mode=mode):
                result = self.sw.chamfer_edges(chamfer_type=mode, distance2=second)
                self.assertEqual(result["error_code"], SwErrors.swInvalidInput)
        self.fm.InsertFeatureChamfer.assert_not_called()

    def test_shell_uses_newest_shell_feature_and_face_selection(self):
        self.feature.GetTypeName2 = lambda: "Shell"
        self.doc.FeatureByPositionReverse = lambda index: self.feature if index == 0 else None
        with patch("solidworks_mcp.automation.more_features.select_by_ray", return_value=True) as select:
            result = self.sw.shell(thickness=2.5, face_rays=[self.ray], outward=True, unit="mm")
        self.assertTrue(result["success"], result)
        self.assertEqual(select.call_args.kwargs["sel_type"], int(SwSelectTypeCode.swSelFACES))
        self.assertEqual(result["data"]["faces_removed"], 1)
        self.doc.InsertFeatureShell.assert_called_once_with(0.0025, True)

    def test_shell_rejects_stale_feature_after_insert(self):
        self.feature.GetTypeName2 = lambda: "Boss"
        self.doc.FeatureByPositionReverse = lambda index: self.feature
        with patch("solidworks_mcp.automation.more_features.detect_modal_dialog", return_value={}):
            result = self.sw.shell()
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], SwErrors.swFeatureError)

    def test_fillet_without_geometry_is_deleted(self):
        self.fm.FeatureFillet3.return_value = FakeSolidFeature("EmptyFillet", faces=0)
        result = self.sw.fillet_edges()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["feature_name"], "EmptyFillet")
        self.assertTrue(result["data"]["dead_feature_deleted"])
        self.assertEqual(self.sw.deleted_features, ["EmptyFillet"])
