"""Solid feature selection and COM failure regression coverage."""
import unittest
from unittest.mock import Mock, patch
from solidworks_mcp.automation import solid_features as sf
from test_v6 import FakeSolidAutomation


class SolidFeatureGuardTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeSolidAutomation()
        self.doc = self.sw.doc
        self.ray = {"origin":[1,2,3],"direction":[0,0,-1]}
        self.operations = [
            ("create_loft",(["A","B"],),{},"InsertProtrusionBlend2"),
            ("create_loft",(["A","B"],),{"cut":True},"InsertCutBlend"),
            ("create_rib",(),{},"InsertRib"),
            ("apply_draft",(),{"neutral_plane":"Top Plane","face_names":["Face1"]},"InsertMultiFaceDraft"),
            ("simple_hole",(6,),{"depth":5,"face_name":"Face1"},"SimpleHole2"),
            ("hole_wizard",(2,"M6"),{"face_name":"Face1"},"HoleWizard5"),
        ]

    def test_disconnected_operations(self):
        error = {"success":False,"message":"disconnected"}
        self.sw.get_active_doc = lambda:(None,error)
        for name,args,kwargs,api in self.operations:
            with self.subTest(api=api):
                self.assertIs(getattr(self.sw,name)(*args,**kwargs),error)

    def test_outer_com_failures(self):
        self.sw.ensure_features_not_frozen = Mock(side_effect=RuntimeError("COM"))
        for name,args,kwargs,api in self.operations:
            with self.subTest(api=api):
                result = getattr(self.sw,name)(*args,**kwargs)
                self.assertFalse(result["success"])
                self.assertIn("COM",result["message"])

    def test_feature_api_failures_reach_verification(self):
        for name,args,kwargs,api in self.operations:
            with self.subTest(api=api):
                fm = Mock()
                getattr(fm,api).side_effect = RuntimeError(api+" failed")
                self.sw._typed_fm = Mock(return_value=fm)
                self.sw._verify_and_finish = Mock(return_value={"success":False})
                result = getattr(self.sw,name)(*args,**kwargs)
                self.assertFalse(result["success"])
                self.assertIsNone(self.sw._verify_and_finish.call_args.args[1])
                self.assertEqual(self.sw._verify_and_finish.call_args.kwargs["extra"]["api_error"],api+" failed")

    def test_close_active_sketch(self):
        self.doc.SketchManager.ActiveSketch = object()
        self.doc.SketchManager.InsertSketch = Mock()
        self.sw._close_active_sketch(self.doc)
        self.doc.SketchManager.InsertSketch.assert_called_once_with(True)

    def test_close_active_sketch_exception(self):
        self.doc.SketchManager.ActiveSketch = object()
        self.doc.SketchManager.InsertSketch = Mock(side_effect=RuntimeError("COM"))
        self.sw._close_active_sketch(self.doc)
        self.doc.SketchManager.InsertSketch.assert_called_once_with(True)

    def test_named_entity_invalid(self):
        for entity in (None,42,{},{"name":""}):
            ok,detail = self.sw._select_named_entity(self.doc,entity,1,False)
            self.assertFalse(ok)
            self.assertEqual(detail["error"],"Expected a name")

    def test_named_entity_explicit_type(self):
        with patch.object(sf,"select_by_id2",return_value=True) as select:
            ok,detail = self.sw._select_named_entity(self.doc,{"name":"Edge1","select_type":"EDGE"},2,True)
        self.assertTrue(ok)
        self.assertEqual(detail["select_type"],"EDGE")
        select.assert_called_once_with(self.doc,"Edge1","EDGE",append=True,mark=2)

    def test_named_entity_segment_fallback(self):
        with patch.object(sf,"select_by_id2",side_effect=[False,True]) as select:
            ok,detail = self.sw._select_named_entity(self.doc,"Guide",2,True)
        self.assertTrue(ok)
        self.assertEqual(detail["select_type"],"EXTSKETCHSEGMENT")
        self.assertEqual(select.call_count,2)

    def test_named_entity_non_sketch_failure_no_fallback(self):
        with patch.object(sf,"select_by_id2",return_value=False) as select:
            ok,detail = self.sw._select_named_entity(self.doc,{"name":"Edge1","select_type":"EDGE"},2,True)
        self.assertFalse(ok)
        select.assert_called_once()

    def test_face_missing_reference(self):
        ok,detail = self.sw._select_face(self.doc)
        self.assertFalse(ok)
        self.assertIn("error",detail)

    def test_loft_guide_selection_failure(self):
        self.doc.unselectable.add("Guide")
        result = self.sw.create_loft(["A","B"],guide_curves=["Guide"])
        self.assertFalse(result["success"])
        self.assertIn("guide curve",result["message"])
        self.assertNotIn("InsertProtrusionBlend2",self.doc.FeatureManager.calls)

    def test_loft_centerline_selection_failure(self):
        self.doc.unselectable.add("Center")
        result = self.sw.create_loft(["A","B"],centerline="Center")
        self.assertFalse(result["success"])
        self.assertIn("centerline",result["message"])

    def test_loft_invalid_profile(self):
        result = self.sw.create_loft(["A",{}])
        self.assertFalse(result["success"])

    def test_rib_explicit_sketch(self):
        result = self.sw.create_rib(sketch_name="RibSketch",both_sides=True,reverse_thickness=True,reverse_material=True,draft_outward=True,normal_to_sketch=False,draft_from_wall=True)
        self.assertTrue(result["success"],result)
        args = self.doc.FeatureManager.calls["InsertRib"]
        self.assertEqual((args[0],args[1],args[4],args[6],args[8],args[9]),(True,True,True,True,False,True))

    def test_rib_unselectable_sketch(self):
        self.doc.unselectable.add("RibSketch")
        self.assertFalse(self.sw.create_rib(sketch_name="RibSketch")["success"])
        self.assertNotIn("InsertRib",self.doc.FeatureManager.calls)

    def test_draft_neutral_face_fallback(self):
        with patch.object(sf,"select_by_id2",side_effect=[False,True,True]):
            result = self.sw.apply_draft(neutral_plane="Face0",face_names=["Face1"])
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["selections"]["neutral"]["select_type"],"FACE")

    def test_draft_neutral_selection_failure(self):
        self.doc.unselectable.add("Missing")
        result = self.sw.apply_draft(neutral_plane="Missing",face_names=["Face1"])
        self.assertFalse(result["success"])
        self.assertIn("neutral plane",result["message"])

    def test_draft_neutral_ray(self):
        result = self.sw.apply_draft(neutral_plane_ray=self.ray,face_names=["Face1"])
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["selections"]["neutral"]["mark"],1)

    def test_draft_face_rays(self):
        self.sw._select_entities_by_rays = Mock(return_value=(1,[1]))
        result = self.sw.apply_draft(neutral_plane="Top Plane",face_rays=[self.ray,self.ray])
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["faces_selected"],1)
        self.assertEqual(result["data"]["selections"]["faces"][0]["missed_indices"],[1])

    def test_hole_invalid_diameter(self):
        for diameter in (None,0,-1):
            self.assertFalse(self.sw.simple_hole(diameter,depth=5,face_name="Face1")["success"])

    def test_hole_invalid_depth(self):
        for depth in (0,-1):
            self.assertFalse(self.sw.simple_hole(6,depth=depth,face_name="Face1")["success"])

    def test_hole_unselectable_face(self):
        self.doc.unselectable.add("Face1")
        self.assertFalse(self.sw.simple_hole(6,depth=5,face_name="Face1")["success"])
        self.assertNotIn("SimpleHole2",self.doc.FeatureManager.calls)

    def test_wizard_missing_placement(self):
        self.assertFalse(self.sw.hole_wizard(2,"M6")["success"])

    def test_wizard_sketch_placement_and_overrides(self):
        result = self.sw.hole_wizard(2,"M6",sketch_name="Points",diameter=6,depth=12,unit="mm",reverse=True,thread_class="6H")
        self.assertTrue(result["success"],result)
        args = self.doc.FeatureManager.calls["HoleWizard5"]
        self.assertAlmostEqual(args[5],0.006)
        self.assertAlmostEqual(args[6],0.012)
        self.assertEqual(args[20:22],("6H",True))
        self.assertEqual(result["data"]["selection"]["select_type"],"SKETCH")

    def test_wizard_unselectable_sketch(self):
        self.doc.unselectable.add("Points")
        self.assertFalse(self.sw.hole_wizard(2,"M6",sketch_name="Points")["success"])
        self.assertNotIn("HoleWizard5",self.doc.FeatureManager.calls)

    def test_wizard_ray_placement(self):
        result = self.sw.hole_wizard(2,"M6",face_ray=self.ray)
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["selection"]["ray"],self.ray)
