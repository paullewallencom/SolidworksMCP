"""Public zoom tool contracts for model bounds, camera padding and failed selections."""
import unittest
from unittest.mock import Mock

from solidworks_mcp.constants import SwErrors
from test_body_enumeration import EnumerationBody, EnumerationDoc
from test_v6 import FakeSolidAutomation


class ViewZoomTests(unittest.TestCase):
    def setUp(self):
        self.rail = EnumerationBody("Rail", bbox=(-0.25, -0.32, 0.347, -0.23, 0.32, 0.367))
        self.doc = EnumerationDoc([self.rail])
        self.doc.ViewZoomTo2 = Mock()
        self.doc.GraphicsRedraw2 = Mock()
        self.sw = FakeSolidAutomation(self.doc)

    def test_union_of_named_body_feature_and_explicit_box(self):
        feature = object()
        self.sw._find_feature = Mock(return_value=feature)
        self.sw._feature_bbox_m = Mock(return_value=((0.1, -0.1, 0.45), (0.2, 0.1, 0.52)))
        result = self.sw.zoom_to(bodies=["Rail"], feature="Roof",
                                 bbox={"min": [0, 0, 180], "max": [250, 10, 200]},
                                 margin=0.1, unit="mm")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["bbox"], {"min": [-250, -320, 180], "max": [250, 320, 520]})
        self.sw._feature_bbox_m.assert_called_once_with(feature)
        self.doc.ViewZoomTo2.assert_called_once()
        # Largest span is 640 mm. The camera gets 64 mm of padding on each side.
        for actual, expected in zip(self.doc.ViewZoomTo2.call_args.args,
                                    (-0.314, -0.384, 0.116, 0.314, 0.384, 0.584)):
            self.assertAlmostEqual(actual, expected)
        self.doc.GraphicsRedraw2.assert_called_once_with()

    def test_explicit_inch_bounds_with_zero_margin(self):
        box = {"min": [-1, 0, 0], "max": [1, 2, 3]}
        result = self.sw.zoom_to(bbox=box, unit="inch", margin=0)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["bbox"], box)
        self.assertEqual(result["data"]["unit"], "inch")
        for actual, expected in zip(self.doc.ViewZoomTo2.call_args.args,
                                    (-0.0254, 0, 0, 0.0254, 0.0508, 0.0762)):
            self.assertAlmostEqual(actual, expected)

    def test_missing_second_body_does_not_frame_partial_selection(self):
        result = self.sw.zoom_to(bodies=["Rail", "Missing"])
        self.assertEqual(result["error_code"], SwErrors.swSelectionError)
        self.assertIn("Missing", result["message"])
        self.doc.ViewZoomTo2.assert_not_called()

    def test_missing_feature_or_feature_without_bounds(self):
        for feature, message in ((None, "not found"), (object(), "no faces")):
            with self.subTest(message=message):
                self.sw._find_feature = Mock(return_value=feature)
                self.sw._feature_bbox_m = Mock(return_value=None)
                result = self.sw.zoom_to(feature="Roof")
                self.assertFalse(result["success"])
                self.assertIn(message, result["message"])
                self.doc.ViewZoomTo2.assert_not_called()

    def test_invalid_or_absent_bounds_do_not_move_camera(self):
        self.rail.bbox = None
        for args in ({}, {"bodies": ["Rail"]}, {"bbox": {"min": [0, 0], "max": [1, 1, 1]}}):
            with self.subTest(args=args):
                result = self.sw.zoom_to(**args)
                self.assertEqual(result["error_code"], SwErrors.swSelectionError)
                self.doc.ViewZoomTo2.assert_not_called()

    def test_camera_failure_is_reported(self):
        self.doc.ViewZoomTo2.side_effect = RuntimeError("viewport unavailable")
        with self.assertLogs("solidworks_mcp.automation.view", level="ERROR"):
            result = self.sw.zoom_to(bodies=["Rail"])
        self.assertFalse(result["success"])
        self.assertIn("viewport unavailable", result["message"])
        self.doc.GraphicsRedraw2.assert_not_called()
