import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from solidworks_mcp.automation.sketches import SketchOperations
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class SketchOperationTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.sm = SimpleNamespace(ActiveSketch=object())
        for name in ("CreateLine", "CreateCircle", "CreateCornerRectangle",
                     "CreateArc", "CreatePolygon", "CreateCenterLine"):
            setattr(self.sm, name, Mock(return_value=object()))
        self.doc.SketchManager = self.sm
        self.doc.Extension = SimpleNamespace(SelectByID2=Mock(return_value=True))
        self.doc.InsertSketch2 = Mock(side_effect=self.toggle)
        self.sw.resolve_plane_name = lambda doc, plane: "Front Plane" if plane == "Front" else None
        self.sw._auto_normal_to = Mock(return_value={"success": True, "data": {}})

    def toggle(self, rebuild):
        self.sm.ActiveSketch = object() if self.sm.ActiveSketch is None else None

    def test_create_plane_sketch_closes_previous(self):
        result = SketchOperations.create_sketch(self.sw)
        self.assertTrue(result["success"], result)
        self.assertEqual(self.doc.InsertSketch2.call_count, 2)
        self.assertEqual(self.doc.Extension.SelectByID2.call_args.args[:2], ("Front Plane", "PLANE"))

    def test_invalid_plane_and_rejected_selection(self):
        self.assertFalse(SketchOperations.create_sketch(self.sw, "Missing")["success"])
        self.doc.Extension.SelectByID2.return_value = False
        self.assertFalse(SketchOperations.create_sketch(self.sw)["success"])

    def test_plane_sketch_toggle_failure(self):
        self.doc.InsertSketch2.side_effect = None
        self.assertFalse(SketchOperations.create_sketch(self.sw)["success"])
        self.sm.ActiveSketch = None
        self.assertFalse(SketchOperations.create_sketch(self.sw)["success"])

    def test_face_sketch_requires_closed_previous_sketch(self):
        self.assertFalse(SketchOperations.create_sketch_on_face(self.sw)["success"])
        self.doc.InsertSketch2.assert_not_called()

    def test_face_coordinates_and_start_verification(self):
        self.sm.ActiveSketch = None
        result = SketchOperations.create_sketch_on_face(self.sw, 10, 20, 30, "mm")
        self.assertTrue(result["success"], result)
        args = self.doc.Extension.SelectByID2.call_args.args
        self.assertEqual(args[:2], ("", "FACE"))
        for actual, expected in zip(args[2:5], (.01, .02, .03)):
            self.assertAlmostEqual(actual, expected)
        self.sm.ActiveSketch = None
        self.doc.InsertSketch2.side_effect = None
        self.assertFalse(SketchOperations.create_sketch_on_face(self.sw)["success"])

    def test_face_selection_failure(self):
        self.sm.ActiveSketch = None
        self.doc.Extension.SelectByID2.return_value = False
        self.assertFalse(SketchOperations.create_sketch_on_face(self.sw)["success"])
        self.doc.InsertSketch2.assert_not_called()

    def test_exit_is_idempotent_and_verified(self):
        self.assertTrue(SketchOperations.exit_sketch(self.sw)["success"])
        self.assertIsNone(self.sm.ActiveSketch)
        self.assertTrue(SketchOperations.exit_sketch(self.sw)["success"])
        self.doc.InsertSketch2.assert_called_once_with(True)
        self.sm.ActiveSketch = object()
        self.doc.InsertSketch2.side_effect = None
        self.assertFalse(SketchOperations.exit_sketch(self.sw)["success"])

    def test_line_length_and_coordinates(self):
        result = SketchOperations.draw_line(self.sw, 0, 0, 30, 40, "mm")
        self.assertTrue(result["success"], result)
        self.assertAlmostEqual(result["data"]["length"], 50)
        self.sm.CreateLine.assert_called_once_with(0, 0, 0, .03, .04, 0)

    def test_circle_center_and_radius(self):
        result = SketchOperations.draw_circle(self.sw, 10, 20, 5, "mm")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["radius"], 5)
        for actual, expected in zip(self.sm.CreateCircle.call_args.args, (.01,.02,0,.015,.02,0)):
            self.assertAlmostEqual(actual, expected)

    def test_rectangle_dimensions(self):
        result = SketchOperations.draw_rectangle(self.sw, 30, 20, -10, -5, "mm")
        self.assertTrue(result["success"], result)
        self.assertEqual((result["data"]["width"], result["data"]["height"]), (40, 25))

    def test_arc_endpoints(self):
        result = SketchOperations.draw_arc_center(self.sw, 0, 0, 20, 0, 90, "mm")
        self.assertTrue(result["success"], result)
        for actual, expected in zip(self.sm.CreateArc.call_args.args, (0,0,0,.02,0,0,0,.02,0,1)):
            self.assertAlmostEqual(actual, expected)

    def test_polygon_and_centerline(self):
        self.assertTrue(SketchOperations.draw_polygon(self.sw, 0, 0, 20, 6, "mm")["success"])
        self.assertEqual(self.sm.CreatePolygon.call_args.args[-2:], (6, False))
        self.assertTrue(SketchOperations.draw_centerline(self.sw)["success"])
        self.sm.CreateCenterLine.assert_called_once()

    def test_degenerate_geometry_does_not_change_view(self):
        for method, kwargs in ((SketchOperations.draw_line, {"x2":0}),
                               (SketchOperations.draw_centerline, {"y2":-50}),
                               (SketchOperations.draw_rectangle, {"x2":-50}),
                               (SketchOperations.draw_circle, {"radius":0}),
                               (SketchOperations.draw_arc_center, {"radius":-1}),
                               (SketchOperations.draw_arc_center, {"end_angle":360}),
                               (SketchOperations.draw_polygon, {"sides":2})):
            with self.subTest(method=method.__name__, kwargs=kwargs):
                self.assertFalse(method(self.sw, **kwargs)["success"])
        self.sw._auto_normal_to.assert_not_called()

    def test_geometry_api_rejection(self):
        for method, api in ((SketchOperations.draw_line,"CreateLine"),
                            (SketchOperations.draw_circle,"CreateCircle"),
                            (SketchOperations.draw_rectangle,"CreateCornerRectangle"),
                            (SketchOperations.draw_arc_center,"CreateArc"),
                            (SketchOperations.draw_polygon,"CreatePolygon"),
                            (SketchOperations.draw_centerline,"CreateCenterLine")):
            with self.subTest(api=api):
                getattr(self.sm, api).return_value = None
                self.assertFalse(method(self.sw)["success"])

    def test_orientation_failure_before_and_after_mutation(self):
        self.sw._auto_normal_to.return_value = {"success":False}
        result = SketchOperations.draw_line(self.sw)
        self.assertFalse(result["data"]["geometry_created"])
        self.sm.CreateLine.assert_not_called()
        self.sw._auto_normal_to.side_effect = [{"success":True}, {"success":False}]
        result = SketchOperations.draw_line(self.sw)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["geometry_created"])
        self.sm.CreateLine.assert_called_once()
