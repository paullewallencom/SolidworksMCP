import unittest
from unittest.mock import Mock, patch
import numpy as np
from solidworks_mcp.automation.vectorization import ImageSketchOperations


class VectorizationBoundaryGuards(unittest.TestCase):
    def setUp(self):
        self.sw=ImageSketchOperations()
        self.rgb=np.zeros((100,100,3),dtype=np.uint8)
        self.alpha=np.full((100,100),255,dtype=np.uint8)
        self.quad=[[0,0],[99,0],[99,99],[0,99]]

    def project(self, **options):
        return self.sw._apply_projection_policy(self.rgb,self.alpha,"silhouette",{"mode":"homography","source_quad_px":self.quad,**options})

    def test_projection_outside_each_boundary(self):
        for index,point in [(0,[-1,0]),(1,[100,0]),(0,[0,-1]),(2,[99,100])]:
            with self.subTest(point=point):
                quad=[p[:] for p in self.quad]
                quad[index]=point
                with self.assertRaisesRegex(ValueError,"inside"):
                    self.project(source_quad_px=quad)

    def test_projection_nonfinite_quad(self):
        with self.assertRaisesRegex(ValueError,"finite"):
            self.project(source_quad_px=[[0,0],[99,0],[99,float("nan")],[0,99]])

    def test_projection_nonconvex(self):
        with self.assertRaisesRegex(ValueError,"convex"):
            self.project(source_quad_px=[[0,0],[99,99],[99,0],[0,99]])

    def test_projection_small_area(self):
        with self.assertRaisesRegex(ValueError,"area"):
            self.project(source_quad_px=[[0,0],[4,0],[4,4],[0,4]])

    def test_projection_invalid_size(self):
        for size in (100,[100],[63,100],[100,63],[16385,100],[100,16385]):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.project(output_size_px=size)

    def test_projection_auto_size(self):
        rgb,alpha,report,matrix=self.project()
        self.assertEqual(rgb.shape,(99,99,3))
        self.assertEqual(alpha.shape,(99,99))
        self.assertTrue(report["orthographic_confirmed"])

    def test_projection_transparent_alpha(self):
        self.alpha[0,0]=0
        _,alpha,_,_=self.project(output_size_px=[100,100])
        self.assertEqual(alpha[0,0],0)

    def test_projection_ill_conditioned(self):
        with patch("cv2.getPerspectiveTransform",return_value=np.diag([1.,1.,1e-12])):
            with self.assertRaisesRegex(ValueError,"ill-conditioned"):
                self.project()

    def test_projection_nonfinite_transform(self):
        with patch("cv2.getPerspectiveTransform",return_value=np.diag([1.,1.,float("inf")])):
            with patch("numpy.linalg.cond",return_value=float("inf")):
                with self.assertRaisesRegex(ValueError,"ill-conditioned"):
                    self.project()

    def test_trace_invalid_confidence(self):
        for cap in (-.1,1.1,float("nan")):
            with self.subTest(cap=cap),self.assertRaisesRegex(ValueError,"confidence_cap"):
                self.sw._apply_projection_policy(self.rgb,self.alpha,"trace_as_is",{"confidence_cap":cap})

    def test_calibration_invalid_distance(self):
        loops=[{"points":[[0,0],[10,10]]}]
        for value in (0,-1,float("inf")):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.sw._calibration_scale(loops,{"mode":"bbox_width","value":value})

    def test_calibration_coincident_points(self):
        with self.assertRaisesRegex(ValueError,"positive"):
            self.sw._calibration_scale([{"points":[[0,0],[1,1]]}],{"mode":"two_points","pixel_points":[[0,0],[0,0]],"distance":10})

    def test_anchor_without_outer_loop(self):
        loops=[{"role":"hole","points":[[2,4],[6,8]]}]
        self.assertEqual(self.sw._image_anchor(loops,{},(100,100)),[4,8])

    def test_anchor_unknown(self):
        with self.assertRaisesRegex(ValueError,"Unknown"):
            self.sw._image_anchor([{"role":"outer","points":[[0,0],[1,1]]}],{"image_anchor":"unknown"},(100,100))

    def test_invalid_contour_records(self):
        for points in ([1,2],[[0,0,0],[1,1,1]],[[0,0]],[[0,0],[float("nan"),1]]):
            with self.subTest(points=points):
                self.assertEqual(self.sw._order_sampled_contour([{"entity_id":"a","points":points}],.1),([],[],False))

    def test_invalid_contour_tolerance(self):
        for tol in (-1,float("inf"),float("nan")):
            with self.subTest(tol=tol),self.assertRaises(ValueError):
                self.sw._order_sampled_contour([],tol)

    def test_contour_reverse_and_disconnect(self):
        records=[{"entity_id":"a","points":[[0,0],[1,0]]},{"entity_id":"b","points":[[2,0],[1,0]]},{"entity_id":"c","points":[[10,0],[11,0]]}]
        points,owners,connected=self.sw._order_sampled_contour(records,.01)
        self.assertEqual(points,[[0,0],[1,0],[2,0]])
        self.assertEqual(owners,["a","a","b"])
        self.assertFalse(connected)

    def test_committed_reversed_tessellation(self):
        actual={"evaluation_points":[[2,0],[1,0]],"commit_conversion":"batched_composite_nurbs","curve_evaluation":{"orientation_reversed":True}}
        np.testing.assert_array_equal(self.sw._sample_committed_entity(actual,{}),[[1,0],[2,0]])

    def test_committed_source_orientation(self):
        actual={"tessellation_points":[[2,0],[1,0]]}
        np.testing.assert_array_equal(self.sw._sample_committed_entity(actual,{"fit_points":[[1,0],[2,0]]}),[[1,0],[2,0]])

    def test_committed_invalid_arc(self):
        self.assertEqual(self.sw._sample_committed_entity({"center":[0,0],"start":[1,0]},{"type":"arc"}).shape,(0,2))

    def test_committed_invalid_circle(self):
        for actual in ({"center":[0],"radius":1},{"center":[0,0],"radius":0}):
            self.assertEqual(self.sw._sample_committed_entity(actual,{"type":"circle"}).shape,(0,2))

    def test_committed_clockwise_arc(self):
        points=self.sw._sample_committed_entity({"center":[0,0],"start":[1,0],"end":[0,-1]},{"type":"arc","direction":-1})
        self.assertTrue(np.all(points[:,1]<=1e-10))
        np.testing.assert_allclose(points[-1],[0,-1],atol=1e-10)

    def test_fitted_invalid_bspline_knots(self):
        controls=[[0,0],[1,1],[2,0],[3,0]]
        np.testing.assert_array_equal(self.sw._sample_fitted_entity({"type":"b_spline","control_points":controls,"knots":[0,1]}),controls)

    def test_fitted_zero_period(self):
        controls=[[0,0],[1,1],[2,0],[3,0]]
        np.testing.assert_array_equal(self.sw._sample_fitted_entity({"type":"b_spline","control_points":controls,"knots":[0]*5,"periodic":True}),controls)

    def test_fitted_spline_failure(self):
        points=[[0,0],[1,1],[2,0],[3,0]]
        with patch("scipy.interpolate.splprep",side_effect=ValueError("fit")):
            np.testing.assert_array_equal(self.sw._sample_fitted_entity({"type":"spline","fit_points":points}),points)

    def test_committed_missing_ids(self):
        with self.assertRaisesRegex(ValueError,"missing entity IDs"):
            self.sw._rasterize_committed_geometry({"entities":[]},[{"entities":[{"id":"a","type":"line"}]}],np.eye(3),(20,20),True)

    def test_committed_deadline(self):
        with self.assertRaises(TimeoutError):
            self.sw._rasterize_committed_geometry({"entities":[{"id":"a","type":"line"}]},[{"entities":[{"id":"a","type":"line"}]}],np.eye(3),(20,20),True,deadline_monotonic=0)

    def test_committed_metadata_mismatch(self):
        actual={"id":"a","type":"spline","construction":True,"evaluation_points":[[1,1],[5,5]]}
        source={"id":"a","type":"line"}
        mask,report=self.sw._rasterize_committed_geometry({"entities":[actual]},[{"entities":[source]}],np.eye(3),(20,20),True)
        self.assertEqual({m["field"] for m in report["metadata_mismatches"]},{"type","construction"})
        self.assertGreater(mask.sum(),0)

    def test_committed_empty_samples(self):
        actual={"id":"a","type":"arc","center":[0,0],"radius":0}
        mask,report=self.sw._rasterize_committed_geometry({"entities":[actual]},[{"entities":[{"id":"a","type":"circle"}]}],np.eye(3),(20,20),False)
        self.assertEqual(report["sampled_entities"],0)
        self.assertEqual(mask.sum(),0)
