"""Readback checks for dimensions and equation table changes after a rebuild."""
import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.constants import SwErrors
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class EquationTable:
    def __init__(self):
        self.rows = ['"Rail" = 20mm']

    def GetCount(self):
        return len(self.rows)

    def Equation(self, index):
        return self.rows[index]

    def Add3(self, index, equation, solve, configuration):
        self.rows.insert(index, equation)
        return index

    def Delete(self, index):
        del self.rows[index]


class DimensionEquationEditTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.dim = SimpleNamespace(SystemValue=0.05)
        self.doc.Parameter = lambda name: self.dim if name == "D1@Rail" else None
        self.table = EquationTable()
        self.doc.GetEquationMgr = lambda: self.table

    def test_linear_write_fallback_and_readback_in_inches(self):
        with patch("solidworks_mcp.automation.config_properties.typed", return_value=None):
            result = self.sw.set_dimension("D1@Rail", 2, unit="inch")
        self.assertTrue(result["success"], result)
        self.assertAlmostEqual(self.dim.SystemValue, 0.0508)
        self.assertEqual(result["data"]["readback"], 2)
        self.assertEqual(self.sw.get_dimension("D1@Rail", "mm")["data"]["value"], 50.8)

    def test_angle_is_written_in_radians_and_reported_in_degrees(self):
        def write(value, configuration, names):
            self.dim.SystemValue = value
        setter = Mock(side_effect=write)
        with patch("solidworks_mcp.automation.config_properties.typed",
                   return_value=SimpleNamespace(SetSystemValue3=setter)):
            result = self.sw.set_dimension("D1@Rail", 90, is_angle=True)
        self.assertTrue(result["success"], result)
        setter.assert_called_once_with(math.pi / 2, 1, None)
        self.assertEqual(result["data"]["readback"], 90)

    def test_rebuild_reverting_dimension_is_reported(self):
        def rebuild():
            self.dim.SystemValue = 0.05
            return True
        self.doc.EditRebuild3 = rebuild
        with patch("solidworks_mcp.automation.config_properties.typed", return_value=None):
            result = self.sw.set_dimension("D1@Rail", 80, unit="mm")
        self.assertFalse(result["success"])
        self.assertAlmostEqual(result["data"]["requested_m"], 0.08)
        self.assertAlmostEqual(result["data"]["readback_m"], 0.05)

    def test_unknown_dimension_does_not_rebuild(self):
        self.doc.EditRebuild3 = Mock()
        result = self.sw.set_dimension("D2@Rail", 5)
        self.assertEqual(result["error_code"], SwErrors.swSelectionError)
        self.doc.EditRebuild3.assert_not_called()

    def test_add_list_delete_preserves_original_equation(self):
        equation = '"Tray" = "Rail" * 2'
        added = self.sw.add_equation(equation)
        self.assertTrue(added["success"], added)
        self.assertEqual(added["data"]["index"], 1)
        rows = self.sw.list_equations()["data"]["equations"]
        self.assertEqual(rows, [{"index": 0, "equation": '"Rail" = 20mm'},
                                {"index": 1, "equation": equation}])
        deleted = self.sw.delete_equation(1)
        self.assertTrue(deleted["success"], deleted)
        self.assertEqual(self.table.rows, ['"Rail" = 20mm'])

    def test_ignored_add_and_delete_report_failure(self):
        self.table.Add3 = lambda *args: 1
        self.table.Delete = lambda index: 0
        added = self.sw.add_equation('"Tray" = 40mm')
        self.assertFalse(added["success"])
        self.assertEqual(added["data"]["add3_return"], 1)
        deleted = self.sw.delete_equation(0)
        self.assertFalse(deleted["success"])
        self.assertEqual(self.table.rows, ['"Rail" = 20mm'])

    def test_out_of_range_edits_leave_table_unchanged(self):
        self.doc.EditRebuild3 = Mock()
        for index in (-1, 1):
            with self.subTest(index=index):
                replaced = self.sw.set_equation(index, '"Rail" = 50mm')
                deleted = self.sw.delete_equation(index)
                self.assertEqual(replaced["error_code"], SwErrors.swInvalidInput)
                self.assertEqual(deleted["error_code"], SwErrors.swInvalidInput)
        self.assertEqual(self.table.rows, ['"Rail" = 20mm'])
        self.doc.EditRebuild3.assert_not_called()
