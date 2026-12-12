"""Document dependency discovery failure and filtering contracts."""
import unittest
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch
from solidworks_mcp.automation.references import ReferenceOperations


class ReferenceDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.sw = ReferenceOperations()
        self.sw._result = lambda success, message, code, data=None: {
            "success": success, "message": message, "code": code, "data": data}
        self.sw._sw_app = SimpleNamespace(GetDocumentDependencies2=Mock())
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "target.sldasm")
        with open(self.path, "wb"):
            pass

    def test_active_document_error_is_preserved(self):
        error = {"success": False, "message": "No active document"}
        self.sw.get_active_doc = Mock(return_value=(None, error))
        self.assertIs(self.sw.list_document_references(), error)
        self.assertIs(self.sw.find_where_used(), error)
        self.sw._sw_app.GetDocumentDependencies2.assert_not_called()

    def test_empty_dependencies(self):
        for raw in (None, (), []):
            self.sw._sw_app.GetDocumentDependencies2.return_value = raw
            self.assertEqual(self.sw._dependencies_of(self.path), [])

    def test_dependency_filtering(self):
        part = os.path.join(self.tmp.name, "part.sldprt")
        self.sw._sw_app.GetDocumentDependencies2.return_value = [
            "empty", "", "self", self.path, "part", part,
            "duplicate", part, "dangling name"]
        result = self.sw.list_document_references(self.path)
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["count"], 1)
        self.assertEqual(result["data"]["missing"][0]["path"], part)
        self.assertEqual(result["data"]["by_kind"], {"part": 1})

    def test_search_scan_exception(self):
        with patch.object(self.sw, "_iter_documents", side_effect=OSError("scan failed")):
            with self.assertLogs("solidworks_mcp.automation.references", level="ERROR"):
                result = self.sw.search_documents(self.tmp.name)
        self.assertFalse(result["success"])
        self.assertIn("scan failed", result["message"])

    def test_reference_parsing_exception(self):
        with patch.object(self.sw, "_dependencies_of", side_effect=ValueError("invalid data")):
            with self.assertLogs("solidworks_mcp.automation.references", level="ERROR"):
                result = self.sw.list_document_references(self.path)
        self.assertFalse(result["success"])
        self.assertIn("invalid data", result["message"])

    def test_reverse_scan_exception(self):
        with patch.object(self.sw, "_iter_documents", side_effect=OSError("scan failed")):
            with self.assertLogs("solidworks_mcp.automation.references", level="ERROR"):
                result = self.sw.find_where_used(self.path)
        self.assertFalse(result["success"])
        self.assertIn("scan failed", result["message"])
