import math
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
from test_v6 import FakeSolidAutomation


class ParametricRenderingTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()

    def sample(self,kind,**kwargs):
        return self.sw._sample_geometry_entities({"entities":[{"id":"E","type":kind,**kwargs}]},.2)

    def test_three_point_ccw(self):
        p=self.sample("arc_3pt",start=[1,0],point=[0,1],end=[-1,0])[0]["points"]
        self.assertGreater(max(y for x,y in p),.9)

    def test_three_point_cw(self):
        p=self.sample("three_point_arc",start=[1,0],mid=[0,-1],end=[-1,0])[0]["points"]
        self.assertLess(min(y for x,y in p),-.9)

    def test_collinear_arc(self):
        self.assertEqual(self.sample("arc_3pt",start=[0,0],point=[1,0],end=[2,0]),[])

    def test_missing_arc_point(self):
        self.assertEqual(self.sample("arc_3pt",start=[0,0],end=[1,0]),[])

    def test_circle(self):
        p=self.sample("circle",center=[2,3],radius=2)[0]["points"]
        self.assertTrue(all(abs(math.dist(v,[2,3])-2)<1e-9 for v in p))

    def test_zero_radius(self):
        self.assertEqual(self.sample("circle",center=[0,0],radius=0),[])

    def test_clockwise_arc(self):
        p=self.sample("arc",center=[0,0],radius=1,start=[1,0],end=[0,-1],clockwise=True)[0]["points"]
        self.assertAlmostEqual(p[-1][1],-1)
        self.assertTrue(all(y<=1e-9 for x,y in p))

    def test_ellipse_axes(self):
        p=self.sample("ellipse",center=[0,0],major_point=[3,0],minor_point=[0,1])[0]["points"]
        self.assertTrue(all(abs(x*x/9+y*y-1)<1e-9 for x,y in p))

    def test_ellipse_rotation(self):
        p=self.sample("ellipse",center=[0,0],major_radius=3,minor_radius=1,rotation_deg=90)[0]["points"]
        self.assertAlmostEqual(p[0][1],3)

    def test_partial_ellipse(self):
        p=self.sample("ellipse",center=[0,0],major_radius=3,minor_radius=1,start_parameter=0,end_parameter=math.pi/2)[0]["points"]
        self.assertAlmostEqual(p[-1][1],1)
        self.assertAlmostEqual(p[-1][0],0)

    def test_degenerate_ellipse(self):
        self.assertEqual(self.sample("ellipse",center=[0,0],major_radius=0,minor_radius=1),[])

    def test_bspline(self):
        p=self.sample("b_spline",order=2,control_points=[[0,0],[2,0]],knots=[0,0,1,1])[0]["points"]
        self.assertEqual(p[-1],[2,0])

    def test_tessellation(self):
        self.assertEqual(self.sample("spline",tessellation_points=[[0,0],[1,2]])[0]["points"],[[0,0],[1,2]])

    def test_fit_fallback(self):
        self.assertEqual(self.sample("spline",fit_points=[[0,0],[1,2]])[0]["points"],[[0,0],[1,2]])

    def test_invalid_points(self):
        self.assertEqual(self.sample("spline",evaluation_points=[[0,0],[float("nan"),1],[2],[1,2]])[0]["points"],[[0,0],[1,2]])

    def test_invalid_step(self):
        for step in (0,-1,float("nan"),float("inf")):
            with self.assertRaises(ValueError):
                self.sw._sample_geometry_entities({},step)

    def test_svg_shapes(self):
        entities=[
            {"id":"line","type":"line","start":[0,0],"end":[1,1],"construction":True},
            {"id":"arc","type":"arc","center":[0,0],"start":[1,0],"end":[0,-1],"radius":1,"start_angle":0,"end_angle":-math.pi/2,"clockwise":True},
            {"id":"circle","type":"arc","center":[0,0],"radius":1},
            {"id":"ellipse","type":"ellipse","center":[0,0],"major_radius":3,"minor_radius":1,"rotation_deg":30},
            {"id":"spline","type":"spline","evaluation_points":[[0,0],[1,2]],"fit_points":[[0,0],[9,9]],"nurbs":{"closed":True}},
            {"id":"tess","type":"spline","tessellation_points":[[0,0],[2,3]]},
            {"id":"fit","type":"spline","fit_points":[[0,0],[4,5]]},
            {"id":"bad","type":"ellipse","center":[0,0],"major_radius":0},
        ]
        geometry={"sketch":{"name":"Sketch1","bbox":{"min":[-3,-3],"max":[3,3]}},"entities":entities}
        with tempfile.TemporaryDirectory() as tmp,patch.object(self.sw,"_load_geometry_payload",return_value=({"success":True},geometry)):
            path=Path(tmp)/"nested"/"test.svg"
            result=self.sw.render_sketch_svg(["Sketch1"],str(path))
            self.assertTrue(result["success"])
            root=ET.parse(path).getroot()
            nodes={n.get("id"):n for n in root.iter() if n.get("id")}
            self.assertEqual(nodes["line"].get("stroke-dasharray"),"4 3")
            self.assertTrue(nodes["circle"].tag.endswith("circle"))
            self.assertIn("rotate(30",nodes["ellipse"].get("transform"))
            self.assertEqual(nodes["spline"].get("d"),"M 0 0 L 1 2 Z")
            self.assertEqual(nodes["tess"].get("d"),"M 0 0 L 2 3")
            self.assertEqual(nodes["fit"].get("d"),"M 0 0 L 4 5")
            self.assertNotIn("bad",nodes)

    def test_svg_empty(self):
        self.assertFalse(self.sw.render_sketch_svg([],"unused.svg")["success"])

    def test_svg_export_failure(self):
        with patch.object(self.sw,"_load_geometry_payload",return_value=({"success":False},None)):
            self.assertFalse(self.sw.render_sketch_svg(["Missing"],"unused.svg")["success"])

    def test_load_payload_failure(self):
        with patch.object(self.sw,"export_sketch_geometry",return_value={"success":False}):
            self.assertIsNone(self.sw._load_geometry_payload("Missing","mm")[1])

    def test_load_payload_success(self):
        geometry={"entities":[]}
        with patch.object(self.sw,"export_sketch_geometry",return_value={"success":True,"data":{"geometry":geometry}}):
            self.assertIs(self.sw._load_geometry_payload("Sketch1","mm")[1],geometry)
