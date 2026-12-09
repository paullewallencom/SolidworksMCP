"""Document inspection across property- and method-style COM wrappers."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from test_v6 import FakeSolidAutomation, FakeSolidDoc


class DocumentInspectionTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)

    def test_part_information_counts_hidden_bodies(self):
        self.doc.GetType = 1
        self.doc.GetPathName = lambda: ""
        self.doc.GetFeatureCount = 7
        self.doc.SketchManager = SimpleNamespace(ActiveSketch=object())
        self.doc.GetBodies2 = Mock(return_value=[object(), object()])
        result = self.sw.get_document_info()
        self.assertTrue(result["success"], result)
        data = result["data"]
        self.assertEqual(data["path"], "Not saved")
        self.assertEqual(data["type"], "Part")
        self.assertEqual(data["feature_count"], 7)
        self.assertTrue(data["has_active_sketch"])
        self.assertEqual(data["solid_body_count"], 2)
        self.doc.GetBodies2.assert_called_once_with(0, False)

    def test_unavailable_body_count_is_distinct_from_empty_part(self):
        self.doc.GetBodies2 = Mock(side_effect=[(), RuntimeError("unavailable")])
        self.assertEqual(self.sw.get_document_info()["data"]["solid_body_count"], 0)
        self.assertIsNone(self.sw.get_document_info()["data"]["solid_body_count"])

    def test_assembly_skips_part_only_query(self):
        self.doc.GetType = lambda: 2
        self.doc.GetBodies2 = Mock()
        result = self.sw.get_document_info()
        self.assertEqual(result["data"]["type"], "Assembly")
        self.assertNotIn("solid_body_count", result["data"])
        self.doc.GetBodies2.assert_not_called()

    def test_list_documents_handles_properties_and_methods(self):
        for use_methods in (False, True):
            with self.subTest(use_methods=use_methods):
                def member(value):
                    return (lambda: value) if use_methods else value

                last = SimpleNamespace(GetTitle=member("Layout"), GetType=member(3), GetNext=member(None))
                first = SimpleNamespace(GetTitle=member("Rail"), GetType=member(1), GetNext=member(last))
                self.sw._sw_app = SimpleNamespace(RevisionNumber="34.5.2", GetFirstDocument=member(first))
                result = self.sw.list_open_documents()
                self.assertTrue(result["success"], result)
                self.assertEqual(result["data"]["documents"], [
                    {"title": "Rail", "type": "Part"}, {"title": "Layout", "type": "Drawing"}])

    def test_empty_session_returns_empty_document_list(self):
        self.sw._sw_app = SimpleNamespace(RevisionNumber="34.5.2", GetFirstDocument=lambda: None)
        self.assertEqual(self.sw.list_open_documents()["data"]["documents"], [])
