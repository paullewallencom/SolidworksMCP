import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_parametric_edge_guards import ParametricHarness
from solidworks_mcp.automation import parametric as p


class ParametricConstraintGuards(unittest.TestCase):
    def setUp(self):
        self.sw = ParametricHarness()
        self.doc = NS(SketchManager=NS(ActiveSketch=NS()), ClearSelection2=Mock())
        self.records = {"a": {"object": object(), "points": {}}}

    def test_constraint_about_unknown(self):
        errors = self.sw._validate_constraint_graph([{"id":"a"}], [{"type":"symmetric","entities":["a"],"about":"missing"}])
        self.assertEqual(errors, ["constraint[0]: unknown ref 'missing'"])

    def test_constraint_about_selected(self):
        self.doc.SketchAddConstraints = Mock(return_value=True)
        with patch.object(self.sw,"_select_reference",return_value=True) as select, patch.object(self.sw,"_active_relation_count",side_effect=[1,2]):
            result = self.sw._apply_constraint(self.doc,self.records,{"type":"symmetric","entities":["a"],"about":"axis"})
        self.assertEqual(result,{"type":"symmetric","before":1,"after":2})
        self.assertEqual(select.call_args_list[-1].args[-1],"axis")
        self.assertTrue(select.call_args_list[-1].kwargs["append"])

    def test_relation_count_without_sketch(self):
        self.doc.SketchManager.ActiveSketch = None
        self.assertIsNone(self.sw._active_relation_count(self.doc))

    def test_default_dimension_position(self):
        self.assertEqual(self.sw._dimension_position_model_m(self.doc,None,"mm"),(0.,0.,0.))

    def test_dimension_name_fallback(self):
        self.assertEqual(self.sw._dimension_name(NS(GetNameForSelection="D1"),NS()),"D1")

    def test_dimension_name_unavailable(self):
        self.assertIsNone(self.sw._dimension_name(NS(),NS()))

    def test_dimension_missing_candidate(self):
        self.doc.AddRadialDimension2 = lambda *args: None
        with patch.object(self.sw,"_select_reference") as select:
            with self.assertRaisesRegex(RuntimeError,"returned no dimension"):
                self.sw._create_dimension(self.doc,self.records,{"type":"radius","entity":"missing"},"mm")
        select.assert_not_called()

    def test_dimension_nonfinite_readback(self):
        class Dimension:
            @property
            def SystemValue(self):
                return float("nan")
            @SystemValue.setter
            def SystemValue(self,value):
                pass
        self.doc.AddDimension2 = lambda *args: NS(GetDimension2=lambda index: Dimension())
        with self.assertRaisesRegex(RuntimeError,"nonfinite"):
            self.sw._create_dimension(self.doc,self.records,{"value":1},"mm")

    def test_batch_disconnected(self):
        error={"success":False,"message":"disconnected"}
        self.sw.get_active_doc=Mock(return_value=(None,error))
        self.assertIs(self.sw.add_dimensions_batch("Sketch",[]),error)

    def test_batch_missing_feature(self):
        self.sw.get_active_doc=Mock(return_value=(self.doc,None))
        self.sw._find_sketch_feature=Mock(return_value=None)
        self.assertFalse(self.sw.add_dimensions_batch("Sketch",[])["success"])

    def test_batch_modal_failure(self):
        self.sw.get_active_doc=Mock(return_value=(self.doc,None))
        self.sw._find_sketch_feature=Mock(return_value=object())
        self.sw._activate_sketch_feature=Mock(return_value=True)
        self.sw._document_key=Mock(return_value="Part")
        with patch("solidworks_mcp.automation.com_utils.detect_modal_dialog",return_value={"modal":True}):
            result=self.sw.add_dimensions_batch("Sketch",[],suppress_modify_dialog=False,rebuild="none")
        self.assertFalse(result["success"])
        self.assertIn("modal dialog",result["message"])

    def test_topology_missing_endpoint(self):
        point=NS(X=0,Y=0,Z=0)
        mapping,open_points=self.sw._geometry_topology({"a":{"points":{"start":point}}})
        self.assertEqual(dict(mapping),{(0,0,0):["a.start"]})
        self.assertEqual(open_points,["a.start"])

    def test_locked_trace_existing_fixed(self):
        point=NS(X=0,Y=0,Z=0)
        records={"a":{"type":"line","points":{"start":point}}}
        constraints=[{"type":"fixed","entities":["a"]},{"type":"fixed","entities":["a.start"]}]
        self.assertEqual(self.sw._locked_trace_constraints(records,constraints),[])

    def test_locked_trace_noncoincident_relation(self):
        records={"a":{"type":"circle","points":{}}}
        self.assertEqual(self.sw._locked_trace_constraints(records,[{"type":"horizontal","entities":["a"]}]),[{"type":"fixed","entities":["a"]}])

    def test_arc_nonpositive_radius(self):
        for radius in (0,-1):
            self.assertEqual(self.sw._directed_arc_extrema([0,0],radius,0,1),[])
