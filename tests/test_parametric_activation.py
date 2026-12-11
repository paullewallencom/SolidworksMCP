import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeSolidAutomation


class ParametricActivationTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.feature=NS(Name="Target",Select2=lambda *args:True)
        self.target=NS(GetFeature=self.feature)
        self.manager=NS(ActiveSketch=None)
        self.doc.SketchManager=self.manager
        self.doc.ClearSelection2=Mock()
        self.manager.InsertSketch=lambda flag:setattr(self.manager,"ActiveSketch",self.target if self.manager.ActiveSketch is None else None)

    def activate(self):
        with patch.object(self.sw,"_auto_normal_to",return_value={"success":True}):
            return self.sw._activate_sketch_feature(self.doc,self.feature)

    def test_activate_inactive(self):
        self.assertTrue(self.activate())

    def test_already_active(self):
        self.manager.ActiveSketch=self.target
        self.assertTrue(self.activate())
        self.doc.ClearSelection2.assert_not_called()

    def test_switch_sketch(self):
        self.manager.ActiveSketch=NS(GetFeature=NS(Name="Other"))
        self.assertTrue(self.activate())

    def test_stuck_sketch(self):
        self.manager.ActiveSketch=NS(GetFeature=NS(Name="Other"))
        self.manager.InsertSketch=lambda flag:None
        self.assertFalse(self.activate())
        self.doc.ClearSelection2.assert_not_called()

    def test_wrong_sketch_opened(self):
        self.manager.InsertSketch=lambda flag:setattr(self.manager,"ActiveSketch",NS(GetFeature=NS(Name="Other")))
        self.assertFalse(self.activate())

    def test_no_sketch_opened(self):
        self.manager.InsertSketch=lambda flag:None
        self.assertFalse(self.activate())

    def test_selection_rejected(self):
        self.feature.Select2=lambda *args:False
        self.assertFalse(self.activate())

    def test_selection_fallback(self):
        self.feature.Select2=Mock(side_effect=RuntimeError("COM"))
        with patch("solidworks_mcp.automation.parametric.select_by_id2",return_value=True):
            self.assertTrue(self.activate())

    def test_missing_name(self):
        self.feature.Name=""
        self.assertFalse(self.activate())

    def test_orientation_failure(self):
        with patch.object(self.sw,"_auto_normal_to",return_value={"success":False}):
            self.assertFalse(self.sw._activate_sketch_feature(self.doc,self.feature))

    def test_rollback_wrong_document(self):
        with patch.object(self.sw,"_document_key",return_value="other"),patch.object(self.sw,"delete_feature") as delete:
            self.assertFalse(self.sw._rollback_created_sketch(self.feature,"Target","original"))
        delete.assert_not_called()

    def test_coordinate_length(self):
        for point in (None,[],[1],[1,2,3,4]):
            with self.assertRaises(ValueError):
                self.sw._to_sketch_m(self.doc,point,"mm")

    def test_coordinate_units(self):
        self.assertEqual(self.sw._to_sketch_m(self.doc,[10,20],"mm"),(.01,.02,0))

    def test_model_point_without_transform(self):
        self.assertEqual(self.sw._model_to_sketch_point(self.doc,[1,2,3]),(1,2,3))

    def test_inverse_without_transform(self):
        self.assertEqual(self.sw._sketch_to_model_point(self.doc,[1,2]),(1,2,0))

    def test_transform_forward(self):
        self.manager.ActiveSketch=NS(ModelToSketchTransform=NS(ArrayData=[1]*16))
        with patch("solidworks_mcp.automation.parametric.transform_point",return_value=(4,5,6)) as transform:
            self.assertEqual(self.sw._model_to_sketch_point(self.doc,[1,2,3]),(4,5,6))
        transform.assert_called_once_with([1]*16,[1,2,3])

    def test_transform_inverse(self):
        self.manager.ActiveSketch=NS(ModelToSketchTransform=NS(Inverse=NS(ArrayData=[1]*16)))
        with patch("solidworks_mcp.automation.parametric.transform_point",return_value=(4,5,6)) as transform:
            self.assertEqual(self.sw._sketch_to_model_point(self.doc,[1,2]),(4,5,6))
        transform.assert_called_once_with([1]*16,(1,2,0))

    def test_persist(self):
        self.doc.Extension.GetPersistReference3=lambda obj:[1,2,3]
        self.assertEqual(self.sw._persist(self.doc,object()),"AQID")

    def test_persist_failure(self):
        self.doc.Extension.GetPersistReference3=Mock(side_effect=RuntimeError("COM"))
        self.assertIsNone(self.sw._persist(self.doc,object()))

    def entity(self,kind,**kwargs):
        return self.sw._create_entity(self.doc,{"type":kind,**kwargs},"mm")

    def test_zero_line(self):
        self.manager.CreateLine=Mock()
        with self.assertRaisesRegex(ValueError,"distinct"):
            self.entity("line",start=[1,2],end=[1,2])
        self.manager.CreateLine.assert_not_called()

    def test_centerline(self):
        self.manager.CreateCenterLine=Mock(return_value=NS())
        self.entity("centerline",start=[0,0],end=[1,2])
        self.manager.CreateCenterLine.assert_called_once_with(0,0,0,.001,.002,0)

    def test_center_arc(self):
        self.manager.CreateArc=Mock(return_value=NS())
        self.entity("arc",center=[0,0],start=[1,0],end=[0,1],direction=-1)
        self.assertEqual(self.manager.CreateArc.call_args.args[-1],-1)

    def test_three_point_arc(self):
        self.manager.Create3PointArc=Mock(return_value=NS())
        self.entity("arc_3pt",start=[0,0],end=[2,0],mid=[1,1])
        self.manager.Create3PointArc.assert_called_once()

    def test_ellipse(self):
        self.manager.CreateEllipse=Mock(return_value=NS())
        self.entity("ellipse",center=[0,0],major_radius=3,minor_radius=2)
        self.manager.CreateEllipse.assert_called_once_with(0,0,0,.003,0,0,0,.002,0)

    def test_ellipse_zero_axis(self):
        self.manager.CreateEllipse=Mock()
        with self.assertRaises(ValueError):
            self.entity("ellipse",center=[0,0],major_point=[0,0],minor_point=[0,1])
        self.manager.CreateEllipse.assert_not_called()

    def test_spline_missing_points(self):
        with self.assertRaises(ValueError):
            self.entity("spline",points=[[0,0]])

    def test_spline_native(self):
        self.manager.CreateSpline2=Mock(return_value=NS())
        with patch("solidworks_mcp.automation.parametric.array_r8",side_effect=lambda v:v):
            self.entity("spline",points=[[0,0],[1,2]])
        self.manager.CreateSpline2.assert_called_once_with([0,0,0,.001,.002,0],True)

    def test_spline_fallback(self):
        self.manager.CreateSpline2=Mock(side_effect=RuntimeError("COM"))
        self.manager.CreateSpline3=Mock(return_value=NS())
        with patch("solidworks_mcp.automation.parametric.array_r8",side_effect=lambda v:v),patch("solidworks_mcp.automation.parametric.win32com.client.VARIANT",return_value=object()):
            self.entity("spline",points=[[0,0],[1,2]])
        self.manager.CreateSpline3.assert_called_once()

    def test_unsupported_entity(self):
        with self.assertRaises(ValueError):
            self.entity("unsupported")

    def test_failed_entity(self):
        self.manager.CreateLine=Mock(return_value=None)
        with self.assertRaises(RuntimeError):
            self.entity("line",start=[0,0],end=[1,0])
