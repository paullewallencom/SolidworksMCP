import unittest
from unittest.mock import Mock, patch

from test_v6 import FakeAutomation
import test_high_level_feature_failures as fixtures


class SweepPlanGuards(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.sw.list_bodies = Mock(return_value={"success":True,"data":{"bodies":[{"name":"Old"}]}})
        self.sw.run_transaction = Mock(return_value={"success":False,"message":"transaction failed"})
        self.sw._path_quality_from_geometry = Mock(return_value={"pass":True})

    def sweep(self, **kwargs):
        args = {"path_sketch":"Path","body_name":"New","unit":"mm"}
        args.update(kwargs)
        return self.sw.create_swept_member(**args)

    def rejected(self, **kwargs):
        result = self.sweep(**kwargs)
        self.assertFalse(result["success"])
        self.sw.run_transaction.assert_not_called()
        return result

    def test_invalid_profile_type(self):
        self.rejected(profile={"type":"unknown"})
        self.sw.list_bodies.assert_not_called()

    def test_missing_body_name(self):
        self.rejected(body_name=None)
        self.sw.list_bodies.assert_not_called()

    def test_conflicting_path_sources(self):
        self.rejected(path={"name":"Other"})
        self.sw.list_bodies.assert_not_called()

    def test_missing_path_sources(self):
        self.rejected(path_sketch=None)
        self.sw.list_bodies.assert_not_called()

    def test_body_listing_failure(self):
        failure = {"success":False}
        self.sw.list_bodies.return_value = failure
        self.assertIs(self.rejected(), failure)

    def test_duplicate_body_rejected(self):
        self.rejected(body_name="Old")

    def test_merge_requires_existing_target(self):
        self.rejected(merge=True)

    def test_declared_path_unit_mismatch(self):
        self.rejected(path_sketch=None,path={"unit":"in"})

    def test_invalid_circle_diameter(self):
        for value in (0,-1,float("nan"),float("inf")):
            self.rejected(profile={"diameter":value})

    def test_circle_builder_failure(self):
        with patch.object(self.sw,"_circle_profile_sketch",side_effect=ValueError("invalid circle")):
            self.rejected()

    def test_circle_sketch_unit_mismatch(self):
        self.rejected(profile={"sketch":{"unit":"in"}})

    def test_circle_builder_missing_profile(self):
        with patch.object(self.sw,"_circle_profile_sketch",return_value=None):
            self.rejected()

    def test_ellipse_builder_failure(self):
        self.rejected(profile={"type":"ellipse","major_radius":0,"minor_radius":1})

    def test_custom_sketch_unit_mismatch(self):
        self.rejected(profile={"type":"custom","sketch":{"unit":"in"}})

    def test_custom_profile_requires_geometry(self):
        self.rejected(profile={"type":"custom"})

    def test_custom_profile_requires_curvature_limit(self):
        self.rejected(profile={"type":"custom","sketch_name":"Profile"})

    def test_declared_contact_failure_prevents_dispatch(self):
        self.sw._declared_path_profile_contact = Mock(return_value={"checked":True,"pass":False})
        self.rejected(path_sketch=None,path={"plane":"Front","entities":[]})
        self.sw._path_quality_from_geometry.assert_not_called()

    def test_declared_quality_failure_prevents_dispatch(self):
        for reason in ("shapely_unavailable","self_intersection"):
            self.sw._path_quality_from_geometry.return_value = {"pass":False,"reason":reason}
            self.rejected(path_sketch=None,path={"plane":"Front","entities":[]},
                          profile={"sketch_name":"Profile"})

    def test_existing_circle_transaction_failure_preserved(self):
        failure = self.sw.run_transaction.return_value
        self.assertIs(self.sweep(profile={"sketch_name":"Profile","diameter":4}),failure)
        args = self.sw.run_transaction.call_args.kwargs
        self.assertEqual([op["op"] for op in args["operations"]],
                         ["validate_sweep_profile","validate_sweep_path","create_sweep_feature"])
        self.assertEqual(args["invariants"]["solid_body_count"],2)
        self.assertAlmostEqual(args["operations"][1]["args"]["min_bend_radius"],2.1)

    def test_custom_merge_plan_preserves_count(self):
        self.sweep(body_name="Old",merge=True,profile={"type":"custom","sketch_name":"Profile","max_radius":2})
        args = self.sw.run_transaction.call_args.kwargs
        self.assertEqual(args["invariants"]["solid_body_count"],1)
        self.assertTrue(args["operations"][-1]["args"]["merge"])

    def test_explicit_profile_sketch_validation(self):
        for kind in ("circle","custom"):
            self.sweep(profile={"type":kind,"sketch":{"name":"Profile","validation":{"other":True}},"max_radius":2})
            args = self.sw.run_transaction.call_args.kwargs
            sketch = args["operations"][0]["args"]
            self.assertEqual(sketch["validation"],{"other":True,"require_closed":True,"closed_contours":1})
            self.assertEqual(args["operations"][-1]["args"]["profile_sketch"],"$steps.0.data.sketch_name")


class SweepCleanupGuards(unittest.TestCase):
    setUp = fixtures.SweepFailureTests.setUp
    sweep = fixtures.SweepFailureTests.sweep

    def test_cleanup_exception_preserves_creation_failure(self):
        self.fm.CreateFeature.side_effect = RuntimeError("creation failed")
        self.doc.ClearSelection2.side_effect = [True,RuntimeError("cleanup failed")]
        result = self.sweep()
        self.assertFalse(result["success"])
        self.assertIn("creation failed",result["message"])

    def test_merge_does_not_rename_new_body(self):
        result = self.sweep(merge=True)
        self.assertTrue(result["success"])
        self.sw._rename_new_body.assert_not_called()
        self.sw.verify_named_body.assert_called_once()
