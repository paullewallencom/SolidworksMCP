import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeAutomation
from solidworks_mcp.automation import geometry_probe as gp


class RayGuardTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = NS(ClearSelection2=Mock(), SelectionManager=NS())
        self.sw.doc = self.doc
        self.origin = [0,0,0]
        self.direction = [1,0,0]

    def probe(self, **kw):
        args = dict(origin=self.origin, direction=self.direction, unit="mm")
        args.update(kw)
        return self.sw.probe_ray(**args)

    def reject(self, **kw):
        with patch.object(self.sw, "_probe_single_ray") as cast:
            self.assertFalse(self.probe(**kw)["success"])
            cast.assert_not_called()

    def test_zero_direction(self):
        self.reject(direction=[0,0,0])

    def test_short_origin(self):
        self.reject(origin=[0,0])

    def test_long_direction(self):
        self.reject(direction=[1,0,0,0])

    def test_nan_origin(self):
        self.reject(origin=[float("nan"),0,0])

    def test_infinite_direction(self):
        self.reject(direction=[float("inf"),0,0])

    def test_zero_radius(self):
        self.reject(radius=0)

    def test_negative_radius(self):
        self.reject(radius=-1)

    def test_infinite_radius(self):
        self.reject(radius=float("inf"))

    def test_unknown_type(self):
        self.reject(sel_type="unknown")

    def test_normalized_large_vector(self):
        with patch.object(self.sw, "_probe_single_ray", return_value=None) as cast:
            self.assertTrue(self.probe(direction=[1e300,0,0])["success"])
            self.assertEqual(cast.call_args.args[2], (1.,0.,0.))

    def test_batch_mixed(self):
        with patch.object(self.sw, "_probe_single_ray", return_value=None) as cast:
            result = self.sw.probe_rays([
                dict(origin=self.origin, direction=[0,0,0]),
                dict(origin=self.origin, direction=self.direction),
                dict(origin=self.origin)], unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(cast.call_count, 1)
        self.assertIn("error", result["data"]["results"][0])
        self.assertNotIn("error", result["data"]["results"][1])
        self.assertIn("error", result["data"]["results"][2])

    def test_batch_unknown_type(self):
        self.assertFalse(self.sw.probe_rays([], sel_type="bad")["success"])

    def test_section_bad_count(self):
        with patch.object(self.sw, "_probe_single_ray") as cast:
            for count in (0,-1,1.5,True):
                with self.subTest(count=count):
                    self.assertFalse(self.sw.probe_section(n_rays=count)["success"])
            cast.assert_not_called()

    def test_section_bad_angles(self):
        with patch.object(self.sw, "_probe_single_ray") as cast:
            self.assertFalse(self.sw.probe_section(angle_end=float("nan"))["success"])
            cast.assert_not_called()

    def test_section_bad_radius(self):
        self.assertFalse(self.sw.probe_section(radius=-1)["success"])

    def test_section_bad_type(self):
        self.assertFalse(self.sw.probe_section(sel_type="bad")["success"])

    def test_section_single(self):
        with patch.object(self.sw, "_probe_single_ray", return_value=None):
            result = self.sw.probe_section(n_rays=1, angle_start=30)
        self.assertEqual(result["data"]["rays"], [{"theta":30., "hit":False}])

    def test_section_partial(self):
        with patch.object(self.sw, "_probe_single_ray", return_value=None):
            result = self.sw.probe_section(n_rays=3, angle_start=0, angle_end=90)
        self.assertEqual([r["theta"] for r in result["data"]["rays"]], [0.,45.,90.])

    def test_section_body_only(self):
        with patch.object(self.sw, "_probe_single_ray", return_value={"body_name":"Body"}):
            result = self.sw.probe_section(n_rays=1)
        self.assertFalse(result["data"]["rays"][0]["hit"])

    def test_select_invalid_preserves_selection(self):
        with patch.object(gp, "select_by_ray") as select:
            result = self.sw.select_face_by_ray(self.origin, [0,0,0])
        self.assertFalse(result["success"])
        select.assert_not_called()
        self.doc.ClearSelection2.assert_not_called()

    def test_select_miss(self):
        with patch.object(gp, "select_by_ray", return_value=False):
            self.assertFalse(self.sw.select_face_by_ray(self.origin,self.direction)["success"])

    def test_select_append(self):
        self.doc.SelectionManager.GetSelectedObject6 = lambda *args: NS(GetBody=lambda: NS(Name="Body"))
        with patch.object(gp, "select_by_ray", return_value=True) as select:
            result = self.sw.select_face_by_ray(self.origin,self.direction,mark=32,append=True)
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["body_name"],"Body")
        self.assertEqual(select.call_args.kwargs["mark"],32)
        self.doc.ClearSelection2.assert_not_called()

    def test_select_exception(self):
        with patch.object(gp, "select_by_ray", side_effect=RuntimeError("COM failure")):
            self.assertFalse(self.sw.select_face_by_ray(self.origin,self.direction)["success"])

    def test_probe_exception(self):
        with patch.object(self.sw, "_probe_single_ray", side_effect=RuntimeError("COM failure")):
            self.assertFalse(self.probe()["success"])

    def test_section_exception(self):
        with patch.object(self.sw, "_probe_single_ray", side_effect=RuntimeError("COM failure")):
            self.assertFalse(self.sw.probe_section(n_rays=1)["success"])

    def test_body_only_hit(self):
        self.doc.SelectionManager.GetSelectedObject6 = lambda *args: NS(Name="Face", GetBody=lambda: NS(Name="Body"))
        with patch.object(gp, "select_by_ray", return_value=True):
            result = self.probe()
        self.assertTrue(result["data"]["hit"])
        self.assertEqual(result["data"]["body_name"],"Body")
        self.assertNotIn("distance",result["data"])
