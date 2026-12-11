"""Whole-document mass measurements and part/assembly bounding boxes."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.constants import SwErrors
from test_body_enumeration import EnumerationBody, EnumerationDoc
from test_v6 import FakeSolidAutomation


class DocumentMeasurementTests(unittest.TestCase):
    def setUp(self):
        rail = EnumerationBody("Rail", bbox=(-0.25, -0.32, 0.347, -0.23, 0.32, 0.367))
        deck = EnumerationBody("Deck", visible=False, bbox=(-0.25, -0.32, 0.367, 0.25, 0.32, 0.37))
        self.doc = EnumerationDoc([rail, deck])
        self.sw = FakeSolidAutomation(self.doc)

    def test_mass_in_kg_and_geometry_in_requested_units(self):
        props = SimpleNamespace(Mass=1.62, Volume=0.0006, SurfaceArea=0.02,
                                CenterOfMass=(-0.01, 0.02, 0.03))
        self.doc.Extension = SimpleNamespace(CreateMassProperty=lambda: props)
        result = self.sw.get_mass_properties(unit="cm")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"], {"mass_kg": 1.62, "volume": 600, "surface_area": 200,
                                          "center_of_mass": [-1, 2, 3], "unit": "cm"})

    def test_hidden_mass_option_is_applied_before_reading_mass(self):
        class MassProperties:
            IncludeHiddenBodiesOrComponents = False

            @property
            def Mass(self):
                return 3 if self.IncludeHiddenBodiesOrComponents else 1

        self.doc.Extension = SimpleNamespace(CreateMassProperty=MassProperties())
        result = self.sw.get_mass_properties()
        self.assertEqual(result["data"]["mass_kg"], 1)
        self.assertIsNone(result["data"]["volume"])
        result = self.sw.get_mass_properties(include_hidden=True)
        self.assertEqual(result["data"]["mass_kg"], 3)

    def test_density_and_principal_moments_stay_in_si_units(self):
        props = SimpleNamespace(Density=2700, PrincipleMomentsOfInertia=(0.01, 0.02, 0.03))
        self.doc.Extension = SimpleNamespace(CreateMassProperty=props)
        data = self.sw.get_mass_properties(unit="mm", include_moments=True)["data"]
        self.assertEqual(data["density_kg_m3"], 2700)
        self.assertEqual(data["principal_moments_kg_m2"], [0.01, 0.02, 0.03])
        self.assertIsNone(data["principal_axes"])

    def test_missing_mass_property_provider_returns_error(self):
        self.doc.Extension = SimpleNamespace()
        result = self.sw.get_mass_properties()
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], SwErrors.swUnknownError)

    def test_part_bounds_respect_visibility_and_name_filters(self):
        for kwargs, size, count in (({}, [500, 640, 23], 2),
                                    ({"visible_only": True}, [20, 640, 20], 1),
                                    ({"names": ["Deck"]}, [500, 640, 3], 1)):
            with self.subTest(kwargs=kwargs):
                result = self.sw.get_bounding_box(unit="mm", **kwargs)
                self.assertTrue(result["success"], result)
                self.assertEqual(result["data"]["size"], size)
                self.assertEqual(result["data"]["items"], count)
                self.assertEqual(result["data"]["document_type"], "part")

    def test_missing_requested_body_rejects_partial_bounds(self):
        result = self.sw.get_bounding_box(names=["Deck", "Missing"])
        self.assertEqual(result["error_code"], SwErrors.swSelectionError)
        self.assertEqual(result["data"]["missing"], ["Missing"])
        self.assertCountEqual(result["data"]["existing"], ["Rail", "Deck"])

    def test_suppressed_assembly_component_is_excluded(self):
        self.doc.doc_type = 2
        rail = SimpleNamespace(Name2="Rail-1", IsSuppressed=False,
                               GetBox=Mock(return_value=(-0.1, 0, 0, 0.2, 0.04, 0.03)))
        spare = SimpleNamespace(Name2="Spare-1", IsSuppressed=True, GetBox=Mock())
        self.doc.GetComponents = lambda top_only: [rail, spare] if top_only else []
        with patch("solidworks_mcp.automation.config_properties.typed", return_value=None):
            result = self.sw.get_bounding_box(unit="cm")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"], {"min": [-10, 0, 0], "max": [20, 4, 3],
                                          "size": [30, 4, 3], "unit": "cm",
                                          "items": 1, "document_type": "assembly"})
        spare.GetBox.assert_not_called()

    def test_empty_part_and_drawing_return_distinct_errors(self):
        self.doc.bodies.clear()
        empty = self.sw.get_bounding_box()
        self.assertEqual(empty["error_code"], SwErrors.swSelectionError)
        self.doc.doc_type = 3
        drawing = self.sw.get_bounding_box()
        self.assertEqual(drawing["error_code"], SwErrors.swInvalidInput)
