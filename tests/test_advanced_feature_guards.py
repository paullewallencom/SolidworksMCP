import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import advanced_features as af
from test_v6 import FakeSolidAutomation


class AdvancedFeatureGuardTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.feat=NS(Name="Boss1",GetFaces=[NS(GetBox=[0,0,0,.01,.02,.03])])
        self.fm=Mock()
        self.fm.FeatureExtrusion3.return_value=self.feat
        self.fm.FeatureCut4.return_value=self.feat
        for obj,name,value in [
            (af,"typed",self.fm),
            (af,"detect_modal_dialog",{"modal":False}),
            (self.sw,"ensure_features_not_frozen",{}),
            (self.sw,"_prepare_profile_selection",("Sketch1",None)),
            (self.sw,"_body_names",["Rail"]),
        ]:
            p=patch.object(obj,name,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def test_invalid_bbox_before_mutation(self):
        for bounds in ({},{"min":[0,0],"max":[1,1,1]},
                       {"min":[2,0,0],"max":[1,1,1]},
                       {"min":[0,0,0],"max":[1,1,1],"tolerance":-1},
                       {"min":[0,0,0],"max":[float("nan"),1,1]}):
            with self.subTest(bounds=bounds):
                self.assertFalse(self.sw.advanced_extrude(expected_bbox=bounds)["success"])
        self.fm.FeatureExtrusion3.assert_not_called()

    def test_missing_bbox_rolls_back(self):
        self.feat.GetFaces=[NS(GetBox=None)]
        result=self.sw.advanced_extrude(expected_bbox={"min":[0,0,0],"max":[50,50,50]},unit="mm")
        self.assertFalse(result["success"],result)
        self.assertTrue(result["data"]["feature_deleted"])
        self.assertEqual(self.sw.deleted_features,["Boss1"])

    def test_outside_bbox_rolls_back(self):
        result=self.sw.advanced_extrude(expected_bbox={"min":[0,0,0],"max":[1,1,1]},unit="mm")
        self.assertFalse(result["success"],result)
        self.assertTrue(result["data"]["feature_deleted"])

    def test_inside_bbox(self):
        result=self.sw.advanced_extrude(expected_bbox={"min":[0,0,0],"max":[50,50,50]},unit="mm")
        self.assertTrue(result["success"],result)

    def test_dead_feature(self):
        self.feat.GetFaces=[]
        result=self.sw.advanced_extrude()
        self.assertFalse(result["success"],result)
        self.assertTrue(result["data"]["dead_feature_deleted"])

    def test_api_exception(self):
        self.fm.FeatureExtrusion3.side_effect=RuntimeError("COM failure")
        result=self.sw.advanced_extrude()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"COM failure")

    def test_unexpected_merge(self):
        self.sw._body_names.side_effect=[["Rail","Deck"],["Rail"]]
        result=self.sw.advanced_extrude(expected_merge_bodies=[])
        self.assertFalse(result["success"],result)
        self.assertEqual(result["data"]["unexpected_merged"],["Deck"])

    def test_allowed_merge(self):
        self.sw._body_names.side_effect=[["Rail","Deck"],["Rail"]]
        result=self.sw.advanced_extrude(expected_merge_bodies=["Deck"])
        self.assertTrue(result["success"],result)

    def test_missing_reference(self):
        self.assertFalse(self.sw.advanced_extrude(end_condition="up_to_surface")["success"])
        self.assertFalse(self.sw.advanced_cut(start_condition="surface")["success"])
        self.fm.FeatureExtrusion3.assert_not_called()
        self.fm.FeatureCut4.assert_not_called()

    def test_reference_selection_error(self):
        error={"success":False,"message":"miss"}
        ray={"origin":[0,0,0],"direction":[0,0,1]}
        with patch.object(self.sw,"_select_ray_reference",return_value=error):
            self.assertIs(self.sw.advanced_extrude(end_condition="up_to_surface",ref_face_ray=ray),error)
            self.assertIs(self.sw.advanced_cut(start_condition="surface",start_face_ray=ray),error)

    def test_abort_flag_search_after_failed_cleanup(self):
        for data in ({"feature_deleted":False},{"dead_feature_deleted":False},
                     {"scope_feature_rename_rollback_failures":[{"reason":"failed"}]}):
            with self.subTest(data=data):
                with patch.object(self.sw,"_create_extrusion_feature",return_value={"success":False,"message":"failed","data":dict(data)}) as create:
                    params=dict(end_condition="blind",start_condition="sketch_plane",direction_flip=False,offset_reverse=False,flip_start_offset=False)
                    result=self.sw._create_with_flag_search(False,"Sketch1",params,"mm")
                self.assertTrue(result["data"]["auto_flags_aborted"])
                create.assert_called_once()

    def test_actual_flag_search_aborts_on_dead_feature(self):
        self.feat.GetFaces=[]
        with patch.object(self.sw,"_delete_feature_object",return_value=False):
            result=self.sw.advanced_extrude(auto_flags=True)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["auto_flags_aborted"])
        self.fm.FeatureExtrusion3.assert_called_once()


class FeatureManagementGuardTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeSolidAutomation()
        self.doc = self.sw.doc
        self.ops = af.AdvancedFeatureOperations

    def test_tree_without_subfeatures(self):
        second = NS(Name="B")
        first = NS(Name="A",GetNextFeature=lambda:second,GetFirstSubFeature=lambda:NS(Name="child"))
        self.assertEqual(list(self.sw._walk_features(NS(FirstFeature=first),False)),[first,second])

    def test_bbox_invalid_faces(self):
        self.assertIsNone(self.sw._feature_bbox_m(NS(GetFaces=lambda:[NS(GetBox=lambda:[1,2])])))

    def test_bbox_read_exception(self):
        with patch.object(af,"com_get",side_effect=[[object()],RuntimeError("box")]):
            self.assertIsNone(self.sw._feature_bbox_m(object()))

    def test_rename_same_name(self):
        self.assertEqual(self.ops._rename_feature_safe(self.sw,self.doc,NS(Name="A"),"A"),("A",None))

    def test_rename_collision_multiple_suffixes(self):
        self.sw._feature_names = lambda d:["A","B","B_2"]
        actual,warning = self.ops._rename_feature_safe(self.sw,self.doc,NS(Name="A"),"B")
        self.assertEqual(actual,"B_3")
        self.assertIn("already exists",warning)

    def test_rename_readonly(self):
        class Feature:
            @property
            def Name(self):
                return "A"
        self.sw._feature_names = lambda d:[]
        actual,warning = self.ops._rename_feature_safe(self.sw,self.doc,Feature(),"B")
        self.assertEqual(actual,"A")
        self.assertIn("did not stick",warning)

    def test_select_feature_fallback(self):
        doc = NS(ClearSelection2=Mock(side_effect=RuntimeError("clear")))
        feat = NS(Select2=Mock(side_effect=RuntimeError("select")))
        with patch.object(af,"select_by_id2",side_effect=[False,False,False,True]) as select:
            self.assertTrue(self.sw._select_feature(doc,feat,"A"))
            self.assertEqual(select.call_args.args[-1],"REFAXIS")

    def test_delete_selection_failure(self):
        self.sw._select_feature = Mock(return_value=False)
        self.assertFalse(self.ops._delete_feature_object(self.sw,self.doc,NS(),"A"))

    def test_delete_fallback_exception(self):
        self.sw._select_feature = Mock(return_value=True)
        doc = NS(Extension=NS(DeleteSelection2=Mock(side_effect=RuntimeError("delete"))),EditDelete=Mock(side_effect=RuntimeError("fallback")))
        self.assertFalse(self.ops._delete_feature_object(self.sw,doc,NS(),"A"))

    def test_delete_fallback_feature_remains(self):
        self.sw._select_feature = Mock(return_value=True)
        self.sw._find_feature = lambda *a:NS()
        doc = NS(Extension=NS(DeleteSelection2=lambda *a:False),EditDelete=Mock())
        self.assertFalse(self.ops._delete_feature_object(self.sw,doc,NS(),"A"))

    def test_delete_absorbed_cleanup(self):
        orphan = NS(Name="Sketch",Select2=lambda *a:True)
        feat = NS(GetFirstSubFeature=lambda:orphan)
        self.sw._select_feature = Mock(return_value=True)
        self.sw._find_feature = lambda *a:orphan
        delete = Mock(return_value=True)
        doc = NS(Extension=NS(DeleteSelection2=delete),ClearSelection2=Mock())
        self.assertTrue(self.ops._delete_feature_object(self.sw,doc,feat,"A",True))
        self.assertEqual([c.args for c in delete.call_args_list],[(2,),(0,)])

    def test_delete_absorbed_cleanup_exception(self):
        orphan = NS(Name="Sketch",Select2=Mock(side_effect=RuntimeError("orphan")))
        self.sw._select_feature = Mock(return_value=True)
        self.sw._find_feature = lambda *a:orphan
        doc = NS(Extension=NS(DeleteSelection2=lambda *a:True),ClearSelection2=Mock())
        self.assertTrue(self.ops._delete_feature_object(self.sw,doc,NS(GetFirstSubFeature=lambda:orphan),"A",True))

    def test_dependents_ignore_invalid_names(self):
        self.assertEqual(self.sw._feature_dependents(NS(GetChildren=lambda:[NS(Name=3),NS(Name="B"),NS()])),["B"])

    def test_management_disconnected(self):
        error = {"success":False}
        self.sw.get_active_doc = lambda:(None,error)
        for method,args in [(self.sw.delete_feature,("A",)),(self.sw.rename_feature,("A","B")),(self.sw.get_feature_status,("A",)),(self.sw.advanced_extrude,()),(self.sw.advanced_cut,())]:
            self.assertIs(method(*args),error)

    def test_management_outer_exceptions(self):
        self.sw.get_active_doc = Mock(side_effect=RuntimeError("COM"))
        for method,args in [(self.sw.delete_feature,("A",)),(self.sw.rename_feature,("A","B")),(self.sw.get_feature_status,("A",)),(self.sw.advanced_extrude,()),(self.sw.advanced_cut,())]:
            self.assertFalse(method(*args)["success"])

    def test_rename_does_not_stick(self):
        self.sw._find_feature = lambda *a:NS(Name="A")
        self.sw._rename_feature_safe = lambda *a:("A","failed")
        self.assertFalse(self.sw.rename_feature("A","B")["success"])

    def test_delete_object_failure(self):
        self.sw._find_feature = lambda *a:NS()
        self.sw._delete_feature_object = Mock(return_value=False)
        self.assertFalse(self.sw.delete_feature("A")["success"])

    def test_profile_active_sketch_does_not_close(self):
        doc = NS(SketchManager=NS(ActiveSketch=NS(GetFeature=lambda:NS(Name="Sketch")),InsertSketch=Mock()))
        name,error = self.sw._prepare_profile_selection(doc,None)
        self.assertEqual(name,"Sketch")
        self.assertFalse(error["success"])

    def test_profile_closure_exception(self):
        doc = NS(SketchManager=NS(ActiveSketch=object(),InsertSketch=Mock(side_effect=RuntimeError("close"))))
        name,error = self.sw._prepare_profile_selection(doc,"Sketch")
        self.assertFalse(error["success"])

    def test_profile_clear_selection_failure(self):
        doc = NS(SketchManager=NS(ActiveSketch=None),ClearSelection2=Mock(side_effect=RuntimeError("clear")))
        with patch.object(af,"select_by_id2",return_value=True):
            self.assertEqual(self.sw._prepare_profile_selection(doc,"Sketch"),("Sketch",None))

    def test_invalid_reference_ray(self):
        self.assertFalse(self.sw._select_ray_reference(self.doc,{},1,"mm")["success"])

    def test_scope_body_selection_exception(self):
        self.sw._find_body = lambda *a:NS(Select2=Mock(side_effect=RuntimeError("select")))
        with patch.object(af,"create_select_data",return_value=object()):
            self.assertFalse(self.sw._select_scope_bodies(self.doc,["Body"])["success"])

    def test_flag_search_exhaustion(self):
        self.sw._create_extrusion_feature = Mock(return_value={"success":False,"message":"failed","data":{"feature_bbox":{"min":[0,0,0]},"merged_bodies":["A"]}})
        params = dict(end_condition="offset_from_surface",start_condition="offset",direction_flip=False,offset_reverse=False,flip_start_offset=False)
        result = self.sw._create_with_flag_search(True,"Sketch",params,"mm")
        self.assertFalse(result["success"])
        self.assertEqual(len(result["data"]["auto_flags_attempts"]),8)
        self.assertEqual(result["data"]["auto_flags_attempts"][0]["merged_bodies"],["A"])


class ScopedCutRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeSolidAutomation()
        self.box = [0,0,0,0.01,0.02,0.03]
        self.before = NS(Name="Rail",GetBodyBox=self.box)
        self.after = []
        self.cut_done = False
        self.feat = NS(Name="Cut1",GetFaces=[NS(GetBox=self.box)])
        self.conflict = None
        self.fm = NS(FeatureCut4=self.create_cut)
        self.sw._find_body = self.find_body
        self.sw._get_solid_bodies = lambda d:self.after if self.cut_done else [self.before]
        self.sw._find_feature = lambda d,n:self.conflict if n=="Rail" else None
        for obj,name,value in [(af,"typed",self.fm),(self.sw,"ensure_features_not_frozen",{}),(self.sw,"_prepare_profile_selection",("Sketch1",None)),(self.sw,"_select_scope_bodies",None)]:
            p = patch.object(obj,name,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def create_cut(self,*args):
        self.cut_done = True
        return self.feat

    def find_body(self,doc,name):
        bodies = self.after if self.cut_done else [self.before]
        return next((b for b in bodies if b.Name==name),None)

    def cut(self,**kwargs):
        return self.sw.advanced_cut(scope_bodies=["Rail"],**kwargs)

    def assert_restore_failure(self,reason):
        result = self.cut()
        self.assertFalse(result["success"],result)
        self.assertEqual(result["data"]["scope_name_restore_failures"][0]["reason"],reason)
        self.assertTrue(result["data"]["feature_deleted"])
        self.assertEqual(self.sw.deleted_features,["Cut1"])
        return result

    def test_body_already_named(self):
        self.after = [NS(Name="Rail",GetBodyBox=self.box)]
        result = self.cut()
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["scope_name_restorations"],[])

    def test_body_missing(self):
        self.assert_restore_failure("post_cut_body_not_found")

    def test_body_without_bbox(self):
        self.after = [NS(Name="New",GetBodyBox=None)]
        self.assert_restore_failure("post_cut_body_match_is_ambiguous")

    def test_body_equal_distance(self):
        self.after = [NS(Name=n,GetBodyBox=self.box) for n in ("A","B")]
        self.assert_restore_failure("post_cut_body_match_is_ambiguous")

    def test_body_mixed_measurable_candidates(self):
        self.after = [NS(Name="A",GetBodyBox=self.box),NS(Name="B",GetBodyBox=None)]
        self.assert_restore_failure("post_cut_body_match_is_ambiguous")

    def test_body_unique_best_match(self):
        best = NS(Name="A",GetBodyBox=self.box)
        other = NS(Name="B",GetBodyBox=[1,1,1,2,2,2])
        self.after = [other,best]
        result = self.cut()
        self.assertTrue(result["success"],result)
        self.assertEqual(best.Name,"Rail")
        self.assertEqual(other.Name,"B")

    def readonly_body(self,raises=False):
        box = self.box
        class Body:
            GetBodyBox = box
            @property
            def Name(self):
                return "New"
            @Name.setter
            def Name(self,value):
                if raises:
                    raise RuntimeError("rename denied")
        return Body()

    def test_body_rename_exception(self):
        self.after = [self.readonly_body(True)]
        self.assert_restore_failure("rename denied")

    def test_body_rename_silent_rejection(self):
        self.after = [self.readonly_body()]
        self.assert_restore_failure("rename_did_not_stick")

    def test_blocking_feature_rename_rejected(self):
        self.after = [self.readonly_body()]
        self.conflict = NS(Name="Rail")
        self.sw._rename_feature_safe = lambda *a:("Rail","denied")
        self.assert_restore_failure("blocking_feature_rename_failed")

    def test_body_rename_still_rejected_after_collision(self):
        self.after = [self.readonly_body()]
        self.conflict = NS(Name="Rail")
        result = self.assert_restore_failure("rename_did_not_stick_after_feature_collision_resolution")
        self.assertEqual(self.conflict.Name,"Rail")
        self.assertEqual(result["data"]["scope_feature_rename_rollback_failures"],[])

    def test_body_disappears_after_collision(self):
        self.after = [self.readonly_body()]
        self.conflict = NS(Name="Rail")
        def rename(doc,feat,name):
            feat.Name = name
            self.after = []
            return name,None
        self.sw._rename_feature_safe = rename
        self.assert_restore_failure("post_cut_body_not_found")
        self.assertEqual(self.conflict.Name,"Rail")

    def test_second_body_rename_raises(self):
        self.after = [self.readonly_body()]
        self.conflict = NS(Name="Rail")
        def rename(doc,feat,name):
            feat.Name = name
            self.after = [self.readonly_body(True)]
            return name,None
        self.sw._rename_feature_safe = rename
        self.assert_restore_failure("rename denied")

    def test_feature_rollback_raises(self):
        class Conflict:
            name = "Rail"
            @property
            def Name(self):
                return self.name
            @Name.setter
            def Name(self,value):
                if value=="Rail":
                    raise RuntimeError("rollback denied")
                self.name = value
        self.conflict = Conflict()
        self.after = [self.readonly_body()]
        result = self.assert_restore_failure("rename_did_not_stick_after_feature_collision_resolution")
        self.assertEqual(result["data"]["scope_feature_rename_rollback_failures"][0]["reason"],"rollback denied")

    def test_feature_rollback_silently_rejected(self):
        class Conflict:
            name = "Rail"
            @property
            def Name(self):
                return self.name
            @Name.setter
            def Name(self,value):
                if value!="Rail":
                    self.name = value
        self.conflict = Conflict()
        self.after = [self.readonly_body()]
        result = self.assert_restore_failure("rename_did_not_stick_after_feature_collision_resolution")
        self.assertEqual(result["data"]["scope_feature_rename_rollback_failures"][0]["reason"],"rename_did_not_stick")


class RemainingAdvancedGuardTests(unittest.TestCase):
    setUp = AdvancedFeatureGuardTests.setUp
    def test_two_direction_blind(self):
        result=self.sw.advanced_extrude(depth=10,depth2=5,draft_angle2_deg=3,unit="mm")
        self.assertTrue(result["success"],result)
        args=self.fm.FeatureExtrusion3.call_args.args
        self.assertFalse(args[0])
        self.assertEqual(args[3:5],(af.END_CONDITION_MAP["blind"],)*2)
        self.assertAlmostEqual(args[6],.005)
        self.assertTrue(args[8])

    def test_profile_selection_error(self):
        error={"success":False,"message":"profile missing"}
        self.sw._prepare_profile_selection.return_value=(None,error)
        self.assertIs(self.sw.advanced_extrude(),error)
        self.fm.FeatureExtrusion3.assert_not_called()

    def test_both_reference_selections_succeed(self):
        ray={"origin":[0,0,0],"direction":[0,0,1]}
        with patch.object(self.sw,"_select_ray_reference",return_value=None) as select:
            result=self.sw.advanced_extrude(end_condition="up_to_surface",start_condition="surface",ref_face_ray=ray,start_face_ray=ray)
        self.assertTrue(result["success"],result)
        self.assertEqual(select.call_count,2)

    def test_scope_selection_error(self):
        error={"success":False,"message":"scope missing"}
        with patch.object(self.sw,"_select_scope_bodies",return_value=error):
            self.assertIs(self.sw.advanced_cut(scope_bodies=["Rail"]),error)
        self.fm.FeatureCut4.assert_not_called()

    def test_dynamic_manager_fallback(self):
        self.sw.doc.FeatureManager=self.fm
        with patch.object(af,"typed",return_value=None):
            result=self.sw.advanced_extrude()
        self.assertTrue(result["success"],result)
        self.assertFalse(result["data"]["typed_feature_manager"])

    def test_live_feature_without_bbox(self):
        self.feat.GetFaces=[NS(GetBox=None)]
        result=self.sw.advanced_extrude()
        self.assertTrue(result["success"],result)
        self.assertIsNone(result["data"]["feature_bbox"])


class RemainingManagementGuardTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()

    def test_missing_profile(self):
        self.sw.last_sketch=None
        self.sw._get_sketch_info=lambda d:[]
        doc=NS(SketchManager=NS(ActiveSketch=None),ClearSelection2=Mock())
        name,error=self.sw._prepare_profile_selection(doc,None)
        self.assertIsNone(name)
        self.assertFalse(error["success"])
        self.assertIn("No sketch found",error["message"])

    def test_last_profile_selected(self):
        doc=NS(SketchManager=NS(ActiveSketch=None),ClearSelection2=Mock())
        with patch.object(af,"select_by_id2",return_value=True):
            self.assertEqual(self.sw._prepare_profile_selection(doc,None),("Sketch1",None))

    def test_absorbed_missing_and_unselectable(self):
        orphan=NS(Name="Sketch",Select2=lambda *a:False)
        missing=NS(Name="Missing",GetNextSubFeature=lambda:orphan)
        unnamed=NS(Name="",GetNextSubFeature=lambda:missing)
        feat=NS(GetFirstSubFeature=lambda:unnamed)
        self.sw._select_feature=Mock(return_value=True)
        self.sw._find_feature=lambda d,n:orphan if n=="Sketch" else None
        delete=Mock(return_value=True)
        doc=NS(Extension=NS(DeleteSelection2=delete),ClearSelection2=Mock())
        self.assertTrue(af.AdvancedFeatureOperations._delete_feature_object(self.sw,doc,feat,"A",True))
        delete.assert_called_once_with(2)

    def test_flag_candidates_unique_order(self):
        params=dict(end_condition="offset_from_surface",start_condition="offset",direction_flip=True,offset_reverse=False,flip_start_offset=True)
        combos=self.sw._flag_candidates(params)
        self.assertEqual(len(combos),8)
        self.assertEqual(len(set(combos)),8)
        self.assertEqual(combos[0],(True,False,True))


class UntouchedBodyGuardTests(unittest.TestCase):
    setUp = ScopedCutRecoveryTests.setUp
    create_cut = ScopedCutRecoveryTests.create_cut
    find_body = ScopedCutRecoveryTests.find_body
    cut = ScopedCutRecoveryTests.cut

    def test_untouched_body_excluded_from_matching(self):
        untouched=NS(Name="Deck",GetBodyBox=self.box)
        replacement=NS(Name="New",GetBodyBox=[0,0,0,.009,.02,.03])
        self.after=[untouched,replacement]
        self.sw._get_solid_bodies=lambda d:self.after if self.cut_done else [self.before,untouched]
        result=self.cut()
        self.assertTrue(result["success"],result)
        self.assertEqual(untouched.Name,"Deck")
        self.assertEqual(replacement.Name,"Rail")
        self.assertEqual(result["data"]["scope_name_restorations"],[{"from":"New","to":"Rail"}])
