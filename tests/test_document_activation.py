"""Document activation regression tests with isolated COM doubles."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import workflow as wf
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class ActivateDocumentTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeSolidAutomation(FakeSolidDoc())
        self.first = NS(GetTitle=lambda: "Frame.SLDPRT",
                        GetPathName=lambda: r"C:\CAD\Frame.SLDPRT")
        self.second = NS(GetTitle=lambda: "Wheel.SLDPRT",
                         GetPathName=lambda: r"C:\CAD\Wheel.SLDPRT",
                         GetNext=lambda: None)
        self.first.GetNext = lambda: self.second
        self.app = NS(GetFirstDocument=lambda: self.first, ActiveDoc=self.first)
        self.sw._sw_app = self.app
        def activate(title, silent, options, errors):
            self.app.ActiveDoc = self.second if title == "Wheel.SLDPRT" else self.first
        self.app.ActivateDoc3 = Mock(side_effect=activate)
        self.variant = patch.object(wf.win32com.client,"VARIANT",return_value=object())
        self.variant.start()
        self.addCleanup(self.variant.stop)

    def test_not_connected(self):
        self.sw._sw_app = None
        self.assertFalse(self.sw.activate_document("Frame")["success"])

    def test_empty_title(self):
        self.assertFalse(self.sw.activate_document("")["success"])
        self.app.ActivateDoc3.assert_not_called()

    def test_full_title_case_insensitive(self):
        result = self.sw.activate_document("wheel.sldprt")
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["active"],"Wheel.SLDPRT")
        self.assertIs(self.app.ActiveDoc,self.second)

    def test_path_match(self):
        result = self.sw.activate_document(r"c:\cad\wheel.sldprt")
        self.assertTrue(result["success"],result)
        self.assertIs(self.app.ActiveDoc,self.second)

    def test_basename_match(self):
        self.assertTrue(self.sw.activate_document("Wheel")["success"])
        self.assertIs(self.app.ActiveDoc,self.second)

    def test_missing_document(self):
        result = self.sw.activate_document("Missing")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["open"],["Frame.SLDPRT","Wheel.SLDPRT"])
        self.app.ActivateDoc3.assert_not_called()

    def test_no_open_documents(self):
        self.app.GetFirstDocument = lambda: None
        result = self.sw.activate_document("Frame")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["open"],[])

    def test_missing_title_and_path(self):
        self.first.GetTitle = lambda: None
        self.first.GetPathName = lambda: None
        result = self.sw.activate_document("Wheel")
        self.assertTrue(result["success"],result)

    def test_activation_rejected_by_readback(self):
        self.app.ActivateDoc3 = Mock(return_value=True)
        result = self.sw.activate_document("Wheel")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["active"],"Frame.SLDPRT")
        self.assertEqual(result["data"]["requested"],"Wheel.SLDPRT")

    def test_activation_com_exception(self):
        self.app.ActivateDoc3 = Mock(side_effect=RuntimeError("COM"))
        self.assertFalse(self.sw.activate_document("Wheel")["success"])

    def test_activation_exception_but_target_already_active(self):
        self.app.ActivateDoc3 = Mock(side_effect=RuntimeError("COM"))
        self.assertTrue(self.sw.activate_document("Frame")["success"])

    def test_active_document_missing_after_activation(self):
        self.app.ActiveDoc = None
        self.app.ActivateDoc3 = Mock()
        result = self.sw.activate_document("Wheel")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["active"],"")

    def test_variant_creation_failure(self):
        with patch.object(wf.win32com.client,"VARIANT",side_effect=RuntimeError("COM")):
            self.assertFalse(self.sw.activate_document("Wheel")["success"])
        self.app.ActivateDoc3.assert_not_called()
