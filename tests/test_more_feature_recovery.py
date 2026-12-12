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


class MoreFeatureRemainingTests(unittest.TestCase):
    setUp=MoreFeatureRecoveryTests.setUp

    def test_midplane_selection_failure(self):
        with patch.object(self.sw,"_select_plane_or_face",side_effect=[True,False]):
            result=self.sw._mid_plane(self.doc,"A",None,"B",None,None,"mm")
        self.assertFalse(result["success"])

    def test_midplane_creation_failure(self):
        error={"success":False}
        with patch.object(self.sw,"_select_plane_or_face",return_value=True),patch.object(self.sw,"measure",return_value={"success":True,"data":{"distance":.02}}),patch.object(self.sw,"reference_plane",return_value=error):
            self.assertIs(self.sw._mid_plane(self.doc,"A",None,"B",None,None,"mm"),error)

    def test_midplane_both_sides_fail(self):
        with patch.object(self.sw,"_select_plane_or_face",return_value=True),patch.object(self.sw,"measure",return_value={"success":True,"data":{"distance":.02}}),patch.object(self.sw,"reference_plane",return_value={"success":True,"data":{"feature_name":"Plane"}}),patch.object(self.sw,"delete_feature",return_value={"success":True}) as delete:
            result=self.sw._mid_plane(self.doc,"A",None,"B",None,None,"mm")
        self.assertFalse(result["success"])
        self.assertEqual(delete.call_count,2)

    def test_revolve_sketch_close_exception(self):
        self.doc.SketchManager.ActiveSketch=object()
        self.doc.SketchManager.InsertSketch=Mock(side_effect=RuntimeError("close"))
        self.assertTrue(self.sw.revolve_boss()["success"])

    def test_circular_axis_missing(self):
        with patch.object(self.sw,"_select_direction",return_value=False):
            self.assertFalse(self.sw.circular_pattern(["A"])["success"])

    def test_circular_seed_missing(self):
        with patch.object(self.sw,"_select_direction",return_value=True),patch.object(self.sw,"_select_features",return_value=False):
            self.assertFalse(self.sw.circular_pattern(["A"])["success"])

    def test_mirror_ray_miss(self):
        with patch.object(mf,"select_by_ray",return_value=False):
            self.assertFalse(self.sw.mirror_feature(mirror_face_ray={"origin":[0,0,0],"direction":[0,0,1]})["success"])

    def test_mirror_missing_body(self):
        self.sw._find_body=lambda *a:None
        with patch.object(self.sw,"resolve_plane_name",return_value="Plane"):
            self.assertFalse(self.sw.mirror_feature(mirror_plane="Plane",mirror_bodies=["A"])["success"])

    def test_mirror_missing_seed(self):
        with patch.object(self.sw,"resolve_plane_name",return_value="Plane"),patch.object(self.sw,"_select_features",return_value=False):
            self.assertFalse(self.sw.mirror_feature(mirror_plane="Plane",seed_features=["A"])["success"])

    def test_direction_all_named_types_miss(self):
        mf.select_by_id2.return_value=False
        self.assertFalse(self.sw._select_direction(self.doc,None,"A",1,"mm"))

    def test_feature_selection_fallback_success(self):
        self.sw._find_feature=lambda *a:NS(Select2=lambda *a:False)
        with patch.object(self.sw,"_mark_seldata",return_value=object()):
            self.assertTrue(self.sw._select_features(self.doc,["A"],4))

    def test_skip_definition_exception(self):
        self.sw._find_feature=lambda *a:NS(GetDefinition=object())
        with patch.object(mf,"typed",side_effect=RuntimeError("definition")):
            result=self.sw._apply_skipped_instances(self.doc,"Pattern",[[1,0]])
        self.assertEqual(result,{"verified":False,"error":"definition"})


class ExportRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.ints={75:203,78:1,211:0}
        self.toggles={69:False}
        self.app=NS(GetUserPreferenceIntegerValue=lambda p:self.ints.get(p),GetUserPreferenceToggle=lambda p:self.toggles.get(p),SetUserPreferenceIntegerValue=Mock(side_effect=self.ints.__setitem__),SetUserPreferenceToggle=Mock(side_effect=self.toggles.__setitem__))
        self.sw._sw_app=self.app
        self.doc.ConfigurationManager=NS(ActiveConfiguration=NS(Name="Default"))

    def test_configuration_switch_rejected(self):
        error={"success":False}
        with patch.object(self.sw,"activate_configuration",return_value=error) as activate:
            self.assertIs(self.sw.export_file("x.step",configuration="Other"),error)
        self.assertEqual([c.args for c in activate.call_args_list],[("Other",),("Default",)])

    def test_same_configuration_no_switch(self):
        with patch.object(self.sw,"activate_configuration") as activate,patch.object(self.sw,"_export_file_core",return_value={"success":True}):
            result=self.sw.export_file("x.step",configuration="Default")
        activate.assert_not_called()
        self.assertEqual(result["data"]["options"],{"configuration":"Default"})

    def test_step_preference_restored(self):
        def export(*a):
            self.assertEqual(self.ints[75],242)
            return {"success":True}
        with patch.object(self.sw,"_export_file_core",side_effect=export):
            result=self.sw.export_file("x.step",step_ap=242)
        self.assertEqual(result["data"]["options"],{"step_ap":242})
        self.assertEqual(self.ints[75],203)

    def test_integer_preference_rejected(self):
        self.app.SetUserPreferenceIntegerValue.side_effect=None
        with patch.object(self.sw,"_export_file_core") as export:
            self.assertFalse(self.sw.export_file("x.step",step_ap=242)["success"])
        export.assert_not_called()

    def test_toggle_unreadable(self):
        self.toggles.clear()
        with patch.object(self.sw,"_export_file_core") as export:
            self.assertFalse(self.sw.export_file("x.stl",stl={"binary":True})["success"])
        export.assert_not_called()
        self.app.SetUserPreferenceToggle.assert_not_called()

    def test_toggle_rejected(self):
        self.app.SetUserPreferenceToggle.side_effect=None
        self.assertFalse(self.sw.export_file("x.stl",stl={"binary":True})["success"])

    def test_stl_preferences_restored(self):
        options={"binary":True,"quality":"fine","units":"cm"}
        def export(*a):
            self.assertEqual(self.ints[78],2)
            self.assertEqual(self.ints[211],1)
            self.assertTrue(self.toggles[69])
            return {"success":True}
        with patch.object(self.sw,"_export_file_core",side_effect=export):
            result=self.sw.export_file("x.stl",stl=options)
        self.assertEqual(result["data"]["options"],{"stl":options})
        self.assertEqual(self.ints,{75:203,78:1,211:0})
        self.assertFalse(self.toggles[69])

    def test_no_options_success(self):
        with patch.object(self.sw,"_export_file_core",return_value={"success":True}):
            self.assertEqual(self.sw.export_file("x.step"),{"success":True})

    def test_integer_restore_exception(self):
        self.app.SetUserPreferenceIntegerValue.side_effect=[None,RuntimeError("restore")]
        self.app.GetUserPreferenceIntegerValue=lambda p:next(self.values)
        self.values=iter([203,242])
        with patch.object(self.sw,"_export_file_core",return_value={"success":True}):
            self.assertTrue(self.sw.export_file("x.step",step_ap=242)["success"])

    def test_toggle_restore_exception(self):
        self.app.SetUserPreferenceToggle.side_effect=[None,RuntimeError("restore")]
        self.values=iter([False,True])
        self.app.GetUserPreferenceToggle=lambda p:next(self.values)
        with patch.object(self.sw,"_export_file_core",return_value={"success":True}):
            self.assertTrue(self.sw.export_file("x.stl",stl={"binary":True})["success"])

    def test_configuration_restore_exception(self):
        with patch.object(self.sw,"activate_configuration",side_effect=[{"success":True},RuntimeError("restore")]),patch.object(self.sw,"_export_file_core",return_value={"success":True}):
            self.assertTrue(self.sw.export_file("x.step",configuration="Other")["success"])

    def test_export_fallback_creates_directory_and_file(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        self.doc.Extension.SaveAs=Mock(side_effect=RuntimeError("primary"))
        def save(path,*args):
            Path(path).write_bytes(b"STEP")
            return True
        self.doc.SaveAs3=save
        with TemporaryDirectory() as tmp,patch.object(mf.win32com.client,"VARIANT",side_effect=lambda t,v:NS(value=v)):
            result=self.sw._export_file_core(str(Path(tmp)/"nested"/"x.step"))
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["size_bytes"],4)

    def test_both_export_apis_fail(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        self.doc.Extension.SaveAs=Mock(side_effect=RuntimeError("primary"))
        self.doc.SaveAs3=Mock(side_effect=RuntimeError("fallback"))
        with TemporaryDirectory() as tmp,patch.object(mf.win32com.client,"VARIANT",side_effect=lambda t,v:NS(value=v)):
            self.assertFalse(self.sw._export_file_core(str(Path(tmp)/"x.step"))["success"])

    def test_empty_export_rejected(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        def save(path,*args):
            Path(path).touch()
            return True
        self.doc.Extension.SaveAs=save
        with TemporaryDirectory() as tmp,patch.object(mf.win32com.client,"VARIANT",side_effect=lambda t,v:NS(value=v)):
            result=self.sw._export_file_core(str(Path(tmp)/"x.step"))
        self.assertFalse(result["success"])
        self.assertIn("empty file",result["message"])


class MoreFeatureCompletionTests(unittest.TestCase):
    setUp=MoreFeatureRecoveryTests.setUp

    def test_axis_without_entities(self):
        self.doc.InsertAxis2=Mock()
        result=self.sw.reference_axis([])
        self.assertFalse(result["success"])
        self.assertIn("No defining entities",result["message"])
        self.doc.InsertAxis2.assert_not_called()

    def test_axis_requested_name(self):
        axis=NS(Name="Axis1",GetTypeName2="RefAxis")
        self.doc.InsertAxis2=Mock(return_value=True)
        self.doc.FeatureByPositionReverse=lambda i:axis
        result=self.sw.reference_axis(["Front Plane"],feature_name="DriveAxis")
        self.assertTrue(result["success"],result)
        self.assertEqual(axis.Name,"DriveAxis")
        self.assertEqual(result["data"]["feature_name"],"DriveAxis")

    def test_chamfer_partial_selection_explicitly_allowed(self):
        with patch.object(self.sw,"_select_entities_by_rays",return_value=(1,[1])):
            result=self.sw.chamfer_edges(edge_rays=[{},{}],require_all_selections=False)
        self.fm.InsertFeatureChamfer.assert_called_once()
        self.assertTrue(result["success"],result)

    def test_linear_verified_skips(self):
        skips=[[1,0]]
        verified={"verified":True,"requested":skips,"skipped_count":1,"error":None}
        with patch.object(self.sw,"_select_direction",return_value=True),patch.object(self.sw,"_select_features",return_value=True),patch.object(self.sw,"_apply_skipped_instances",return_value=verified) as apply:
            result=self.sw.linear_pattern(["Seed"],skip_instances=skips)
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["skipped_instances"],verified)
        apply.assert_called_once()

    def test_skipped_count_array_fallback(self):
        definition=NS()
        after=NS(SkippedItemArray=[1],GetSkippedItemCount=-1)
        feat=NS(GetDefinition=definition,ModifyDefinition=Mock())
        self.sw._find_feature=lambda *a:feat
        with patch.object(mf,"typed",side_effect=[definition,after]),patch.object(mf.win32com.client,"VARIANT",side_effect=lambda t,v:NS(value=v)):
            result=self.sw._apply_skipped_instances(self.doc,"Pattern",[[1,0]])
        self.assertTrue(result["verified"],result)
        self.assertEqual(result["skipped_count"],1)
        self.assertEqual(definition.SkippedItemArray.value,[1,0])
        feat.ModifyDefinition.assert_called_once()

    def test_mirror_without_plane_or_ray(self):
        result=self.sw.mirror_feature(seed_features=["Seed"])
        self.assertFalse(result["success"])
        self.assertIn("mirror plane/face",result["message"])
        self.fm.InsertMirrorFeature2.assert_not_called()

    def test_mark_selection_data_delegation(self):
        marker=NS(Mark=4)
        with patch("solidworks_mcp.automation.com_utils.create_select_data",return_value=marker) as create:
            self.assertIs(self.sw._mark_seldata(self.doc,4),marker)
        create.assert_called_once_with(self.doc,4)
