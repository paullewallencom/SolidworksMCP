import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeSolidAutomation
from solidworks_mcp.automation import parametric as p


class ComplexExportTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()

    def point(self,x,y):
        return NS(X=x,Y=y,Z=0)

    def segment(self,kind=3,**kwargs):
        return NS(**{"GetType":kind,"GetStartPoint2":self.point(0,0),
                     "GetEndPoint2":self.point(.002,0),**kwargs})

    def export(self,segment,include=None,unit="mm"):
        with patch.object(self.sw,"_persist",return_value="pid"),patch.object(p,"typed",side_effect=lambda obj,kind:obj):
            return self.sw._export_segment(self.sw.doc,segment,"S1",unit,include)

    def curve(self,**kwargs):
        return NS(**{"GetEndParams":(True,0.,1.,False,False),
                     "Evaluate2":lambda t,d:[.002*t,.004*t*(1-t),0],**kwargs})

    def test_ellipse(self):
        item=self.export(self.segment(2,GetCenterPoint2=self.point(0,0),
                     GetMajorPoint2=self.point(0,.003),GetMinorPoint2=self.point(.001,0)))
        self.assertAlmostEqual(item["major_radius"],3)
        self.assertAlmostEqual(item["minor_radius"],1)
        self.assertAlmostEqual(item["rotation_deg"],90)

    def test_arc_direction_fallback(self):
        item=self.export(self.segment(1,GetCenterPoint2=self.point(.001,0),GetRadius=.001,IsClockwise=True))
        self.assertTrue(item["clockwise"])
        self.assertEqual(item["radius"],1)

    def test_arc_direction_explicit(self):
        item=self.export(self.segment(1,GetRotationDir=-1))
        self.assertTrue(item["clockwise"])
        self.assertEqual(item["rotation_direction"],-1)

    def test_fit_points_objects(self):
        item=self.export(self.segment(GetSplinePoints=[self.point(0,0),self.point(.002,0)]))
        self.assertEqual(item["fit_points"],[[0,0],[2,0]])

    def test_fit_points_flat(self):
        item=self.export(self.segment(GetInterpolationPoints=[0,0,0,.002,0,0]))
        self.assertEqual(item["fit_points"],[[0,0],[2,0]])

    def test_fit_points_disabled(self):
        item=self.export(self.segment(GetSplinePoints=[0,0,0,.002,0,0]),{"spline_fit_points":False})
        self.assertNotIn("fit_points",item)

    def test_adaptive_export(self):
        item=self.export(self.segment(GetCurve=self.curve()),{"spline_export_mode":"adaptive_evaluate"})
        self.assertGreater(len(item["evaluation_points"]),2)
        self.assertIn("curve_evaluation",item)

    def test_adaptive_export_failure(self):
        item=self.export(self.segment(GetCurve=self.curve(GetEndParams=None)),{"spline_export_mode":"adaptive_evaluate"})
        self.assertIn("curve_evaluation_error",item)

    def test_adaptive_export_timeout(self):
        with self.assertRaises(TimeoutError):
            self.export(self.segment(GetCurve=self.curve()),{"spline_export_mode":"adaptive_evaluate","deadline_monotonic":0})

    def test_tessellation(self):
        tess=Mock(return_value=[0,0,0,.002,0,0])
        item=self.export(self.segment(GetCurve=NS(GetTessPts=tess)),{"spline_export_mode":"tessellation","spline_chord_tolerance_mm":.1},"in")
        self.assertAlmostEqual(tess.call_args.args[0],.0001)
        self.assertAlmostEqual(item["tessellation_points"][-1][0],.002/.0254)

    def test_tessellation_failure(self):
        item=self.export(self.segment(GetCurve=NS(GetTessPts=lambda *a:[0,0,0])),{"spline_export_mode":"tessellation"})
        self.assertIn("tessellation_error",item)

    def test_nurbs_export(self):
        b=NS(Dimension=3,Order=2,ControlPointsCount=2,Periodic=False,
             GetControlPoints=[0,0,0,.002,0,0],GetKnotPoints=[0,0,1,1])
        curve=self.curve(GetBCurveParams5=lambda *a:b,GetLength3=lambda *a:.002)
        item=self.export(self.segment(GetCurve=curve))
        self.assertEqual(item["nurbs"]["degree"],1)
        self.assertEqual(item["nurbs"]["control_points"],[[0,0],[2,0]])
        self.assertEqual(item["nurbs"]["curve_length"],2)

    def test_nurbs_missing_curve_parameters(self):
        item=self.export(self.segment(GetCurve=NS()))
        self.assertNotIn("nurbs",item)

    def test_deterministic_source(self):
        source={"type":"b_spline","order":2,"knots":[0,0,1,1],
                "control_points":[[0,0],[2,0]],"commit_conversion":"test","original_type":"line"}
        item=self.export(self.segment(),{"spline_export_mode":"deterministic_source_nurbs","source_entity":source})
        self.assertEqual(item["commit_conversion"],"test")
        self.assertEqual(item["evaluation_points"][-1],[2,0])

    def test_deterministic_invalid_source(self):
        for source in ({},{"type":"b_spline","periodic":True},{"type":"b_spline","order":2,"control_points":[[0,0],[2,0]],"knots":[]}):
            with self.assertRaises(RuntimeError):
                self.export(self.segment(),{"spline_export_mode":"deterministic_source_nurbs","source_entity":source})

    def test_adaptive_units(self):
        mm,md=self.sw._adaptive_curve_points(self.curve(),"mm",.001)
        inch,ind=self.sw._adaptive_curve_points(self.curve(),"in",.001)
        self.assertEqual(len(mm),len(inch))
        self.assertAlmostEqual(md["accepted_max_chord_error_mm"],ind["accepted_max_chord_error_mm"])
        self.assertAlmostEqual(inch[-1][0]*25.4,mm[-1][0])

    def test_adaptive_invalid_range(self):
        for params in (None,(True,0,0,False,False),(True,0,float("inf"),False,False)):
            with self.assertRaises(RuntimeError):
                self.sw._adaptive_curve_points(self.curve(GetEndParams=params),"mm",.01)

    def test_adaptive_invalid_tolerance(self):
        for tol in (0,-1,float("nan"),float("inf")):
            with self.assertRaisesRegex(RuntimeError,"Chord tolerance"):
                self.sw._adaptive_curve_points(self.curve(),"mm",tol)

    def test_adaptive_missing_point(self):
        with self.assertRaisesRegex(RuntimeError,"no point"):
            self.sw._adaptive_curve_points(self.curve(Evaluate2=lambda *a:[]),"mm",.01)

    def test_adaptive_budget(self):
        with self.assertRaisesRegex(RuntimeError,"point budget"):
            self.sw._adaptive_curve_points(self.curve(),"mm",1e-8,max_evaluations=32)

    def test_adaptive_reverse_range(self):
        points,d=self.sw._adaptive_curve_points(self.curve(GetEndParams=(True,1,0,False,False)),"mm",.01)
        self.assertEqual(points[0],[2,0])
        self.assertEqual(points[-1],[0,0])

    def test_adaptive_degenerate_chord(self):
        points,d=self.sw._adaptive_curve_points(self.curve(Evaluate2=lambda *a:[0,0,0]),"mm",.01)
        self.assertEqual(points[0],points[-1])
        self.assertEqual(d["accepted_max_chord_error_mm"],0)
