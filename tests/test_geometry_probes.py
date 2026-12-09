"""Ray and section probe results at the SOLIDWORKS selection boundary."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from solidworks_mcp.constants import SwErrors, SwSelectTypeCode
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class GeometryProbeTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.doc.ClearSelection2 = Mock()
        self.sw = FakeSolidAutomation(self.doc)
        self.point = (0.04, 0.06, 0.03)
        entity = SimpleNamespace(Name="Side", GetBody=lambda: SimpleNamespace(Name="Rail"))
        self.doc.SelectionManager = SimpleNamespace(
            GetSelectionPoint2=lambda index, mark: self.point,
            GetSelectedObject6=lambda index, mark: entity,
            GetSelectedObjectType3=lambda index, mark: int(SwSelectTypeCode.swSelFACES))
        selection = patch("solidworks_mcp.automation.geometry_probe.select_by_ray", return_value=True)
        self.select = selection.start()
        self.addCleanup(selection.stop)

    def test_probe_converts_coordinates_radius_and_distance(self):
        result = self.sw.probe_ray([10, 20, 30], [3, 4, 0], radius=2, unit="mm")
        self.assertTrue(result["success"], result)
        self.select.assert_called_once_with(self.doc, (0.01, 0.02, 0.03), (0.6, 0.8, 0.0),
                                            sel_type=int(SwSelectTypeCode.swSelFACES), radius_m=0.002)
        data = result["data"]
        self.assertTrue(data["hit"])
        self.assertEqual(data["point"], [40, 60, 30])
        self.assertEqual(data["distance"], 50)
        self.assertEqual((data["body_name"], data["entity_name"]), ("Rail", "Side"))

    def test_body_hit_without_coordinates_does_not_invent_distance(self):
        self.point = None
        data = self.sw.probe_ray([0, 0, 0], [1, 0, 0])["data"]
        self.assertTrue(data["hit"])
        self.assertEqual(data["body_name"], "Rail")
        self.assertNotIn("point", data)
        self.assertNotIn("distance", data)

    def test_batch_preserves_hit_miss_and_invalid_ray_order(self):
        self.select.side_effect = [False, True]
        rays = [{"origin": [0, 0, 0], "direction": direction}
                for direction in ([1, 0, 0], [0, 0, 0], [0, 1, 0])]
        data = self.sw.probe_rays(rays, unit="mm")["data"]
        self.assertEqual((data["hits"], data["total"]), (1, 3))
        missed, invalid, hit = data["results"]
        self.assertEqual(missed, {"hit": False, **rays[0]})
        self.assertFalse(invalid["hit"])
        self.assertIn("error", invalid)
        self.assertTrue(hit["hit"])
        self.assertEqual(self.select.call_count, 2)

    def test_full_section_groups_distances_without_duplicate_end_ray(self):
        self.select.side_effect = [True, False, True, False]
        points = iter([(0.03, 0, 0.01), (-0.02, 0, 0.01)])
        self.doc.SelectionManager.GetSelectionPoint2 = lambda index, mark: next(points)
        data = self.sw.probe_section(axis="z", value=10, n_rays=4, unit="mm")["data"]
        self.assertEqual(data["origin"], [0, 0, 10])
        self.assertEqual([r["theta"] for r in data["rays"]], [0, 90, 180, 270])
        self.assertEqual([r["hit"] for r in data["rays"]], [True, False, True, False])
        self.assertEqual(data["bodies"], {"Rail": {"hits": 2, "r_min": 20, "r_max": 30}})

    def test_partial_section_in_x_plane_includes_both_endpoints(self):
        self.select.return_value = False
        origin = [9, 1, 2]
        data = self.sw.probe_section(axis="x", value=4, origin=origin, n_rays=2,
                                     angle_start=0, angle_end=90, unit="cm")["data"]
        self.assertEqual(origin, [9, 1, 2])
        self.assertEqual(data["origin"], [4, 1, 2])
        first, last = self.select.call_args_list
        self.assertEqual(first.args[1:3], ((0.04, 0.01, 0.02), (0, 1, 0)))
        for actual, expected in zip(last.args[2], (0, 0, 1)):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual([r["theta"] for r in data["rays"]], [0, 90])

    def test_invalid_section_axis_never_selects(self):
        result = self.sw.probe_section(axis="w")
        self.assertEqual(result["error_code"], SwErrors.swInvalidInput)
        self.select.assert_not_called()

    def test_appending_marked_face_preserves_existing_selection(self):
        marks = []
        def selected(index, mark):
            marks.append(mark)
            return SimpleNamespace(GetBody=lambda: SimpleNamespace(Name="Tray"))

        self.doc.SelectionManager.GetSelectedObject6 = selected
        result = self.sw.select_face_by_ray([0, 0, 0], [2, 0, 0], mark=32, append=True)
        self.assertTrue(result["success"], result)
        self.doc.ClearSelection2.assert_not_called()
        self.assertTrue(self.select.call_args.kwargs["append"])
        self.assertEqual(self.select.call_args.kwargs["mark"], 32)
        self.assertEqual(marks, [32])
        self.assertEqual(result["data"]["body_name"], "Tray")

    def test_face_selection_miss_reports_error_and_replaces_old_selection(self):
        self.select.return_value = False
        result = self.sw.select_face_by_ray([0, 0, 0], [0, 0, 1], mark=1)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], SwErrors.swSelectionError)
        self.doc.ClearSelection2.assert_called_once_with(True)
