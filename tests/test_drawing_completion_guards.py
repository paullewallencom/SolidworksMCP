import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import test_drawing_annotation_guards as fixtures


class DrawingCompletionGuards(unittest.TestCase):
    setUp = fixtures.DrawingAnnotationGuardTests.setUp

    def test_document_failure_blocks_annotations(self):
        failure = {"success": False, "message": "no drawing"}
        with patch.object(self.sw, "get_active_doc", return_value=(None, failure)):
            for operation, args in [
                (self.sw.add_drawing_dimension, ([[1, 2]], 10, 20)),
                (self.sw.insert_drawing_note, ("hello", 10, 20)),
                (self.sw.insert_balloons, ()),
                (self.sw.insert_center_marks, ([[1, 2]],)),
                (self.sw.list_drawing_annotations, ())]:
                with self.subTest(operation=operation.__name__):
                    self.assertIs(operation(*args), failure)
        self.doc.ClearSelection2.assert_not_called()

    def test_outer_annotation_errors(self):
        with patch.object(self.sw, "get_active_doc", side_effect=RuntimeError("lost drawing")):
            for operation, args in [
                (self.sw.add_drawing_dimension, ([[1, 2]], 10, 20)),
                (self.sw.insert_drawing_note, ("hello", 10, 20)),
                (self.sw.insert_balloons, ()),
                (self.sw.insert_center_marks, ([[1, 2]],)),
                (self.sw.list_drawing_annotations, ())]:
                with self.subTest(operation=operation.__name__):
                    result = operation(*args)
                    self.assertFalse(result["success"])
                    self.assertIn("lost drawing", result["message"])
        self.doc.ClearSelection2.assert_not_called()

    def test_dimension_api_exception_reports_failure(self):
        original = __import__("solidworks_mcp.automation.drawings", fromlist=["com_get"]).com_get
        def read(obj, name, *args, **kwargs):
            if obj is self.doc and name == "AddDimension2":
                raise RuntimeError("dimension failed")
            return original(obj, name, *args, **kwargs)
        with patch.object(self.sw, "_select_sheet_point", return_value=True), patch("solidworks_mcp.automation.drawings.com_get", side_effect=read):
            result = self.sw.add_drawing_dimension([[1, 2]], 10, 20)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"], "dimension failed")

    def test_note_api_exception_reports_failure(self):
        from solidworks_mcp.automation import drawings
        original = drawings.com_get
        def read(obj, name, *args, **kwargs):
            if obj is self.doc and name == "InsertNote":
                raise RuntimeError("note failed")
            return original(obj, name, *args, **kwargs)
        with patch.object(drawings, "com_get", side_effect=read):
            result = self.sw.insert_drawing_note("hello", 10, 20)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"], "note failed")

    def test_specific_annotation_without_text(self):
        annotation = NS(GetSpecificAnnotation=NS(GetText="", GetDimension=None))
        info = self.sw._annotation_info(annotation)
        self.assertNotIn("text", info)
        self.assertNotIn("dimension", info)

    def test_invalid_dimension_kind_and_empty_entities(self):
        self.assertFalse(self.sw.add_drawing_dimension([[1, 2]], 10, 20, dimension_type="unknown")["success"])
        self.assertFalse(self.sw.add_drawing_dimension([], 10, 20)["success"])
        self.doc.ClearSelection2.assert_not_called()

    def test_invalid_balloon_content(self):
        self.doc.AutoBalloon3 = Mock()
        result = self.sw.insert_balloons(lower_text_content="unknown")
        self.assertFalse(result["success"])
        self.doc.AutoBalloon3.assert_not_called()

    def test_empty_center_mark_points(self):
        self.doc.InsertCenterMark2 = Mock()
        self.assertFalse(self.sw.insert_center_marks([])["success"])
        self.doc.InsertCenterMark2.assert_not_called()
        self.doc.ClearSelection2.assert_not_called()

    def test_invalid_annotation_filter(self):
        self.view.GetAnnotations = Mock()
        result = self.sw.list_drawing_annotations(annotation_type="unknown")
        self.assertFalse(result["success"])
        self.view.GetAnnotations.assert_not_called()

    def test_named_center_mark_view_activated(self):
        self.doc.InsertCenterMark2 = Mock(side_effect=lambda *args: setattr(self, "count", 1))
        with patch.object(self.sw, "_select_sheet_point", return_value=True):
            result = self.sw.insert_center_marks([[1, 2]], view_name="Front")
        self.assertTrue(result["success"])
        self.assertEqual(self.doc.activated_views, ["Front"])
        self.assertEqual(result["data"]["center_mark_count"], 1)

    def test_explicit_model_resolution_failure_blocks_creation(self):
        with patch.object(self.sw, "_resolve_model_name", return_value=("", {"success": False, "message": "model unavailable"})):
            result = self.sw.insert_drawing_view()
        self.assertFalse(result["success"])
        self.assertEqual(self.doc.calls, [])


    def test_nonfinite_converted_placement_blocks_mutation(self):
        self.doc.InsertNote = Mock()
        self.doc.AddDimension2 = Mock()
        for operation, args in [
            (self.sw.insert_drawing_view, ()),
            (self.sw.insert_bom_table, ()),
            (self.sw.add_drawing_dimension, ([[1, 2]],)),
            (self.sw.insert_drawing_note, ("hello",))]:
            with self.subTest(operation=operation.__name__), patch.object(self.sw._units, "to_meters", side_effect=[float("inf"), 0.01]):
                result = operation(*args, x=10, y=20)
                self.assertFalse(result["success"])
                self.assertIn("finite", result["message"])
        self.doc.ClearSelection2.assert_not_called()
        self.doc.InsertNote.assert_not_called()
        self.doc.AddDimension2.assert_not_called()
        self.assertEqual(self.view.bom_calls, [])
        self.assertEqual(self.doc.calls, [])

    def test_nonfinite_converted_selection_never_reaches_com(self):
        with patch.object(self.sw._units, "to_meters", side_effect=[0.01, float("inf")]), patch("solidworks_mcp.automation.drawings.select_by_id2") as select:
            self.assertFalse(self.sw._select_sheet_point(self.doc, [1, 2], "EDGE"))
        select.assert_not_called()

    def test_named_dimension_activates_view_before_selection(self):
        def select(*args, **kwargs):
            self.assertEqual(self.doc.activated_views, ["Front"])
            return True
        def add(*args):
            self.count += 1
        self.doc.AddDimension2 = add
        with patch.object(self.sw, "_select_sheet_point", side_effect=select):
            result = self.sw.add_drawing_dimension([[1, 2]], 10, 20, view_name="Front")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["added"], 1)

    def test_named_note_activates_view_before_insertion(self):
        def insert(text):
            self.assertEqual(self.doc.activated_views, ["Front"])
            return NS(GetAnnotation=lambda: NS(SetPosition=lambda *args: True), GetText=lambda: text)
        self.doc.InsertNote = insert
        result = self.sw.insert_drawing_note("hello", 10, 20, view_name="Front")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["view"], "Front")

    def test_named_annotation_listing_excludes_other_views(self):
        from test_v6 import FakeDrawingView
        other = FakeDrawingView("Back")
        other.GetAnnotations = Mock()
        self.doc.views["Sheet1"].append(other)
        self.view.GetAnnotations = lambda: [NS(GetName="A", GetType=6)]
        result = self.sw.list_drawing_annotations(view_name="Front")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["total"], 1)
        self.assertEqual([v["view"] for v in result["data"]["views"]], ["Front"])
        other.GetAnnotations.assert_not_called()
