import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation.base import SolidWorksAutomation as AutomationBase
from solidworks_mcp.automation import features as f


class FeatureHarness(f.FeatureOperations, AutomationBase):
    pass


class LegacyFeatureRecovery(unittest.TestCase):
    def setUp(self):
        self.sw=FeatureHarness()
        self.fm=Mock()
        self.doc=NS(FeatureManager=self.fm,SketchManager=NS(ActiveSketch=None),ClearSelection2=Mock(),Extension=NS(SelectByID2=Mock(return_value=True)))
        self.doc.FirstFeature=NS(Name="Sketch",GetTypeName2="ProfileFeature",GetNextFeature=None)
        self.sw.get_active_doc=Mock(return_value=(self.doc,None))
        self.variant=patch.object(f.win32com.client,"VARIANT",return_value=None)
        self.variant.start()
        self.addCleanup(self.variant.stop)

    def test_disconnected_operations(self):
        error={"success":False}
        self.sw.get_active_doc.return_value=(None,error)
        for name in ("extrude_sketch","cut_extrude","fillet_edges","chamfer_edges","list_features","select_edge"):
            with self.subTest(name=name):
                self.assertIs(getattr(self.sw,name)(),error)

    def test_outer_com_errors(self):
        self.sw.get_active_doc.side_effect=RuntimeError("COM")
        for name in ("extrude_sketch","cut_extrude","fillet_edges","chamfer_edges","list_features","select_edge"):
            with self.subTest(name=name):
                self.assertFalse(getattr(self.sw,name)()["success"])

    def test_active_sketch_identity_missing(self):
        self.doc.SketchManager.ActiveSketch=NS()
        self.assertFalse(self.sw._close_and_select_sketch(self.doc)[0])
        self.doc.ClearSelection2.assert_not_called()

    def test_active_sketch_preferred(self):
        self.doc.SketchManager.ActiveSketch=NS(GetFeature=NS(Name="Active"))
        self.doc.SketchManager.InsertSketch=Mock()
        self.assertEqual(self.sw._close_and_select_sketch(self.doc),(True,"Active",""))
        self.doc.SketchManager.InsertSketch.assert_called_once_with(True)

    def test_sketch_close_fallback(self):
        self.doc.SketchManager.ActiveSketch=NS(GetFeature=NS(Name="Active"))
        self.doc.SketchManager.InsertSketch=Mock(side_effect=RuntimeError("COM"))
        self.doc.InsertSketch2=Mock()
        self.assertTrue(self.sw._close_and_select_sketch(self.doc)[0])
        self.doc.InsertSketch2.assert_called_once_with(True)

    def test_both_close_calls_fail(self):
        self.doc.SketchManager.ActiveSketch=NS(GetFeature=NS(Name="Active"))
        self.doc.SketchManager.InsertSketch=Mock(side_effect=RuntimeError("COM"))
        self.doc.InsertSketch2=Mock(side_effect=RuntimeError("COM"))
        self.assertTrue(self.sw._close_and_select_sketch(self.doc)[0])

    def test_selection_fallback(self):
        self.doc.Extension.SelectByID2.side_effect=[False,True]
        self.assertTrue(self.sw._close_and_select_sketch(self.doc)[0])
        self.assertEqual(self.doc.Extension.SelectByID2.call_count,2)

    def test_selection_rejected(self):
        self.doc.Extension.SelectByID2.return_value=False
        self.assertFalse(self.sw._close_and_select_sketch(self.doc)[0])

    def test_selection_exception(self):
        self.doc.ClearSelection2.side_effect=RuntimeError("COM")
        self.assertIn("Error in sketch selection",self.sw._close_and_select_sketch(self.doc)[2])

    def test_missing_sketch_diagnostics(self):
        self.doc.FirstFeature=None
        for name in ("extrude_sketch","cut_extrude"):
            result=getattr(self.sw,name)()
            self.assertFalse(result["success"])
            self.assertEqual(result["data"]["diagnostics"]["sketch_count"],0)

    def test_extrude_legacy_signature(self):
        self.fm.FeatureExtrusion2.side_effect=[RuntimeError("signature"),object()]
        result=self.sw.extrude_sketch(both_directions=True)
        self.assertEqual(result["data"]["api_method"],"FeatureExtrusion2_20p")
        self.assertEqual(self.fm.FeatureExtrusion2.call_args.args[3],6)

    def test_extrude_third_api(self):
        self.fm.FeatureExtrusion2.side_effect=RuntimeError("signature")
        self.fm.FeatureExtrusion3.return_value=object()
        self.assertEqual(self.sw.extrude_sketch()["data"]["api_method"],"FeatureExtrusion3")

    def test_all_extrude_apis_fail(self):
        self.fm.FeatureExtrusion2.side_effect=RuntimeError("COM")
        self.fm.FeatureExtrusion3.side_effect=RuntimeError("COM")
        self.assertFalse(self.sw.extrude_sketch()["success"])

    def test_cut_fallback(self):
        self.fm.FeatureCut3.side_effect=RuntimeError("signature")
        self.fm.FeatureCut4.return_value=object()
        self.assertEqual(self.sw.cut_extrude()["data"]["api_method"],"FeatureCut4")

    def test_cut_both_directions(self):
        for through in (True,False):
            with self.subTest(through=through):
                self.assertTrue(self.sw.cut_extrude(through_all=through,both_directions=True)["success"])
                expected=int(f.SwEndConditions.swEndCondThroughAllBoth) if through else 6
                self.assertEqual(self.fm.FeatureCut3.call_args.args[3],expected)

    def test_all_cut_apis_fail(self):
        self.fm.FeatureCut3.side_effect=RuntimeError("COM")
        self.fm.FeatureCut4.side_effect=RuntimeError("COM")
        self.assertFalse(self.sw.cut_extrude()["success"])

    def test_fillet_fallback(self):
        self.fm.FeatureFillet3.side_effect=RuntimeError("COM")
        self.fm.SimpleFillet.return_value=object()
        self.assertIn("SimpleFillet",self.sw.fillet_edges()["message"])

    def test_all_fillet_apis_fail(self):
        self.fm.FeatureFillet3.side_effect=RuntimeError("COM")
        self.fm.SimpleFillet.side_effect=RuntimeError("COM")
        self.assertFalse(self.sw.fillet_edges()["success"])

    def test_chamfer_api_failure(self):
        self.fm.InsertFeatureChamfer.side_effect=RuntimeError("COM")
        self.assertFalse(self.sw.chamfer_edges()["success"])

    def test_feature_tree_diagnostics(self):
        self.doc.FirstFeature.GetNextFeature=NS(Name="Boss",GetTypeName2="Extrusion",GetNextFeature=None)
        info=self.sw._get_sketch_info(self.doc)
        self.assertEqual(info["feature_count"],2)
        self.assertEqual(info["sketch_names"],["Sketch"])
        self.assertEqual(self.sw._find_last_sketch(self.doc),"Sketch")

    def test_tree_read_exception(self):
        with patch.object(f,"com_get",side_effect=RuntimeError("COM")):
            self.assertIsNone(self.sw._find_last_sketch(self.doc))
            self.assertEqual(self.sw._get_sketch_info(self.doc)["feature_count"],0)
            self.assertFalse(self.sw.list_features()["success"])

    def test_tree_member_read_exception(self):
        original=f.com_get
        def read(obj,member,*args,**kwargs):
            if member in ("Name","GetTypeName2"):
                raise RuntimeError("COM")
            return original(obj,member,*args,**kwargs)
        with patch.object(f,"com_get",side_effect=read):
            self.assertIsNone(self.sw._find_last_sketch(self.doc))
            self.assertEqual(self.sw._get_sketch_info(self.doc)["sketch_count"],0)
            self.assertEqual(self.sw.list_features()["data"]["count"],0)

    def test_sketch_manager_unavailable(self):
        del self.doc.SketchManager
        self.assertFalse(self.sw._get_sketch_info(self.doc)["has_active_sketch"])

    def test_cut_null_primary_result(self):
        self.fm.FeatureCut3.return_value=None
        self.fm.FeatureCut4.return_value=object()
        result=self.sw.cut_extrude(depth=12,unit="mm")
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["api_method"],"FeatureCut4")
        self.fm.FeatureCut4.assert_called_once()
        self.assertAlmostEqual(self.fm.FeatureCut4.call_args.args[5],.012)

    def test_fillet_null_primary_result(self):
        self.fm.FeatureFillet3.return_value=None
        self.fm.SimpleFillet.return_value=object()
        result=self.sw.fillet_edges(radius=3,unit="mm")
        self.assertTrue(result["success"],result)
        self.assertIn("SimpleFillet",result["message"])
        self.fm.SimpleFillet.assert_called_once_with(.003,True,True,True)
