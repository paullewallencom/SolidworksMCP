"""Regression coverage for drawing document and sheet operations."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.automation.drawings import DrawingOperations
from solidworks_mcp.constants import SwDocumentTypes, SwErrors
from solidworks_mcp.utils.units import UnitConverter


class DrawingDoc:
    def __init__(self):
        self.GetType = SwDocumentTypes.swDocDRAWING
        self.GetSheetNames = ["Sheet1"]
        self.GetCurrentSheet = SimpleNamespace(GetName="Sheet1")
        self.SetupSheet5 = Mock(return_value=True)
        self.NewSheet4 = Mock(side_effect=self._add)
        self.activation_calls = []

    def _add(self, *args):
        self.GetSheetNames.append(args[0] or "Sheet2")
        return True

    def ActivateSheet(self, name):
        self.activation_calls.append(name)
        self.GetCurrentSheet.GetName = name
        return False  # readback, rather than the return value, is authoritative


class DrawingHarness(DrawingOperations):
    """Exercise the mixin without starting SOLIDWORKS or resolving a typelib."""
    def __init__(self):
        self.doc = DrawingDoc()
        self.is_connected = True
        self.connect = Mock(return_value={"success": True})
        self._units = UnitConverter("mm")
        self._create_from_template = Mock(return_value=(
            self.doc, {"template": "Drawing.drwdot", "template_source": "config"}))
        self._get_doc_title = Mock(return_value="Drawing1")
        self.get_active_doc = Mock(return_value=(self.doc, None))

    def _result(self, success, message, error_code=SwErrors.swSuccess, data=None):
        result = {"success": success, "message": message,
                  "error_code": int(error_code)}
        if data:
            result["data"] = data
        return result


class DrawingDocumentTests(unittest.TestCase):
    def setUp(self):
        self.sw = DrawingHarness()
        self.doc = self.sw.doc
        patcher = patch("solidworks_mcp.automation.drawings.typed", return_value=None)
        self.typed = patcher.start()
        self.addCleanup(patcher.stop)

    def assert_invalid_sheet_arguments(self, **kwargs):
        for operation in (self.sw.create_new_drawing, self.sw.add_sheet):
            with self.subTest(operation=operation.__name__, kwargs=kwargs):
                result = operation(**kwargs)
                self.assertFalse(result["success"], result)
                self.assertEqual(result["error_code"], SwErrors.swInvalidInput)
        self.sw._create_from_template.assert_not_called()
        self.doc.SetupSheet5.assert_not_called()
        self.doc.NewSheet4.assert_not_called()

    def test_missing_custom_width(self):
        self.assert_invalid_sheet_arguments(paper_size="custom", height=100)

    def test_missing_custom_height(self):
        self.assert_invalid_sheet_arguments(paper_size="custom", width=100)

    def test_zero_custom_dimension(self):
        self.assert_invalid_sheet_arguments(paper_size="custom", width=0, height=100)

    def test_negative_dimension(self):
        self.assert_invalid_sheet_arguments(width=-1)

    def test_nonfinite_dimensions(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            self.assert_invalid_sheet_arguments(width=value)

    def test_nonnumeric_dimension(self):
        self.assert_invalid_sheet_arguments(width="wide")

    def test_invalid_scale_numerator(self):
        for value in (0, -1, float("nan"), float("inf"), None):
            self.assert_invalid_sheet_arguments(scale_numerator=value)

    def test_invalid_scale_denominator(self):
        for value in (0, -1, float("nan"), float("inf"), "bad"):
            self.assert_invalid_sheet_arguments(scale_denominator=value)

    def test_unknown_paper(self):
        self.assert_invalid_sheet_arguments(paper_size="A7")

    def test_failed_connection(self):
        self.sw.is_connected = False
        failure = {"success": False, "message": "connection failed"}
        self.sw.connect.return_value = failure
        self.assertIs(self.sw.create_new_drawing(), failure)
        self.sw._create_from_template.assert_not_called()

    def test_reconnect_success(self):
        self.sw.is_connected = False
        result = self.sw.create_new_drawing()
        self.assertTrue(result["success"], result)
        self.sw.connect.assert_called_once_with()
        self.sw._create_from_template.assert_called_once_with("drawing")

    def test_missing_template(self):
        failure = {"success": False, "message": "missing drawing template"}
        self.sw._create_from_template.return_value = (None, failure)
        self.assertIs(self.sw.create_new_drawing(), failure)
        self.doc.SetupSheet5.assert_not_called()

    def test_template_exception(self):
        self.sw._create_from_template.side_effect = RuntimeError("template failure")
        result = self.sw.create_new_drawing()
        self.assertFalse(result["success"])
        self.assertIn("template failure", result["message"])

    def test_setup_false_preserves_created_document(self):
        self.doc.SetupSheet5.return_value = False
        result = self.sw.create_new_drawing()
        self.assertTrue(result["success"], result)
        self.assertFalse(result["data"]["sheet_setup_applied"])
        self.assertEqual(result["data"]["template"], "Drawing.drwdot")

    def test_setup_exception_reports_unapplied(self):
        self.doc.SetupSheet5.side_effect = RuntimeError("COM failure")
        result = self.sw.create_new_drawing()
        self.assertTrue(result["success"], result)
        self.assertFalse(result["data"]["sheet_setup_applied"])

    def test_typed_setup_custom_inches(self):
        wrapper = SimpleNamespace(SetupSheet5=Mock(return_value=True))
        self.typed.return_value = wrapper
        result = self.sw.create_new_drawing(
            paper_size=" CUSTOM ", width=10, height=5, unit="inch",
            first_angle=True, scale_numerator=2, scale_denominator=3,
            sheet_format="format.slddrt")
        self.assertTrue(result["success"], result)
        args = wrapper.SetupSheet5.call_args.args
        self.assertEqual(args[:7], ("Sheet1", 12, 12, 2.0, 3.0, True, "format.slddrt"))
        self.assertAlmostEqual(args[7], 0.254)
        self.assertAlmostEqual(args[8], 0.127)
        self.assertEqual(args[9:], ("", True))
        self.doc.SetupSheet5.assert_not_called()
        self.assertEqual(result["data"]["scale"], [2.0, 3.0])

    def test_default_sheet_name_and_paper(self):
        self.doc.GetCurrentSheet = None
        result = self.sw.create_new_drawing(paper_size=None)
        self.assertTrue(result["success"], result)
        self.assertEqual(self.doc.SetupSheet5.call_args.args[:3], ("Sheet1", 8, 13))

    def test_document_error_propagated(self):
        failure = {"success": False, "message": "no active document"}
        self.sw.get_active_doc.return_value = (None, failure)
        for operation, args in ((self.sw.list_sheets, ()), (self.sw.add_sheet, ()),
                                (self.sw.activate_sheet, ("Sheet1",))):
            self.assertIs(operation(*args), failure)
        self.doc.NewSheet4.assert_not_called()

    def test_wrong_document_type(self):
        self.doc.GetType = SwDocumentTypes.swDocASSEMBLY
        result = self.sw.add_sheet()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["document_type"], int(SwDocumentTypes.swDocASSEMBLY))
        self.doc.NewSheet4.assert_not_called()

    def test_empty_sheet_list(self):
        self.doc.GetSheetNames = None
        self.doc.GetCurrentSheet = None
        self.assertEqual(self.sw.list_sheets()["data"], {"sheets": [], "active": None})

    def test_list_exception(self):
        self.sw.get_active_doc.side_effect = RuntimeError("lost drawing")
        result = self.sw.list_sheets()
        self.assertFalse(result["success"])
        self.assertIn("lost drawing", result["message"])

    def test_activation_missing_name(self):
        self.assertFalse(self.sw.activate_sheet("")["success"])
        self.assertEqual(self.doc.activation_calls, [])

    def test_activation_readback_overrides_false_return(self):
        self.doc.GetSheetNames.append("Sheet2")
        self.assertTrue(self.sw.activate_sheet("Sheet2")["success"])
        self.assertEqual(self.doc.activation_calls, ["Sheet2"])

    def test_activation_exception(self):
        self.sw.get_active_doc.side_effect = RuntimeError("lost drawing")
        self.assertFalse(self.sw.activate_sheet("Sheet1")["success"])

    def test_add_custom_sheet_with_generated_name(self):
        result = self.sw.add_sheet(paper_size="custom", width=20, height=30,
                                   unit="cm", scale_numerator=3, scale_denominator=2,
                                   first_angle=True, sheet_format="format.slddrt")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["sheet"], "Sheet2")
        args = self.doc.NewSheet4.call_args.args
        self.assertEqual(args[:7], ("", 12, 12, 3.0, 2.0, True, "format.slddrt"))
        self.assertAlmostEqual(args[7], 0.2)
        self.assertAlmostEqual(args[8], 0.3)

    def test_add_exception_no_new_sheet(self):
        self.doc.NewSheet4.side_effect = RuntimeError("COM failure")
        result = self.sw.add_sheet("Sheet2")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["sheets"], ["Sheet1"])

    def test_add_readback_overrides_false_return(self):
        def add_then_false(*args):
            self.doc._add(*args)
            return False
        self.doc.NewSheet4.side_effect = add_then_false
        self.assertTrue(self.sw.add_sheet("Sheet2")["success"])

    def test_add_outer_exception(self):
        self.sw.get_active_doc.side_effect = RuntimeError("lost drawing")
        self.assertFalse(self.sw.add_sheet("Sheet2")["success"])
