"""Native opens and neutral imports at the SOLIDWORKS application boundary."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pythoncom

from solidworks_mcp.constants import SwDocumentTypes, SwErrors
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class DocumentOpenTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.doc = FakeSolidDoc()
        self.doc.GetTitle = lambda: "Chassis"
        self.app = SimpleNamespace(RevisionNumber="34.5.2", OpenDoc6=Mock(return_value=self.doc),
                                   LoadFile4=Mock(return_value=self.doc), GetImportFileData=Mock())
        self.sw = FakeSolidAutomation(self.doc)
        self.sw._sw_app = self.app

    def fixture(self, filename):
        path = self.root / filename
        path.touch()
        return str(path)

    def test_missing_file_never_calls_open_or_import(self):
        result = self.sw.open_document(str(self.root / "missing.step"))
        self.assertEqual(result["error_code"], SwErrors.swFileNotFoundError)
        self.app.OpenDoc6.assert_not_called()
        self.app.LoadFile4.assert_not_called()

    def test_native_extensions_select_correct_document_type(self):
        for extension, expected in (("SLDPRT", SwDocumentTypes.swDocPART),
                                    ("sldasm", SwDocumentTypes.swDocASSEMBLY),
                                    ("SLDDRW", SwDocumentTypes.swDocDRAWING)):
            with self.subTest(extension=extension):
                path = self.fixture("Chassis." + extension)
                result = self.sw.open_document(path)
                self.assertTrue(result["success"], result)
                self.assertEqual(self.app.OpenDoc6.call_args.args[:4], (path, int(expected), 0, ""))
                self.assertEqual(result["data"]["name"], "Chassis")
                self.assertNotIn("configuration", result["data"])
        self.app.LoadFile4.assert_not_called()

    def test_open_flags_and_configuration_are_forwarded(self):
        path = self.fixture("Chassis.SLDASM")
        for options, flags in (({"silent": True}, 1), ({"read_only": True}, 2),
                               ({"view_only": True}, 4), ({"lightweight": True}, 192),
                               ({"dont_load_hidden_components": True}, 256),
                               ({"silent": True, "read_only": True, "lightweight": True}, 195)):
            with self.subTest(options=options):
                result = self.sw.open_document(path, configuration="Field", **options)
                self.assertTrue(result["success"], result)
                self.assertEqual(self.app.OpenDoc6.call_args.args[2:4], (flags, "Field"))
                self.assertEqual(result["data"]["configuration"], "Field")

    def test_native_open_reports_warnings_and_distinguishes_errors(self):
        path = self.fixture("Chassis.sldasm")
        for doc, code, success in ((self.doc, 0, True), (self.doc, 8, False), (None, 0, False)):
            with self.subTest(code=code, success=success):
                def open_doc(path, kind, flags, configuration, errors, warnings):
                    errors.value = code
                    warnings.value = 2
                    return doc
                self.app.OpenDoc6.side_effect = open_doc
                result = self.sw.open_document(path)
                self.assertEqual(result["success"], success)
                self.assertEqual(result["data"]["warnings"], 2)
                if not success:
                    self.assertEqual(result["error_code"], SwErrors.swFileLoadError)
                    self.assertEqual(result["data"]["errors"], code)

    def test_step_uses_import_options_and_reports_unsaved_part(self):
        path = self.fixture("Chassis.STEP")
        settings = object()
        self.app.GetImportFileData.return_value = settings
        result = self.sw.open_document(path, read_only=True)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["imported_format"], "step")
        self.assertIn("unsaved", result["data"]["note"])
        self.assertEqual(self.app.LoadFile4.call_args.args[:3], (path, "", settings))
        self.app.OpenDoc6.assert_not_called()

    def test_import_without_options_passes_null_dispatch(self):
        path = self.fixture("Mesh.stl")
        self.app.GetImportFileData.side_effect = RuntimeError("Options unavailable")
        result = self.sw.open_document(path)
        self.assertTrue(result["success"], result)
        options = self.app.LoadFile4.call_args.args[2]
        self.assertEqual(options.varianttype, pythoncom.VT_DISPATCH)
        self.assertIsNone(options.value)

    def test_import_diagnostics_propagate_without_native_retry(self):
        path = self.fixture("Chassis.step")
        def load_file(path, arguments, settings, errors):
            errors.value = 16
            return self.doc
        self.app.LoadFile4.side_effect = load_file
        result = self.sw.open_document(path)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], SwErrors.swFileLoadError)
        self.assertEqual(result["data"]["errors"], 16)
        self.app.OpenDoc6.assert_not_called()
