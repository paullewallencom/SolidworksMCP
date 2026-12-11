import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import advanced_features as af
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class AdvancedFeatureManagementTests(unittest.TestCase):
    def setUp(self):
        self.doc=FakeSolidDoc()
        self.sw=FakeSolidAutomation(self.doc)
        for name in ("_rename_feature_safe","_delete_feature_object","_find_last_sketch"):
            if hasattr(af.AdvancedFeatureOperations,name):
                setattr(self.sw,name,getattr(af.AdvancedFeatureOperations,name).__get__(self.sw))
        self.feature=NS(Name="Boss",GetTypeName2="Extrusion",GetFaces=[NS(GetBox=[0,0,0,.01,.02,.03])],GetNextFeature=None,GetFirstSubFeature=None,GetChildren=[],IsSuppressed=False,Select2=Mock(return_value=True))
        self.doc.FirstFeature=self.feature

    def test_walk_subfeatures(self):
        sub=NS(Name="Sketch",GetNextSubFeature=None)
        self.feature.GetFirstSubFeature=sub
        self.assertEqual(self.sw._feature_names(self.doc),["Boss","Sketch"])
        self.assertIs(self.sw._find_feature(self.doc,"Sketch"),sub)
        self.assertEqual(list(self.sw._walk_features(self.doc,False)),[self.feature])

    def test_bbox(self):
        self.assertEqual(self.sw._feature_bbox(self.feature,"mm"),{"min":[0,0,0],"max":[10,20,30]})
        self.feature.GetFaces=[]
        self.assertIsNone(self.sw._feature_bbox(self.feature,"mm"))

    def test_bbox_union(self):
        self.feature.GetFaces.append(NS(GetBox=[-.01,0,0,.02,.01,.04]))
        self.assertEqual(self.sw._feature_bbox(self.feature,"mm"),{"min":[-10,0,0],"max":[20,20,40]})

    def test_rename_collision(self):
        self.feature.GetNextFeature=NS(Name="Rail",GetNextFeature=None)
        result=self.sw.rename_feature("Boss","Rail")
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["actual_name"],"Rail_2")

    def test_rename_missing(self):
        self.assertFalse(self.sw.rename_feature("missing","Rail")["success"])

    def test_rename_same(self):
        self.assertTrue(self.sw.rename_feature("Boss","Boss")["success"])

    def test_dry_run(self):
        self.feature.GetChildren=[NS(Name="Cut"),NS(Name=None)]
        result=self.sw.delete_feature("Boss",dry_run=True)
        self.assertEqual(result["data"]["dependents"],["Cut"])
        self.feature.Select2.assert_not_called()

    def test_delete_missing(self):
        self.assertFalse(self.sw.delete_feature("missing")["success"])

    def test_delete_success(self):
        self.doc.Extension.DeleteSelection2=Mock(return_value=True)
        self.assertTrue(self.sw.delete_feature("Boss")["success"])
        self.doc.Extension.DeleteSelection2.assert_called_once_with(0)

    def test_delete_selection_failure(self):
        self.feature.Select2.return_value=False
        with patch.object(af,"select_by_id2",return_value=False):
            self.assertFalse(self.sw.delete_feature("Boss")["success"])

    def test_delete_fallback(self):
        self.doc.Extension.DeleteSelection2=Mock(return_value=False)
        self.doc.EditDelete=lambda:setattr(self.doc,"FirstFeature",None)
        self.assertTrue(self.sw.delete_feature("Boss")["success"])

    def test_feature_status(self):
        self.assertTrue(self.sw.get_feature_status("Boss")["data"]["alive"])
        self.feature.GetFaces=[]
        self.assertFalse(self.sw.get_feature_status("Boss")["data"]["alive"])
        self.feature.GetTypeName2="ProfileFeature"
        self.assertTrue(self.sw.get_feature_status("Boss")["data"]["alive"])
        self.feature.IsSuppressed=True
        self.assertTrue(self.sw.get_feature_status("Boss")["data"]["suppressed"])
        self.assertFalse(self.sw.get_feature_status("missing")["success"])

    def test_profile_selection(self):
        with patch.object(af,"select_by_id2",return_value=True) as select:
            name,error=self.sw._prepare_profile_selection(self.doc,"Sketch1")
        self.assertIsNone(error)
        self.assertEqual(name,"Sketch1")
        select.assert_called_once_with(self.doc,"Sketch1","SKETCH",mark=0)

    def test_profile_selection_failure(self):
        with patch.object(af,"select_by_id2",return_value=False):
            _,error=self.sw._prepare_profile_selection(self.doc,"Sketch1")
        self.assertFalse(error["success"])

    def test_active_sketch_stuck(self):
        self.doc.SketchManager=NS(ActiveSketch=NS(),InsertSketch=Mock())
        with patch.object(af,"select_by_id2") as select:
            _,error=self.sw._prepare_profile_selection(self.doc,"Sketch1")
        self.assertFalse(error["success"])
        select.assert_not_called()

    def test_active_sketch_identity(self):
        manager=NS(ActiveSketch=NS(GetFeature=NS(Name="Active")))
        manager.InsertSketch=lambda _:setattr(manager,"ActiveSketch",None)
        self.doc.SketchManager=manager
        with patch.object(af,"select_by_id2",return_value=True):
            name,error=self.sw._prepare_profile_selection(self.doc,None)
        self.assertEqual(name,"Active")
        self.assertIsNone(error)

    def test_ray_conversion(self):
        with patch.object(af,"select_by_ray",return_value=True) as select:
            self.assertIsNone(self.sw._select_ray_reference(self.doc,{"origin":[10,20,30],"direction":[0,0,1]},32,"mm"))
        self.assertEqual(select.call_args.args[1],(.01,.02,.03))
        self.assertEqual(select.call_args.kwargs["mark"],32)

    def test_ray_invalid_and_miss(self):
        self.assertFalse(self.sw._select_ray_reference(self.doc,{},1,"mm")["success"])
        with patch.object(af,"select_by_ray",return_value=False):
            self.assertFalse(self.sw._select_ray_reference(self.doc,{"origin":[0,0,0],"direction":[0,0,1]},1,"mm")["success"])

    def test_scope_selection(self):
        body=NS(Select2=Mock(return_value=True))
        with patch.object(self.sw,"_find_body",return_value=body), patch.object(af,"create_select_data",return_value="selection") as create:
            self.assertIsNone(self.sw._select_scope_bodies(self.doc,["Rail"]))
            create.assert_called_once_with(self.doc,mark=8)
            body.Select2.assert_called_once_with(True,"selection")
            body.Select2.return_value=False
            self.assertFalse(self.sw._select_scope_bodies(self.doc,["Rail"])["success"])

    def test_scope_missing(self):
        with patch.object(self.sw,"_find_body",return_value=None):
            self.assertFalse(self.sw._select_scope_bodies(self.doc,["Rail"])["success"])

    def test_flag_search(self):
        params=dict(end_condition="offset_from_surface",start_condition="offset",direction_flip=False,offset_reverse=False,flip_start_offset=False)
        self.assertEqual(len(self.sw._flag_candidates(params)),8)
        with patch.object(self.sw,"_create_extrusion_feature",side_effect=[{"success":False,"message":"failed"},{"success":True,"message":"ok","data":{"feature_bbox":{"min":[0,0,0]}}}]):
            result=self.sw._create_with_flag_search(False,"Sketch",params,"mm")
        self.assertTrue(result["success"])
        self.assertEqual(len(result["data"]["auto_flags_attempts"]),2)
        self.assertTrue(result["data"]["chosen_flags"]["flip_start_offset"])
        self.assertFalse(params["flip_start_offset"])

    def test_flag_search_exhausted(self):
        params=dict(end_condition="blind",start_condition="sketch_plane",direction_flip=False,offset_reverse=False,flip_start_offset=False)
        with patch.object(self.sw,"_create_extrusion_feature",return_value={"success":False,"message":"failed"}):
            result=self.sw._create_with_flag_search(True,"Sketch",params,"mm")
        self.assertFalse(result["success"])
        self.assertEqual(len(result["data"]["auto_flags_attempts"]),2)

    def test_invalid_extrusion_parameters(self):
        for args in ({"end_condition":"invalid"},{"start_condition":"invalid"},{"draft_angle_deg":90},{"depth2":-1},{"depth2":1,"end_condition":"through_all"},{"draft_angle2_deg":90},{"draft_angle2_deg":2}):
            with self.subTest(args=args):
                self.assertFalse(self.sw.advanced_extrude(**args)["success"])
