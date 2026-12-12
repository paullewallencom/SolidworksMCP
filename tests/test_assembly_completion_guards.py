import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import test_assembly_insertion as insertion
import test_assembly_interference as interference
import test_assembly_component_editing as editing

MODULE = "solidworks_mcp.automation.assembly."


class InsertionCompletion(unittest.TestCase):
    setUp = insertion.InsertionTests.setUp
    add = insertion.InsertionTests.add
    insert = insertion.InsertionTests.insert

    def test_conversion_overflow_blocks_preload(self):
        with patch.object(self.sw._units, "to_meters", side_effect=[float("inf"), 0, 0]):
            result = self.insert()
        self.assertFalse(result["success"])
        self.assertIn("finite", result["message"])
        self.sw._preload_component_document.assert_not_called()
        self.doc.AddComponent5.assert_not_called()

    def test_document_lost_after_preload(self):
        failure = {"success": False, "message": "assembly lost"}
        with patch.object(self.sw, "_require_assembly", side_effect=[(self.doc, None), (None, failure)]):
            self.assertIs(self.insert(), failure)
        self.doc.AddComponent5.assert_not_called()
        self.doc.AddComponent4.assert_not_called()


class DependencyCompletion(unittest.TestCase):
    setUp = interference.DiagnosticTests.setUp

    def test_nonmate_feature_skipped(self):
        self.doc.FirstFeature = NS(GetTypeName2="Boss", GetNextFeature=None)
        self.assertEqual(self.sw._iter_mate_features(self.doc), [])

    def test_selection_exception_falls_back(self):
        c = NS(Name2="Part-1", Select4=Mock(side_effect=RuntimeError("COM")), Select2=lambda *args: True)
        self.doc.components = [c]
        with patch(MODULE + "typed", return_value=None):
            self.assertEqual(self.sw._select_components(self.doc, ["Part-1"]), ([c], []))

    def test_failed_selection_is_missing(self):
        c = NS(Name2="Part-1", Select4=lambda *args: False, Select2=lambda *args: False)
        self.doc.components = [c]
        with patch(MODULE + "typed", return_value=None):
            self.assertEqual(self.sw._select_components(self.doc, ["Part-1"]), ([], ["Part-1"]))

    def test_mate_dependency_scan_skips_unrelated_entities(self):
        target = NS(Name2="Part-1")
        entities = [None, NS(ReferenceComponent=NS(Name2="Other-1")), NS(ReferenceComponent=target)]
        mate = NS(GetMateEntityCount=3, MateEntity=lambda i: entities[i])
        unrelated = NS(GetMateEntityCount=1, MateEntity=lambda i: entities[1])
        self.sw._iter_mate_features = lambda doc: [
            NS(Name="Unknown"), NS(Name="Other", GetSpecificFeature2=unrelated),
            NS(Name="TargetMate", GetSpecificFeature2=mate)]
        self.assertEqual(self.sw._mates_referencing(self.doc, target), ["TargetMate"])

    def test_exploded_names_legacy_fallback(self):
        self.doc.GetExplodedViewNames2 = Mock(side_effect=RuntimeError("unsupported"))
        self.doc.GetExplodedViewNames = lambda: ["Legacy", "", None]
        with patch(MODULE + "typed", return_value=None):
            self.assertEqual(self.sw._exploded_view_names(self.doc, "Default"), ["Legacy"])

    def test_exploded_names_active_configuration(self):
        self.doc.GetActiveConfiguration = lambda: NS(Name="Alternate")
        self.doc.GetExplodedViewNames2 = Mock(return_value=["Exploded", None])
        with patch(MODULE + "typed", return_value=None):
            self.assertEqual(self.sw._exploded_view_names(self.doc), ["Exploded"])
        self.doc.GetExplodedViewNames2.assert_called_once_with("Alternate")


class InterferenceCompletion(unittest.TestCase):
    setUp = interference.InterferenceTests.setUp
    check = interference.InterferenceTests.check

    def test_missing_face_area_preserves_collision(self):
        self.api.ToolsCheckInterference2.return_value = (1, [self.a, self.b], [NS(GetArea=None)])
        result = self.check()
        self.assertFalse(result["success"])
        entry = result["data"]["interferences"][0]
        self.assertEqual(entry["components"], ["A-1", "B-1"])
        self.assertNotIn("face_area", entry)


class PatternCompletion(unittest.TestCase):
    setUp = editing.PatternTests.setUp
    pattern = editing.PatternTests.pattern

    def test_document_failure_prevents_pattern(self):
        failure = {"success": False, "message": "assembly unavailable"}
        with patch.object(self.sw, "_require_assembly", return_value=(None, failure)):
            self.assertIs(self.pattern(), failure)
        self.doc.FeatureManager.FeatureLinearPattern5.assert_not_called()

    def test_failed_pattern_rename_preserves_actual_name(self):
        def create(*args):
            self.doc.components.append(NS(Name2="Wheel-2"))
            return NS(Name="Pattern1")
        self.doc.FeatureManager.FeatureCircularPattern5.side_effect = create
        with patch.object(self.sw, "_rename_feature_safe", return_value=(None, "denied")):
            result = self.pattern(pattern_type="circular", feature_name="Requested")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["feature"], "Pattern1")


    def test_pattern_document_exception_prevents_mutation(self):
        with patch.object(self.sw, "_require_assembly", side_effect=RuntimeError("assembly lost")):
            result = self.pattern()
        self.assertFalse(result["success"])
        self.assertIn("assembly lost", result["message"])
        self.doc.ClearSelection2.assert_not_called()
        self.doc.FeatureManager.FeatureLinearPattern5.assert_not_called()
        self.doc.FeatureManager.FeatureCircularPattern5.assert_not_called()


class DeletionIdentityCompletion(unittest.TestCase):
    setUp = editing.EditingTests.setUp

    def test_component_identity_lost_before_delete(self):
        with patch.object(self.sw, "_find_component", return_value=NS(Name2=None)):
            result = self.sw.delete_component("Wheel-1")
        self.assertFalse(result["success"])
        self.assertIn("identity unavailable", result["message"])
        self.sw._mates_referencing.assert_not_called()
        self.sw._select_components.assert_not_called()
        self.doc.ClearSelection2.assert_not_called()
        self.doc.Extension.DeleteSelection2.assert_not_called()
