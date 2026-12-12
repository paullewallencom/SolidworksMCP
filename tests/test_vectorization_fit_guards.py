import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import numpy as np
from solidworks_mcp.automation.vectorization import ImageSketchOperations


class VectorizationFitGuards(unittest.TestCase):
    def setUp(self):
        self.sw = ImageSketchOperations()
        self.mask = np.zeros((40,40), dtype=np.uint8)
        self.open_points = np.column_stack([np.arange(8.), np.arange(8.)**2])
        angles = np.linspace(0,2*np.pi,12,endpoint=False)
        self.closed_points = np.column_stack([np.cos(angles),np.sin(angles)])

    def test_missing_dependency(self):
        self.sw._error = Mock(return_value={"success":False})
        with patch("importlib.util.find_spec",return_value=None):
            self.assertFalse(self.sw._image_dependencies()["success"])
        self.assertEqual(self.sw._error.call_args.args[0],"CAPABILITY_UNAVAILABLE")

    def test_mask_small_component_removed(self):
        self.mask[5:15,5:15]=255
        self.mask[30,30]=255
        result=self.sw._clean_mask(self.mask,10,1)
        self.assertEqual(result[30,30],0)
        self.assertEqual(result[10,10],255)

    def test_empty_mask_score(self):
        score,report=self.sw._score_mask(self.mask,True,10)
        self.assertEqual(report["reason"],"no contour")
        self.assertLess(score,0)

    def test_invalid_topology_level(self):
        for level in (0,1,float("nan")):
            with self.subTest(level=level),self.assertRaises(ValueError):
                self.sw._extract_topology(self.mask,{},1,level)

    def test_topology_short_contour(self):
        with patch("skimage.measure.find_contours",return_value=[np.array([[0,0],[1,1]])]):
            with self.assertRaisesRegex(ValueError,"No external"):
                self.sw._extract_topology(self.mask,{},1)

    def test_topology_open_contour(self):
        contour=np.column_stack([np.arange(10),np.arange(10)])
        with patch("skimage.measure.find_contours",return_value=[contour]):
            with self.assertRaisesRegex(ValueError,"No external"):
                self.sw._extract_topology(self.mask,{},1)

    def test_topology_invalid_polygon(self):
        contour=np.array([[0,0],[1,1],[2,2],[3,3],[4,4],[3,3],[2,2],[1,1],[0,0]])
        with patch("skimage.measure.find_contours",return_value=[contour]):
            with self.assertRaisesRegex(ValueError,"No external"):
                self.sw._extract_topology(self.mask,{},1)

    def test_topology_below_minimum_area(self):
        self.mask[10:14,10:14]=255
        with self.assertRaisesRegex(ValueError,"No external"):
            self.sw._extract_topology(self.mask,{},10)

    def test_topology_empty_all_mode(self):
        with self.assertRaisesRegex(ValueError,"no valid contours"):
            self.sw._extract_topology(self.mask,{"mode":"all"},1)

    def test_topology_largest_without_holes(self):
        self.mask[3:30,3:30]=255
        self.mask[10:20,10:20]=0
        self.mask[33:37,33:37]=255
        loops=self.sw._extract_topology(self.mask,{"mode":"largest_external_only"},1)
        self.assertEqual(len(loops),1)
        self.assertEqual(loops[0]["role"],"outer")

    def test_line_degenerate(self):
        self.assertIsNone(self.sw._line_fit([[0,0],[1,1],[0,0]]))

    def test_circle_too_few_points(self):
        self.assertIsNone(self.sw._circle_fit([[0,0],[1,1]]))

    def test_circle_nonpositive_radius(self):
        with patch("scipy.optimize.least_squares",return_value=NS(x=[0,0,0])):
            self.assertIsNone(self.sw._circle_fit(self.closed_points))

    def test_circle_nonfinite_radius(self):
        with patch("scipy.optimize.least_squares",return_value=NS(x=[0,0,float("nan")])):
            self.assertIsNone(self.sw._circle_fit(self.closed_points))

    def test_circle_optimizer_failure(self):
        with patch("scipy.optimize.least_squares",side_effect=RuntimeError("fit")):
            self.assertIsNone(self.sw._circle_fit(self.closed_points))

    def test_curvature_short_path(self):
        self.assertEqual(self.sw._curvature_corners([[0,0],[1,0],[1,1]],.1),[0])

    def test_regularized_spline_failure(self):
        with patch("scipy.interpolate.splprep",side_effect=ValueError("fit")):
            result=self.sw._regularized_spline(self.closed_points,.1,closed=True,max_fit_points=4)
        self.assertEqual(result[0],result[-1])

    def test_periodic_short_path(self):
        entity,report=self.sw._fit_periodic_bspline(self.closed_points[:5],.1,20)
        self.assertIsNone(entity)
        self.assertEqual(report["reason"],"fewer_than_8_source_points")

    def test_periodic_degenerate(self):
        entity,report=self.sw._fit_periodic_bspline(np.zeros((10,2)),.1,20)
        self.assertIsNone(entity)
        self.assertEqual(report["reason"],"degenerate_closed_contour")

    def test_periodic_invalid_seam(self):
        tck=([0]*12,[np.arange(8.),np.arange(8.)],3)
        with patch("scipy.interpolate.splprep",return_value=(tck,None)):
            entity,report=self.sw._fit_periodic_bspline(self.closed_points,.1,20)
        self.assertIsNone(entity)
        self.assertEqual(report["evaluated_candidates"],28)

    def test_periodic_invalid_knots(self):
        controls=np.vstack([self.closed_points[:4],self.closed_points[:3]])
        tck=([0]*9,[controls[:,0],controls[:,1]],3)
        with patch("scipy.interpolate.splprep",return_value=(tck,None)):
            entity,report=self.sw._fit_periodic_bspline(self.closed_points,.1,20)
        self.assertIsNone(entity)
        self.assertEqual(report["evaluated_candidates"],28)

    def test_periodic_complexity_rejection(self):
        self.sw._symmetric_curve_error=Mock(return_value=0.)
        entity,report=self.sw._fit_periodic_bspline(self.closed_points,.1,1)
        self.assertIsNone(entity)
        self.assertIsNotNone(report["best_geometric_pass"])

    def test_open_short_path(self):
        entity,report=self.sw._fit_open_bspline(self.open_points[:3],.1,20)
        self.assertIsNone(entity)
        self.assertEqual(report["reason"],"fewer_than_4_source_points")

    def test_open_degenerate(self):
        entity,report=self.sw._fit_open_bspline(np.zeros((8,2)),.1,20)
        self.assertIsNone(entity)
        self.assertEqual(report["reason"],"degenerate_open_path")

    def test_open_invalid_knots(self):
        tck=([0]*3,[np.arange(4.),np.arange(4.)],3)
        with patch("scipy.interpolate.splprep",return_value=(tck,None)):
            entity,report=self.sw._fit_open_bspline(self.open_points,.1,20)
        self.assertIsNone(entity)
        self.assertEqual(report["evaluated_candidates"],28)

    def test_open_complexity_rejection(self):
        self.sw._symmetric_curve_error=Mock(return_value=0.)
        entity,report=self.sw._fit_open_bspline(self.open_points,.1,1)
        self.assertIsNone(entity)
        self.assertEqual(report["reason"],"accuracy_and_complexity_could_not_both_pass")

    def test_explicit_anchor_modes(self):
        loops=[{"role":"outer","points":[[0,0],[4,8],[2,4]]}]
        for placement,expected in [
            ({"image_anchor":[1,2]},[1,2]),
            ({"image_anchor":"silhouette_bbox_center"},[2,4]),
            ({"image_anchor":"image_center"},[30,20]),
            ({"image_anchor":"centroid"},[2,4]),
            ({"image_anchor":"pixel_point","pixel_point":[3,5]},[3,5])]:
            with self.subTest(placement=placement):
                self.assertEqual(self.sw._image_anchor(loops,placement,(40,60)),expected)

    def test_fitted_clockwise_arc(self):
        points=self.sw._sample_fitted_entity({"type":"arc","center":[0,0],"start":[1,0],"end":[0,-1],"direction":-1})
        np.testing.assert_allclose(points[-1],[0,-1],atol=1e-10)
        self.assertTrue(np.all(points[:,1]<=1e-10))

    def test_fitted_bspline_exception(self):
        controls=[[0,0],[1,1],[2,1],[3,0]]
        with patch("scipy.interpolate.splev",side_effect=ValueError("evaluation")):
            points=self.sw._sample_fitted_entity({"type":"b_spline","control_points":controls,"knots":[0]*4+[1]*4})
        np.testing.assert_array_equal(points,controls)
