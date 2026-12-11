import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.automation.more_features import MoreFeatureOperations
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class PatternExportTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.doc.ClearSelection2 = Mock()
        self.sw.ensure_features_not_frozen = Mock()
        self.sw._typed_fm = Mock(return_value=SimpleNamespace(
            FeatureRevolve2=Mock(return_value=object()),
            FeatureLinearPattern5=Mock(return_value=object()),
            FeatureCircularPattern5=Mock(return_value=object()),
            InsertMirrorFeature2=Mock(return_value=object())))
        self.sw._verify_and_finish = Mock(return_value={"success":True,"data":{"feature_name":"Pattern"}})
        self.sw._select_direction = Mock(return_value=True)
        self.sw._select_features = Mock(return_value=True)
        self.sw._mark_seldata = Mock(return_value=None)
        self.select = patch("solidworks_mcp.automation.more_features.select_by_id2", return_value=True)
        self.pick = self.select.start()
        self.addCleanup(self.select.stop)

    def test_revolve_parameters(self):
        result = self.sw.revolve_boss(sketch_name="Sketch1", angle=90, axis_name="Axis1", unit="mm")
        self.assertTrue(result["success"], result)
        args = self.sw._typed_fm.return_value.FeatureRevolve2.call_args.args
        self.assertAlmostEqual(args[8], 1.57079632679)
        self.assertFalse(args[3])

    def test_revolve_cut(self):
        self.assertTrue(self.sw.revolve_cut(sketch_name="Sketch1")["success"])
        self.assertTrue(self.sw._typed_fm.return_value.FeatureRevolve2.call_args.args[3])

    def test_revolve_invalid_options(self):
        for kwargs in ({"thin_type":"bad"}, {"thin_type":"two_direction"},
                       {"both_directions":True,"mid_plane":True},
                       {"angle2":20}, {"both_directions":True},
                       {"both_directions":True,"angle2":20}):
            self.assertFalse(self.sw.revolve_boss(**kwargs)["success"])
        self.sw._typed_fm.assert_not_called()

    def test_revolve_missing_axis(self):
        self.pick.side_effect = [True,False,False]
        self.assertFalse(self.sw.revolve_boss(sketch_name="Sketch1",axis_name="Missing")["success"])
        self.sw._typed_fm.assert_not_called()

    def test_revolve_missing_sketch(self):
        self.pick.return_value = False
        self.assertFalse(self.sw.revolve_boss(sketch_name="Missing")["success"])

    def test_linear_pattern_arguments(self):
        result = self.sw.linear_pattern(["Rail"],direction_entity="Axis",count=4,spacing=25,unit="mm")
        self.assertTrue(result["success"], result)
        args = self.sw._typed_fm.return_value.FeatureLinearPattern5.call_args.args
        self.assertEqual(args[0],4)
        self.assertAlmostEqual(args[1],.025)

    def test_linear_pattern_second_direction_required(self):
        self.assertFalse(self.sw.linear_pattern(["Rail"],direction_entity="Axis",count2=3)["success"])
        self.sw._select_direction.side_effect = [True,False]
        self.assertFalse(self.sw.linear_pattern(["Rail"],direction_entity="Axis",count2=3,direction2_entity="Axis2")["success"])
        self.sw._typed_fm.assert_not_called()

    def test_linear_pattern_missing_direction_or_seed(self):
        self.sw._select_direction.return_value = False
        self.assertFalse(self.sw.linear_pattern(["Rail"])["success"])
        self.sw._select_direction.return_value = True
        self.sw._select_features.return_value = False
        self.assertFalse(self.sw.linear_pattern(["Rail"])["success"])

    def test_linear_pattern_invalid_skip(self):
        for skip in ([[0,0]], [[3,0]], [[1,1]], [[1]], [["1",0]]):
            self.assertFalse(self.sw.linear_pattern(["Rail"],direction_entity="Axis",skip_instances=skip)["success"])
        self.sw._typed_fm.assert_not_called()

    def test_linear_pattern_skip_verification(self):
        self.sw._apply_skipped_instances = Mock(return_value={"verified":False,"error":"mismatch"})
        self.sw._verify_and_finish.return_value["message"] = "Pattern"
        result = self.sw.linear_pattern(["Rail"],direction_entity="Axis",skip_instances=[[1,0]])
        self.assertFalse(result["success"])

    def test_circular_pattern_fallback(self):
        api = self.sw._typed_fm.return_value.FeatureCircularPattern5
        api.side_effect = [None,object()]
        result = self.sw.circular_pattern(["Rail"],axis_entity="Axis",geometry_pattern=True)
        self.assertTrue(result["success"], result)
        self.assertEqual(api.call_count,2)
        self.assertFalse(api.call_args.args[4])

    def test_circular_pattern_failed_reselection(self):
        api = self.sw._typed_fm.return_value.FeatureCircularPattern5
        api.return_value = None
        self.sw._select_direction.side_effect = [True,False]
        self.assertFalse(self.sw.circular_pattern(["Rail"],axis_entity="Axis",geometry_pattern=True)["success"])
        self.assertEqual(api.call_count,1)

    def test_mirror_feature_and_body(self):
        self.sw.resolve_plane_name = lambda doc,name:name
        self.assertTrue(self.sw.mirror_feature(mirror_plane="Front",seed_features=["Rail"])["success"])
        self.sw._find_body = Mock(return_value=SimpleNamespace(Select2=Mock(return_value=True)))
        self.assertTrue(self.sw.mirror_feature(mirror_plane="Front",mirror_bodies=["Body1"])["success"])
        self.assertTrue(self.sw._typed_fm.return_value.InsertMirrorFeature2.call_args.args[0])

    def test_mirror_rejects_unselected_body(self):
        self.sw.resolve_plane_name = lambda doc,name:name
        self.sw._find_body = Mock(return_value=SimpleNamespace(Select2=Mock(return_value=False)))
        self.assertFalse(self.sw.mirror_feature(mirror_plane="Front",mirror_bodies=["Body1"])["success"])
        self.sw._typed_fm.assert_not_called()

    def test_seed_selection_requires_every_feature(self):
        feat = SimpleNamespace(Select2=Mock(return_value=True))
        self.sw._find_feature = lambda doc,name: feat if name=="Rail" else None
        self.assertTrue(MoreFeatureOperations._select_features(self.sw,self.doc,["Rail"],4))
        self.assertFalse(MoreFeatureOperations._select_features(self.sw,self.doc,["Rail","Missing"],4))
        self.assertFalse(MoreFeatureOperations._select_features(self.sw,self.doc,[],4))
        feat.Select2.return_value = False
        self.pick.return_value = False
        self.assertFalse(MoreFeatureOperations._select_features(self.sw,self.doc,["Rail"],4))

    def test_export_option_validation(self):
        for path, kwargs in (("x.stl",{"step_ap":242}),("x.step",{"step_ap":999}),
                             ("x.step",{"stl":{"binary":True}}),
                             ("x.stl",{"stl":{"units":"bad"}}),
                             ("x.stl",{"stl":{"quality":"bad"}})):
            self.assertFalse(self.sw.export_file(path,**kwargs)["success"])

    def test_export_preferences_restored(self):
        prefs = {75:203,78:1,211:0}
        toggles = {69:False}
        self.sw._sw_app = SimpleNamespace(
            GetUserPreferenceIntegerValue=lambda key:prefs[key],
            SetUserPreferenceIntegerValue=lambda key,value:prefs.__setitem__(key,value),
            GetUserPreferenceToggle=lambda key:toggles[key],
            SetUserPreferenceToggle=lambda key,value:toggles.__setitem__(key,value))
        def export(path,overwrite):
            self.assertEqual(prefs[78],2)
            self.assertEqual(prefs[211],3)
            self.assertTrue(toggles[69])
            return {"success":True,"data":{}}
        self.sw._export_file_core = export
        result = self.sw.export_file("x.stl",stl={"quality":"fine","units":"in","binary":True})
        self.assertTrue(result["success"],result)
        self.assertEqual(prefs,{75:203,78:1,211:0})
        self.assertFalse(toggles[69])

    def test_export_unknown_original_preference(self):
        setter = Mock()
        self.sw._sw_app = SimpleNamespace(GetUserPreferenceIntegerValue=lambda key:None,
                                           SetUserPreferenceIntegerValue=setter)
        self.assertFalse(self.sw.export_file("x.step",step_ap=242)["success"])
        setter.assert_not_called()

    def test_export_core_file_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"part.step"
            path.write_bytes(b"original")
            self.assertFalse(self.sw._export_file_core(str(path),False)["success"])
            self.assertFalse(self.sw._export_file_core(str(path.with_suffix(".bad")))["success"])
            self.doc.Extension.SaveAs = lambda *args:True
            self.assertFalse(self.sw._export_file_core(str(path),True)["success"])
            def save(filepath,*args):
                Path(filepath).write_bytes(b"new export")
                return True
            self.doc.Extension.SaveAs = save
            result = self.sw._export_file_core(str(path),True)
            self.assertTrue(result["success"],result)
            self.assertEqual(result["data"]["size_bytes"],10)
