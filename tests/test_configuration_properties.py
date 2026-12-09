"""Configuration selection and document/configuration property scope."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from solidworks_mcp.constants import SwErrors
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class PropertyManager:
    def __init__(self, values):
        self.values = values.copy()
        self.writes = []

    def GetNames(self):
        return list(self.values)

    def Get(self, name):
        return self.values[name]

    def Add3(self, name, type_code, value, overwrite):
        self.writes.append((name, type_code, value, overwrite))
        self.values[name] = value

    def Delete2(self, name):
        del self.values[name]


class ConfigurationPropertyTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.file = PropertyManager({"Revision": "A"})
        self.rover = PropertyManager({"Revision": "B"})
        managers = {"": self.file, "Rover": self.rover}
        self.doc.Extension = SimpleNamespace(CustomPropertyManager=lambda scope: managers.get(scope))
        self.active = SimpleNamespace(Name="Default")
        self.doc.ConfigurationManager = SimpleNamespace(ActiveConfiguration=self.active)
        self.doc.GetConfigurationNames = lambda: ["Default", "Rover"]

    def test_configuration_write_and_delete_leave_file_property_intact(self):
        result = self.sw.set_custom_property("Revision", "C", configuration="Rover")
        self.assertTrue(result["success"], result)
        self.assertEqual(self.rover.writes, [("Revision", 30, "C", 2)])
        self.assertEqual(result["data"]["configuration"], "Rover")
        self.assertEqual(self.sw.list_custom_properties("Rover")["data"]["properties"],
                         [{"name": "Revision", "value": "C"}])
        result = self.sw.delete_custom_property("Revision", configuration="Rover")
        self.assertTrue(result["success"], result)
        self.assertEqual(self.rover.values, {})
        self.assertEqual(self.sw.list_custom_properties()["data"],
                         {"configuration": "<document>", "properties": [{"name": "Revision", "value": "A"}]})

    def test_default_write_changes_file_scope_only(self):
        result = self.sw.set_custom_property("Revision", "D")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["configuration"], "<document>")
        self.assertEqual(self.file.values["Revision"], "D")
        self.assertEqual(self.rover.values["Revision"], "B")

    def test_missing_scope_does_not_fall_back_to_file(self):
        for op in (lambda: self.sw.list_custom_properties("Absent"),
                   lambda: self.sw.set_custom_property("Revision", "D", "Absent"),
                   lambda: self.sw.delete_custom_property("Revision", "Absent")):
            result = op()
            self.assertFalse(result["success"])
        self.assertEqual(self.file.values, {"Revision": "A"})
        self.assertEqual(self.file.writes, [])

    def test_normalized_number_returns_actual_stored_value(self):
        def add_number(name, type_code, value, overwrite):
            self.assertEqual((name, type_code, value, overwrite), ("Count", 3, "5", 2))
            self.rover.values[name] = "5.00"

        self.rover.Add3 = add_number
        result = self.sw.set_custom_property("Count", "5", "Rover", type="NUMBER")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["stored_value"], "5.00")

    def test_text_write_and_delete_detect_silently_ignored_changes(self):
        self.rover.Add3 = lambda *args: 0
        self.rover.Delete2 = lambda name: 0
        written = self.sw.set_custom_property("Revision", "C", "Rover")
        self.assertFalse(written["success"])
        self.assertEqual(written["data"]["readback"], "B")
        deleted = self.sw.delete_custom_property("Revision", "Rover")
        self.assertFalse(deleted["success"])
        self.assertEqual(self.rover.values, {"Revision": "B"})

    def test_invalid_property_type_rejected_before_write(self):
        result = self.sw.set_custom_property("Count", "5", "Rover", type="integerish")
        self.assertEqual(result["error_code"], SwErrors.swInvalidInput)
        self.assertEqual(self.rover.writes, [])

    def test_activation_uses_active_configuration_readback(self):
        def activate(name):
            self.active.Name = name
            return False

        self.doc.ShowConfiguration2 = activate
        result = self.sw.activate_configuration("Rover")
        self.assertTrue(result["success"], result)
        self.assertEqual(self.sw.list_configurations()["data"],
                         {"active": "Rover", "configurations": ["Default", "Rover"]})
        self.doc.ShowConfiguration2 = lambda name: True
        failed = self.sw.activate_configuration("Default")
        self.assertFalse(failed["success"])
        self.assertEqual(failed["data"]["active"], "Rover")

    def test_missing_configuration_reports_choices_without_activation(self):
        self.doc.ShowConfiguration2 = Mock()
        result = self.sw.activate_configuration("Absent")
        self.assertEqual(result["error_code"], SwErrors.swSelectionError)
        self.assertEqual(result["data"]["existing_configurations"], ["Default", "Rover"])
        self.doc.ShowConfiguration2.assert_not_called()
