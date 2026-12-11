import unittest
from unittest.mock import patch
import numpy as np
from test_v6 import FakeAutomation
from solidworks_mcp.automation.vectorization import ImageSketchOperations as Ops


class OpenCurveTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        self.points=np.array([[0.,0.],[1.,2.],[3.,1.],[4.,4.]])

    def fit(self,points=None,prefer=None):
        return self.sw._fit_open_path_hybrid(self.points if points is None else points,.05,prefer or ["line","arc","spline"],64,64)

    def test_resample_endpoints(self):
        p=Ops._resample_open([[0,0],[3,4]],1)
        self.assertEqual(len(p),6)
        np.testing.assert_allclose(p[[0,-1]],[[0,0],[3,4]])
        np.testing.assert_allclose(np.linalg.norm(np.diff(p,axis=0),axis=1),1)

    def test_duplicate_points(self):
        np.testing.assert_allclose(Ops._resample_open([[0,0],[0,0],[2,0],[2,0]],1),[[0,0],[1,0],[2,0]])

    def test_degenerate_path(self):
        with self.assertRaisesRegex(ValueError,"distinct points"):
            self.fit([[1,2],[1,2]])

    def test_single_point(self):
        with self.assertRaises(ValueError):
            self.fit([[1,2]])

    def test_invalid_step(self):
        for step in (0,-1,float("nan"),float("inf")):
            with self.assertRaises(ValueError):
                Ops._resample_open(self.points,step)

    def test_invalid_coordinates(self):
        with self.assertRaises(ValueError):
            Ops._resample_open([[0,0],[float("nan"),1]],1)

    def test_straight_line(self):
        entities,error=self.fit([[0,0],[5,0],[10,0]])
        self.assertEqual(entities[0]["type"],"line")
        self.assertLess(error,1e-8)

    def test_arc(self):
        angles=np.linspace(0,np.pi/2,101)
        entities,error=self.fit(np.column_stack([10*np.cos(angles),10*np.sin(angles)]),["arc"])
        self.assertEqual(entities[0]["type"],"arc")
        self.assertLessEqual(error,.05)

    def test_spline_excluded(self):
        with patch.object(self.sw,"_line_fit",return_value=None),patch.object(self.sw,"_circle_fit",return_value=None):
            with self.assertRaisesRegex(ValueError,"excludes spline"):
                self.fit(prefer=["line","arc"])

    def test_bspline_selected(self):
        entity={"type":"b_spline","fit_error_mm":.01}
        with patch.object(self.sw,"_fit_open_bspline",return_value=(entity,{"accepted":True})):
            entities,error=self.fit(prefer=["spline"])
        self.assertEqual(entities[0]["type"],"b_spline")
        self.assertEqual(error,.01)

    def fallback(self,error,bspline=None):
        with patch.object(self.sw,"_fit_open_bspline",return_value=(bspline,{})),patch.object(self.sw,"_regularized_spline",return_value=self.points.tolist()),patch.object(self.sw,"_sample_fitted_entity",return_value=self.points),patch.object(self.sw,"_symmetric_curve_error",return_value=error):
            return self.fit(prefer=["spline"])

    def test_fallback(self):
        entities,error=self.fallback(.02)
        self.assertEqual(entities[0]["type"],"spline")
        self.assertFalse(entities[0]["closed"])
        self.assertEqual(error,.02)

    def test_bspline_over_tolerance(self):
        entities,error=self.fallback(.02,{"type":"b_spline","fit_error_mm":.1})
        self.assertEqual(entities[0]["type"],"spline")

    def test_fallback_rejected(self):
        for error in (.1,float("nan"),float("inf")):
            with self.subTest(error=error),self.assertRaisesRegex(ValueError,"fit_error_mm"):
                self.fallback(error)

    def test_raster_open_line(self):
        path={"role":"outer","closed":False,"entities":[{"type":"line","start":[4,8],"end":[20,8]}]}
        raster,paths=self.sw._rasterize_fitted_paths([path],np.eye(3),(32,32))
        self.assertEqual(raster.shape,(32,32))
        self.assertGreater(raster[8,12],0)
        self.assertEqual(raster[20,12],0)
        self.assertEqual(len(paths),1)

    def test_raster_empty(self):
        raster,paths=self.sw._rasterize_fitted_paths([{"role":"outer","entities":[]}],np.eye(3),(32,32))
        self.assertFalse(raster.any())
        self.assertEqual(paths,[])

    def test_raster_closed(self):
        path={"role":"outer","closed":True,"entities":[{"type":"line","start":[5,5],"end":[20,5]},{"type":"line","start":[20,5],"end":[20,20]}]}
        raster,paths=self.sw._rasterize_fitted_paths([path],np.eye(3),(32,32))
        self.assertTrue(paths[0]["closed"])
        self.assertGreater(raster[12,12],0)

    def test_raster_single_sample(self):
        with patch.object(self.sw,"_sample_fitted_entity",return_value=np.array([[5.,5.]])):
            raster,paths=self.sw._rasterize_fitted_paths([{"role":"outer","entities":[{}]}],np.eye(3),(32,32))
        self.assertFalse(raster.any())
        self.assertEqual(paths,[])
