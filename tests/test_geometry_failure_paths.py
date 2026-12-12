import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import test_geometry_contours as fixtures
from test_v6 import FakeAutomation
from solidworks_mcp.automation import geometry_probe as gp


class FailureTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ContourTests()
        self.fixture.setUp()
        self.sw = self.fixture.sw
        self.doc = self.fixture.doc
        self.manager = self.fixture.manager
        self.sketch = self.fixture.sketch

    def contour(self, **kw):
        return self.fixture.run_contour(**kw)

    def test_short_transform(self):
        self.sketch.ModelToSketchTransform.ArrayData = [1] * 15
        self.assertFalse(self.contour()["success"])
        self.manager.CreateLine.assert_not_called()

    def test_nonfinite_transform(self):
        self.sketch.ModelToSketchTransform.ArrayData[0] = float("nan")
        self.assertFalse(self.contour()["success"])

    def test_zero_scale(self):
        self.sketch.ModelToSketchTransform.ArrayData[12] = 0
        self.assertFalse(self.contour()["success"])

    def test_nonnumeric_transform(self):
        self.sketch.ModelToSketchTransform.ArrayData[0] = "bad"
        self.assertIsNone(self.sw._get_sketch_transform_data(self.doc))

    def test_no_active_transform(self):
        self.manager.ActiveSketch = None
        self.assertIsNone(self.sw._get_sketch_transform_data(self.doc))

    def test_transform_access_failure(self):
        self.assertIsNone(self.sw._get_sketch_transform_data(NS()))

    def test_contour_access_failure(self):
        self.assertIsNone(self.sw._count_closed_contours(NS()))

    def test_contour_state_exception(self):
        with patch.object(gp, "com_get", side_effect=[[object()], RuntimeError("COM")]):
            self.assertIsNone(self.sw._count_closed_contours(self.manager))

    def test_clear_probe_failure(self):
        self.doc.ClearSelection2.side_effect = RuntimeError("COM")
        with patch.object(gp, "select_by_ray") as select:
            self.assertFalse(self.sw.probe_ray([0,0,0],[1,0,0])["success"])
            select.assert_not_called()

    def test_clear_face_failure(self):
        self.doc.ClearSelection2.side_effect = RuntimeError("COM")
        with patch.object(gp, "select_by_ray") as select:
            self.assertFalse(self.sw.select_face_by_ray([0,0,0],[1,0,0])["success"])
            select.assert_not_called()

    def test_hit_metadata_exceptions(self):
        self.doc.SelectionManager = NS()
        with patch.object(gp, "select_by_ray", return_value=True), patch.object(
                gp, "com_get", side_effect=RuntimeError("COM")):
            self.assertIsNone(self.sw._probe_single_ray(self.doc,(0,0,0),(1,0,0),.001,2))

    def test_hit_entity_without_body(self):
        self.doc.SelectionManager = NS(GetSelectionPoint2=lambda *a: (.01,0,0),
                                       GetSelectedObject6=lambda *a: NS(Name="Face"))
        with patch.object(gp, "select_by_ray", return_value=True):
            result = self.sw.probe_ray([0,0,0],[1,0,0],unit="mm")
        self.assertTrue(result["data"]["hit"])
        self.assertEqual(result["data"]["distance"],10)
        self.assertIsNone(result["data"]["body_name"])

    def test_select_metadata_exception(self):
        self.doc.SelectionManager = NS()
        with patch.object(gp, "select_by_ray", return_value=True), patch.object(
                gp, "com_get", side_effect=RuntimeError("COM")):
            result = self.sw.select_face_by_ray([0,0,0],[1,0,0])
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["body_name"])

    def test_missing_document(self):
        error = {"success":False,"message":"no document"}
        with patch.object(self.sw,"get_active_doc",return_value=(None,error)):
            for call in (lambda: self.sw.probe_ray([0,0,0],[1,0,0]),
                         lambda: self.sw.probe_rays([]),
                         self.sw.probe_section,
                         lambda: self.sw.select_face_by_ray([0,0,0],[1,0,0]),
                         self.contour):
                self.assertIs(call(),error)

    def test_batch_outer_exception(self):
        self.assertFalse(self.sw.probe_rays(None)["success"])

    def test_section_unnamed_body(self):
        with patch.object(self.sw,"_probe_single_ray",return_value={"point_m":(.01,0,0)}):
            result = self.sw.probe_section(n_rays=1,unit="mm")
        self.assertTrue(result["data"]["rays"][0]["hit"])
        self.assertEqual(result["data"]["bodies"],{})

    def test_missing_endpoints(self):
        points,bbox,count = self.sw._segments_endpoint_check([{}])
        self.assertEqual((points,bbox,count),([],None,1))

    def test_redraw_exception(self):
        self.doc.GraphicsRedraw2.side_effect = RuntimeError("COM")
        self.assertTrue(self.contour()["success"])

    def test_post_creation_clear_exception(self):
        self.doc.ClearSelection2.side_effect = RuntimeError("COM")
        self.assertTrue(self.contour()["success"])

    def test_partial_unknown_closure(self):
        self.sketch.GetSketchContours = lambda: None
        self.assertTrue(self.contour(close=False)["success"])

    def test_orientation_exception(self):
        self.sw._auto_normal_to.side_effect = RuntimeError("COM")
        self.assertFalse(self.contour()["success"])

    def test_add_to_db_setup_failure(self):
        class Manager:
            ActiveSketch = self.sketch
            CreateLine = Mock()
            @property
            def AddToDB(self):
                raise RuntimeError("COM")
        self.doc.SketchManager = Manager()
        self.assertFalse(self.contour()["success"])
        self.doc.SketchManager.CreateLine.assert_not_called()

    def test_add_to_db_restore_failure(self):
        class Manager:
            ActiveSketch = self.sketch
            CreateLine = Mock(return_value=object())
            @property
            def AddToDB(self):
                return False
            @AddToDB.setter
            def AddToDB(self,value):
                if not value:
                    raise RuntimeError("restore failed")
        self.doc.SketchManager = Manager()
        result = self.contour()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["segments_created"],3)
        self.assertTrue(any("restore AddToDB" in e for e in result["data"]["errors"]))

    def test_selected_face_metadata_missing(self):
        self.doc.SelectionManager = NS(GetSelectedObject6=lambda *args: None)
        with patch.object(gp, "select_by_ray", return_value=True):
            result = self.sw.select_face_by_ray([0,0,0],[1,0,0],mark=8)
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["body_name"])
        self.assertEqual(result["data"]["mark"],8)

    def test_selected_face_without_body(self):
        face = NS(GetBody=lambda: None)
        self.doc.SelectionManager = NS(GetSelectedObject6=lambda *args: face)
        with patch.object(gp, "select_by_ray", return_value=True):
            result = self.sw.select_face_by_ray([0,0,0],[1,0,0],append=True)
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["body_name"])
        self.doc.ClearSelection2.assert_not_called()

    def test_sketch_name_lookup_exception(self):
        original = gp.com_get
        def get(obj, name, *args, **kwargs):
            if obj is self.sketch and name == "Name":
                raise RuntimeError("name unavailable")
            return original(obj, name, *args, **kwargs)
        with patch.object(gp, "com_get", side_effect=get):
            result = self.contour()
        self.assertTrue(result["success"], result)
        self.assertIsNone(result["data"]["sketch_name"])
        self.assertEqual(result["data"]["segments_created"],3)
        self.assertFalse(self.manager.AddToDB)

    def test_unknown_add_to_db_state_prevents_geometry(self):
        self.manager.AddToDB = None
        result = self.contour()
        self.assertFalse(result["success"])
        self.assertIn("Original AddToDB state is unavailable", result["message"])
        self.assertIsNone(self.manager.AddToDB)
        self.manager.CreateLine.assert_not_called()
        self.manager.CreateArc.assert_not_called()
        self.manager.CreateCenterLine.assert_not_called()

    def test_enabled_add_to_db_state_restored(self):
        self.manager.AddToDB = True
        def create(*args):
            self.assertFalse(self.manager.AddToDB)
            return object()
        self.manager.CreateLine.side_effect = create
        result = self.contour(add_to_db=False)
        self.assertTrue(result["success"], result)
        self.assertTrue(self.manager.AddToDB)
        self.assertEqual(self.manager.CreateLine.call_count, 3)
