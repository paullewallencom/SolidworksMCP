"""Template selection and document creation through the public CAD operations."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_v6 import FakeSolidAutomation, FakeSolidDoc


class DocumentCreationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.doc = FakeSolidDoc()
        self.doc.GetTitle = lambda: "New chassis"
        self.doc.ShowNamedView2 = Mock()
        self.doc.ViewZoomtofit2 = Mock()
        self.sw = FakeSolidAutomation(self.doc)
        self.sw._config = SimpleNamespace(part_template="auto", assembly_template="auto")
        self.app = SimpleNamespace(RevisionNumber="34.5.2", NewDocument=Mock(return_value=self.doc))
        self.sw._sw_app = self.app
        discovery = patch("solidworks_mcp.automation.documents.find_template", return_value=None)
        self.discover = discovery.start()
        self.addCleanup(discovery.stop)

    def template(self, name):
        path = self.root / name
        path.touch()
        return str(path)

    def test_explicit_part_and_assembly_templates_take_precedence(self):
        part = self.template("Rail.prtdot")
        assembly = self.template("Chassis.asmdot")
        self.sw._config.part_template = part
        self.sw._config.assembly_template = assembly
        for create, expected, path in ((self.sw.create_new_part, "Part", part),
                                       (self.sw.create_new_assembly, "Assembly", assembly)):
            with self.subTest(document_type=expected):
                result = create()
                self.assertTrue(result["success"], result)
                self.assertEqual(result["data"], {"name": "New chassis", "type": expected,
                                                  "template": path, "template_source": "mcp_config"})
                self.app.NewDocument.assert_called_with(path, 0, 0, 0)
        self.discover.assert_not_called()

    def test_missing_explicit_template_reports_error_without_creating_document(self):
        self.sw._config.part_template = str(self.root / "missing.prtdot")
        result = self.sw.create_new_part()
        self.assertFalse(result["success"])
        error = result["data"]["error"]
        self.assertEqual(error["code"], "CAPABILITY_UNAVAILABLE")
        self.assertEqual(error["details"], {"document_type": "part",
                                            "template_source": "configured_path_missing"})
        self.discover.assert_not_called()
        self.app.NewDocument.assert_not_called()

    def test_automatic_assembly_template_uses_filesystem_match(self):
        self.discover.return_value = self.template("Discovered.asmdot")
        result = self.sw.create_new_assembly()
        self.assertTrue(result["success"], result)
        self.discover.assert_called_once_with("assembly")
        self.app.NewDocument.assert_called_once_with(self.discover.return_value, 0, 0, 0)
        self.assertEqual(result["data"]["template_source"], "filesystem_discovery")

    def test_auto_mode_reports_unavailable_when_no_source_has_a_template(self):
        self.discover.return_value = str(self.root / "stale.prtdot")
        with patch("solidworks_mcp.automation.documents.resolve_solidworks_constant",
                   side_effect=LookupError("Preference unavailable")):
            result = self.sw.create_new_part()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["error"]["details"]["template_source"], "not_configured")
        self.app.NewDocument.assert_not_called()

    def test_rejected_template_reports_path_and_source(self):
        path = self.template("Rejected.asmdot")
        self.sw._config.assembly_template = path
        self.app.NewDocument.return_value = None
        result = self.sw.create_new_assembly()
        self.assertFalse(result["success"])
        error = result["data"]["error"]
        self.assertEqual(error["code"], "COM_MEMBER_MISMATCH")
        self.assertEqual(error["details"], {"template": path, "template_source": "mcp_config"})
        self.doc.ShowNamedView2.assert_not_called()

    def test_view_failure_does_not_lose_created_document(self):
        self.sw._config.part_template = self.template("Rail.prtdot")
        self.doc.ShowNamedView2.side_effect = RuntimeError("View unavailable")
        result = self.sw.create_new_part()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["name"], "New chassis")
        self.app.NewDocument.assert_called_once()
