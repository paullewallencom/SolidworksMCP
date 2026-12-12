"""Regression tests for bounded parametric geometry readback and rollback."""
import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp.automation import parametric as p
from solidworks_mcp.automation.base import SolidWorksAutomation as AutomationBase


class ParametricHarness(p.ParametricSketchOperations, AutomationBase):
    """Use the real parametric mixin and base without attaching to SolidWorks."""


class ParametricEdgeGuardTests(unittest.TestCase):
    def setUp(self):
        self.sw = ParametricHarness()
        self.nurbs = {
            "degree": 2,
            "control_points": [[0, 0], [1, 2], [2, 0]],
            "knots": [0, 0, 0, 1, 1, 1],
        }

    @staticmethod
    def point(x, y):
        return NS(X=x, Y=y, Z=0)

    def spline(self, *points):
        return NS(GetPoints2=list(points))

    @staticmethod
    def source(start=(0, 0), end=(2, 0)):
        return {"id": "span", "control_points": [start, end]}

    def test_chain_count_mismatch(self):
        with self.assertRaisesRegex(RuntimeError, "segment count"):
            self.sw._match_b_spline_chain_segments([], [self.source()], "mm", .01)

    def test_chain_missing_endpoints(self):
        segment = self.spline(self.point(0, 0))
        with self.assertRaisesRegex(RuntimeError, "endpoints are unavailable"):
            self.sw._match_b_spline_chain_segments([segment], [self.source()], "mm", .01)

    def test_chain_missing_source_controls(self):
        segment = self.spline(self.point(0, 0), self.point(.002, 0))
        with self.assertRaisesRegex(ValueError, "source requires control points"):
            self.sw._match_b_spline_chain_segments([segment], [{"id": "span"}], "mm", .01)

    def test_chain_endpoint_mismatch(self):
        segment = self.spline(self.point(0, 0), self.point(.003, 0))
        with self.assertRaisesRegex(RuntimeError, "endpoints do not match"):
            self.sw._match_b_spline_chain_segments([segment], [self.source()], "mm", .01)

    def test_chain_forward_match_preserves_source(self):
        segment = self.spline(self.point(0, 0), self.point(.002, 0))
        source = self.source()
        result = self.sw._match_b_spline_chain_segments([segment], [source], "mm", .01)
        self.assertIs(result[0]["segment"], segment)
        self.assertEqual(result[0]["id"], "span")
        self.assertEqual(result[0]["endpoint_error_mm"], 0)
        self.assertFalse(result[0]["orientation_reversed"])
        self.assertNotIn("actual_orientation_reversed", source)

    def test_spline_native_parameter_rejections(self):
        manager = Mock(_oleobj_=None)
        controls = [(0, 0, 0), (.002, 0, 0)]
        knots = [0, 0, 1, 1]
        data = manager.CreateSplineParamData.return_value
        with patch.object(p, "array_r8", side_effect=list):
            data.SetControlPoints.return_value = False
            with self.assertRaisesRegex(RuntimeError, "rejected B-spline control"):
                self.sw._create_b_spline_segments(manager, controls, knots, 2, False)
            data.SetKnotPoints.assert_not_called()
            data.SetControlPoints.return_value = True
            data.SetKnotPoints.return_value = False
            with self.assertRaisesRegex(RuntimeError, "rejected B-spline knot"):
                self.sw._create_b_spline_segments(manager, controls, knots, 2, False)
        manager.CreateSplinesByEqnParams2.assert_not_called()

    def test_spline_native_single_and_empty_returns(self):
        controls = [(0, 0, 0), (.002, 0, 0)]
        knots = [0, 0, 1, 1]
        data = NS(SetControlPoints=lambda v: True, SetKnotPoints=lambda v: True)
        manager = NS(CreateSplineParamData=lambda: data)
        segment = object()
        with patch.object(p, "array_r8", side_effect=list):
            for raw, expected in ((None, []), (segment, [segment]),
                                  ([None, segment, None], [segment])):
                with self.subTest(raw=raw):
                    manager.CreateSplinesByEqnParams2 = lambda d: raw
                    self.assertEqual(
                        self.sw._create_b_spline_segments(manager, controls, knots, 2, False),
                        expected)

    def test_spline_native_rejects_nonfinite_before_com(self):
        manager = Mock()
        for controls, knots in (
            ([(0, 0, 0), (math.inf, 0, 0)], [0, 0, 1, 1]),
            ([(0, 0, 0), (.002, 0, 0)], [0, 0, math.nan, 1]),
        ):
            with self.subTest(controls=controls, knots=knots):
                with self.assertRaisesRegex(ValueError, "parameters must be finite"):
                    self.sw._create_b_spline_segments(manager, controls, knots, 2, False)
        manager.CreateSplineParamData.assert_not_called()

    def test_spline_chain_no_created_segments(self):
        doc = NS(SketchManager=NS())
        entity = {"id": "chain", "type": "b_spline_chain",
                  "order": 2, "control_points": [[0, 0], [2, 0]],
                  "knots": [0, 0, 1, 1], "segments": [self.source()]}
        with patch.object(self.sw, "_create_b_spline_segments", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "failed to create 'b_spline_chain'"):
                self.sw._create_entity(doc, entity, "mm")

    def test_spline_points_scalar_wrapper(self):
        point = self.point(0, 0)
        self.assertEqual(self.sw._spline_sketch_points(NS(GetPoints2=point)), [point])
        self.assertEqual(self.sw._spline_sketch_points(NS(GetPoints2=[None, point])), [point])

    def test_nurbs_adaptive_rejects_zero_homogeneous_weight(self):
        nurbs = {**self.nurbs, "weights": [1e-20, 1, 1]}
        with self.assertRaisesRegex(RuntimeError, "evaluated to zero weight"):
            self.sw._adaptive_nurbs_points(nurbs, .01)

    def test_nurbs_adaptive_nonfinite_intermediate(self):
        nurbs = {**self.nurbs, "weights": [2, 1, 1],
                 "control_points": [[1e308, 0], [1, 2], [2, 0]]}
        with self.assertRaisesRegex(RuntimeError, "non-finite point"):
            self.sw._adaptive_nurbs_points(nurbs, .01)

    def test_nurbs_adaptive_no_evaluable_knot_span(self):
        nurbs = {**self.nurbs, "knots": [0, 0, 0, 1e-16, 1e-16, 1e-16]}
        with self.assertRaisesRegex(RuntimeError, "no evaluable knot span"):
            self.sw._adaptive_nurbs_points(nurbs, .01)

    def test_nurbs_adaptive_rejects_nonfinite_controls(self):
        nurbs = {**self.nurbs, "control_points": [[0, 0], [math.nan, 1], [2, 0]]}
        with self.assertRaisesRegex(RuntimeError, "invalid controls"):
            self.sw._adaptive_nurbs_points(nurbs, .01)

    def test_nurbs_adaptive_constant_curve(self):
        nurbs = {**self.nurbs, "control_points": [[1, 2]] * 3}
        points, diagnostic = self.sw._adaptive_nurbs_points(nurbs, .01)
        self.assertTrue(all(point == [1, 2] for point in points))
        self.assertEqual(diagnostic["accepted_max_chord_error_mm"], 0)
        self.assertEqual(diagnostic["max_refinement_depth"], 0)

    def test_bulk_spline_deadline_after_com_read(self):
        read = Mock(return_value=[])
        sketch = NS(GetSplineParams3=lambda flag: read(flag))
        with patch.object(p.time, "monotonic", side_effect=[0., 0., 2., 2.]):
            with self.assertRaisesRegex(TimeoutError, "exceeded its deadline"):
                self.sw._bulk_spline_records(sketch, "mm", .01, deadline_monotonic=1.)
        read.assert_called_once_with(True)

    def test_adaptive_curve_rejects_nonfinite_point(self):
        curve = NS(GetEndParams=(True, 0., 1., False, False),
                   Evaluate2=lambda t, derivatives: [t, math.inf, 0])
        with self.assertRaisesRegex(RuntimeError, "non-finite point"):
            self.sw._adaptive_curve_points(curve, "mm", .01)

    def test_adaptive_curve_deadline_after_evaluation(self):
        evaluate = Mock(return_value=[0, 0, 0])
        curve = NS(GetEndParams=(True, 0., 1., False, False), Evaluate2=evaluate)
        with patch.object(p.time, "monotonic", side_effect=[0., 2.]):
            with self.assertRaisesRegex(TimeoutError, "exceeded its deadline"):
                self.sw._adaptive_curve_points(curve, "mm", .01, deadline_monotonic=1.)
        evaluate.assert_called_once_with(0., 0)

    def test_adaptive_curve_refinement_depth_bound(self):
        # A pathological curve provider returns alternating directions at
        # successively smaller dyadic parameters, never converging locally.
        def evaluate(t, derivatives):
            return [0, 0, 0] if t == 0 else (
                [.001, 0, 0] if math.frexp(t)[1] % 2 else [0, .001, 0])
        curve = NS(GetEndParams=(True, 0., 1., False, False), Evaluate2=evaluate)
        with self.assertRaisesRegex(RuntimeError, "refinement depth"):
            self.sw._adaptive_curve_points(curve, "mm", .001)

    def rollback_doc(self):
        feature = NS(Name="Created")
        manager = NS(ActiveSketch=NS(), InsertSketch=Mock(side_effect=RuntimeError("COM")))
        doc = NS(SketchManager=manager, FirstFeature=feature,
                 ClearSelection2=Mock(side_effect=RuntimeError("COM")))
        self.sw.get_active_doc = Mock(return_value=(doc, None))
        self.sw.delete_feature = Mock(side_effect=lambda *a, **kw: setattr(doc, "FirstFeature", None))
        return doc, feature

    def test_rollback_fallback_closes_sketch_before_deleting(self):
        doc, feature = self.rollback_doc()
        doc.InsertSketch2 = Mock(side_effect=lambda flag: setattr(doc.SketchManager, "ActiveSketch", None))
        with patch.object(p.time, "sleep"):
            self.assertTrue(self.sw._rollback_created_sketch(feature, "Created"))
        doc.ClearSelection2.assert_called_once_with(True)
        doc.InsertSketch2.assert_called_once_with(True)
        self.sw.delete_feature.assert_called_once_with("Created", delete_absorbed=True)
        self.assertEqual(self.sw._runtime.metrics["rollbacks"], 1)

    def test_rollback_both_close_methods_fail_without_delete(self):
        doc, feature = self.rollback_doc()
        doc.InsertSketch2 = Mock(side_effect=RuntimeError("COM"))
        with patch.object(p.time, "sleep"):
            self.assertFalse(self.sw._rollback_created_sketch(feature, "Created"))
        self.assertEqual(doc.SketchManager.InsertSketch.call_count, 3)
        self.assertEqual(doc.InsertSketch2.call_count, 3)
        self.sw.delete_feature.assert_not_called()

    def test_rollback_connection_loss_after_closing(self):
        doc, feature = self.rollback_doc()
        doc.InsertSketch2 = Mock(side_effect=lambda flag: setattr(doc.SketchManager, "ActiveSketch", None))
        self.sw.get_active_doc.side_effect = [(doc, None), (None, {"success": False})]
        with patch.object(p.time, "sleep"):
            self.assertFalse(self.sw._rollback_created_sketch(feature, "Created"))
        self.sw.delete_feature.assert_not_called()

    def test_rollback_falls_back_to_requested_feature_name(self):
        doc, feature = self.rollback_doc()
        doc.SketchManager.ActiveSketch = None
        doc.FirstFeature = NS(Name="Requested")
        self.assertTrue(self.sw._rollback_created_sketch(feature, "Requested"))
        self.sw.delete_feature.assert_called_once_with("Requested", delete_absorbed=True)

    def test_rollback_disappearing_feature_is_not_deleted(self):
        doc, feature = self.rollback_doc()
        doc.SketchManager.ActiveSketch = None
        with patch.object(self.sw, "_find_sketch_feature", side_effect=[feature, None]):
            self.assertTrue(self.sw._rollback_created_sketch(feature, "Created"))
        self.sw.delete_feature.assert_not_called()
        self.assertEqual(self.sw._runtime.metrics["rollbacks"], 1)
