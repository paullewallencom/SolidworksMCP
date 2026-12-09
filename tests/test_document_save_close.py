"""Document save and close guarantees, using temporary files and a fake CAD session."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.constants import SwErrors
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class DocumentSaveCloseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "Rail.SLDPRT"
        self.doc = FakeSolidDoc()
        self.doc.GetPathName = lambda: str(self.path)
        self.doc.GetTitle = lambda: self.path.name
        self.doc.SaveAs = Mock()
        self.sw = FakeSolidAutomation(self.doc)
        self.app = SimpleNamespace(ActiveDoc=self.doc, CloseDoc=Mock())
        self.sw._sw_app = self.app

    def test_existing_different_file_requires_overwrite(self):
        target = self.root / "Other.SLDPRT"
        target.write_bytes(b"existing part")
        result = self.sw.save_document(str(target), overwrite=False)
        self.assertEqual(result["error_code"], SwErrors.swInvalidInput)
        self.assertEqual(target.read_bytes(), b"existing part")
        self.doc.SaveAs.assert_not_called()

    def test_part_cannot_be_saved_as_native_assembly(self):
        target = self.root / "Rail.SLDASM"
        result = self.sw.save_document(str(target))
        self.assertEqual(result["error_code"], SwErrors.swInvalidFileType)
        self.assertFalse(target.exists())
        self.doc.SaveAs.assert_not_called()

    def test_current_file_can_be_updated_with_overwrite_disabled(self):
        self.path.write_bytes(b"old")
        os.utime(self.path, (1000000000, 1000000000))
        def save(path):
            Path(path).write_bytes(b"updated")
            return True
        self.doc.SaveAs.side_effect = save
        result = self.sw.save_document(str(self.path), overwrite=False)
        self.assertTrue(result["success"], result)
        self.assertEqual(self.path.read_bytes(), b"updated")
        self.assertEqual(result["data"]["method"], "SaveAs")

    def test_success_return_requires_new_or_updated_file(self):
        self.doc.SaveAs.return_value = True
        for existing in (False, True):
            with self.subTest(existing=existing):
                if existing:
                    self.path.write_bytes(b"old")
                result = self.sw.save_document(str(self.path))
                self.assertFalse(result["success"])
                self.assertEqual(result["error_code"], SwErrors.swFileSaveError)
                self.assertEqual(self.path.exists(), existing)

    def test_unsaved_part_cannot_be_saved_in_place(self):
        self.doc.GetPathName = lambda: ""
        result = self.sw.save_document()
        self.assertEqual(result["error_code"], SwErrors.swFileSaveError)
        self.doc.SaveAs.assert_not_called()

    def test_dirty_document_stays_open_until_discard_requested(self):
        self.doc.GetSaveFlag = lambda: True
        self.app.CloseDoc.side_effect = lambda title: setattr(self.app, "ActiveDoc", None)
        result = self.sw.close_document()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["unsaved_changes"])
        self.app.CloseDoc.assert_not_called()
        result = self.sw.close_document(discard_changes=True)
        self.assertTrue(result["success"], result)
        self.app.CloseDoc.assert_called_once_with(self.path.name)

    def test_failed_save_prevents_close_and_returns_save_diagnostics(self):
        typed_doc = SimpleNamespace(Save3=lambda *args: (False, 8, 2))
        with patch("solidworks_mcp.automation.documents.typed", return_value=typed_doc):
            result = self.sw.close_document(save=True)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], SwErrors.swFileSaveError)
        self.assertEqual(result["data"], {"errors": 8, "warnings": 2})
        self.app.CloseDoc.assert_not_called()

    def test_close_reports_failure_if_document_is_still_active(self):
        result = self.sw.close_document(discard_changes=True)
        self.app.CloseDoc.assert_called_once_with(self.path.name)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["document"], self.path.name)
