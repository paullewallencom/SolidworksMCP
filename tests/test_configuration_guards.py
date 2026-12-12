import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeSolidAutomation, FakeSolidDoc
from test_configuration_properties import PropertyManager


class ConfigurationGuardTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.manager = PropertyManager({"Count":"5","Flag":"Yes","Revision":"A"})
        self.doc.GetConfigurationNames = lambda: ["Default","Rover"]
        self.doc.Extension = NS(CustomPropertyManager=lambda scope: self.manager)
        self.doc.ConfigurationManager = NS(ActiveConfiguration=NS(Name="Default"))

    def stored(self, value):
        self.manager.Add3 = lambda name, *args: self.manager.values.__setitem__(name,value)

    def test_unknown_scope_blocks_fallback(self):
        for result in (self.sw.list_custom_properties("Missing"),
                       self.sw.set_custom_property("Revision","B","Missing"),
                       self.sw.delete_custom_property("Revision","Missing")):
            self.assertFalse(result["success"])
        self.assertEqual(self.manager.values["Revision"],"A")
        self.assertEqual(self.manager.writes,[])

    def test_unknown_configuration_enumeration(self):
        self.doc.GetConfigurationNames=lambda: None
        self.assertFalse(self.sw.set_custom_property("Revision","B","Rover")["success"])

    def test_file_scope_without_configuration_enumeration(self):
        self.doc.GetConfigurationNames=lambda: None
        self.assertTrue(self.sw.set_custom_property("Revision","B")["success"])

    def test_numeric_normalization(self):
        self.stored("5.000")
        self.assertTrue(self.sw.set_custom_property("Count","5",type="number")["success"])

    def test_numeric_stale_value(self):
        self.stored("5")
        self.assertFalse(self.sw.set_custom_property("Count","6",type="number")["success"])

    def test_double_normalization(self):
        self.stored("1.2500")
        self.assertTrue(self.sw.set_custom_property("Count","1.25",type="double")["success"])

    def test_double_mismatch(self):
        self.stored("1.2501")
        self.assertFalse(self.sw.set_custom_property("Count","1.25",type="double")["success"])

    def test_numeric_invalid_readback(self):
        for value in ("NaN","Infinity","invalid",None):
            self.stored(value)
            self.assertFalse(self.sw.set_custom_property("Count","5",type="number")["success"])

    def test_numeric_nonfinite_request(self):
        for value in ("NaN","Infinity"):
            self.stored(value)
            self.assertFalse(self.sw.set_custom_property("Count",value,type="number")["success"])

    def test_boolean_true_normalization(self):
        self.stored("Yes")
        self.assertTrue(self.sw.set_custom_property("Flag","true",type="yes_no")["success"])

    def test_boolean_false_normalization(self):
        self.stored("No")
        self.assertTrue(self.sw.set_custom_property("Flag","false",type="yes_no")["success"])

    def test_boolean_stale_value(self):
        self.stored("Yes")
        self.assertFalse(self.sw.set_custom_property("Flag","false",type="yes_no")["success"])

    def test_boolean_unknown_readback(self):
        self.stored("unknown")
        self.assertFalse(self.sw.set_custom_property("Flag","true",type="yes_no")["success"])

    def test_boolean_unknown_request(self):
        self.stored("Yes")
        self.assertFalse(self.sw.set_custom_property("Flag","maybe",type="yes_no")["success"])

    def test_date_presence(self):
        self.stored("12/11/2026")
        self.assertTrue(self.sw.set_custom_property("Date","2026-12-11",type="date")["success"])

    def test_date_missing(self):
        self.stored("")
        self.assertFalse(self.sw.set_custom_property("Date","2026-12-11",type="date")["success"])

    def test_delete_readback_exception(self):
        def names():
            if "Revision" not in self.manager.values:
                raise RuntimeError("readback failed")
            return list(self.manager.values)
        self.manager.GetNames=names
        result=self.sw.delete_custom_property("Revision")
        self.assertFalse(result["success"])
        self.assertIn("could not be verified",result["message"])

    def test_delete_last_property(self):
        self.manager.values={"Revision":"A"}
        self.assertTrue(self.sw.delete_custom_property("Revision")["success"])

    def test_delete_missing_property(self):
        self.assertFalse(self.sw.delete_custom_property("Missing")["success"])

    def test_property_read_exception(self):
        self.manager.Get=Mock(side_effect=RuntimeError("read"))
        result=self.sw.list_custom_properties()
        self.assertTrue(result["success"])
        self.assertTrue(all(p["value"] is None for p in result["data"]["properties"]))

    def test_property_write_read_exception(self):
        self.manager.Get=Mock(side_effect=RuntimeError("read"))
        self.assertFalse(self.sw.set_custom_property("Revision","B")["success"])

    def test_empty_property_list(self):
        self.manager.values={}
        self.assertEqual(self.sw.list_custom_properties()["data"]["properties"],[])

    def test_empty_configuration_list(self):
        self.doc.GetConfigurationNames=lambda: None
        self.doc.ConfigurationManager=None
        self.assertEqual(self.sw.list_configurations()["data"],{"configurations":[],"active":None})

    def test_missing_configuration_name(self):
        self.assertFalse(self.sw.activate_configuration("")["success"])

    def test_missing_property_name(self):
        self.assertFalse(self.sw.set_custom_property("","B")["success"])
        self.assertFalse(self.sw.delete_custom_property("")["success"])

    def test_material_typed_read(self):
        with patch("solidworks_mcp.automation.config_properties.typed",return_value=NS(GetMaterialPropertyName2=lambda scope: ("Steel","db"))):
            result=self.sw.get_material()
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["material"],"Steel")

    def test_material_read_failure(self):
        with patch("solidworks_mcp.automation.config_properties.typed",return_value=None):
            result=self.sw.get_material()
        self.assertIsNone(result["data"]["material"])

    def test_material_write_mismatch(self):
        self.doc.SetMaterialPropertyName2=Mock()
        with patch.object(self.sw,"_read_material",return_value=("Steel","db")):
            self.assertFalse(self.sw.set_material("Aluminum")["success"])

    def test_material_write_success(self):
        self.doc.SetMaterialPropertyName2=Mock()
        with patch.object(self.sw,"_read_material",return_value=("Steel","db")):
            self.assertTrue(self.sw.set_material("steel")["success"])
        self.doc.SetMaterialPropertyName2.assert_called_once_with("","SOLIDWORKS Materials","steel")

    def test_material_missing_name(self):
        self.assertFalse(self.sw.set_material("")["success"])


    def test_malformed_material_response(self):
        for response in ("Steel", ("Steel",), None):
            with self.subTest(response=response):
                with patch("solidworks_mcp.automation.config_properties.typed",
                           return_value=NS(GetMaterialPropertyName2=lambda scope: response)):
                    result = self.sw.get_material()
                self.assertIsNone(result["data"]["material"])
                self.assertIsNone(result["data"]["database"])

    def test_nonfinite_angle_rejected_before_write(self):
        dim = NS(SystemValue=0.5, SetSystemValue3=Mock())
        parameter = Mock(return_value=dim)
        self.doc.Parameter = lambda name: parameter(name)
        self.doc.EditRebuild3 = Mock()
        for value in (float("nan"), float("inf"), -float("inf")):
            with self.subTest(value=value):
                result = self.sw.set_dimension("D1@Sketch1", value, is_angle=True)
                self.assertFalse(result["success"])
                self.assertIn("finite", result["message"])
        self.assertEqual(parameter.call_count, 3)
        dim.SetSystemValue3.assert_not_called()
        self.doc.EditRebuild3.assert_not_called()
        self.assertEqual(dim.SystemValue, 0.5)

    def test_equation_update_verified_by_readback(self):
        class Equations:
            def __init__(self):
                self.values = ['"Width" = 10', '"Height" = 20']
            def GetCount(self):
                return len(self.values)
            @property
            def Equation(self):
                return lambda index: self.values[index]
            @Equation.setter
            def Equation(self, assignment):
                index, value = assignment
                self.values[index] = value
        manager = Equations()
        self.doc.GetEquationMgr = lambda: manager
        rebuild = Mock(return_value=True)
        self.doc.EditRebuild3 = lambda: rebuild()
        result = self.sw.set_equation(1, '"Height" = 25')
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"], {"index": 1, "equation": '"Height" = 25'})
        self.assertEqual(manager.values, ['"Width" = 10', '"Height" = 25'])
        rebuild.assert_called_once_with()
