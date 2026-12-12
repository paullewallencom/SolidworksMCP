import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import sketches
from test_v6 import FakeSolidAutomation


class SketchGeometryRecoveryTests(unittest.TestCase):
    operations = (
        ("draw_line", "CreateLine"),
        ("draw_circle", "CreateCircle"),
        ("draw_rectangle", "CreateCornerRectangle"),
        ("draw_arc_center", "CreateArc"),
        ("draw_polygon", "CreatePolygon"),
        ("draw_centerline", "CreateCenterLine"),
    )

    def setUp(self):
        self.sw = FakeSolidAutomation()
        self.doc = self.sw.doc
        self.manager = NS(ActiveSketch=None)
        self.doc.SketchManager = self.manager
        for _, api in self.operations:
            setattr(self.manager, api, Mock(return_value=object()))
        self.doc.InsertSketch2 = Mock(side_effect=self.toggle)
        self.doc.Extension.SelectByID2 = Mock(return_value=True)
        self.sw.resolve_plane_name = Mock(return_value="Front Plane")
        self.sw._auto_normal_to = Mock(return_value={"success":True,"data":{"verified":True}})
        p = patch.object(sketches.win32com.client,"VARIANT",return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def toggle(self, *args):
        self.manager.ActiveSketch = object() if self.manager.ActiveSketch is None else None

    def test_disconnected(self):
        error = {"success":False}
        self.sw.get_active_doc = lambda:(None,error)
        for name in ["create_sketch","create_sketch_on_face","exit_sketch"] + [n for n,_ in self.operations]:
            with self.subTest(name=name):
                self.assertIs(getattr(self.sw,name)(),error)

    def test_unknown_plane(self):
        self.sw.resolve_plane_name.return_value=None
        self.assertFalse(self.sw.create_sketch("Unknown")["success"])
        self.doc.InsertSketch2.assert_not_called()

    def test_existing_sketch_closed_before_creation(self):
        self.manager.ActiveSketch=object()
        self.assertTrue(self.sw.create_sketch()["success"])
        self.assertEqual(self.doc.InsertSketch2.call_count,2)

    def test_existing_sketch_refuses_close(self):
        self.manager.ActiveSketch=object()
        self.doc.InsertSketch2.side_effect=None
        self.assertFalse(self.sw.create_sketch()["success"])
        self.doc.Extension.SelectByID2.assert_not_called()

    def test_plane_selection_rejected(self):
        self.doc.Extension.SelectByID2.return_value=False
        self.assertFalse(self.sw.create_sketch()["success"])
        self.doc.InsertSketch2.assert_not_called()

    def test_plane_sketch_not_started(self):
        self.doc.InsertSketch2.side_effect=None
        self.assertFalse(self.sw.create_sketch()["success"])
        self.sw._auto_normal_to.assert_not_called()

    def test_plane_sketch_orientation_failure(self):
        self.sw._auto_normal_to.return_value={"success":False,"data":{"reason":"camera"}}
        result=self.sw.create_sketch()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["sketch_created"])

    def test_face_active_sketch_rejected(self):
        self.manager.ActiveSketch=object()
        self.assertFalse(self.sw.create_sketch_on_face()["success"])
        self.doc.Extension.SelectByID2.assert_not_called()

    def test_face_selection_rejected(self):
        self.doc.Extension.SelectByID2.return_value=False
        self.assertFalse(self.sw.create_sketch_on_face(unit="mm")["success"])
        self.doc.InsertSketch2.assert_not_called()

    def test_face_sketch_not_started(self):
        self.doc.InsertSketch2.side_effect=None
        self.assertFalse(self.sw.create_sketch_on_face()["success"])

    def test_face_sketch_orientation_failure(self):
        self.sw._auto_normal_to.return_value={"success":False}
        result=self.sw.create_sketch_on_face(1,2,3,unit="mm")
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["sketch_created"])

    def test_face_coordinate_conversion(self):
        result=self.sw.create_sketch_on_face(1,2,3,unit="mm")
        self.assertTrue(result["success"],result)
        self.assertEqual(self.doc.Extension.SelectByID2.call_args.args[2:5],(.001,.002,.003))

    def test_exit_no_active_sketch(self):
        self.assertTrue(self.sw.exit_sketch()["success"])
        self.doc.InsertSketch2.assert_not_called()

    def test_exit_refused(self):
        self.manager.ActiveSketch=object()
        self.doc.InsertSketch2.side_effect=None
        self.assertFalse(self.sw.exit_sketch()["success"])

    def test_exit_success(self):
        self.manager.ActiveSketch=object()
        self.assertTrue(self.sw.exit_sketch()["success"])
        self.assertIsNone(self.manager.ActiveSketch)

    def test_lifecycle_com_exception(self):
        self.sw.get_active_doc=Mock(side_effect=RuntimeError("COM"))
        for name in ("create_sketch","create_sketch_on_face","exit_sketch"):
            with self.subTest(name=name):
                self.assertFalse(getattr(self.sw,name)()["success"])

    def test_degenerate_geometry(self):
        cases=[("draw_line",dict(x2=0)),("draw_circle",dict(radius=0)),("draw_circle",dict(radius=float("nan"))),("draw_rectangle",dict(x2=-50)),("draw_rectangle",dict(y2=-25)),("draw_arc_center",dict(radius=-1)),("draw_arc_center",dict(radius=float("inf"))),("draw_arc_center",dict(end_angle=360)),("draw_polygon",dict(radius=0)),("draw_polygon",dict(radius=float("nan"))),("draw_polygon",dict(sides=3.5)),("draw_polygon",dict(sides=2)),("draw_polygon",dict(sides=101)),("draw_centerline",dict(y2=-50))]
        for name,kwargs in cases:
            with self.subTest(name=name,kwargs=kwargs):
                self.assertFalse(getattr(self.sw,name)(**kwargs)["success"])
        self.sw._auto_normal_to.assert_not_called()
        for _,api in self.operations:
            getattr(self.manager,api).assert_not_called()

    def test_preflight_blocks_all_geometry(self):
        self.sw._auto_normal_to.return_value={"success":False}
        for name,api in self.operations:
            with self.subTest(name=name):
                result=getattr(self.sw,name)()
                self.assertFalse(result["success"])
                self.assertFalse(result["data"]["geometry_created"])
                getattr(self.manager,api).assert_not_called()

    def test_null_geometry_result(self):
        for name,api in self.operations:
            with self.subTest(name=name):
                getattr(self.manager,api).return_value=None
                self.assertFalse(getattr(self.sw,name)()["success"])

    def test_geometry_com_exception(self):
        for name,api in self.operations:
            with self.subTest(name=name):
                getattr(self.manager,api).side_effect=RuntimeError("geometry")
                self.assertFalse(getattr(self.sw,name)()["success"])

    def test_postflight_failure_reports_mutation(self):
        for name,api in self.operations:
            with self.subTest(name=name):
                self.sw._auto_normal_to.side_effect=[{"success":True},{"success":False}]
                result=getattr(self.sw,name)()
                self.assertFalse(result["success"])
                self.assertTrue(result["data"]["geometry_created"])
                getattr(self.manager,api).assert_called_once()

    def test_geometry_success_explicit_units(self):
        for name,api in self.operations:
            with self.subTest(name=name):
                result=getattr(self.sw,name)(unit="mm")
                self.assertTrue(result["success"],result)
                getattr(self.manager,api).assert_called_once()
                self.assertIn("orientation",result["data"])

    def test_geometry_success_default_units(self):
        for name,api in self.operations:
            with self.subTest(name=name):
                self.assertTrue(getattr(self.sw,name)()["success"])
