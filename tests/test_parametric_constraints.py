import unittest
import math
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeSolidAutomation
from solidworks_mcp.automation import parametric as p


class ParametricConstraintTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.segment=NS()
        self.start=NS(X=0,Y=0,Z=0)
        self.end=NS(X=1,Y=0,Z=0)
        self.records={"L1":{"object":self.segment,"points":{"start":self.start,"end":self.end}}}
        self.doc.ClearSelection2=Mock()
        self.doc.SketchAddConstraints=Mock(return_value=True)
        self.dimension=NS(SystemValue=0,FullName="D1@Sketch1",DrivenState=2)
        self.display=NS(GetDimension2=lambda index:self.dimension)
        self.doc.AddDimension2=lambda *args:self.display
        self.doc.AddHorizontalDimension2=lambda *args:self.display
        self.doc.AddVerticalDimension2=lambda *args:self.display
        self.doc.AddRadialDimension2=lambda *args:self.display
        self.doc.AddDiameterDimension2=lambda *args:self.display

    def test_reference_entity(self):
        self.assertEqual(self.sw._resolve_entity_ref(self.records,"L1"),("entity",self.segment))

    def test_reference_point(self):
        self.assertEqual(self.sw._resolve_entity_ref(self.records,"L1.start"),("start",self.start))
        self.assertEqual(self.sw._resolve_entity_ref(self.records,"L1.center"),("center",None))

    def test_reference_invalid(self):
        for ref in ("L1.typo","L1.","missing",None,[],{}):
            self.assertEqual(self.sw._resolve_entity_ref(self.records,ref),(None,None))

    def test_reference_origin(self):
        with patch.object(p,"select_by_id2",return_value=True) as select:
            self.assertTrue(self.sw._select_reference(self.doc,self.records,"origin",True))
            select.assert_called_once_with(self.doc,"Origin","EXTSKETCHPOINT",append=True)

    def test_graph_duplicate_and_unknown(self):
        errors=self.sw._validate_constraint_graph([{"id":"L1"}],[{"type":"horizontal","entities":["L1"]},{"type":"horizontal","entities":["L1"]},{"type":"bad","entities":["missing"]}])
        self.assertEqual(len(errors),3)

    def test_graph_valid(self):
        self.assertEqual(self.sw._validate_constraint_graph([{"id":"L1"}],[{"type":"horizontal","entities":["L1"]}]),[])

    def test_constraint_success(self):
        with patch.object(self.sw,"_select_reference",return_value=True),patch.object(self.sw,"_active_relation_count",side_effect=[1,2]):
            result=self.sw._apply_constraint(self.doc,self.records,{"type":"horizontal","entities":["L1"]})
        self.assertEqual(result["after"],2)

    def test_constraint_partial_selection(self):
        with patch.object(self.sw,"_select_reference",side_effect=[True,False]):
            with self.assertRaises(ValueError):
                self.sw._apply_constraint(self.doc,self.records,{"type":"coincident","entities":["L1.start","L1.end"]})
        self.doc.SketchAddConstraints.assert_not_called()

    def test_constraint_implicit_axis(self):
        with self.assertRaisesRegex(ValueError,"centerline"):
            self.sw._apply_constraint(self.doc,self.records,{"type":"horizontal","entities":["axis_x"]})

    def test_constraint_redundant(self):
        with patch.object(self.sw,"_select_reference",return_value=True),patch.object(self.sw,"_active_relation_count",return_value=2):
            self.assertIsNone(self.sw._apply_constraint(self.doc,self.records,{"type":"horizontal","entities":["L1"]},True))
            with self.assertRaises(RuntimeError):
                self.sw._apply_constraint(self.doc,self.records,{"type":"horizontal","entities":["L1"]})

    def test_relation_manager_fallback(self):
        sketch=NS(GetRelations=[],RelationManager=NS(GetRelations=lambda flag:[1,2]))
        self.assertEqual(self.sw._sketch_relations(sketch),[1,2])

    def test_relation_invalid_array(self):
        self.assertEqual(self.sw._sketch_relations(NS(GetRelations=1,RelationManager=NS(GetRelations=lambda flag:2))),[])

    def create(self,request):
        with patch.object(self.sw,"_select_reference",return_value=True),patch.object(self.sw,"_dimension_position_model_m",return_value=(0,0,0)),patch.object(p,"resolve_solidworks_constant",side_effect=LookupError):
            return self.sw._create_dimension(self.doc,self.records,request,"mm")

    def test_dimension_length_units(self):
        result=self.create({"type":"length","entity":"L1","value":25})
        self.assertAlmostEqual(self.dimension.SystemValue,.025)
        self.assertTrue(result["driving"])
        self.assertEqual(result["name"],"D1@Sketch1")

    def test_dimension_angle_units(self):
        self.create({"type":"angle","from":"L1.start","to":"L1.end","value":90})
        self.assertAlmostEqual(self.dimension.SystemValue,math.pi/2)

    def test_dimension_variants(self):
        for kind in ("horizontal","vertical","radius","diameter"):
            with self.subTest(kind=kind):
                self.assertEqual(self.create({"type":kind,"entities":["L1"],"value":10})["type"],kind)

    def test_dimension_missing_display(self):
        self.doc.AddDimension2=lambda *args:None
        with self.assertRaisesRegex(RuntimeError,"no dimension"):
            self.create({"entities":["L1"]})

    def test_dimension_missing_object(self):
        self.display.GetDimension2=lambda index:None
        with self.assertRaisesRegex(RuntimeError,"IDimension"):
            self.create({"entities":["L1"]})

    def test_dimension_readback_missing(self):
        original=p.com_get
        def read(obj,member,*args,**kwargs):
            if member=="SystemValue":
                return None
            return original(obj,member,*args,**kwargs)
        with patch.object(p,"com_get",side_effect=read):
            with self.assertRaisesRegex(RuntimeError,"read-back unavailable"):
                self.create({"entities":["L1"],"value":10})

    def test_dimension_readback_mismatch(self):
        original=p.com_get
        def read(obj,member,*args,**kwargs):
            if member=="SystemValue":
                return 99
            return original(obj,member,*args,**kwargs)
        with patch.object(p,"com_get",side_effect=read):
            with self.assertRaisesRegex(RuntimeError,"mismatch"):
                self.create({"entities":["L1"],"value":10})

    def test_dimension_nonfinite(self):
        self.doc.AddDimension2=Mock(return_value=self.display)
        for kind in ("distance","angle"):
            for value in (float("nan"),float("inf"),float("-inf")):
                with self.subTest(kind=kind,value=value),self.assertRaisesRegex(ValueError,"nonfinite"):
                    self.create({"type":kind,"entities":["L1"],"value":value})
        self.doc.AddDimension2.assert_not_called()
        self.doc.ClearSelection2.assert_not_called()

    def test_dimension_selection_failure(self):
        with patch.object(self.sw,"_select_reference",return_value=False):
            with self.assertRaisesRegex(ValueError,"select dimension"):
                self.sw._create_dimension(self.doc,self.records,{"entities":["missing"]},"mm")

    def test_topology_open(self):
        _,ends=self.sw._geometry_topology(self.records)
        self.assertEqual(set(ends),{"L1.start","L1.end"})

    def test_topology_construction_excluded(self):
        self.records["L1"]["construction"]=True
        self.assertEqual(self.sw._geometry_topology(self.records)[1],[])

    def test_topology_validation(self):
        self.assertIn("Expected",self.sw._topology_validation_message([],1,{"closed_contours":2}))
        self.assertIn("fully closed",self.sw._topology_validation_message(["L1.start"],0,{"require_closed":True}))
        self.assertIsNone(self.sw._topology_validation_message([],1,{"closed_contours":1}))
