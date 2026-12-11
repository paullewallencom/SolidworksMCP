import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import view
from test_v6 import FakeSolidAutomation


def matrix(translation=(0,0,0),scale=1):
    return [1,0,0,0,1,0,0,0,1,*translation,scale,0,0,0]


class CameraGeometryTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.doc.ActiveView=NS(Orientation3=NS(ArrayData=matrix()),
                               Transform=NS(ArrayData=matrix()),
                               FrameWidth=1000,FrameHeight=800,Scale2=2,
                               Translation3="center")
        self.doc.GraphicsRedraw2=Mock()
        self.doc.ViewZoomTo2=Mock()
        self.doc.ViewZoomtofit2=Mock()
        self.sw._sw_app=NS(FrameState=0,GetMathUtility=NS())
        self.points=[(200,200,0),(800,600,0)]

    def test_invalid_basis(self):
        for data in ([],[float("nan")]+matrix()[1:],
                     [-1]+matrix()[1:],[1,1,0,0,1,0,0,0,1]):
            with self.subTest(data=data),self.assertRaises(ValueError):
                self.sw._orientation_basis(data)

    def test_no_active_view(self):
        self.doc.ActiveView=None
        with self.assertRaises(RuntimeError):
            self.sw._active_view_state(self.doc)

    def test_no_active_sketch(self):
        self.doc.SketchManager=NS(ActiveSketch=None)
        with self.assertRaises(RuntimeError):
            self.sw._active_sketch_basis(self.doc)
        self.assertEqual(self.sw._active_sketch_model_points(self.doc),[])

    def test_sketch_points_and_circle_extrema(self):
        center=NS(X=2,Y=3,Z=0)
        sketch=NS(ModelToSketchTransform=NS(Inverse=NS(ArrayData=matrix((10,20,30)))),
                  GetSketchPoints2=[NS(X=1,Y=2,Z=0)],
                  GetSketchSegments=[NS(GetCenterPoint2=center,GetRadius=2),NS()])
        self.doc.SketchManager=NS(ActiveSketch=sketch)
        points=self.sw._active_sketch_model_points(self.doc)
        self.assertEqual(set(points),{(11,22,30),(10,23,30),(14,23,30),(12,21,30),(12,25,30)})

    def test_missing_inverse(self):
        self.doc.SketchManager=NS(ActiveSketch=NS(ModelToSketchTransform=NS()))
        self.assertEqual(self.sw._active_sketch_model_points(self.doc),[])

    def test_visible_bodies(self):
        self.doc.GetBodies2=lambda *args:[NS(Visible=True,GetBodyBox=[0,0,0,1,2,3]),
                                        NS(Visible=False,GetBodyBox=[10,10,10,20,20,20])]
        points=self.sw._visible_body_model_points(self.doc)
        self.assertEqual(len(points),8)
        self.assertIn((1,2,3),points)
        self.assertNotIn((20,20,20),points)

    def test_invalid_bbox(self):
        self.assertEqual(self.sw._bbox_corners([1,2]),[])

    def test_fit_scope_priority(self):
        with patch.object(self.sw,"_active_sketch_model_points",return_value=self.points),patch.object(self.sw,"_visible_body_model_points") as bodies:
            self.assertEqual(self.sw._fit_target_points(self.doc),(self.points,"active_sketch"))
            bodies.assert_not_called()

    def test_fit_scope_bodies(self):
        with patch.object(self.sw,"_active_sketch_model_points",return_value=[(0,0,0)]),patch.object(self.sw,"_visible_body_model_points",return_value=self.points):
            self.assertEqual(self.sw._fit_target_points(self.doc),(self.points,"visible_bodies"))

    def test_fit_scope_empty(self):
        with patch.object(self.sw,"_active_sketch_model_points",return_value=[]),patch.object(self.sw,"_visible_body_model_points",return_value=[]):
            self.assertEqual(self.sw._fit_target_points(self.doc),([],"empty_geometry"))

    def test_fit_measurement(self):
        result=self.sw._fit_measurement(self.doc,self.points)
        self.assertTrue(result["verified"])
        self.assertEqual(result["screen_bbox_px"],[200,200,800,600])
        self.assertAlmostEqual(result["dominant_fill_ratio"],.6)

    def test_fit_clipped(self):
        result=self.sw._fit_measurement(self.doc,[(-20,200,0),(800,600,0)])
        self.assertFalse(result["verified"])
        self.assertTrue(result["clipped"])

    def test_fit_off_center(self):
        result=self.sw._fit_measurement(self.doc,[(0,0,0),(400,400,0)])
        self.assertFalse(result["verified"])
        self.assertFalse(result["clipped"])

    def test_fit_missing_transform(self):
        self.doc.ActiveView.Transform=None
        with self.assertRaises(RuntimeError):
            self.sw._fit_measurement(self.doc,self.points)

    def test_zoom_padding(self):
        self.sw._zoom_to_points(self.doc,[(0,0,0),(10,5,0)],margin=.1)
        self.doc.ViewZoomTo2.assert_called_once_with(-1,-1,-1,11,6,1)

    def test_minimized_fit(self):
        self.sw._sw_app.FrameState=2
        with patch.object(self.sw,"_fit_target_points",return_value=(self.points,"active_sketch")):
            result=self.sw._fit_active_working_geometry(self.doc)
        self.assertTrue(result["verified"])
        self.assertFalse(result["verification_applicable"])

    def test_minimized_fit_failure(self):
        self.sw._sw_app.FrameState=2
        self.doc.ViewZoomTo2.side_effect=RuntimeError("failed")
        with patch.object(self.sw,"_fit_target_points",return_value=(self.points,"active_sketch")):
            result=self.sw._fit_active_working_geometry(self.doc)
        self.assertFalse(result["verified"])

    def test_empty_fit_failure(self):
        self.doc.ViewZoomtofit2.side_effect=RuntimeError("failed")
        with patch.object(self.sw,"_fit_target_points",return_value=([],"empty_geometry")):
            self.assertFalse(self.sw._fit_active_working_geometry(self.doc)["verified"])

    def test_fit_scale_correction(self):
        bad={"verified":False,"dominant_fill_ratio":1.1}
        good={"verified":True,"dominant_fill_ratio":.55}
        with patch.object(self.sw,"_fit_target_points",return_value=(self.points,"active_sketch")),patch.object(self.sw,"_fit_measurement",side_effect=[bad,bad,good]):
            result=self.sw._fit_active_working_geometry(self.doc)
        self.assertTrue(result["verified"])
        self.assertAlmostEqual(self.doc.ActiveView.Scale2,1)
        self.assertEqual(self.doc.ActiveView.Translation3,"center")

    def test_fit_all_methods_fail(self):
        bad={"verified":False,"dominant_fill_ratio":0}
        self.doc.ViewZoomTo2.side_effect=RuntimeError("failed")
        self.doc.ViewZoomtofit2.side_effect=RuntimeError("failed")
        with patch.object(self.sw,"_fit_target_points",return_value=(self.points,"active_sketch")),patch.object(self.sw,"_fit_measurement",return_value=bad):
            result=self.sw._fit_active_working_geometry(self.doc)
        self.assertFalse(result["verified"])
        self.assertEqual(len(result["attempts"]),3)

    def test_custom_invalid_vectors(self):
        for direction in ([],[1,2],[float("inf"),0,0]):
            self.assertFalse(self.sw.set_view_orientation(view_direction=direction)["success"])

    def test_custom_transform_missing(self):
        utility=Mock()
        utility.CreateTransform.return_value=None
        with patch.object(view,"typed",return_value=utility),patch.object(view.win32com.client,"VARIANT",return_value="array"):
            self.assertFalse(self.sw.set_view_orientation(view_direction=[0,0,-1])["success"])

    def test_custom_transform_success(self):
        utility=Mock()
        transform=NS(ArrayData=matrix())
        utility.CreateTransform.return_value=transform
        with patch.object(view,"typed",return_value=utility),patch.object(view.win32com.client,"VARIANT",return_value="array"):
            self.assertTrue(self.sw.set_view_orientation(view_direction=[0,0,-1],zoom_to_fit=False)["success"])
        self.assertIs(self.doc.ActiveView.Orientation3,transform)

    def test_assign_missing_typed_utility(self):
        with patch.object(view,"typed",return_value=None),self.assertRaises(RuntimeError):
            self.sw._assign_view_basis(self.doc,{"toward_viewer":[0,0,1],"up":[0,1,0]})

    def test_assign_missing_transform(self):
        utility=Mock()
        utility.CreateTransform.return_value=None
        with patch.object(view,"typed",return_value=utility),patch.object(view.win32com.client,"VARIANT",return_value="array"),self.assertRaises(RuntimeError):
            self.sw._assign_view_basis(self.doc,{"toward_viewer":[0,0,1],"up":[0,1,0]})

    def test_named_view_false(self):
        self.doc.ShowNamedView2=Mock(return_value=False)
        self.assertFalse(self.sw.set_view_orientation("front")["success"])

    def test_named_view_exception(self):
        self.doc.ShowNamedView2=Mock(side_effect=RuntimeError("failed"))
        self.assertFalse(self.sw.set_view_orientation("front")["success"])
