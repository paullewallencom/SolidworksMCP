import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeSolidAutomation, FakeSolidDoc
from test_dimension_equation_edits import EquationTable


class DimensionEquationGuardTests(unittest.TestCase):
    def setUp(self):
        self.doc=FakeSolidDoc()
        self.sw=FakeSolidAutomation(self.doc)
        self.dim=NS(SystemValue=0.05)
        self.doc.Parameter=lambda name: self.dim
        self.table=EquationTable()
        self.doc.GetEquationMgr=lambda: self.table
        self.doc.EditRebuild3=lambda: True
        self.equation='"Width" = 30mm'

    def write(self, value=80, wrapper=None):
        with patch("solidworks_mcp.automation.config_properties.typed",return_value=wrapper):
            return self.sw.set_dimension("D1@Rail",value)

    def test_nonfinite_dimension_read(self):
        for value in (float("nan"),float("inf"),-float("inf")):
            self.dim.SystemValue=value
            self.assertFalse(self.sw.get_dimension("D1@Rail")["success"])

    def test_nonfinite_dimension_request(self):
        for value in (float("nan"),float("inf")):
            self.assertFalse(self.write(value)["success"])
        self.assertEqual(self.dim.SystemValue,0.05)

    def test_nonfinite_dimension_readback(self):
        for value in (float("nan"),float("inf")):
            def rebuild():
                self.dim.SystemValue=value
                return True
            self.doc.EditRebuild3=rebuild
            self.assertFalse(self.write()["success"])

    def test_dimension_rebuild_failure(self):
        self.doc.EditRebuild3=lambda: False
        result=self.write()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])

    def test_typed_setter_rejected(self):
        self.assertFalse(self.write(wrapper=NS(SetSystemValue3=lambda *args: 1))["success"])
        self.assertEqual(self.dim.SystemValue,0.05)

    def test_typed_setter_exception_no_fallback(self):
        setter=Mock(side_effect=RuntimeError("setter"))
        self.assertFalse(self.write(wrapper=NS(SetSystemValue3=setter))["success"])
        self.assertEqual(self.dim.SystemValue,0.05)

    def test_typed_setter_zero_status(self):
        def setter(value,*args):
            self.dim.SystemValue=value
            return 0
        self.assertTrue(self.write(wrapper=NS(SetSystemValue3=setter))["success"])

    def test_fallback_write_exception(self):
        class ReadOnly:
            @property
            def SystemValue(self): return 0.05
        self.dim=ReadOnly()
        self.assertFalse(self.write()["success"])

    def test_missing_dimension_readback(self):
        def rebuild():
            self.dim.SystemValue=None
            return True
        self.doc.EditRebuild3=rebuild
        self.assertFalse(self.write()["success"])

    def test_missing_dimension_name(self):
        self.assertFalse(self.sw.get_dimension("")["success"])
        self.assertFalse(self.sw.set_dimension("",1)["success"])

    def test_missing_dimension(self):
        self.doc.Parameter=lambda name: None
        self.assertFalse(self.sw.get_dimension("D1")["success"])

    def test_missing_dimension_value(self):
        self.dim.SystemValue=None
        self.assertFalse(self.sw.get_dimension("D1")["success"])

    def test_equation_add_wrong_text(self):
        self.table.Add3=lambda *args: self.table.rows.append("wrong")
        self.assertFalse(self.sw.add_equation(self.equation)["success"])

    def test_equation_add_multiple_rows(self):
        self.table.Add3=lambda *args: self.table.rows.extend([self.equation,"extra"])
        self.assertFalse(self.sw.add_equation(self.equation)["success"])

    def test_equation_add_missing_readback(self):
        self.table.Equation=lambda index: None
        self.assertFalse(self.sw.add_equation(self.equation)["success"])

    def test_equation_add_negative_count(self):
        self.table.GetCount=lambda: -1
        self.assertFalse(self.sw.add_equation(self.equation)["success"])

    def test_equation_add_unknown_count(self):
        self.table.GetCount=lambda: None
        self.assertFalse(self.sw.add_equation(self.equation)["success"])

    def test_equation_add_rebuild_failure(self):
        self.doc.EditRebuild3=lambda: False
        self.assertFalse(self.sw.add_equation(self.equation)["success"])

    def test_equation_delete_rebuild_failure(self):
        self.doc.EditRebuild3=lambda: False
        self.assertFalse(self.sw.delete_equation(0)["success"])

    def test_equation_delete_multiple_rows(self):
        self.table.rows.append(self.equation)
        self.table.Delete=lambda index: self.table.rows.clear()
        self.assertFalse(self.sw.delete_equation(0)["success"])

    def test_equation_delete_unknown_count(self):
        self.table.GetCount=lambda: len(self.table.rows) if self.table.rows else None
        self.assertFalse(self.sw.delete_equation(0)["success"])

    def test_invalid_equation_indices(self):
        for index in (True,0.5,"0",None):
            self.assertFalse(self.sw.set_equation(index,self.equation)["success"])
            self.assertFalse(self.sw.delete_equation(index)["success"])
        self.assertEqual(len(self.table.rows),1)

    def test_equation_set_missing_readback(self):
        self.assertFalse(self.sw.set_equation(0,self.equation)["success"])

    def test_equation_set_rebuild_failure(self):
        self.doc.EditRebuild3=lambda: False
        self.assertFalse(self.sw.set_equation(0,self.equation)["success"])

    def test_equation_manager_missing(self):
        self.doc.GetEquationMgr=lambda: None
        self.assertFalse(self.sw.add_equation(self.equation)["success"])
        self.assertFalse(self.sw.set_equation(0,self.equation)["success"])
        self.assertFalse(self.sw.delete_equation(0)["success"])

    def test_empty_equation(self):
        self.assertFalse(self.sw.add_equation("")["success"])
        self.assertFalse(self.sw.set_equation(0,"")["success"])

    def test_equation_list_read_exception(self):
        def fail(index): raise RuntimeError("read")
        self.table.Equation=fail
        self.assertIsNone(self.sw.list_equations()["data"]["equations"][0]["equation"])
