import unittest
from unittest.mock import Mock

from test_v6 import FakeAutomation
from solidworks_mcp.automation.high_level import HighLevelOperations as Ops


class GeometryPreflightTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()

    def test_degenerate_radius_samples(self):
        for points in ([[0,0],[0,0],[1,0]], [[0,0],[1,0],[2,0]]):
            self.assertIsNone(Ops._polyline_minimum_radius(points))
        self.assertAlmostEqual(Ops._polyline_minimum_radius([[1,0],[0,1],[-1,0]]), 1)

    def test_path_payload_failure_preserved(self):
        failure = {"success": False, "message": "unavailable"}
        self.sw._load_geometry_payload = Mock(return_value=(failure, None))
        self.assertEqual(self.sw._path_quality("Path", 2, "mm"), (failure, None))

    def test_construction_only_path(self):
        self.assertEqual(self.sw._path_quality_from_geometry({"entities":[{"construction":True}]}, 2),
                         {"pass":False,"reason":"empty_path"})

    def test_duplicate_samples_do_not_form_path(self):
        self.sw._sample_geometry = Mock(return_value=([[0,0],[0,0]], None))
        self.assertEqual(self.sw._path_quality_from_geometry({"entities":[{"type":"line"}]}, 2),
                         {"pass":False,"reason":"unsampled_path"})

    def test_profile_payload_failure_preserved(self):
        failure = {"success": False}
        self.sw._load_geometry_payload = Mock(return_value=(failure, None))
        self.assertIs(self.sw.validate_sweep_profile("Profile"), failure)

    def test_intrinsic_closed_profiles(self):
        for entity in ({"type":"ellipse"}, {"type":"circle"},
                       {"type":"spline","nurbs":{"closed":True}},
                       {"type":"arc","start":[1,0],"end":[1,0]},
                       {"type":"arc","start":[1,0]}):
            with self.subTest(entity=entity):
                self.sw._load_geometry_payload = Mock(return_value=({}, {"entities":[entity]}))
                self.assertTrue(self.sw.validate_sweep_profile("Profile")["success"])

    def test_open_and_multiple_contours_rejected(self):
        for geometry in ({"entities":[]},
                         {"entities":[{"type":"arc","start":[0,0],"end":[1,0]}]},
                         {"entities":[{"type":"circle"}],"contours":[{"closed":True},{"closed":True}]}):
            self.sw._load_geometry_payload = Mock(return_value=({}, geometry))
            self.assertFalse(self.sw.validate_sweep_profile("Profile")["success"])

    def test_ellipse_invalid_radii(self):
        for major, minor in ((float("nan"),1),(1,float("inf")),(0,1),(1,-1)):
            with self.assertRaises(ValueError):
                Ops._ellipse_profile_sketch({"major_radius":major,"minor_radius":minor},"Body","mm")

    def test_circle_invalid_diameter(self):
        for diameter in (0,-1,float("inf")):
            with self.assertRaises(ValueError):
                Ops._circle_profile_sketch({"diameter":diameter},"Body","mm")

    def test_standard_plane_mapping(self):
        for plane, expected in (("Front Plane",[2,3,0]),("Top",[2,0,3]),("Right",[0,2,3]),("Custom",None)):
            self.assertEqual(Ops._standard_plane_model_point(plane,[2,3]),expected)

    def test_contact_skips_construction_and_incomplete_points(self):
        path = {"plane":"Front","entities":[{"construction":True,"start":[0,0]},
                {"id":"line","start":[2],"end":[2,3]}]}
        result = Ops._declared_path_profile_contact(path,{"plane":"Right"})
        self.assertTrue(result["checked"])
        self.assertFalse(result["pass"])

    def test_nonstandard_planes_not_claimed_verified(self):
        path = {"plane":"Custom","entities":[{"start":[0,0]}]}
        self.assertEqual(Ops._declared_path_profile_contact(path,{"plane":"Front"}),
                         {"checked":False,"reason":"nonstandard_or_unsampled_path"})
        self.assertEqual(Ops._declared_path_profile_contact(path,{"plane":"Custom"}),
                         {"checked":False,"reason":"nonstandard_profile_plane"})

    def test_contact_on_each_standard_plane(self):
        path = {"plane":"Front","entities":[{"id":"line","start":[0,0],"end":[2,3]}]}
        for plane in ("Front","Top","Right"):
            result = Ops._declared_path_profile_contact(path,{"plane":plane})
            self.assertTrue(result["checked"])
            self.assertTrue(result["pass"])
