import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.automation.more_features import MoreFeatureOperations
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class ReferenceGeometryTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.doc.ClearSelection2 = Mock()
        self.sw.ensure_features_not_frozen = Mock()
        self.sw.resolve_plane_name = lambda doc, name: name
        self.fm = SimpleNamespace(InsertRefPlane=Mock(return_value=SimpleNamespace(Name="Plane1")))
        self.sw._typed_fm = Mock(return_value=self.fm)
        p = patch("solidworks_mcp.automation.more_features.select_by_id2", return_value=True)
        self.pick = p.start()
        self.addCleanup(p.stop)
        p = patch("solidworks_mcp.automation.more_features.detect_modal_dialog", return_value={"modal":False})
        p.start()
        self.addCleanup(p.stop)

    def test_offset_plane_sign_and_reverse(self):
        for offset, reverse, code in ((10,False,8),(-10,False,264),(10,True,264),(-10,True,8)):
            result = self.sw.reference_plane(source="Front",offset=offset,reverse=reverse,unit="mm")
            self.assertTrue(result["success"],result)
            self.assertEqual(self.fm.InsertRefPlane.call_args.args[0],code)
            self.assertAlmostEqual(self.fm.InsertRefPlane.call_args.args[1],.01)

    def test_plane_rename(self):
        result = self.sw.reference_plane(source="Front",feature_name="Datum")
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["feature_name"],"Datum")

    def test_plane_invalid_mode_and_missing_source(self):
        self.assertFalse(self.sw.reference_plane(mode="bad")["success"])
        self.assertFalse(self.sw.reference_plane()["success"])
        self.fm.InsertRefPlane.assert_not_called()

    def test_plane_api_failure(self):
        self.fm.InsertRefPlane.side_effect = RuntimeError("COM")
        self.assertFalse(self.sw.reference_plane(source="Front")["success"])
        self.fm.InsertRefPlane.side_effect = None
        self.fm.InsertRefPlane.return_value = None
        self.assertFalse(self.sw.reference_plane(source="Front")["success"])

    def test_plane_ray(self):
        with patch("solidworks_mcp.automation.more_features.select_by_ray",return_value=True) as ray:
            result = self.sw.reference_plane(source_ray={"origin":[10,20,30],"direction":[0,0,2]},unit="mm")
        self.assertTrue(result["success"],result)
        self.assertEqual(ray.call_args.args[1],(.01,.02,.03))

    def mid(self):
        return self.sw.reference_plane(source="Front",second_source="Back",mode="mid_plane",unit="mm")

    def test_midplane_first_side(self):
        self.sw.measure = Mock(side_effect=[{"success":True,"data":{"distance":.04}},
                                            {"success":True,"data":{"distance":.02}}])
        result = self.mid()
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["mode"],"mid_plane")
        self.assertAlmostEqual(self.fm.InsertRefPlane.call_args.args[1],.02)

    def test_midplane_retry_other_side(self):
        self.sw.measure = Mock(side_effect=[{"success":True,"data":{"distance":.04}},
                                            {"success":True,"data":{"distance":.06}},
                                            {"success":True,"data":{"distance":.02}}])
        self.sw.delete_feature = Mock(return_value={"success":True})
        self.assertTrue(self.mid()["success"])
        self.sw.delete_feature.assert_called_once_with("Plane1")
        self.assertEqual(self.fm.InsertRefPlane.call_args.args[0],264)

    def test_midplane_failed_cleanup_stops_retry(self):
        self.sw.measure = Mock(side_effect=[{"success":True,"data":{"distance":.04}},
                                            {"success":False,"data":{"distance":.02}}])
        self.sw.delete_feature = Mock(return_value={"success":False})
        self.assertFalse(self.mid()["success"])
        self.fm.InsertRefPlane.assert_called_once()

    def test_midplane_invalid_measurement(self):
        self.sw.measure = Mock(return_value={"success":True,"data":{"distance":0}})
        self.assertFalse(self.mid()["success"])
        self.fm.InsertRefPlane.assert_not_called()

    def test_midplane_missing_second_source(self):
        self.assertFalse(self.sw.reference_plane(source="Front",mode="mid_plane")["success"])

    def setup_axis(self):
        self.doc.InsertAxis2 = Mock(return_value=True)
        self.doc.FeatureByPositionReverse = lambda index: SimpleNamespace(Name="Axis1",GetTypeName2="RefAxis")

    def test_axis_success(self):
        self.setup_axis()
        result = self.sw.reference_axis(["Front","Right:PLANE"])
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["feature_name"],"Axis1")
        self.assertTrue(self.pick.call_args.kwargs["append"])

    def test_axis_partial_selection(self):
        self.setup_axis()
        self.pick.side_effect = [True,False]
        self.assertFalse(self.sw.reference_axis(["Front","Missing"])["success"])
        self.doc.InsertAxis2.assert_not_called()

    def test_axis_rejected_api_and_wrong_feature(self):
        self.setup_axis()
        self.doc.InsertAxis2.return_value = False
        self.assertFalse(self.sw.reference_axis(["Front"])["success"])
        self.doc.InsertAxis2.return_value = True
        self.doc.FeatureByPositionReverse = lambda index: SimpleNamespace(GetTypeName2="Boss")
        self.assertFalse(self.sw.reference_axis(["Front"])["success"])

    def test_direction_selection_fallback(self):
        self.pick.side_effect = [False,False,True]
        self.assertTrue(MoreFeatureOperations._select_direction(self.sw,self.doc,None,"Front",1,"mm"))
        self.assertEqual(self.pick.call_args.args[2],"PLANE")
        self.assertFalse(MoreFeatureOperations._select_direction(self.sw,self.doc,None,None,1,"mm"))

    def test_skipped_instance_readback(self):
        data = SimpleNamespace(GetSkippedItemCount=1)
        feat = SimpleNamespace(GetDefinition=data,ModifyDefinition=Mock(return_value=True))
        self.sw._find_feature = lambda doc,name:feat
        with patch("solidworks_mcp.automation.more_features.typed",side_effect=lambda obj,name:obj):
            result = self.sw._apply_skipped_instances(self.doc,"Pattern",[[1,0]])
            self.assertTrue(result["verified"],result)
            data.GetSkippedItemCount = 0
            self.assertFalse(self.sw._apply_skipped_instances(self.doc,"Pattern",[[1,0]])["verified"])

    def test_skipped_instance_missing_feature(self):
        self.sw._find_feature = lambda doc,name:None
        self.assertFalse(self.sw._apply_skipped_instances(self.doc,"Missing",[[1,0]])["verified"])

    def test_export_restores_configuration_on_failure(self):
        self.doc.ConfigurationManager = SimpleNamespace(ActiveConfiguration=SimpleNamespace(Name="Default"))
        self.sw.activate_configuration = Mock(return_value={"success":True})
        self.sw._export_file_core = Mock(return_value={"success":False})
        self.assertFalse(self.sw.export_file("x.step",configuration="Science")["success"])
        self.assertEqual([c.args[0] for c in self.sw.activate_configuration.call_args_list],["Science","Default"])

    def test_export_unknown_configuration(self):
        self.doc.ConfigurationManager = None
        self.sw.activate_configuration = Mock()
        self.assertFalse(self.sw.export_file("x.step",configuration="Science")["success"])
        self.sw.activate_configuration.assert_not_called()
