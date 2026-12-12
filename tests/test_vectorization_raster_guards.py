import unittest
from unittest.mock import patch
import numpy as np
from solidworks_mcp.automation.vectorization import ImageSketchOperations


from solidworks_mcp.automation.parametric import ParametricSketchOperations


class VectorizationHarness(ImageSketchOperations, ParametricSketchOperations):
    pass


class VectorizationRasterGuards(unittest.TestCase):
    def setUp(self):
        self.sw = VectorizationHarness()
        self.a = {"id":"a","type":"line","start":[1,1],"end":[5,1]}
        self.b = {"id":"b","type":"line","start":[5,1],"end":[5,5]}

    def plan(self, entities, **kwargs):
        return self.sw._construction_nurbs_commit_plan(
            [{"entities":entities,"closed":False}],
            kwargs.get("mode","construction_reference"),
            kwargs.get("error",.01),kwargs.get("budget",100))

    def test_single_entity_plan(self):
        entities,report=self.plan([self.a])
        self.assertEqual(entities,[self.a])
        self.assertFalse(report["applied"])

    def test_unsupported_entity_plan(self):
        entities,report=self.plan([self.a,{"id":"x","type":"ellipse"}])
        self.assertEqual(len(entities),2)
        self.assertEqual(report["reason"],"unsupported_or_non_cubic_entity")
        self.assertEqual(report["entity_id"],"x")

    def test_join_gap_rejected(self):
        b={**self.b,"start":[8,1]}
        entities,report=self.plan([self.a,b])
        self.assertEqual(entities,[self.a,b])
        self.assertEqual(report["reason"],"join_adjustment_exceeds_tolerance")

    def test_transport_budget_rejected(self):
        entities,report=self.plan([self.a,self.b],budget=1)
        self.assertEqual(entities,[self.a,self.b])
        self.assertEqual(report["reason"],"transport_control_budget_exceeded")

    def test_degenerate_knot_domain(self):
        spline={"id":"s","type":"b_spline","control_points":[[5,1],[6,1],[7,1],[8,1]],"knots":[0]*8}
        with self.assertRaisesRegex(ValueError,"Degenerate"):
            self.plan([self.a,spline])

    def test_composite_open_chain(self):
        entities,report=self.plan([self.a,self.b])
        self.assertTrue(report["applied"])
        self.assertEqual(report["cad_calls"],1)
        self.assertEqual(report["expected_segments"],2)
        self.assertEqual(len(entities[0]["knots"]),len(entities[0]["control_points"])+4)
        self.assertFalse(entities[0]["closed"])

    def test_zero_radius_arc(self):
        self.assertIsNone(self.sw._primitive_as_cubic_bspline(
            {"type":"arc","center":[0,0],"start":[0,0],"end":[0,0]}))

    def test_locked_trace_estimate(self):
        plan={"transport_control_points":10,"cad_calls":1,"expected_segments":4}
        a=self.sw._batched_commit_profile(plan,"construction_reference")
        b=self.sw._batched_commit_profile(plan,"locked_trace")
        self.assertAlmostEqual(b["estimated_sec"]-a["estimated_sec"],2)

    def test_empty_fitted_loop(self):
        mask,loops=self.sw._rasterize_fitted([{"role":"outer","entities":[]}],np.eye(3),(20,20))
        self.assertEqual(mask.sum(),0)
        self.assertEqual(loops,[])

    def test_empty_fitted_path(self):
        mask,paths=self.sw._rasterize_fitted_paths([{"role":"outer","entities":[]}],np.eye(3),(20,20))
        self.assertEqual(mask.sum(),0)
        self.assertEqual(paths,[])

    def test_fitted_single_sample_path(self):
        entity={"type":"spline","fit_points":[[1,1]]}
        mask,paths=self.sw._rasterize_fitted_paths([{"role":"outer","entities":[entity]}],np.eye(3),(20,20))
        self.assertEqual(mask.sum(),0)
        self.assertEqual(paths,[])

    def test_fitted_single_sample_loop(self):
        entity={"type":"spline","fit_points":[[1,1]]}
        mask,loops=self.sw._rasterize_fitted([{"role":"outer","entities":[entity]}],np.eye(3),(20,20))
        self.assertEqual(mask.sum(),0)
        self.assertEqual(loops,[])

    def test_fitted_empty_entity(self):
        entity={"type":"spline","fit_points":[]}
        for method in (self.sw._rasterize_fitted,self.sw._rasterize_fitted_paths):
            mask,records=method([{"role":"outer","entities":[entity]}],np.eye(3),(20,20))
            self.assertEqual(mask.sum(),0)
            self.assertEqual(records,[])

    def raster(self, records, contours, line_mode=False):
        with patch.object(self.sw,"_sample_geometry_entities",return_value=records):
            return self.sw._rasterize_sketch_geometry(
                {"contours":contours},np.eye(3),(20,20),.01,line_mode=line_mode)

    def test_declared_closed_missing_members(self):
        mask,_,report=self.raster([], [{"id":"missing","closed":True,"entities":["a"]}])
        self.assertEqual(report["disconnected_closed_contours"],["missing"])
        self.assertEqual(mask.sum(),0)

    def test_open_contour_not_filled(self):
        records=[{"entity_id":"a","points":[[1,1],[5,1]]}]
        mask,_,report=self.raster(records,[{"id":"open","closed":False,"entities":["a"]}])
        self.assertEqual(report["closed_contours"],0)
        self.assertEqual(mask.sum(),0)

    def test_degenerate_closed_contour(self):
        records=[{"entity_id":"a","points":[[1,1],[5,1],[1,1]]}]
        mask,_,report=self.raster(records,[{"id":"flat","closed":True,"entities":["a"]}])
        self.assertEqual(report["degenerate_closed_contours"],["flat"])
        self.assertEqual(mask.sum(),0)

    def test_line_mode_contour(self):
        records=[{"entity_id":"a","points":[[1,1],[5,1]]}]
        mask,_,report=self.raster(records,[{"id":"open","closed":False,"entities":["a"]}],True)
        self.assertGreater(mask.sum(),0)
        self.assertIsNone(report["fill_rule"])

    def test_committed_counterclockwise_arc(self):
        points=self.sw._sample_committed_entity(
            {"center":[0,0],"start":[1,0],"end":[0,1]},{"type":"arc"})
        np.testing.assert_allclose(points[-1],[0,1],atol=1e-10)
        self.assertTrue(np.all(points[:,1]>=-1e-10))

    def test_committed_filled_loop(self):
        actual={"id":"a","type":"spline","evaluation_points":[[2,2],[8,2],[8,8],[2,8],[2,2]]}
        source={"id":"a","type":"spline"}
        mask,report=self.sw._rasterize_committed_geometry(
            {"entities":[actual]},[{"entities":[source],"role":"outer","closed":True}],np.eye(3),(20,20),False)
        self.assertEqual(mask[5,5],255)
        self.assertEqual(report["sampled_entities"],1)

    def test_committed_shared_endpoint(self):
        actual=[{"id":"a","type":"line","evaluation_points":[[1,1],[5,1]]},
                {"id":"b","type":"line","evaluation_points":[[5,1],[5,5]]}]
        mask,report=self.sw._rasterize_committed_geometry(
            {"entities":actual},[{"entities":[self.a,self.b]}],np.eye(3),(20,20),True)
        self.assertEqual(report["sampled_entities"],2)
        self.assertGreater(mask.sum(),0)
