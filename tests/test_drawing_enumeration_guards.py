import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import test_v6 as fixtures
from solidworks_mcp.constants import SwErrors


class DrawingEnumerationGuards(unittest.TestCase):
    def setUp(self):
        self.view = fixtures.FakeDrawingView("Front")
        self.doc = fixtures.FakeDrawingDoc(views={"Sheet1": [self.view]})
        self.sw = fixtures.FakeDrawingAutomation(self.doc)
        p = patch("solidworks_mcp.automation.drawings.typed", return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def test_no_sheet_views(self):
        self.doc.GetViews = lambda: None
        self.assertEqual(self.sw._sheet_view_names(self.doc), [])

    def test_empty_sheet_entries_and_unnamed_views(self):
        self.doc.GetViews = lambda: [[], [fixtures.FakeSheet("Sheet1"), NS(Name=None), self.view]]
        self.assertEqual(self.sw._sheet_view_names(self.doc), ["Front"])
        self.assertEqual(self.sw._iter_views(self.doc), [self.doc.GetViews()[1][1], self.view])

    def test_other_sheet_excluded_from_names(self):
        self.doc.sheets.append("Sheet2")
        self.doc.views["Sheet2"] = [fixtures.FakeDrawingView("Back")]
        self.assertEqual(self.sw._sheet_view_names(self.doc), ["Front"])
        self.assertEqual([v.Name for v in self.sw._iter_views(self.doc, False)], ["Front", "Back"])

    def test_missing_current_sheet_lists_available_views(self):
        self.doc.GetCurrentSheet = lambda: None
        self.assertEqual(self.sw._sheet_view_names(self.doc), ["Front"])

    def test_model_resolution_skips_unreferenced_view(self):
        self.doc.views["Sheet1"].insert(0, fixtures.FakeDrawingView("Empty", document_path=None))
        self.assertEqual(self.sw._resolve_model_name(self.doc), ("C:/parts/Part1.SLDPRT", None))

    def test_document_error_prevents_view_operations(self):
        failure = {"success": False, "message": "No drawing"}
        with patch.object(self.sw, "get_active_doc", return_value=(None, failure)):
            for operation, args in [
                (self.sw.insert_drawing_view, ()),
                (self.sw.insert_standard_views, ()),
                (self.sw.set_view_scale, ("Front",)),
                (self.sw.list_drawing_views, ()),
                (self.sw.insert_section_view, ("Front", [0, 0], [10, 0], 100, 100)),
                (self.sw.insert_detail_view, ("Front", [0, 0], 5, 100, 100)),
                (self.sw.insert_model_annotations, ()),
                (self.sw.insert_bom_table, ())]:
                with self.subTest(operation=operation.__name__):
                    self.assertIs(operation(*args), failure)
        self.assertEqual(self.doc.calls, [])

    def test_outer_view_errors_are_reported(self):
        with patch.object(self.sw, "get_active_doc", side_effect=RuntimeError("lost drawing")):
            for operation, args in [
                (self.sw.insert_drawing_view, ()),
                (self.sw.insert_standard_views, ()),
                (self.sw.set_view_scale, ("Front",)),
                (self.sw.list_drawing_views, ()),
                (self.sw.insert_section_view, ("Front", [0, 0], [10, 0], 100, 100)),
                (self.sw.insert_detail_view, ("Front", [0, 0], 5, 100, 100)),
                (self.sw.insert_model_annotations, ())]:
                with self.subTest(operation=operation.__name__):
                    result = operation(*args)
                    self.assertFalse(result["success"])
                    self.assertIn("lost drawing", result["message"])
        self.assertEqual(self.doc.calls, [])

    def test_missing_model_prevents_standard_views(self):
        self.view.ReferencedDocument = None
        result = self.sw.insert_standard_views()
        self.assertFalse(result["success"])
        self.assertIn("No model to reference", result["message"])
        self.assertEqual(self.doc.calls, [])

    def test_missing_detail_parent_prevents_sketch_creation(self):
        result = self.sw.insert_detail_view("Missing", [0, 0], 5, 100, 100)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["existing_views"], ["Front"])
        self.assertEqual(self.doc.SketchManager.circles, [])
        self.assertEqual(self.doc.activated_views, [])

    def test_missing_scale_target_does_not_change_existing_view(self):
        result = self.sw.set_view_scale("Missing", 2, 3)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["existing_views"], ["Front"])
        self.assertEqual(self.view.ScaleRatio, (1.0, 1.0))
        self.assertTrue(self.view.UseSheetScale)

    def test_rename_failure_reports_actual_name(self):
        class Unrenameable(fixtures.FakeDrawingView):
            @property
            def Name(self):
                return "Actual"
            @Name.setter
            def Name(self, value):
                if value != "Actual":
                    raise RuntimeError("rename denied")
        self.doc.next_views = [Unrenameable("Actual")]
        result = self.sw.insert_drawing_view(name="Requested")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["view"]["name"], "Actual")

    def test_bom_explicit_configuration_forwarded(self):
        result = self.sw.insert_bom_table("Front", configuration="Alternate")
        self.assertTrue(result["success"])
        self.assertIn("Alternate", self.view.bom_calls[0])
