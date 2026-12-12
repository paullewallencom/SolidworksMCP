import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_parametric_edge_guards import ParametricHarness
from solidworks_mcp.automation import parametric as p


class ParametricExportGuards(unittest.TestCase):
    def setUp(self):
        self.sw = ParametricHarness()
        self.doc = NS()
        self.sw._persist = Mock(return_value=None)

    def export(self, kind, segment, **include):
        with patch.object(self.sw, "_segment_type", return_value=(kind, 0)):
            return self.sw._export_segment(self.doc, segment, "a", "mm", include)

    def test_disconnected_analysis(self):
        error = {"success":False}
        self.sw.get_active_doc = Mock(return_value=(None,error))
        self.assertIs(self.sw.analyze_sketch_dof("Sketch"),error)

    def test_disconnected_export(self):
        error = {"success":False}
        self.sw.get_active_doc = Mock(return_value=(None,error))
        self.assertIs(self.sw.export_sketch_geometry("Sketch"),error)

    def test_construction_geometry_excluded(self):
        self.assertEqual(self.sw._sample_geometry_entities({"entities":[{"type":"line","construction":True,"start":[0,0],"end":[1,0]}]},.1),[])

    def test_arc_missing_radius_and_endpoints(self):
        item = self.export("arc",NS())
        self.assertNotIn("radius",item)
        self.assertNotIn("start_angle",item)
        self.assertFalse(item["clockwise"])

    def test_ellipse_missing_axes(self):
        item = self.export("ellipse",NS(GetCenterPoint2=NS(X=0,Y=0,Z=0)))
        self.assertNotIn("major_point",item)
        self.assertNotIn("minor_point",item)
        self.assertNotIn("major_radius",item)

    def test_ellipse_missing_minor_axis(self):
        item = self.export("ellipse",NS(GetCenterPoint2=NS(X=0,Y=0,Z=0),GetMajorPoint2=NS(X=.001,Y=0,Z=0)))
        self.assertEqual(item["major_point"],[1.,0.])
        self.assertNotIn("major_radius",item)

    def test_spline_missing_endpoints(self):
        item = self.export("spline",NS(GetPoints2=[]))
        self.assertNotIn("start",item)
        self.assertNotIn("end",item)

    def test_spline_unreadable_endpoint(self):
        item = self.export("spline",NS(GetPoints2=[NS(X=0,Y=0,Z=0),None,object()]))
        self.assertNotIn("end",item)

    def test_bulk_exact_nurbs_dispatch(self):
        record={"nurbs":{"degree":1},"evaluation_points":[[0,0],[1,0]],"curve_evaluation":{}}
        records=[record]
        segment=NS(GetStartPoint2=NS(X=0,Y=0,Z=0),GetEndPoint2=NS(X=.001,Y=0,Z=0))
        item=self.export("spline",segment,spline_export_mode="bulk_exact_nurbs",_bulk_spline_records=records)
        self.assertEqual(item["nurbs"],{"degree":1})
        self.assertEqual(item["evaluation_points"],[[0,0],[1,0]])
        self.assertEqual(records,[])

    def test_rational_nurbs_weights(self):
        bcurve=NS(Dimension=4,Order=2,ControlPointsCount=2,GetControlPoints=[0,0,0,1,.001,0,0,.5],GetKnotPoints=[0,0,1,1])
        curve=NS(GetEndParams=(True,0.,1.,False,False),GetBCurveParams5=lambda *args:bcurve,GetLength3=lambda *args:.001)
        with patch.object(p,"typed",return_value=curve):
            item=self.export("spline",NS(GetCurve=curve))
        self.assertEqual(item["nurbs"]["weights"],[1.,.5])
        self.assertEqual(item["nurbs"]["control_points"],[[0.,0.],[1.,0.]])

    def test_nonnumeric_coordinate(self):
        self.assertIsNone(self.sw._point_coords(NS(X="invalid",Y=0,Z=0),"mm"))

    def test_nonfinite_coordinates(self):
        for value in (float("nan"),float("inf"),float("-inf")):
            with self.subTest(value=value):
                self.assertIsNone(self.sw._point_coords(NS(X=0,Y=value,Z=0),"mm"))

    def test_missing_single_coordinate(self):
        self.assertIsNone(self.sw._point_coords(NS(X=1,Y=2),"mm"))

    def test_coordinate_overflow(self):
        self.assertIsNone(self.sw._point_coords(NS(X=10**400,Y=0,Z=0),"mm"))

    def test_valid_origin_preserved(self):
        self.assertEqual(self.sw._point_coords(NS(X=0,Y=0,Z=0),"mm"),[0.,0.,0.])

    def test_center_point_analysis(self):
        segment=NS(GetCenterPoint2=NS(X=.001,Y=.002,Z=0),GetType=1,GetConstrainedStatus=3)
        sketch=NS(GetSketchSegments=[segment],GetConstrainedStatus=3)
        self.sw._document_key=Mock(return_value="Part")
        result=self.sw._analyze_sketch_objects(self.doc,NS(Name="Sketch"),sketch)
        self.assertEqual(result["status"],"fully_defined")
        self.assertEqual(len(result["items"]),1)

    def test_discontinuous_nurbs_refinement_limit(self):
        # A discontinuity transverse to the incoming chord forces refinement.
        nurbs={"degree":1,"control_points":[[0,0],[1e9,0],[1e9,1e9],[2e9,1e9]],"knots":[0,0,.5,.5,1,1]}
        with self.assertRaisesRegex(RuntimeError,"refinement depth"):
            self.sw._adaptive_nurbs_points(nurbs,1e-6)

    def test_svg_optional_geometry(self):
        import tempfile
        from pathlib import Path
        import xml.etree.ElementTree as ET
        entities=[
            {"id":"arc","type":"arc","center":[0,0],"start":[1,0],"end":[0,1],"radius":1,"start_angle":0,"end_angle":1.5707963267948966},
            {"id":"ellipse","type":"ellipse","center":[0,0],"major_radius":2,"minor_radius":1},
            {"id":"invalid_ellipse","type":"ellipse","center":[0,0],"major_radius":0,"minor_radius":1},
            {"id":"empty_spline","type":"spline"},
            {"id":"unknown","type":"point","point":[0,0]},
        ]
        geometry={"sketch":{"name":"Sketch","bbox":{"min":[-2,-1],"max":[2,1]}},"entities":entities}
        empty={"sketch":{"name":"Empty","bbox":None},"entities":[]}
        self.sw._load_geometry_payload=Mock(side_effect=[({},empty),({},geometry)])
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"test.svg"
            result=self.sw.render_sketch_svg(["Empty","Sketch"],str(path),view={"invert_y_for_display":False})
            self.assertTrue(result["success"],result)
            root=ET.parse(path).getroot()
            ns={"s":"http://www.w3.org/2000/svg"}
            self.assertEqual(len(root.findall(".//s:ellipse",ns)),1)
            self.assertEqual(len(root.findall(".//s:path",ns)),1)
            self.assertIsNone(root.find("s:g",ns).get("transform"))

    def test_unknown_sampling_type(self):
        self.assertEqual(self.sw._sample_geometry_entities({"entities":[{"id":"a","type":"unknown"}]},.1),[])

    def test_export_incomplete_center_geometry(self):
        self.sw.get_active_doc=Mock(return_value=(self.doc,None))
        feature=NS(Name="Sketch")
        self.sw._find_sketch_feature=Mock(return_value=feature)
        self.sw._sketch_specific=Mock(return_value=NS())
        self.sw._document_key=Mock(return_value="Part")
        self.sw._sketch_segments=Mock(return_value=[object(),object()])
        self.sw._export_segment=Mock(side_effect=[
            {"id":"a","type":"point","center":[1,2],"construction":False},
            {"id":"b","type":"ellipse","center":[3,4],"construction":False},
        ])
        result=self.sw.export_sketch_geometry("Sketch",unit="mm",include={"topology":False},output={"mode":"inline"})
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["geometry"]["sketch"]["bbox"],{"min":[1,2],"max":[3,4]})
