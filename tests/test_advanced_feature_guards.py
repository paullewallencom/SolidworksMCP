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
