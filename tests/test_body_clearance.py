"""Clearance verdicts using controlled IMeasure and temporary body responses."""
import unittest
from unittest.mock import Mock, patch

from solidworks_mcp.constants import SwBodyOperationType, SwErrors
from test_body_enumeration import EnumerationBody, EnumerationDoc
from test_v6 import FakeSolidAutomation


class Solid(EnumerationBody):
    def __init__(self, name, volume, bbox=None):
        super().__init__(name, bbox=bbox)
        self.volume = volume
        self.Select2 = Mock(return_value=True)
        self.copy = Mock(spec=["Operations2"])
        self.Copy2 = Mock(return_value=self.copy)

    def GetMassProperties(self, density):
        return (0, 0, 0, self.volume)


class BodyClearanceTests(unittest.TestCase):
    def setUp(self):
        self.rail = Solid("Rail", 0.0008)
        self.tray = Solid("Tray", 0.0005)
        self.doc = EnumerationDoc([self.rail, self.tray])
        self.sw = FakeSolidAutomation(self.doc)
        self.measure = Mock(spec=["Calculate", "Distance", "IsIntersect"])
        self.measure.Calculate.return_value = True
        self.measure.Distance = 0.002
        self.measure.IsIntersect = False
        extension = Mock(spec=["CreateMeasure"])
        extension.CreateMeasure.return_value = self.measure
        wrappers = {(self.doc.Extension, "IModelDocExtension"): extension,
                    (self.rail.copy, "IBody2"): self.rail.copy}
        wrapper_patch = patch("solidworks_mcp.automation.bodies.typed",
                              side_effect=lambda obj, name: wrappers.get((obj, name)))
        wrapper_patch.start()
        self.addCleanup(wrapper_patch.stop)
        self.rail.copy.Operations2.return_value = ([], 0)

    def check(self, required=None):
        return self.sw.check_clearance("Rail", "Tray", min_clearance=required, unit="mm")

    def test_gap_at_required_distance_passes(self):
        result = self.check(2)
        self.assertTrue(result["success"], result)
        data = result["data"]
        self.assertTrue(data["measure_ok"])
        self.assertTrue(data["intersect_check_ok"])
        self.assertTrue(data["clearance_ok"])
        self.assertEqual(data["min_distance"], 2)
        self.assertEqual(data["intersection_volume"], 0)
        self.assertFalse(data["interference"])
        self.rail.copy.Operations2.assert_called_once_with(
            int(SwBodyOperationType.SWBODYINTERSECT), self.tray.copy, 0)

    def test_positive_gap_below_requirement_fails(self):
        result = self.check(3)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], SwErrors.swFeatureError)
        self.assertFalse(result["data"]["clearance_ok"])
        self.assertEqual(result["data"]["required_clearance"], 3)
        self.assertFalse(result["data"]["interference"])

    def test_touching_without_overlap_fails_positive_requirement(self):
        self.measure.Distance = 0
        result = self.check(0.1)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["min_distance"], 0)
        self.assertFalse(result["data"]["interference"])

    def test_overlap_combines_volumes_and_bounds_and_overrides_distance(self):
        left = Solid("left", 1e-9, (-0.003, 0, 0, 0, 0.002, 0.004))
        right = Solid("right", 2e-9, (0, -0.001, 0, 0.004, 0.001, 0.003))
        self.rail.copy.Operations2.return_value = ([left, right], 0)
        for required in (None, 0):
            with self.subTest(required=required):
                result = self.check(required)
                self.assertEqual(result["success"], required is None)
                data = result["data"]
                self.assertTrue(data["interference"])
                self.assertEqual(data["min_distance"], 0)
                self.assertEqual(data["intersection_volume"], 3)
                self.assertEqual(data["intersection_bbox"],
                                 {"min": [-3, -1, 0], "max": [4, 2, 4]})

    def test_impossible_intersection_volume_is_discarded(self):
        self.rail.copy.Operations2.return_value = ([Solid("invalid", 0.001)], 0)
        result = self.check(1)
        self.assertTrue(result["success"], result)
        data = result["data"]
        self.assertFalse(data["intersect_check_ok"])
        self.assertIsNone(data["intersection_volume"])
        self.assertEqual(data["min_distance"], 2)

    def test_legacy_copy_used_when_copy2_raises(self):
        self.rail.Copy2.side_effect = RuntimeError("unavailable")
        self.rail.Copy = Mock(return_value=self.rail.copy)
        result = self.check()
        self.assertTrue(result["data"]["intersect_check_ok"])
        self.rail.Copy.assert_called_once_with()

    def test_measure_can_report_interference_without_copy(self):
        self.tray.Copy2.return_value = None
        self.measure.Distance = 0
        self.measure.IsIntersect = True
        result = self.check(1)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["interference"])
        self.assertFalse(result["data"]["intersect_check_ok"])
        self.assertIsNone(result["data"]["intersection_volume"])

    def test_both_checks_unavailable_return_unknown(self):
        self.measure.Calculate.return_value = False
        self.rail.copy.Operations2.side_effect = RuntimeError("unavailable")
        result = self.check(1)
        self.assertEqual(result["error_code"], SwErrors.swUnknownError)
        self.assertFalse(result["success"])
        self.assertIsNone(result["data"]["interference"])
        self.assertIsNone(result["data"]["min_distance"])

    def test_no_overlap_cannot_prove_positive_gap_without_distance(self):
        for calculated, distance in ((False, None), (True, -1)):
            with self.subTest(calculated=calculated, distance=distance):
                self.measure.Calculate.return_value = calculated
                self.measure.Distance = distance
                result = self.check(0.1)
                self.assertFalse(result["success"])
                self.assertEqual(result["error_code"], SwErrors.swUnknownError)
                data = result["data"]
                self.assertFalse(data["interference"])
                self.assertEqual(data["intersection_volume"], 0)
                self.assertIsNone(data["min_distance"])
                self.assertEqual(data["required_clearance"], 0.1)
                self.assertIsNone(data["clearance_ok"])

    def test_no_overlap_suffices_for_zero_or_unspecified_gap(self):
        self.measure.Calculate.return_value = False
        for required in (0, None):
            with self.subTest(required=required):
                result = self.check(required)
                self.assertTrue(result["success"], result)
                self.assertIsNone(result["data"]["min_distance"])
                if required is None:
                    self.assertNotIn("clearance_ok", result["data"])
                else:
                    self.assertTrue(result["data"]["clearance_ok"])

    def test_unknown_body_does_not_start_measurement(self):
        result = self.sw.check_clearance("Missing", "Tray")
        self.assertEqual(result["error_code"], SwErrors.swSelectionError)
        self.assertEqual(result["data"]["existing_bodies"], ["Rail", "Tray"])
        self.measure.Calculate.assert_not_called()
        self.rail.Copy2.assert_not_called()
