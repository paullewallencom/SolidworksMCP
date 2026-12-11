import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from test_v6 import FakeSolidAutomation


class ParametricAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeSolidAutomation()
        self.feature = NS(Name="Sketch1")

    def segment(self, kind=0, status=2, start=(0,0), end=(.01,0)):
        def point(xy):
            return NS(X=xy[0], Y=xy[1], Z=0)
        return NS(GetType=kind, GetConstrainedStatus=status,
                  GetStartPoint2=point(start), GetEndPoint2=point(end))

    def analyze(self, segments, status=2, relations=(), recommendations=True):
        sketch=NS(GetSketchSegments=segments, GetConstrainedStatus=status,
                  GetRelations=list(relations))
        with patch.object(self.sw,"_persist",return_value=None):
            return self.sw._analyze_sketch_objects(self.sw.doc,self.feature,sketch,recommendations)

    def test_underdefined_line(self):
        data=self.analyze([self.segment()])
        self.assertEqual(data["status"],"under_defined")
        self.assertEqual(data["remaining_dof"],4)
        self.assertEqual(data["items"][0]["recommendation"]["target"],"origin")

    def test_fully_defined(self):
        data=self.analyze([self.segment(status=3)],3)
        self.assertEqual(data["remaining_dof"],0)
        self.assertIsNone(data["items"][0]["recommendation"])

    def test_free_entity_types(self):
        data=self.analyze([self.segment(1),self.segment(3),self.segment(99)])
        self.assertEqual([i["free"] for i in data["items"]],
                         [["center_x","center_y","radius"],["control_points"],["position","shape"]])
        self.assertEqual(data["items"][1]["recommendation"]["type"],"dimension")

    def test_connectivity(self):
        data=self.analyze([self.segment(),self.segment(start=(.01,0),end=(.02,0)),
                           self.segment(start=(.03,0),end=(.04,0))])
        self.assertEqual(data["connectivity_components"],2)
        self.assertEqual([i["component"] for i in data["items"]],[1,1,2])

    def test_no_recommendations(self):
        self.assertIsNone(self.analyze([self.segment()],recommendations=False)["items"][0]["recommendation"])

    def test_conflict_candidates(self):
        for status in (4,5,6):
            data=self.analyze([self.segment(status=status)],status,[NS(GetRelationType=17,GetStatus=1)]*10)
            self.assertEqual(len(data["conflict_candidates"]),8)
            self.assertEqual(data["false_parameterization"]["fixed_relations"],10)
            self.assertEqual(data["false_parameterization"]["parametric_quality"],0)

    def test_empty_sketch(self):
        data=self.analyze([])
        self.assertEqual(data["connectivity_components"],0)
        self.assertEqual(data["remaining_dof"],0)

    def test_missing_sketch(self):
        with patch.object(self.sw,"_find_sketch_feature",return_value=None):
            self.assertFalse(self.sw.analyze_sketch_dof("missing")["success"])

    def test_not_a_sketch(self):
        with patch.object(self.sw,"_find_sketch_feature",return_value=self.feature),patch.object(self.sw,"_sketch_specific",return_value=None):
            self.assertFalse(self.sw.analyze_sketch_dof("Sketch1")["success"])

    def test_public_analysis(self):
        sketch=NS(GetSketchSegments=[],GetConstrainedStatus=3)
        with patch.object(self.sw,"_find_sketch_feature",return_value=self.feature),patch.object(self.sw,"_sketch_specific",return_value=sketch):
            result=self.sw.analyze_sketch_dof("Sketch1")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["status"],"fully_defined")

    def geometry(self,y=0):
        return {"entities":[{"id":"L1","type":"line","start":[0,y],"end":[1,y]}]}

    def compare(self,offset=0,tolerance=None,unit="mm",**kwargs):
        return self.sw.compare_sketches("A","B",tolerance=tolerance or {"max_mm":.1},unit=unit,
            reference_geometry=self.geometry(),candidate_geometry=self.geometry(offset),**kwargs)

    def test_identical(self):
        result=self.compare()
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["metrics"]["max"],0)

    def test_offset_failure(self):
        result=self.compare(.2)
        self.assertFalse(result["success"])
        self.assertAlmostEqual(result["data"]["metrics"]["hausdorff"],.2)
        self.assertIn("error",result["data"])

    def test_offset_pass(self):
        self.assertTrue(self.compare(.05)["success"])

    def test_inch_tolerance(self):
        self.assertFalse(self.compare(.01,unit="in")["success"])
        self.assertTrue(self.compare(.001,unit="in")["success"])

    def test_mean_and_p95_limits(self):
        for key in ("mean_mm","p95_mm"):
            self.assertFalse(self.compare(.2,{key:.1})["success"])

    def test_invalid_tolerances(self):
        for tol in ({"sample_step":0},{"sample_step":float("nan")},{"max_mm":-1},{"mean_mm":float("nan")}):
            self.assertFalse(self.compare(tolerance=tol)["success"])

    def test_partial_payload(self):
        self.assertFalse(self.sw.compare_sketches("A","B",reference_geometry=self.geometry())["success"])

    def test_empty_geometry(self):
        self.assertFalse(self.sw.compare_sketches("A","B",reference_geometry={},candidate_geometry=self.geometry())["success"])

    def test_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/"report.json")
            result=self.compare(report_path=path)
            self.assertTrue(result["success"])
            self.assertTrue(json.loads(Path(path).read_text())["pass"])

    def test_export_failure(self):
        failure={"success":False,"message":"missing"}
        with patch.object(self.sw,"_load_geometry_payload",return_value=(failure,None)):
            self.assertEqual(self.sw.compare_sketches("A","B"),failure)

    def test_candidate_export_failure(self):
        failure={"success":False,"message":"missing"}
        with patch.object(self.sw,"_load_geometry_payload",side_effect=[({},self.geometry()),(failure,None)]):
            self.assertEqual(self.sw.compare_sketches("A","B"),failure)

    def test_export_comparison(self):
        with patch.object(self.sw,"_load_geometry_payload",return_value=({},self.geometry())):
            self.assertTrue(self.sw.compare_sketches("A","B")["success"])
