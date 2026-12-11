import math
import struct
import unittest
from types import SimpleNamespace as NS
from test_v6 import FakeSolidAutomation


class ParametricNurbsTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.curve={"degree":2,"control_points":[[0,0],[1,2],[2,0]],
                    "knots":[0,0,0,1,1,1]}

    @staticmethod
    def packed(a,b):
        return struct.unpack("<d",struct.pack("<ii",a,b))[0]

    def payload(self,dimension=3,order=3,count=3,periodic=0,controls=None,knots=None):
        if controls is None:
            controls=[0,0,0,.001,.002,0,.002,0,0]
        if knots is None:
            knots=[0,0,0,1,1,1]
        return [self.packed(dimension,order),self.packed(count,periodic)]+controls+knots+[0,0,0]

    def test_com_array_variants(self):
        for raw,expected in [(None,[]),((False,[1]),[]),((True,[1,2]),[1,2]),
                             ((True,None),[]),([1,2],[1,2]),(7,[7]),(iter([3]),[3])]:
            self.assertEqual(self.sw._com_out_array(raw),expected)

    def test_packed_signed(self):
        self.assertEqual(self.sw._unpack_packed_double(self.packed(-3,7)),(-3,7))

    def test_polynomial_endpoints(self):
        points=self.sw._sample_nurbs(self.curve,.1)
        self.assertEqual(points[0],[0,0])
        self.assertEqual(points[-1],[2,0])
        self.assertGreater(max(p[1] for p in points),.99)

    def test_rational_curve(self):
        curve={**self.curve,"weights":[1,2,1]}
        points=self.sw._sample_nurbs(curve,.1)
        self.assertGreater(max(p[1] for p in points),1.3)

    def test_length_sampling(self):
        self.assertEqual(len(self.sw._sample_nurbs({**self.curve,"curve_length":10},.1)),101)

    def test_invalid_sample_inputs(self):
        for changes in ({"degree":0},{"knots":[0,1]},{"weights":[1]},
                        {"weights":[1,0,1]},{"weights":[1,float("nan"),1]},
                        {"knots":[0,0,.5,.4,1,1]},
                        {"control_points":[[0,0],[1,float("inf")],[2,0]]},
                        {"parameter_range":[1,0]}):
            with self.subTest(changes=changes):
                self.assertEqual(self.sw._sample_nurbs({**self.curve,**changes},.1),[])

    def test_parse_polynomial(self):
        result=self.sw._parse_bulk_spline_params(self.payload(),"mm")
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["control_points"],self.curve["control_points"])
        self.assertEqual(result[0]["knots"],self.curve["knots"])
        self.assertEqual(result[0]["weights"],[])

    def test_parse_rational(self):
        controls=[0,0,0,1,.002,.004,0,2,.002,0,0,1]
        result=self.sw._parse_bulk_spline_params(self.payload(dimension=4,controls=controls),"mm")[0]
        self.assertEqual(result["weights"],[1,2,1])
        self.assertEqual(result["control_points"],self.curve["control_points"])

    def test_parse_multiple(self):
        self.assertEqual(len(self.sw._parse_bulk_spline_params(self.payload()*2,"mm")),2)

    def test_parse_empty(self):
        self.assertEqual(self.sw._parse_bulk_spline_params(None,"mm"),[])

    def test_parse_truncated_header(self):
        with self.assertRaisesRegex(RuntimeError,"truncated header"):
            self.sw._parse_bulk_spline_params([0.0],"mm")

    def test_parse_invalid_dimension(self):
        with self.assertRaisesRegex(RuntimeError,"invalid dimension"):
            self.sw._parse_bulk_spline_params(self.payload(dimension=2),"mm")

    def test_parse_invalid_sizes(self):
        for args in ({"order":1},{"order":17},{"count":2}):
            with self.assertRaisesRegex(RuntimeError,"invalid spline sizes"):
                self.sw._parse_bulk_spline_params(self.payload(**args),"mm")

    def test_parse_invalid_periodic_flag(self):
        with self.assertRaisesRegex(RuntimeError,"periodic flag"):
            self.sw._parse_bulk_spline_params(self.payload(periodic=2),"mm")

    def test_parse_periodic_rejected(self):
        with self.assertRaisesRegex(RuntimeError,"periodic spline"):
            self.sw._parse_bulk_spline_params(self.payload(periodic=1,knots=[0,1,2,3]),"mm")

    def test_parse_truncated_data(self):
        with self.assertRaisesRegex(RuntimeError,"truncated spline"):
            self.sw._parse_bulk_spline_params(self.payload()[:-1],"mm")

    def test_parse_invalid_weights(self):
        controls=[0,0,0,1,.002,.004,0,0,.002,0,0,1]
        with self.assertRaisesRegex(RuntimeError,"invalid rational weights"):
            self.sw._parse_bulk_spline_params(self.payload(dimension=4,controls=controls),"mm")

    def test_parse_invalid_knots(self):
        for knots in ([0,0,0,0,0,0],[0,0,.5,.4,1,1],[0,0,0,1,1,float("nan")]):
            with self.assertRaisesRegex(RuntimeError,"invalid knot"):
                self.sw._parse_bulk_spline_params(self.payload(knots=knots),"mm")

    def test_adaptive_refinement(self):
        coarse,cd=self.sw._adaptive_nurbs_points(self.curve,.1)
        fine,fd=self.sw._adaptive_nurbs_points(self.curve,.001)
        self.assertGreater(len(fine),len(coarse))
        self.assertLessEqual(fd["accepted_max_chord_error_mm"],.001)
        self.assertEqual(fine[0],[0,0])
        self.assertEqual(fine[-1],[2,0])

    def test_adaptive_rational(self):
        points,d=self.sw._adaptive_nurbs_points({**self.curve,"weights":[1,2,1]},.01)
        self.assertGreater(max(p[1] for p in points),1.3)

    def test_adaptive_invalid_inputs(self):
        for changes in ({"degree":0},{"weights":[1]},{"weights":[1,-1,1]},
                        {"knots":[0,0,.5,.4,1,1]},
                        {"parameter_range":[-1,1]},{"parameter_range":[1,0]}):
            with self.subTest(changes=changes),self.assertRaises(RuntimeError):
                self.sw._adaptive_nurbs_points({**self.curve,**changes},.01)

    def test_adaptive_invalid_tolerance(self):
        for tolerance in (0,-1,float("nan"),float("inf")):
            with self.assertRaisesRegex(RuntimeError,"Chord tolerance"):
                self.sw._adaptive_nurbs_points(self.curve,tolerance)

    def test_adaptive_budget(self):
        with self.assertRaisesRegex(RuntimeError,"point budget"):
            self.sw._adaptive_nurbs_points(self.curve,1e-6,max_evaluations=64)

    def test_bulk_records(self):
        sketch=NS(GetSplineParams3=lambda flag:self.payload(),GetSplineCount=1)
        result=self.sw._bulk_spline_records(sketch,"mm",.01)
        self.assertEqual(len(result),1)
        self.assertFalse(result[0]["nurbs"]["closed"])
        self.assertEqual(result[0]["curve_evaluation"]["bulk_spline_count"],1)

    def test_bulk_count_mismatch(self):
        sketch=NS(GetSplineParams3=lambda flag:self.payload(),GetSplineCount=2)
        with self.assertRaisesRegex(RuntimeError,"count does not match"):
            self.sw._bulk_spline_records(sketch,"mm",.01)

    def test_bulk_deadline(self):
        with self.assertRaises(TimeoutError):
            self.sw._bulk_spline_records(NS(),"mm",.01,deadline_monotonic=0)

    def record(self,a,b):
        return {"evaluation_points":[a,b],"curve_evaluation":{}}

    def test_match_forward(self):
        records=[self.record([5,0],[6,0]),self.record([0,0],[2,0])]
        result=self.sw._take_matching_bulk_spline(records,[0,0],[2,0],.01)
        self.assertFalse(result["curve_evaluation"]["orientation_reversed"])
        self.assertEqual(len(records),1)

    def test_match_reverse(self):
        records=[self.record([2,0],[0,0])]
        result=self.sw._take_matching_bulk_spline(records,[0,0],[2,0],.01)
        self.assertTrue(result["curve_evaluation"]["orientation_reversed"])
        self.assertEqual(result["evaluation_points"],[[0,0],[2,0]])

    def test_match_errors(self):
        with self.assertRaisesRegex(RuntimeError,"too few"):
            self.sw._take_matching_bulk_spline([], [0,0],[2,0],.01)
        records=[self.record([5,0],[6,0])]
        with self.assertRaisesRegex(RuntimeError,"unavailable"):
            self.sw._take_matching_bulk_spline(records,None,[2,0],.01)
        with self.assertRaisesRegex(RuntimeError,"do not match"):
            self.sw._take_matching_bulk_spline(records,[0,0],[2,0],.01)
        self.assertEqual(len(records),1)
