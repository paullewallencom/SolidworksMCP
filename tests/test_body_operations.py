"""Behavior of body tools at the SOLIDWORKS COM boundary."""
import unittest
from unittest.mock import call, patch

from solidworks_mcp.constants import SwErrors
from test_body_enumeration import EnumerationBody, EnumerationDoc
from test_v6 import FakeSolidAutomation


class EditableBody(EnumerationBody):
    def HideBody(self, hide):
        self.Visible = not hide


class MeasuredBody(EnumerationBody):
    def GetMassProperties(self, density):
        # SI units: centre of mass, volume, surface area.
        return (-0.02, 0.03, 0.04, 0.000006, 0.0022)


class BodyOperationsTests(unittest.TestCase):
    def setUp(self):
        self.rail = EditableBody("Rail")
        self.tray = MeasuredBody("Tray", visible=False)
        self.sw = FakeSolidAutomation(EnumerationDoc([self.rail, self.tray]))

    def test_list_bodies_uses_typed_body_with_per_body_fallback(self):
        wrapped = EnumerationBody("Rail", 27, bbox=(0, 0, 0, 0.1, 0.2, 0.3))
        with patch("solidworks_mcp.automation.bodies.typed",
                   side_effect=[wrapped, None]) as wrap:
            result = self.sw.list_bodies(unit="mm")
        self.assertEqual(wrap.call_args_list,
                         [call(self.rail, "IBody2"),
                          call(self.tray, "IBody2")])
        rail, tray = result["data"]["bodies"]
        self.assertEqual(rail["face_count"], 27)
        self.assertEqual(rail["bbox"]["max"], [100, 200, 300])
        self.assertEqual(tray["name"], "Tray")
        self.assertFalse(tray["visible"])

    def test_hide_then_show_a_hidden_body(self):
        for visible in (False, True):
            with self.subTest(visible=visible):
                result = self.sw.set_body_visibility("Rail", visible)
                self.assertTrue(result["success"])
                self.assertEqual(self.rail.Visible, visible)
                self.assertEqual(result["data"]["visible"], visible)
                self.assertFalse(self.tray.Visible)

    def test_visibility_write_ignored_by_solidworks(self):
        with patch.object(self.rail, "HideBody", return_value=None):
            result = self.sw.set_body_visibility("Rail", False)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["visible"])

    def test_rename_hidden_body(self):
        result = self.sw.rename_body("Tray", "Battery tray")
        self.assertTrue(result["success"])
        self.assertEqual(self.tray.Name, "Battery tray")
        self.assertEqual(self.rail.Name, "Rail")

    def test_invalid_rename_preserves_both_names(self):
        for new_name in ("  ", "Tray"):
            with self.subTest(new_name=new_name):
                result = self.sw.rename_body("Rail", new_name)
                self.assertEqual(result["error_code"], SwErrors.swInvalidInput)
                self.assertEqual((self.rail.Name, self.tray.Name), ("Rail", "Tray"))

    def test_missing_body_reports_available_names(self):
        for operation in (lambda: self.sw.rename_body("Missing", "Frame"),
                          lambda: self.sw.set_body_visibility("Missing", False),
                          lambda: self.sw.body_volume("Missing")):
            result = operation()
            self.assertEqual(result["error_code"], SwErrors.swSelectionError)
            self.assertEqual(result["data"]["existing_bodies"], ["Rail", "Tray"])

    def test_named_body_converts_linear_area_and_volume_units(self):
        result = self.sw.body_volume("Tray", unit="cm")
        self.assertEqual(result["data"]["volume_unit"], "cm^3")
        item, = result["data"]["bodies"]
        self.assertEqual(item["name"], "Tray")
        self.assertEqual(item["center_of_mass"], [-2, 3, 4])
        self.assertEqual(item["surface_area"], 22)
        self.assertAlmostEqual(item["volume_exact"], 6)
        self.assertEqual(item["volume"], 6)

    def test_missing_mass_properties_preserves_other_results(self):
        with patch("solidworks_mcp.automation.bodies.typed", return_value=None):
            result = self.sw.body_volume(unit="mm")
        self.assertTrue(result["success"])
        rail, tray = result["data"]["bodies"]
        self.assertEqual(rail, {"name": "Rail", "error": "GetMassProperties unavailable"})
        self.assertEqual(tray["volume"], 6000)

    def test_typed_fallback_supplies_mass_properties(self):
        with patch("solidworks_mcp.automation.bodies.typed", return_value=self.tray):
            result = self.sw.body_volume("Rail", unit="m")
        item, = result["data"]["bodies"]
        self.assertEqual(item["name"], "Rail")
        self.assertAlmostEqual(item["volume_exact"], 0.000006)
