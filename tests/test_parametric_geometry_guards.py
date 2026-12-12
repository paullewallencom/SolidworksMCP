import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_parametric_edge_guards import ParametricHarness
from solidworks_mcp.automation import parametric as p


class ParametricGeometryGuards(unittest.TestCase):
    def setUp(self):
        self.sw = ParametricHarness()
        self.manager = NS()
        self.doc = NS(SketchManager=self.manager)

    def test_wait_refresh_failure(self):
        self.sw.get_active_doc = Mock(return_value=(None, {"success": False}))
        with patch.object(p.time, "monotonic", side_effect=[0, 0, 3]), patch.object(p.time, "sleep"):
            self.assertEqual(self.sw._wait_for_active_sketch(self.doc), (self.doc, None))

    def test_find_feature_delegate(self):
        feature = object()
        self.sw._find_feature = Mock(return_value=feature)
        self.assertIs(self.sw._find_sketch_feature(self.doc, "Sketch"), feature)

    def test_find_feature_delegate_miss(self):
        feature = NS(Name="Sketch")
        self.doc.FirstFeature = feature
        self.sw._find_feature = Mock(return_value=None)
        self.assertIs(self.sw._find_sketch_feature(self.doc, "Sketch"), feature)

    def test_activation_exception(self):
        self.assertFalse(self.sw._activate_sketch_feature(NS(), NS(Name="Sketch")))

    def test_model_point_two_coordinates(self):
        self.assertEqual(self.sw._model_to_sketch_point(self.doc, [1, 2]), (1., 2., 0.))

    def test_three_coordinate_conversion(self):
        self.manager.ActiveSketch = NS()
        self.assertEqual(self.sw._to_sketch_m(self.doc, [1, 2, 3], "mm"), (.001, .002, .003))

    def test_empty_persistent_reference(self):
        self.doc.Extension = NS(GetPersistReference3=lambda obj: [])
        self.assertIsNone(self.sw._persist(self.doc, object()))

    def test_spline_both_apis_fail(self):
        self.manager.CreateSpline2 = Mock(side_effect=RuntimeError("COM"))
        self.manager.CreateSpline3 = Mock(side_effect=RuntimeError("COM"))
        with patch.object(p, "array_r8", side_effect=list), patch.object(p.win32com.client, "VARIANT", return_value=None):
            self.assertIsNone(self.sw._create_spline(self.manager, [(0,0,0), (1,0,0)]))
        self.manager.CreateSpline3.assert_called_once()

    def test_invalid_spline_order(self):
        for order in (1, 3):
            with self.subTest(order=order), self.assertRaisesRegex(ValueError, "control_points >= order"):
                self.sw._create_b_spline_segments(self.manager, [(0,0,0), (1,0,0)], [], order, False)

    def test_missing_spline_points(self):
        self.assertEqual(self.sw._spline_sketch_points(NS()), [])

    def test_unreadable_chain_endpoint(self):
        segment = NS(GetPoints2=[object(), object()])
        with patch.object(self.sw, "_point_coords", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "endpoints are unreadable"):
                self.sw._match_b_spline_chain_segments([segment], [{"id":"a","control_points":[[0,0],[1,0]]}], "mm", .01)

    def test_circle_creation(self):
        segment = object()
        self.manager.CreateCircle = Mock(return_value=segment)
        self.assertIs(self.sw._create_entity(self.doc, {"type":"circle","center":[0,0],"radius":2}, "mm"), segment)
        self.manager.CreateCircle.assert_called_once_with(0.,0.,0.,.002,0.,0.)

    def test_invalid_circle_radius(self):
        self.manager.CreateCircle = Mock()
        for radius in (0, -1, float("nan"), float("inf")):
            with self.subTest(radius=radius), self.assertRaisesRegex(ValueError, "finite and positive" if radius in (0, -1) else "Value must be a finite number"):
                self.sw._create_entity(self.doc, {"type":"circle","center":[0,0],"radius":radius}, "mm")
        self.manager.CreateCircle.assert_not_called()

    def test_invalid_ellipse_radius(self):
        for major, minor in ((0,1),(1,0),(float("nan"),1),(1,float("inf"))):
            with self.subTest(major=major,minor=minor), self.assertRaisesRegex(ValueError,"finite and positive"):
                self.sw._create_entity(self.doc, {"type":"ellipse","center":[0,0],"major_radius":major,"minor_radius":minor}, "mm")

    def test_single_b_spline_dispatch(self):
        segment = object()
        with patch.object(self.sw, "_create_b_spline", return_value=segment) as create:
            result = self.sw._create_entity(self.doc, {"type":"b_spline","control_points":[[0,0],[1,0]],"knots":[0,0,1,1],"order":2}, "mm")
        self.assertIs(result, segment)
        create.assert_called_once_with(self.manager, [(0.,0.,0.),(.001,0.,0.)], [0,0,1,1], 2, False)

    def test_nonconstruction_chain(self):
        segment = NS()
        entity = {"type":"b_spline_chain","control_points":[[0,0],[1,0]],"order":2,"knots":[0,0,1,1]}
        with patch.object(self.sw, "_create_b_spline_segments", return_value=[segment]), patch.object(self.sw, "_match_b_spline_chain_segments", return_value=[]):
            self.assertEqual(self.sw._create_entity(self.doc, entity, "mm"), {"entity_group":True,"items":[]})
        self.assertFalse(hasattr(segment,"ConstructionGeometry"))

    def test_construction_write_failure(self):
        self.manager.CreateCircle = Mock(return_value=object())
        result = self.sw._create_entity(self.doc, {"type":"circle","center":[0,0],"radius":1,"construction":True}, "mm")
        self.assertIs(result, self.manager.CreateCircle.return_value)

    def test_entity_points_spline_fallback(self):
        start, end = object(), object()
        self.assertEqual(self.sw._entity_points(NS(GetPoints2=[start,end])), {"start":start,"end":end})

    def test_entity_points_preserves_native_start(self):
        start, other, end = object(), object(), object()
        self.assertEqual(self.sw._entity_points(NS(GetStartPoint2=start,GetPoints2=[other,end])), {"start":start,"end":end})

    def test_entity_points_missing(self):
        self.assertEqual(self.sw._entity_points(NS()), {})

    def test_select_none(self):
        self.assertFalse(self.sw._select_com_object(None,False,self.doc))

    def test_select_all_methods_fail(self):
        with patch.object(p,"create_select_data",return_value=None):
            self.assertFalse(self.sw._select_com_object(NS(),False,self.doc))

    def test_select_fallback(self):
        obj = NS(Select=lambda append: True)
        with patch.object(p,"create_select_data",return_value=None):
            self.assertTrue(self.sw._select_com_object(obj,True,self.doc))

    def test_select_rejected_does_not_retry(self):
        obj = NS(Select4=lambda append,data: False,Select2=Mock(return_value=True))
        with patch.object(p,"create_select_data",return_value=None):
            self.assertFalse(self.sw._select_com_object(obj,False,self.doc))
        obj.Select2.assert_not_called()
