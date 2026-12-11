import math
import unittest
from unittest.mock import patch
from types import SimpleNamespace as NS
from test_v6 import FakeAutomation, FakeSegment


class ParametricExportBoundsTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        self.doc=self.sw.doc

    def export(self,entities):
        self.doc.sketch.segments=[FakeSegment((0,0),(.001,0)) for _ in entities]
        items=[{"id":str(i),"construction":False,**e} for i,e in enumerate(entities)]
        with patch.object(self.sw,"_export_segment",side_effect=items):
            result=self.sw.export_sketch_geometry(self.doc.feature.Name,unit="mm",output={"mode":"inline"})
        self.assertTrue(result["success"],result)
        return result["data"]["geometry"]

    def test_circle_bounds(self):
        g=self.export([{"type":"arc","center":[2,3],"radius":4}])
        self.assertEqual(g["sketch"]["bbox"],{"min":[-2,-1],"max":[6,7]})

    def test_quarter_arc_bounds(self):
        g=self.export([{"type":"arc","center":[0,0],"radius":2,"start":[2,0],"end":[0,2]}])
        self.assertEqual(g["sketch"]["bbox"],{"min":[0,0],"max":[2,2]})

    def test_clockwise_arc_bounds(self):
        g=self.export([{"type":"arc","center":[0,0],"radius":2,"start":[2,0],"end":[0,2],"clockwise":True}])
        self.assertEqual(g["sketch"]["bbox"],{"min":[-2,-2],"max":[2,2]})

    def test_rotated_ellipse_bounds(self):
        g=self.export([{"type":"ellipse","center":[1,2],"major_point":[4,6],"minor_point":[-1,3]}])
        b=g["sketch"]["bbox"]
        self.assertAlmostEqual(b["max"][0],1+math.sqrt(13),places=5)
        self.assertAlmostEqual(b["min"][1],2-math.sqrt(17),places=5)

    def test_nurbs_bounds(self):
        g=self.export([{"type":"spline","nurbs":{"degree":1,"order":2,"control_points":[[0,0],[3,4]],"knots":[0,0,1,1],"curve_length":5}}])
        self.assertEqual(g["sketch"]["bbox"],{"min":[0,0],"max":[3,4]})

    def test_empty_bounds(self):
        self.assertIsNone(self.export([])["sketch"]["bbox"])

    def test_missing_dimension_value(self):
        display=NS(GetDimension2=lambda i:NS(FullName="D1",DrivenState=1))
        self.doc.feature.GetFirstDisplayDimension=lambda:display
        self.doc.feature.GetNextDisplayDimension=lambda previous:None
        d=self.export([])["dimensions"][0]
        self.assertIsNone(d["value"])
        self.assertIsNone(d["system_value_m"])

    def test_missing_dimension_object(self):
        self.doc.feature.GetFirstDisplayDimension=lambda:NS(GetDimension2=lambda i:None)
        self.doc.feature.GetNextDisplayDimension=lambda previous:None
        self.assertEqual(self.export([])["dimensions"],[])

    def contours(self,edges):
        return self.sw._contours_from_entities([{"id":str(i),"type":"line","start":a,"end":b} for i,(a,b) in enumerate(edges)])

    def test_open_chain(self):
        self.assertFalse(self.contours([([0,0],[1,0]),([1,0],[2,0])])[0]["closed"])

    def test_triangle(self):
        self.assertTrue(self.contours([([0,0],[1,0]),([1,0],[0,1]),([0,1],[0,0])])[0]["closed"])

    def test_branch(self):
        self.assertFalse(self.contours([([0,0],[1,0]),([1,0],[0,1]),([0,1],[0,0]),([1,0],[2,0])])[0]["closed"])

    def test_disconnected(self):
        c=self.contours([([0,0],[1,0]),([2,0],[3,0])])
        self.assertEqual(len(c),2)
        self.assertTrue(all(not x["closed"] for x in c))

    def test_intrinsic_circle(self):
        c=self.sw._contours_from_entities([{"id":"c","type":"circle","center":[0,0],"radius":1}])
        self.assertTrue(c[0]["closed"])

    def test_construction_excluded(self):
        self.assertEqual(self.sw._contours_from_entities([{"id":"c","type":"line","construction":True}]),[])

    def test_missing_sketch(self):
        with patch.object(self.sw,"_find_sketch_feature",return_value=None):
            self.assertFalse(self.sw.export_sketch_geometry("missing")["success"])
