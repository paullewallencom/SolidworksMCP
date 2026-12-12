import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import test_assembly_component_guards as fixtures

MODULE = "solidworks_mcp.automation.assembly."


class AssemblyDiagnosticGuards(unittest.TestCase):
    setUp = fixtures.ComponentGuards.setUp

    def operations(self):
        return [
            (self.sw.insert_component, ("part.SLDPRT",)),
            (self.sw.list_components, ()),
            (self.sw.set_component_fixed, ("Wheel-1",)),
            (self.sw.add_mate, ("A", "B", "coincident")),
            (self.sw.list_mates, ()),
            (self.sw.delete_mate, ("Mate1",)),
            (self.sw.check_assembly_interference, ()),
            (self.sw.delete_component, ("Wheel-1",)),
            (self.sw.replace_component, ("Wheel-1", "part.SLDPRT")),
            (self.sw.set_component_suppression, ("Wheel-1",)),
            (self.sw.explode_assembly, ()),
            (self.sw.show_exploded, ()),
            (self.sw.list_exploded_views, ()),
        ]

    def test_document_failure_prevents_dispatch(self):
        failure = {"success": False, "message": "assembly unavailable"}
        self.doc.ClearSelection2 = Mock()
        with patch.object(self.sw, "get_active_doc", return_value=(None, failure)):
            for operation, args in self.operations():
                with self.subTest(operation=operation.__name__):
                    self.assertIs(operation(*args), failure)
        self.doc.ClearSelection2.assert_not_called()

    def test_document_exception_reported(self):
        self.doc.ClearSelection2 = Mock()
        with patch.object(self.sw, "get_active_doc", side_effect=RuntimeError("assembly lost")):
            for operation, args in self.operations():
                with self.subTest(operation=operation.__name__):
                    result = operation(*args)
                    self.assertFalse(result["success"])
                    self.assertIn("assembly lost", result["message"])
        self.doc.ClearSelection2.assert_not_called()

    def test_unnamed_component_not_matched(self):
        self.doc.components = [NS(Name2=None), self.a]
        self.assertIs(self.sw._find_component(self.doc, "Wheel"), self.a)
        self.assertIsNone(self.sw._find_component(self.doc, "Other"))

    def test_mate_without_specific_feature(self):
        info = self.sw._mate_info(NS(Name="Mate1"))
        self.assertEqual(info["name"], "Mate1")
        self.assertIsNone(info["type"])
        self.assertIsNone(info["value"])

    def test_mate_metadata_and_driving_value(self):
        mate = NS(Type=5, Alignment=1, Flipped=True, GetMateEntityCount=2,
                  DisplayDimension=NS(GetDimension2=lambda index: NS(SystemValue=.025)))
        info = self.sw._mate_info(NS(Name="Distance1", GetSpecificFeature2=mate, IsSuppressed=False))
        self.assertEqual(info["type"], "distance")
        self.assertEqual(info["alignment"], "anti_aligned")
        self.assertEqual(info["entity_count"], 2)
        self.assertFalse(info["suppressed"])
        self.assertTrue(info["flipped"])
        self.assertAlmostEqual(info["value"], .025)

    def test_missing_dimension_value_remains_unknown(self):
        for dimension in (None, NS(SystemValue=None)):
            mate = NS(DisplayDimension=NS(GetDimension2=lambda index: dimension))
            self.assertIsNone(self.sw._mate_info(NS(GetSpecificFeature2=mate))["value"])

    def test_mate_walk_stops_on_com_exception(self):
        from solidworks_mcp.automation import assembly
        sub = NS(GetNextSubFeature=None)
        group = NS(GetTypeName2="MateGroup", GetFirstSubFeature=sub)
        self.doc.FirstFeature = group
        original = assembly.com_get
        def read(obj, name, *args, **kwargs):
            if obj is group and name == "GetNextFeature":
                raise RuntimeError("tree unavailable")
            return original(obj, name, *args, **kwargs)
        with patch.object(assembly, "com_get", side_effect=read):
            self.assertEqual(self.sw._iter_mate_features(self.doc), [sub])

    def test_no_reported_problems_skips_detail_query(self):
        ext = NS(GetWhatsWrongCount=Mock(return_value=0), GetWhatsWrong=Mock())
        with patch(MODULE + "typed", return_value=ext):
            self.assertEqual(self.sw._whats_wrong(self.doc), [])
        ext.GetWhatsWrong.assert_not_called()

    def test_rename_noop_skips_tree_access(self):
        with patch.object(self.sw, "_iter_mate_features") as walk:
            for current, requested in [("", "New"), ("Old", ""), ("Old", "Old")]:
                self.assertIsNone(self.sw._rename_mate_feature(self.doc, current, requested))
        walk.assert_not_called()

    def test_rename_denied_does_not_report_new_name(self):
        class Feature:
            @property
            def Name(self):
                return "Old"
            @Name.setter
            def Name(self, value):
                raise RuntimeError("rename denied")
        feature = Feature()
        with patch.object(self.sw, "_iter_mate_features", return_value=[feature]):
            self.assertIsNone(self.sw._rename_mate_feature(self.doc, "Old", "New"))
        self.assertEqual(feature.Name, "Old")

    def test_fix_readback_after_selection_cleanup_failure(self):
        self.a.Select4 = Mock(return_value=True)
        self.doc.FixComponent = lambda: setattr(self.a, "IsFixed", True)
        self.doc.ClearSelection2 = Mock(side_effect=[True, RuntimeError("cleanup failed")])
        with patch(MODULE + "create_select_data", return_value=None):
            self.assertTrue(self.sw._set_component_fix_state(self.doc, self.a, True))
        self.assertEqual(self.doc.ClearSelection2.call_count, 2)
