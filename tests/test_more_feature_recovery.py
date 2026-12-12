import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import more_features as mf
from test_v6 import FakeSolidAutomation


class MoreFeatureRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.feat=NS(Name="Feature1",GetFaces=[object()])
        self.fm=Mock()
        for name in ("FeatureRevolve2","FeatureFillet3","InsertFeatureChamfer","FeatureLinearPattern5","FeatureCircularPattern5","InsertMirrorFeature2","InsertRefPlane"):
            getattr(self.fm,name).return_value=self.feat
        for obj,name,value in [(self.sw,"ensure_features_not_frozen",{}),(self.sw,"_typed_fm",self.fm),(mf,"detect_modal_dialog",{"modal":False}),(mf,"select_by_id2",True)]:
            p=patch.object(obj,name,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def test_disconnected_operations(self):
        error={"success":False}
        self.sw.get_active_doc=lambda:(None,error)
        for name,args in [("revolve_boss",()),("shell",()),("reference_plane",()),("reference_axis",()),("fillet_edges",()),("chamfer_edges",()),("linear_pattern",(["A"],)),("circular_pattern",(["A"],)),("mirror_feature",()),("export_file",("x.step",)),("_export_file_core",("x.step",))]:
            with self.subTest(name=name):
                self.assertIs(getattr(self.sw,name)(*args),error)

    def test_outer_com_exceptions(self):
        self.sw.get_active_doc=Mock(side_effect=RuntimeError("COM"))
        for name,args in [("revolve_boss",()),("shell",()),("reference_plane",()),("reference_axis",()),("fillet_edges",()),("chamfer_edges",()),("linear_pattern",(["A"],)),("circular_pattern",(["A"],)),("mirror_feature",()),("export_file",("x.step",)),("_export_file_core",("x.step",))]:
            with self.subTest(name=name):
                self.assertFalse(getattr(self.sw,name)(*args)["success"])

    def test_revolve_invalid_combinations(self):
        for kw in ({"thin_type":"bad"},{"thin_type":"two_direction"},{"both_directions":True,"mid_plane":True},{"angle2":30},{"both_directions":True},{"both_directions":True,"angle":300,"angle2":90}):
            self.assertFalse(self.sw.revolve_boss(**kw)["success"])
        self.fm.FeatureRevolve2.assert_not_called()

    def test_revolve_missing_sketch(self):
        self.sw.last_sketch=None
        self.assertFalse(self.sw.revolve_boss()["success"])

    def test_revolve_axis_failure(self):
        mf.select_by_id2.side_effect=[True,False,False]
        self.assertFalse(self.sw.revolve_boss(axis_name="Axis")["success"])
        self.fm.FeatureRevolve2.assert_not_called()

    def test_revolve_api_failure(self):
        self.fm.FeatureRevolve2.side_effect=RuntimeError("revolve")
        result=self.sw.revolve_boss()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"revolve")

    def test_revolve_two_direction_thin(self):
        result=self.sw.revolve_boss(angle=90,angle2=45,both_directions=True,thin=True,thin_type="two_direction",thin_thickness2=2,unit="mm")
        self.assertTrue(result["success"],result)
        args=self.fm.FeatureRevolve2.call_args.args
        self.assertFalse(args[0])
        self.assertEqual(args[14],3)
        self.assertAlmostEqual(args[16],.002)

    def test_shell_wrong_feature_type(self):
        self.doc.InsertFeatureShell=Mock(return_value=True)
        self.doc.FeatureByPositionReverse=lambda i:NS(GetTypeName2="Boss")
        self.assertFalse(self.sw.shell()["success"])

    def test_shell_api_exception(self):
        self.doc.InsertFeatureShell=Mock(side_effect=RuntimeError("shell"))
        result=self.sw.shell()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"shell")

    def test_ray_selection_exception(self):
        self.assertEqual(self.sw._select_entities_by_rays(self.doc,[{}],1),(0,[0]))

    def test_all_rays_miss(self):
        with patch.object(self.sw,"_select_entities_by_rays",return_value=(0,[0])):
            for method,kw in [(self.sw.shell,{"face_rays":[{}]}),(self.sw.fillet_edges,{"edge_rays":[{}]}),(self.sw.chamfer_edges,{"edge_rays":[{}]})]:
                self.assertFalse(method(**kw)["success"])

    def test_partial_rays_rejected(self):
        with patch.object(self.sw,"_select_entities_by_rays",return_value=(1,[1])):
            for method,kw in [(self.sw.shell,{"face_rays":[{},{}]}),(self.sw.fillet_edges,{"edge_rays":[{},{}]}),(self.sw.chamfer_edges,{"edge_rays":[{},{}]})]:
                result=method(**kw)
                self.assertFalse(result["success"])
                self.assertEqual(result["data"]["missed_indices"],[1])

    def test_plane_api_exception(self):
        self.fm.InsertRefPlane.side_effect=RuntimeError("plane")
        with patch.object(self.sw,"_select_plane_or_face",return_value=True):
            result=self.sw.reference_plane(source="Front Plane")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"plane")

    def test_axis_api_rejected(self):
        self.doc.InsertAxis2=Mock(return_value=False)
        self.assertFalse(self.sw.reference_axis(["Front Plane"])["success"])

    def test_axis_api_exception(self):
        self.doc.InsertAxis2=Mock(side_effect=RuntimeError("axis"))
        result=self.sw.reference_axis(["Front Plane"])
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"axis")

    def test_axis_selection_failure(self):
        mf.select_by_id2.return_value=False
        self.assertFalse(self.sw.reference_axis(["A:EDGE"])["success"])

    def test_fillet_api_exception(self):
        self.fm.FeatureFillet3.side_effect=RuntimeError("fillet")
        result=self.sw.fillet_edges()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"fillet")

    def test_chamfer_api_exception(self):
        self.fm.InsertFeatureChamfer.side_effect=RuntimeError("chamfer")
        result=self.sw.chamfer_edges()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"chamfer")

    def test_chamfer_invalid_parameters(self):
        for kw in ({"chamfer_type":"bad"},{"chamfer_type":"distance_distance"},{"distance2":2}):
            self.assertFalse(self.sw.chamfer_edges(**kw)["success"])
        self.fm.InsertFeatureChamfer.assert_not_called()

    def test_linear_direction2_missing(self):
        with patch.object(self.sw,"_select_direction",return_value=True):
            self.assertFalse(self.sw.linear_pattern(["A"],count2=2)["success"])
        self.fm.FeatureLinearPattern5.assert_not_called()

    def test_linear_api_exception(self):
        self.fm.FeatureLinearPattern5.side_effect=RuntimeError("linear")
        with patch.object(self.sw,"_select_direction",return_value=True),patch.object(self.sw,"_select_features",return_value=True):
            result=self.sw.linear_pattern(["A"])
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"linear")

    def test_circular_restore_selection_failure(self):
        self.fm.FeatureCircularPattern5.return_value=None
        with patch.object(self.sw,"_select_direction",side_effect=[True,False]),patch.object(self.sw,"_select_features",return_value=True):
            result=self.sw.circular_pattern(["A"])
        self.assertFalse(result["success"])
        self.assertIn("restore pattern selections",result["message"])
        self.fm.FeatureCircularPattern5.assert_called_once()

    def test_circular_api_exception(self):
        self.fm.FeatureCircularPattern5.side_effect=RuntimeError("circular")
        with patch.object(self.sw,"_select_direction",return_value=True),patch.object(self.sw,"_select_features",return_value=True):
            result=self.sw.circular_pattern(["A"],geometry_pattern=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"circular")

    def test_mirror_body_selection_exception(self):
        self.sw._find_body=lambda *a:NS(Select2=Mock(side_effect=RuntimeError("body")))
        with patch.object(self.sw,"_mark_seldata",return_value=object()),patch.object(self.sw,"resolve_plane_name",return_value="Front Plane"):
            result=self.sw.mirror_feature(mirror_plane="Front Plane",mirror_bodies=["A"])
        self.assertFalse(result["success"])
        self.fm.InsertMirrorFeature2.assert_not_called()

    def test_mirror_api_exception(self):
        self.fm.InsertMirrorFeature2.side_effect=RuntimeError("mirror")
        with patch.object(self.sw,"resolve_plane_name",return_value="Front Plane"),patch.object(self.sw,"_select_features",return_value=True):
            result=self.sw.mirror_feature(mirror_plane="Front Plane",seed_features=["A"])
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"mirror")

    def test_invalid_direction_ray(self):
        self.assertFalse(self.sw._select_direction(self.doc,{},None,1,"mm"))
        self.assertFalse(self.sw._select_direction(self.doc,{"origin":[0,0,0]},None,1,"mm"))

    def test_feature_selection_fallback_failure(self):
        self.sw._find_feature=lambda *a:NS(Select2=Mock(side_effect=RuntimeError("select")))
        mf.select_by_id2.return_value=False
        with patch.object(self.sw,"_mark_seldata",return_value=object()):
            self.assertFalse(self.sw._select_features(self.doc,["A"],4))

    def test_export_invalid_options(self):
        for path,kw in [("x.stl",{"step_ap":242}),("x.step",{"step_ap":999}),("x.step",{"stl":{"binary":True}}),("x.stl",{"stl":{"units":"bad"}}),("x.stl",{"stl":{"quality":"bad"}})]:
            self.assertFalse(self.sw.export_file(path,**kw)["success"])

    def test_export_missing_original_configuration(self):
        self.doc.ConfigurationManager=None
        self.assertFalse(self.sw.export_file("x.step",configuration="Other")["success"])
