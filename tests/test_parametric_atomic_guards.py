import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock
from contextlib import nullcontext
from test_parametric_edge_guards import ParametricHarness


class ParametricAtomicGuards(unittest.TestCase):
    def setUp(self):
        self.sw = ParametricHarness()
        self.feature = NS(Name="Created")
        self.sketch = NS(GetFeature=self.feature, GetConstrainedStatus=2, GetSketchContours=[])
        self.doc = NS(SketchManager=NS(ActiveSketch=self.sketch, AddToDB=False), EditRebuild3=lambda: True)
        self.sw.get_active_doc = Mock(return_value=(self.doc,None))
        self.sw._document_key = Mock(return_value="Part")
        self.sw._find_sketch_feature = Mock(return_value=None)
        self.sw.create_sketch = Mock(return_value={"success":True})
        self.sw._create_entity = Mock(return_value=NS())
        self.sw._auto_normal_to = Mock(return_value={"success":True})
        self.sw._rollback_created_sketch = Mock(return_value=True)
        self.sw.dimension_input_guard = Mock(return_value=nullcontext())
        self.entities = [{"id":"a","type":"line","start":[0,0],"end":[1,0]}]

    def create(self, **kwargs):
        return self.sw.create_parametric_sketch("New",entities=self.entities,unit="mm",**kwargs)

    def test_empty_bbox(self):
        self.assertIsNone(self.sw._entity_bbox([], "mm"))

    def test_collinear_arc_bbox(self):
        result=self.sw._entity_bbox([{"type":"arc_3pt","start":[0,0],"mid":[1,0],"end":[2,0]}],"mm")
        self.assertEqual(result["max"],[2,0])

    def test_explicit_ellipse_axes_bbox(self):
        result=self.sw._entity_bbox([{"type":"ellipse","center":[1,2],"major_point":[4,2],"minor_point":[1,4]}],"mm")
        self.assertEqual(result,{"min":[-2.,0.],"max":[4.,4.],"unit":"mm"})

    def test_idempotent_replay(self):
        self.sw._runtime.idempotent_put("key",{"success":True,"data":{}})
        result=self.create(idempotency_key="key")
        self.assertTrue(result["data"]["idempotent_replay"])
        self.sw.create_sketch.assert_not_called()

    def test_invalid_constraint_graph(self):
        self.assertFalse(self.create(constraints=[{"type":"invalid"}])["success"])
        self.sw.get_active_doc.assert_not_called()

    def test_disconnected(self):
        error={"success":False}
        self.sw.get_active_doc.return_value=(None,error)
        self.assertIs(self.create(),error)

    def test_sketch_creation_failure(self):
        error={"success":False}
        self.sw.create_sketch.return_value=error
        self.assertIs(self.create(),error)

    def test_missing_active_sketch(self):
        self.sw._wait_for_active_sketch=Mock(return_value=(self.doc,None))
        self.sw._find_new_sketch_feature=Mock(return_value=None)
        self.assertIn("Active sketch is unavailable",self.create()["message"])

    def test_missing_feature(self):
        self.sketch.GetFeature=None
        self.assertIn("Active sketch feature is unavailable",self.create()["message"])

    def test_reactivate_created_feature(self):
        self.sw._wait_for_active_sketch=Mock(side_effect=[(self.doc,None),(self.doc,self.sketch)])
        self.sw._find_new_sketch_feature=Mock(return_value=self.feature)
        self.sw._activate_sketch_feature=Mock(return_value=True)
        self.assertTrue(self.create()["success"])
        self.sw._activate_sketch_feature.assert_called_once_with(self.doc,self.feature)

    def test_reactivation_rejected(self):
        self.sw._wait_for_active_sketch=Mock(return_value=(self.doc,None))
        self.sw._find_new_sketch_feature=Mock(return_value=self.feature)
        self.sw._activate_sketch_feature=Mock(return_value=False)
        self.assertFalse(self.create()["success"])
        self.sw._rollback_created_sketch.assert_called_once()

    def test_dimensions_and_equations(self):
        self.sw._create_dimension=Mock(return_value={"id":"d","name":"D1","dimension_object":object()})
        add=Mock(return_value=0)
        self.doc.GetEquationMgr=NS(Add2=lambda *args:add(*args))
        result=self.create(dimensions=[{"id":"d"}],equations=[{"dimension":"d","expression":"2"}])
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["dimensions"],[{"id":"d","name":"D1"}])
        add.assert_called_once_with(-1,'"D1" = 2',True)

    def test_missing_equation_manager(self):
        result=self.create(equations=[{"dimension":"D1","expression":"2"}])
        self.assertIn("Equation manager is unavailable",result["message"])
        self.sw._rollback_created_sketch.assert_called_once()

    def test_rejected_equation(self):
        self.doc.GetEquationMgr=NS(Add2=lambda *args:-1)
        self.assertIn("Equation rejected",self.create(equations=[{"dimension":"D1","expression":"2"}])["message"])

    def test_topology_failure(self):
        result=self.create(validation={"closed_contours":1})
        self.assertFalse(result["success"])
        self.sw._rollback_created_sketch.assert_called_once()

    def test_topology_failure_without_rollback(self):
        self.assertFalse(self.create(validation={"closed_contours":1},transaction={"rollback_on_failure":False})["success"])
        self.sw._rollback_created_sketch.assert_not_called()

    def test_orientation_failure(self):
        self.sw._auto_normal_to.return_value={"success":False}
        self.assertIn("verification failed",self.create()["message"])

    def test_hidden_fix_prohibited(self):
        self.assertIn("Hidden Fix fallback",self.create(solve={"target":"fully_defined","allow_fix_fallback":True})["message"])

    def test_underdefined_analysis(self):
        self.sw._analyze_sketch_objects=Mock(return_value={"diagnostic":"underdefined"})
        self.assertIn("did not reach fully_defined",self.create(solve={"target":"fully_defined"})["message"])
        self.sw._analyze_sketch_objects.assert_called_once()

    def test_grouped_geometry(self):
        self.sw._create_entity.return_value={"entity_group":True,"items":[{"id":"a","segment":NS(),"source":self.entities[0]}]}
        result=self.create()
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["entities_created"],1)

    def test_add_to_db_restore_exception(self):
        class Manager:
            ActiveSketch=self.sketch
            @property
            def AddToDB(self):
                return False
            @AddToDB.setter
            def AddToDB(self,value):
                if not value:
                    raise RuntimeError("COM")
        self.doc.SketchManager=Manager()
        self.assertTrue(self.create()["success"])
