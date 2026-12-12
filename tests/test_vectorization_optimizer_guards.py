import unittest
from unittest.mock import Mock, patch
import numpy as np
from solidworks_mcp.automation.vectorization import ImageSketchOperations


class VectorizationOptimizerGuards(unittest.TestCase):
    def setUp(self):
        self.sw=ImageSketchOperations()
        self.points=np.array([[0.,0.],[2.,0.],[2.,2.],[0.,2.]])
        self.spline={"type":"spline","fit_points":self.points.tolist(),"closed":True}
        self.explicit={"type":"b_spline","control_points":self.points.tolist(),"fit_error_mm":.01}
        self.line={"type":"line","start":[0,0],"end":[2,0]}

    def test_materialization_periodic_failure(self):
        self.sw._fit_periodic_bspline=Mock(return_value=(None,{"reason":"fit"}))
        entities,report=self.sw._materialize_explicit_splines([self.spline],self.points,.1,{})
        self.assertIsNone(entities)
        self.assertEqual(report["reason"],"explicit_spline_fit_failed")

    def test_materialization_open_failure(self):
        self.sw._fit_open_bspline=Mock(return_value=(None,{"reason":"fit"}))
        entities,report=self.sw._materialize_explicit_splines([{**self.spline,"closed":False}],self.points,.1,{})
        self.assertIsNone(entities)
        self.assertEqual(report["reason"],"explicit_spline_fit_failed")

    def test_materialization_control_budget(self):
        entities,report=self.sw._materialize_explicit_splines([self.explicit],self.points,.1,{"max_total_control_points":1})
        self.assertIsNone(entities)
        self.assertEqual(report["reason"],"explicit_spline_total_control_budget_exceeded")

    def test_materialization_global_error(self):
        self.sw._fit_periodic_bspline=Mock(return_value=(dict(self.explicit),{}))
        self.sw._sample_fitted_entity=Mock(return_value=self.points)
        self.sw._symmetric_curve_error=Mock(return_value=.2)
        entities,report=self.sw._materialize_explicit_splines([self.spline],self.points,.1,{})
        self.assertIsNone(entities)
        self.assertEqual(report["reason"],"explicit_spline_global_error_exceeded")

    def test_materialization_open_success(self):
        self.sw._fit_open_bspline=Mock(return_value=(dict(self.explicit),{}))
        self.sw._sample_fitted_entity=Mock(return_value=self.points)
        self.sw._symmetric_curve_error=Mock(return_value=.01)
        entities,report=self.sw._materialize_explicit_splines([{**self.spline,"closed":False},self.line],self.points,.1,{})
        self.assertEqual(report["reason"],"accepted")
        self.assertFalse(entities[0]["closed"])
        self.assertEqual(entities[1],self.line)

    def optimizer(self, strategy, hybrid_valid, periodic_valid):
        self.sw._fit_loop_hybrid_primitives=Mock(return_value=([dict(self.line)],.01))
        self.sw._materialize_explicit_splines=Mock(return_value=([dict(self.line)],{"global_fit_error_mm":.01}) if hybrid_valid else (None,{"reason":"fit"}))
        self.sw._fit_periodic_bspline=Mock(return_value=(dict(self.explicit),{}) if periodic_valid else (None,{"reason":"fit"}))
        return self.sw._fit_loop_hybrid(self.points,.1,["line","spline"],10,{"curve_strategy":strategy})

    def test_hybrid_budget_failure(self):
        with self.assertRaisesRegex(ValueError,"Hybrid primitive"):
            self.optimizer("hybrid_primitives",False,False)

    def test_periodic_budget_failure(self):
        with self.assertRaisesRegex(ValueError,"Periodic B-spline"):
            self.optimizer("periodic_bspline",True,False)

    def test_auto_no_candidates(self):
        with self.assertRaisesRegex(ValueError,"No curve representation"):
            self.optimizer("auto",False,False)

    def test_auto_periodic_only(self):
        entities,error=self.optimizer("auto",False,True)
        self.assertEqual(entities[0]["curve_strategy"],"periodic_bspline")
        self.assertEqual(error,.01)

    def test_auto_hybrid_only(self):
        entities,error=self.optimizer("auto",True,False)
        self.assertEqual(entities[0]["curve_strategy"],"hybrid_primitives")
        self.assertEqual(error,.01)

    def test_periodic_only_success(self):
        entities,error=self.optimizer("periodic_bspline",False,True)
        self.assertEqual(entities[0]["curve_strategy"],"periodic_bspline")
        self.assertEqual(error,.01)

    def test_regularized_closed_early_acceptance(self):
        self.assertEqual(self.sw._regularized_spline([[0,0],[1,0],[0,0]],.1,closed=True),[[0.,0.],[1.,0.]])

    def test_regularized_refinement_limit(self):
        points=np.column_stack([np.arange(20.),np.sin(np.arange(20.))])
        result=self.sw._regularized_spline(points,1e-12,max_fit_points=4)
        self.assertEqual(result[0],points[0].tolist())
        self.assertEqual(result[-1],points[-1].tolist())

    def test_committed_orientation_already_correct(self):
        actual={"evaluation_points":[[0,0],[1,0]]}
        np.testing.assert_array_equal(self.sw._sample_committed_entity(actual,{"fit_points":[[0,0],[1,0]]}),[[0,0],[1,0]])

    def test_primitive_clockwise_wrap(self):
        controls,knots=self.sw._primitive_as_cubic_bspline({"type":"arc","center":[0,0],"start":[1,0],"end":[0,1],"direction":-1})
        self.assertEqual(controls[0],[1,0])
        self.assertEqual(controls[-1],[0,1])
        self.assertEqual(len(knots),len(controls)+4)

    def test_empty_external_topology(self):
        with self.assertRaisesRegex(ValueError,"No external contour"):
            self.sw._extract_topology(np.zeros((20,20),dtype=np.uint8),{"mode":"largest_external_only"},1.)

    def test_hybrid_arc_selection(self):
        import math
        arc={"center":[0,0],"start":[1,0],"end":[0,1],"direction":1,
             "max_error":.01,"mean_error":.005,"monotonic":1.,"sweep":math.pi/2}
        with patch.object(self.sw,"_resample_closed",return_value=self.points),patch.object(self.sw,"_curvature_corners",return_value=[0,2]),patch.object(self.sw,"_circle_fit",return_value=arc),patch.object(self.sw,"_line_fit",return_value=None):
            entities,error=self.sw._fit_loop_hybrid_primitives(self.points,.1,["arc"],10)
        self.assertEqual([e["type"] for e in entities],["arc","arc"])
        self.assertEqual(error,.01)

    def test_reversed_contour_winding(self):
        contour=np.array([[2,2],[2,5],[2,8],[5,8],[8,8],[8,5],[8,2],[5,2],[2,2]],dtype=float)
        with patch("skimage.measure.find_contours",return_value=[contour[::-1]]):
            loops=self.sw._extract_topology(np.zeros((12,12),dtype=np.uint8),{"mode":"largest_external_only"},1.)
        self.assertLess(self.sw._signed_area(contour[::-1, ::-1][:-1].tolist()),0.)
        self.assertGreater(self.sw._signed_area(loops[0]["points"]),0.)

    def test_stalled_spline_refinement(self):
        points=np.column_stack([np.arange(20.),np.zeros(20)])
        class StalledTree:
            def __init__(self, data):
                pass
            def query(self, data):
                return np.ones(len(data)),np.zeros(len(data),dtype=int)
        with patch("scipy.spatial.cKDTree",StalledTree):
            result=self.sw._regularized_spline(points,.01,max_fit_points=8,target_segment_length=100.)
        self.assertEqual(len(result),4)
        self.assertEqual(result[0],points[0].tolist())
        self.assertEqual(result[-1],points[-1].tolist())
