"""Regression tests for verified SOLIDWORKS body appearance writes."""
import unittest

import pythoncom

from solidworks_mcp.constants import SwErrors
from test_body_enumeration import EnumerationBody, EnumerationDoc
from test_v6 import FakeSolidAutomation


class AppearanceBody(EnumerationBody):
    def __init__(self):
        super().__init__("Rail")
        self.material = [0.2, 0.4, 0.8, 0.9, 0.3, 0.6, 0.1, 0.25, 0.05]
        self.writes = []
        self.read_after_write = list

    @property
    def MaterialPropertyValues2(self):
        return self.material

    @MaterialPropertyValues2.setter
    def MaterialPropertyValues2(self, variant):
        if variant.varianttype != (pythoncom.VT_ARRAY | pythoncom.VT_R8):
            raise TypeError("Expected a double array")
        values = list(variant.value)
        self.writes.append(values)
        self.material = self.read_after_write(values)


class BodyAppearanceTests(unittest.TestCase):
    def setUp(self):
        self.body = AppearanceBody()
        self.doc = EnumerationDoc([self.body])
        self.sw = FakeSolidAutomation(self.doc)

    def test_byte_rgb_preserves_other_material_properties(self):
        expected = [0, 128 / 255, 1] + self.body.material[3:]
        result = self.sw.set_body_color("Rail", [0, 128, 255])
        self.assertTrue(result["success"], result)
        self.assertEqual(self.body.writes, [expected])
        self.assertEqual(result["data"]["read_back"], expected)

    def test_normalized_rgb_and_explicit_transparency(self):
        expected = list(self.body.material)
        expected[:3] = [0, 0.5, 1]
        expected[7] = 1
        result = self.sw.set_body_color("Rail", [-0.2, 0.5, 1], transparency=2)
        self.assertTrue(result["success"], result)
        self.assertEqual(self.body.material, expected)

    def test_transparency_clamps_and_preserves_all_other_channels(self):
        expected = list(self.body.material)
        for requested, stored in ((-1, 0), (0.55, 0.55), (2, 1)):
            with self.subTest(requested=requested):
                expected[7] = stored
                result = self.sw.set_body_transparency("Rail", requested)
                self.assertTrue(result["success"], result)
                self.assertEqual(self.body.material, expected)

    def test_missing_material_starts_with_neutral_grey(self):
        self.body.material = None
        result = self.sw.set_body_transparency("Rail", 0.5)
        self.assertTrue(result["success"], result)
        self.assertEqual(self.body.material, [0.79, 0.79, 0.79, 1, 1, 0.5, 0.4, 0.5, 0])

    def test_unreadable_material_uses_defaults_for_colour(self):
        self.body.material = ["invalid"]
        result = self.sw.set_body_color("Rail", [1, 0, 0])
        self.assertTrue(result["success"], result)
        self.assertEqual(self.body.material, [1, 0, 0, 1, 1, 0.5, 0.4, 0, 0])

    def test_quantized_rgb_readback_verifies(self):
        def quantize(values):
            return [round(x * 255) / 255 for x in values[:3]] + values[3:]

        self.body.read_after_write = quantize
        result = self.sw.set_body_color("Rail", [0.79, 0.5, 0.25])
        self.assertTrue(result["success"], result)
        data = result["data"]
        self.assertTrue(data["verified"])
        self.assertNotEqual(data["written"], data["read_back"])
        self.assertEqual(data["read_back"][:3], [201 / 255, 128 / 255, 64 / 255])

    def test_colour_readback_detects_corrupted_rgb(self):
        self.body.read_after_write = lambda values: [0, 0, 0] + values[3:]
        result = self.sw.set_body_color("Rail", [1, 0, 0])
        self.assertFalse(result["success"])
        self.assertFalse(result["data"]["verified"])
        self.assertEqual(result["data"]["written"][:3], [1, 0, 0])
        self.assertEqual(result["data"]["read_back"][:3], [0, 0, 0])

    def test_missing_readback_fails_transparency_write(self):
        self.body.read_after_write = lambda values: None
        result = self.sw.set_body_transparency("Rail", 0.75)
        self.assertFalse(result["success"])
        self.assertFalse(result["data"]["verified"])
        self.assertIsNone(result["data"]["read_back"])

    def test_missing_body_reports_available_names_without_writing(self):
        for method, value in ((self.sw.set_body_color, [1, 0, 0]),
                              (self.sw.set_body_transparency, 0.5)):
            with self.subTest(method=method.__name__):
                result = method("Missing", value)
                self.assertEqual(result["error_code"], SwErrors.swSelectionError)
                self.assertEqual(result["data"]["existing_bodies"], ["Rail"])
                self.assertEqual(self.body.writes, [])

    def test_incomplete_rgb_is_rejected_without_writing(self):
        result = self.sw.set_body_color("Rail", [0.5, 0.25])
        self.assertEqual(result["error_code"], SwErrors.swInvalidInput)
        self.assertEqual(self.body.writes, [])
