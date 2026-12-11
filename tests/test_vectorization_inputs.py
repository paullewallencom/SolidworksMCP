import unittest
from unittest.mock import patch
import numpy as np
from solidworks_mcp.automation.vectorization import ImageSketchOperations as Ops


class VectorizationInputTests(unittest.TestCase):
    def resolve(self, **kwargs):
        return Ops._resolve_approximation({}, kwargs)

    def test_presets(self):
        for preset in ("coarse","balanced","fine","ultra"):
            with self.subTest(preset=preset):
                self.assertEqual(self.resolve(preset=preset)["preset"],preset)

    def test_default(self):
        self.assertEqual(self.resolve()["preset"],"ultra")

    def test_override(self):
        self.assertEqual(Ops._resolve_approximation({"max_entities":20},{"max_entities":30})["max_entities"],30)

    def test_invalid_preset(self):
        with self.assertRaises(ValueError):
            self.resolve(preset="unknown")

    def test_nonfinite_limits(self):
        for key in ("max_error_mm","max_entities","min_feature_mm","min_segment_length_mm","target_segment_length_mm","max_segment_length_mm","corner_angle_deg","max_spline_fit_points","max_total_fit_points","max_total_control_points","max_control_points_per_spline","simplification_tolerance_mm","entity_complexity_weight"):
            for value in (float("nan"),float("inf"),-float("inf"),0,-1):
                with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                    self.resolve(**{key:value})

    def test_invalid_smoothing(self):
        for value in (-1,2,float("nan")):
            with self.assertRaises(ValueError):
                self.resolve(smoothing=value)

    def test_invalid_fit_ratio(self):
        for value in (0,2,float("nan")):
            with self.assertRaises(ValueError):
                self.resolve(spline_fit_tolerance_ratio=value)

    def test_invalid_simplification(self):
        with self.assertRaises(ValueError):
            self.resolve(simplification_tolerance_mm=1)

    def test_invalid_strategy(self):
        with self.assertRaises(ValueError):
            self.resolve(curve_strategy="unknown")

    def test_invalid_output_mode(self):
        with self.assertRaises(ValueError):
            self.resolve(output_mode="unknown")

    def test_reference_mode(self):
        r=self.resolve(output_mode="reference_spline")
        self.assertEqual(r["prefer"],["spline"])
        self.assertEqual(r["curve_strategy"],"periodic_bspline")

    def test_minimal_mode(self):
        self.assertEqual(self.resolve(output_mode="minimal_parametric")["curve_strategy"],"hybrid_primitives")

    def test_invalid_lengths(self):
        for kwargs in ({"min_segment_length_mm":2},{"max_segment_length_mm":.5}):
            with self.assertRaises(ValueError):
                self.resolve(**kwargs)

    def test_invalid_preference(self):
        for value in ([],["unknown"]):
            with self.assertRaises(ValueError):
                self.resolve(prefer=value)

    def test_construction_mode(self):
        self.assertEqual(Ops._prepare_output_entities([{"type":"line"}],"construction_reference"),[{"type":"line","construction":True}])

    def test_commit_policy(self):
        solve,validation=Ops._output_commit_policy("locked_trace",10,2,True)
        self.assertEqual(solve["target"],"fully_defined")
        self.assertEqual(validation,{"max_entities":10,"require_closed":True,"closed_contours":2})
        solve,validation=Ops._output_commit_policy("construction_reference",10,2,True)
        self.assertIsNone(solve["target"])
        self.assertEqual(validation,{"max_entities":10})


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.rgb=np.zeros((100,120,3),dtype=np.uint8)
        self.alpha=np.full((100,120),255,dtype=np.uint8)
        self.quad=[[0,0],[119,0],[119,99],[0,99]]

    def apply(self,policy=None,required=False,mode="silhouette"):
        return Ops._apply_projection_policy(self.rgb,self.alpha,mode,policy,required)

    def homography(self,**kwargs):
        return self.apply({"mode":"homography","source_quad_px":self.quad,**kwargs})

    def test_unspecified(self):
        rgb,alpha,report,matrix=self.apply()
        self.assertIs(rgb,self.rgb)
        self.assertIs(alpha,self.alpha)
        self.assertFalse(report["orthographic_confirmed"])
        np.testing.assert_array_equal(matrix,np.eye(3))

    def test_orthographic(self):
        self.assertTrue(self.apply({"mode":"orthographic"},True)[2]["orthographic_confirmed"])

    def test_trace(self):
        report=self.apply(mode="trace_as_is")[2]
        self.assertEqual(report["confidence_cap"],.75)
        self.assertTrue(report["warnings"])

    def test_trace_invalid_cap(self):
        for value in (-1,2,float("nan")):
            with self.assertRaises(ValueError):
                self.apply({"mode":"trace_as_is","confidence_cap":value})

    def test_invalid_mode(self):
        with self.assertRaises(ValueError):
            self.apply({"mode":"unknown"})

    def test_required(self):
        with self.assertRaises(ValueError):
            self.apply(required=True)

    def test_invalid_quad(self):
        for quad in ([],[[0,0]]*3,[[0,0],[119,0],[119,float("nan")],[0,99]],[[0,0],[120,0],[119,99],[0,99]],[[0,0],[119,99],[119,0],[0,99]],[[0,0],[2,0],[2,2],[0,2]]):
            with self.subTest(quad=quad),self.assertRaises(ValueError):
                self.homography(source_quad_px=quad)

    def test_invalid_size(self):
        for size in (10,[100],[63,100],[100,16385]):
            with self.assertRaises(ValueError):
                self.homography(output_size_px=size)

    def test_explicit_size(self):
        rgb,alpha,report,matrix=self.homography(output_size_px=[80,90])
        self.assertEqual(rgb.shape,(90,80,3))
        self.assertEqual(alpha.shape,(90,80))
        self.assertTrue(report["orthographic_confirmed"])
        for src,dst in zip(self.quad,report["destination_quad_px"]):
            p=matrix@np.array([*src,1])
            np.testing.assert_allclose(p[:2]/p[2],dst,atol=1e-5)

    def test_automatic_size(self):
        self.assertEqual(self.homography()[2]["output_size_px"],[119,99])

    def test_ill_conditioned(self):
        with patch("cv2.getPerspectiveTransform",return_value=np.zeros((3,3))):
            with self.assertRaisesRegex(ValueError,"ill-conditioned"):
                self.homography()

    def test_transparent_alpha(self):
        self.alpha[:]=0
        self.assertFalse(self.homography(output_size_px=[80,80])[1].any())
