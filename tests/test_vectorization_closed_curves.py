import math
import unittest
from unittest.mock import patch
import numpy as np
from scipy.spatial import cKDTree
from test_v6 import FakeAutomation
from solidworks_mcp.automation.vectorization import ImageSketchOperations as Ops


class ClosedCurveTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        self.points=np.array([[0.,0.],[4.,0.],[4.,3.],[0.,3.]])
        self.dense=self.points.copy()

    def test_closed_spline_preserves_distinct_points(self):
        sampled=Ops._sample_fitted_entity({"type":"spline","closed":True,"fit_points":self.points.tolist()},step=.01)
        self.assertGreater(len(sampled),50)
        self.assertLess(cKDTree(sampled).query(self.points)[0].max(),.05)

    def test_explicit_closure_equivalent(self):
        a=Ops._sample_fitted_entity({"type":"spline","closed":True,"fit_points":self.points.tolist()})
        b=Ops._sample_fitted_entity({"type":"spline","closed":True,"fit_points":np.vstack([self.points,self.points[0]]).tolist()})
        np.testing.assert_allclose(a,b)

    def test_open_spline_endpoints(self):
        p=Ops._sample_fitted_entity({"type":"spline","closed":False,"fit_points":self.points.tolist()})
        np.testing.assert_allclose(p[[0,-1]],self.points[[0,-1]],atol=1e-8)

    def test_short_spline(self):
        np.testing.assert_array_equal(Ops._sample_fitted_entity({"type":"spline","fit_points":[[0,0],[1,2]]}),[[0,0],[1,2]])

    def test_circle_samples(self):
        p=Ops._sample_fitted_entity({"type":"circle","center":[2,3],"radius":4})
        np.testing.assert_allclose(np.linalg.norm(p-[2,3],axis=1),4)

    def test_clockwise_arc(self):
        p=Ops._sample_fitted_entity({"type":"arc","center":[0,0],"start":[1,0],"end":[0,-1],"direction":-1})
        self.assertTrue((p[:,1]<=1e-10).all())
        np.testing.assert_allclose(p[-1],[0,-1],atol=1e-10)

    def test_symmetric_error_empty(self):
        self.assertTrue(math.isinf(Ops._symmetric_curve_error([],self.points)))

    def test_symmetric_error_offset(self):
        self.assertAlmostEqual(Ops._symmetric_curve_error([[0,0],[1,0]],[[0,2],[1,2]]),2)

    def test_periodic_short(self):
        curve,report=self.sw._fit_periodic_bspline(self.points,.1,64)
        self.assertIsNone(curve)
        self.assertEqual(report["reason"],"fewer_than_8_source_points")

    def test_periodic_degenerate(self):
        curve,report=self.sw._fit_periodic_bspline(np.zeros((10,2)),.1,64)
        self.assertIsNone(curve)
        self.assertEqual(report["reason"],"degenerate_closed_contour")

    def fit_segments(self,explicit=None,error=.01,limit=10):
        with patch.object(self.sw,"_resample_closed",return_value=self.dense),patch.object(self.sw,"_circle_fit",return_value=None),patch.object(self.sw,"_line_fit",return_value=None),patch.object(self.sw,"_curvature_corners",return_value=[0,2]),patch.object(self.sw,"_fit_open_bspline",return_value=(explicit,{})),patch.object(self.sw,"_regularized_spline",return_value=self.points.tolist()),patch.object(self.sw,"_sample_fitted_entity",return_value=self.points),patch.object(self.sw,"_symmetric_curve_error",return_value=error):
            return self.sw._fit_loop_hybrid_primitives(self.points,.1,["spline"],limit)

    def test_explicit_segment(self):
        entities,error=self.fit_segments({"type":"b_spline","fit_error_mm":.02})
        self.assertEqual(len(entities),2)
        self.assertEqual(entities[0]["type"],"b_spline")
        self.assertEqual(error,.02)

    def test_interpolating_fallback(self):
        entities,error=self.fit_segments()
        self.assertEqual(len(entities),2)
        self.assertEqual(entities[0]["type"],"spline")
        self.assertFalse(entities[0]["closed"])
        self.assertEqual(error,.01)

    def test_over_tolerance_explicit(self):
        entities,_=self.fit_segments({"type":"b_spline","fit_error_mm":.2})
        self.assertEqual(entities[0]["type"],"spline")

    def test_entity_limit(self):
        entities,error=self.fit_segments(limit=1)
        self.assertEqual(len(entities),1)
        self.assertTrue(entities[0]["closed"])

    def test_nonfinite_segment(self):
        for error in (float("nan"),float("inf")):
            with self.assertRaisesRegex(ValueError,"finite"):
                self.fit_segments(error=error)


class CubicConversionTests(unittest.TestCase):
    def sample(self,entity):
        controls,knots=Ops._primitive_as_cubic_bspline(entity)
        self.assertEqual(len(knots),len(controls)+4)
        return Ops._sample_fitted_entity({"type":"b_spline","control_points":controls,"knots":knots,"order":4})

    def test_line_conversion(self):
        p=self.sample({"type":"line","start":[0,0],"end":[3,4]})
        np.testing.assert_allclose(p[[0,-1]],[[0,0],[3,4]],atol=1e-8)
        np.testing.assert_allclose(p[:,1],p[:,0]*4/3,atol=1e-8)

    def test_circle_conversion(self):
        p=self.sample({"type":"circle","center":[0,0],"radius":10})
        self.assertLess(np.max(np.abs(np.linalg.norm(p,axis=1)-10)),.001)

    def test_arc_conversion(self):
        for direction,end in [(1,[0,10]),(-1,[0,-10])]:
            p=self.sample({"type":"arc","center":[0,0],"start":[10,0],"end":end,"direction":direction})
            np.testing.assert_allclose(p[[0,-1]],[[10,0],end],atol=1e-8)
            self.assertLess(np.max(np.abs(np.linalg.norm(p,axis=1)-10)),.001)

    def test_invalid_primitives(self):
        for entity in ({"type":"ellipse"},{"type":"line","start":[0]},{"type":"circle","center":[0]},{"type":"circle","center":[0,0],"radius":0},{"type":"arc","center":[0,0],"start":[0,0],"end":[0,0]},{"type":"arc","center":[0,0],"start":[1,0]}):
            with self.subTest(entity=entity):
                self.assertIsNone(Ops._primitive_as_cubic_bspline(entity))

    def test_existing_cubic(self):
        controls=[[0,0],[1,0],[2,1],[3,1]]
        knots=[0]*4+[1]*4
        self.assertEqual(Ops._primitive_as_cubic_bspline({"type":"b_spline","control_points":controls,"knots":knots}),(controls,knots))

    def test_invalid_cubic(self):
        for entity in ({"order":3},{"periodic":True},{"control_points":[]},{"knots":[]}):
            self.assertIsNone(Ops._primitive_as_cubic_bspline({"type":"b_spline","control_points":[[0,0],[1,0],[2,1],[3,1]],"knots":[0]*4+[1]*4,**entity}))

    def test_invalid_knots_sampling(self):
        controls=[[0,0],[1,0],[2,1],[3,1]]
        np.testing.assert_array_equal(Ops._sample_fitted_entity({"type":"b_spline","control_points":controls,"knots":[]}),controls)
