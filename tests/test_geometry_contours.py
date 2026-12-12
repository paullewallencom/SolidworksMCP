import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeAutomation
from solidworks_mcp.automation import geometry_probe as gp


class ContourTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.sketch = NS(Name="Sketch1", GetSketchContours=lambda: [NS(IsClosed=True)],
                         ModelToSketchTransform=NS(ArrayData=[1,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0]))
        self.manager = NS(ActiveSketch=self.sketch, AddToDB=False,
                          CreateLine=Mock(return_value=object()),
                          CreateArc=Mock(return_value=object()),
                          CreateCenterLine=Mock(return_value=object()))
        self.manager.InsertSketch = Mock(side_effect=lambda _: setattr(self.manager, "ActiveSketch", self.sketch))
        self.doc = NS(SketchManager=self.manager, ClearSelection2=Mock(), GraphicsRedraw2=Mock())
        self.sw.doc = self.doc
        self.sw._auto_normal_to = Mock(return_value={"success": True, "data": {}})
        self.sw.resolve_plane_name = Mock(return_value="Front Plane")
        self.segments = [
            dict(start=[0,0,0], end=[10,0,0]),
            dict(start=[10,0,0], end=[10,10,0]),
            dict(start=[10,10,0], end=[0,0,0])]
    
    def run_contour(self, **kwargs):
        kwargs.setdefault("segments", self.segments)
        kwargs.setdefault("unit", "mm")
        return self.sw.sketch_contour(**kwargs)

    def test_closed(self):
        result = self.run_contour()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["segments_created"], 3)
        self.assertEqual(result["data"]["closed_contours"], 1)
        self.assertFalse(self.manager.AddToDB)
        self.manager.CreateLine.assert_any_call(0.,0.,0.,.01,0.,0.)

    def test_missing_segments(self):
        self.assertFalse(self.run_contour(segments=[])["success"])

    def test_open(self):
        result = self.run_contour(segments=self.segments[:1])
        self.assertFalse(result["success"])
        self.assertEqual(len(result["data"]["open_endpoints"]), 2)

    def test_partial(self):
        self.assertTrue(self.run_contour(segments=self.segments[:1], close=False)["success"])

    def test_zero_closed(self):
        self.sketch.GetSketchContours = lambda: []
        self.assertFalse(self.run_contour()["success"])

    def test_unknown_closed(self):
        self.sketch.GetSketchContours = lambda: None
        self.assertFalse(self.run_contour()["success"])

    def test_unknown_state(self):
        self.sketch.GetSketchContours = lambda: [NS()]
        self.assertIsNone(self.sw._count_closed_contours(self.manager))

    def test_mixed_contours(self):
        self.sketch.GetSketchContours = lambda: [NS(IsClosed=True), NS(IsClosed=False)]
        self.assertEqual(self.sw._count_closed_contours(self.manager), 1)

    def test_no_active_contours(self):
        self.manager.ActiveSketch = None
        self.assertIsNone(self.sw._count_closed_contours(self.manager))

    def test_arc(self):
        result = self.run_contour(segments=[dict(type="arc", center=[0,0,0], start=[10,0,0], end=[0,10,0], direction=-1)], close=False)
        self.assertTrue(result["success"], result)
        self.manager.CreateArc.assert_called_once_with(0.,0.,0.,.01,0.,0.,0.,.01,0.,-1)

    def test_centerline(self):
        result = self.run_contour(segments=[dict(type="centerline", start=[0,0,0], end=[10,0,0])])
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["contour_bbox"])

    def test_unknown_segment(self):
        self.assertFalse(self.run_contour(segments=[dict(type="bad")])["success"])

    def test_create_failure(self):
        self.manager.CreateLine.return_value = None
        self.assertFalse(self.run_contour()["success"])
        self.assertFalse(self.manager.AddToDB)

    def test_partial_failure(self):
        self.manager.CreateLine.side_effect = [object(), RuntimeError("failed"), object()]
        result = self.run_contour()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["segments_created"], 2)
        self.assertFalse(self.manager.AddToDB)

    def test_orientation_before(self):
        self.sw._auto_normal_to.return_value = {"success": False}
        self.assertFalse(self.run_contour()["success"])
        self.manager.CreateLine.assert_not_called()

    def test_orientation_after(self):
        self.sw._auto_normal_to.side_effect = [{"success": True}, {"success": False}]
        result = self.run_contour()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["geometry_created"])

    def test_missing_transform(self):
        self.sketch.ModelToSketchTransform = None
        self.assertFalse(self.run_contour()["success"])
        self.manager.CreateLine.assert_not_called()

    def test_no_plane(self):
        self.manager.ActiveSketch = None
        self.assertFalse(self.run_contour()["success"])

    def test_unknown_plane(self):
        self.manager.ActiveSketch = None
        self.sw.resolve_plane_name.return_value = None
        self.assertFalse(self.run_contour(plane="bad")["success"])

    def test_plane_selection_failure(self):
        self.manager.ActiveSketch = None
        with patch.object(gp, "select_by_id2", return_value=False):
            self.assertFalse(self.run_contour(plane="Front")["success"])

    def test_plane_creation(self):
        self.manager.ActiveSketch = None
        with patch.object(gp, "select_by_id2", return_value=True):
            result = self.run_contour(plane="Front")
        self.assertTrue(result["success"], result)
        self.assertTrue(result["data"]["created_sketch"])

    def test_activation_failure(self):
        self.manager.ActiveSketch = None
        self.manager.InsertSketch.side_effect = None
        with patch.object(gp, "select_by_id2", return_value=True):
            self.assertFalse(self.run_contour(plane="Front")["success"])
        self.manager.CreateLine.assert_not_called()

    def test_face_creation(self):
        self.manager.ActiveSketch = None
        with patch.object(gp, "select_by_ray", return_value=True):
            result = self.run_contour(face_ray=dict(origin=[0,0,10], direction=[0,0,-1]))
        self.assertTrue(result["success"], result)

    def test_face_miss(self):
        self.manager.ActiveSketch = None
        with patch.object(gp, "select_by_ray", return_value=False):
            self.assertFalse(self.run_contour(face_ray=dict(origin=[0,0,10], direction=[0,0,-1]))["success"])

    def test_endpoint_bounds(self):
        points, bbox, count = self.sw._segments_endpoint_check(self.segments)
        self.assertEqual(points, [])
        self.assertEqual(count, 3)
        self.assertEqual(bbox, {"min":[0,0,0], "max":[10,10,0]})

    def test_nonfinite_ray_point(self):
        doc = NS(ClearSelection2=Mock(), SelectionManager=NS(
            GetSelectionPoint2=lambda *args: (float("nan"),0,0),
            GetSelectedObject6=lambda *args: None))
        with patch.object(gp, "select_by_ray", return_value=True):
            self.assertIsNone(self.sw._probe_single_ray(doc, (0,0,0), (1,0,0), .001, 2))
