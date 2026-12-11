import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.automation.features import FeatureOperations
from solidworks_mcp.constants import SwEndConditions
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class CoreFeatureTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        # Exercise real traversal rather than the shared fixture's fixed Sketch1.
        self.sw._find_last_sketch = FeatureOperations._find_last_sketch.__get__(self.sw)
        self.fm = SimpleNamespace(
            FeatureExtrusion2=Mock(return_value=object()),
            FeatureExtrusion3=Mock(return_value=object()),
            FeatureCut3=Mock(return_value=object()),
            FeatureCut4=Mock(return_value=object()),
            FeatureFillet3=Mock(return_value=object()),
            SimpleFillet=Mock(return_value=object()),
            InsertFeatureChamfer=Mock(return_value=object()))
        self.doc.FeatureManager = self.fm
        self.doc.ClearSelection2 = Mock()
        self.doc.Extension = SimpleNamespace(SelectByID2=Mock(return_value=True))
        self.doc.SketchManager = SimpleNamespace(ActiveSketch=None, InsertSketch=Mock())
        self.last = SimpleNamespace(Name="Sketch2", GetTypeName2="ProfileFeature", GetNextFeature=None)
        self.first = SimpleNamespace(Name="Sketch1", GetTypeName2="ProfileFeature", GetNextFeature=self.last)
        self.doc.FirstFeature = self.first

    def test_extrusion_midplane_and_units(self):
        result = FeatureOperations.extrude_sketch(self.sw, 25, True, "mm")
        self.assertTrue(result["success"], result)
        args = self.fm.FeatureExtrusion2.call_args.args
        self.assertEqual(len(args), 23)
        self.assertEqual(args[3], 6)
        self.assertAlmostEqual(args[5], .025)
        self.assertEqual(result["data"]["sketch_name"], "Sketch2")

    def test_active_sketch_precedes_last_sketch(self):
        self.doc.SketchManager.ActiveSketch = SimpleNamespace(GetFeature=lambda: self.first)
        result = FeatureOperations.extrude_sketch(self.sw)
        self.assertTrue(result["success"], result)
        self.doc.SketchManager.InsertSketch.assert_called_once_with(True)
        self.assertEqual(self.doc.Extension.SelectByID2.call_args.args[0], "Sketch1")

    def test_unidentified_active_sketch_is_not_closed(self):
        self.doc.SketchManager.ActiveSketch = SimpleNamespace()
        result = FeatureOperations.extrude_sketch(self.sw)
        self.assertFalse(result["success"])
        self.doc.SketchManager.InsertSketch.assert_not_called()
        self.fm.FeatureExtrusion2.assert_not_called()

    def test_extrusion_fallbacks(self):
        for responses, method in (([None, object()], "FeatureExtrusion2_20p"),
                                  ([RuntimeError("signature"), None], "FeatureExtrusion3")):
            with self.subTest(method=method):
                self.fm.FeatureExtrusion2.side_effect = responses
                result = FeatureOperations.extrude_sketch(self.sw)
                self.assertTrue(result["success"], result)
                self.assertEqual(result["data"]["api_method"], method)

    def test_extrusion_failure_diagnostics(self):
        self.fm.FeatureExtrusion2.side_effect = RuntimeError("rejected")
        self.fm.FeatureExtrusion3.return_value = None
        result = FeatureOperations.extrude_sketch(self.sw)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["diagnostics"]["sketch_names"], ["Sketch1", "Sketch2"])

    def test_no_sketch_prevents_creation(self):
        self.doc.FirstFeature = None
        for operation in (FeatureOperations.extrude_sketch, FeatureOperations.cut_extrude):
            result = operation(self.sw)
            self.assertFalse(result["success"])
        self.fm.FeatureExtrusion2.assert_not_called()
        self.fm.FeatureCut3.assert_not_called()

    def test_cut_end_conditions(self):
        for through, both, condition in ((False, False, 0), (False, True, 6),
            (True, False, 1), (True, True, int(SwEndConditions.swEndCondThroughAllBoth))):
            with self.subTest(through=through, both=both):
                result = FeatureOperations.cut_extrude(self.sw, 12, through, both, "mm")
                self.assertTrue(result["success"], result)
                args = self.fm.FeatureCut3.call_args.args
                self.assertEqual(args[3], condition)
                self.assertAlmostEqual(args[5], 0 if through else .012)

    def test_cut_fallback_and_failure(self):
        self.fm.FeatureCut3.side_effect = RuntimeError("signature")
        result = FeatureOperations.cut_extrude(self.sw)
        self.assertEqual(result["data"]["api_method"], "FeatureCut4")
        self.fm.FeatureCut4.return_value = None
        self.assertFalse(FeatureOperations.cut_extrude(self.sw)["success"])

    def test_fillet_fallback_and_failure(self):
        self.assertTrue(FeatureOperations.fillet_edges(self.sw, 2, "mm")["success"])
        self.fm.FeatureFillet3.side_effect = RuntimeError("signature")
        self.assertTrue(FeatureOperations.fillet_edges(self.sw, 2, "mm")["success"])
        self.fm.SimpleFillet.assert_called_once_with(.002, True, True, True)
        self.fm.SimpleFillet.return_value = None
        self.assertFalse(FeatureOperations.fillet_edges(self.sw)["success"])

    def test_chamfer_units_and_failure(self):
        result = FeatureOperations.chamfer_edges(self.sw, 3, 30, "mm")
        self.assertTrue(result["success"], result)
        args = self.fm.InsertFeatureChamfer.call_args.args
        self.assertAlmostEqual(args[1], .003)
        self.assertAlmostEqual(args[2], math.pi / 6)
        self.fm.InsertFeatureChamfer.side_effect = RuntimeError("rejected")
        self.assertFalse(FeatureOperations.chamfer_edges(self.sw)["success"])

    def test_feature_listing(self):
        result = FeatureOperations.list_features(self.sw)
        self.assertEqual(result["data"]["count"], 2)
        self.assertEqual(result["data"]["features"][0]["name"], "Sketch1")

    def test_unimplemented_edge_selection_preserves_selection(self):
        self.assertFalse(FeatureOperations.select_edge(self.sw, 1)["success"])
        self.doc.ClearSelection2.assert_not_called()
