import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeSolidAutomation
from test_body_enumeration import EnumerationBody, EnumerationDoc


class MeasurementGuardTests(unittest.TestCase):
    def setUp(self):
        self.doc=EnumerationDoc([EnumerationBody("Rail",bbox=(0,0,0,1,2,3))])
        self.sw=FakeSolidAutomation(self.doc)

    def mass(self, **fields):
        self.doc.Extension=NS(CreateMassProperty=lambda: NS(**fields))
        return self.sw.get_mass_properties(include_moments=True)

    def test_nonfinite_mass(self):
        for key in ("Mass","Volume","SurfaceArea","Density"):
            for value in (float("nan"),float("inf")):
                self.assertFalse(self.mass(**{key:value})["success"])

    def test_negative_mass(self):
        for key in ("Mass","Volume","SurfaceArea","Density"):
            self.assertFalse(self.mass(**{key:-1})["success"])

    def test_no_measurements(self):
        self.assertFalse(self.mass()["success"])

    def test_invalid_center(self):
        for value in ((1,2),(1,2,float("nan"))):
            self.assertFalse(self.mass(CenterOfMass=value)["success"])

    def test_invalid_moments(self):
        for value in ((1,2),(1,2,-1),(1,2,float("inf"))):
            self.assertFalse(self.mass(PrincipleMomentsOfInertia=value)["success"])

    def test_invalid_axes(self):
        self.assertFalse(self.mass(PrincipleAxesOfInertia=(1,2,3))["success"])

    def test_valid_axes_and_tensor(self):
        axes=(1,0,0,0,1,0,0,0,1)
        result=self.mass(Mass=1,PrincipleAxesOfInertia=axes,GetMomentOfInertia=lambda kind: axes)
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["principal_axes"],list(axes))
        self.assertEqual(result["data"]["inertia_tensor_at_com_kg_m2"],list(axes))

    def test_hidden_setter_failure(self):
        class Props:
            Mass=1
            @property
            def IncludeHiddenBodiesOrComponents(self): return False
        self.doc.Extension=NS(CreateMassProperty=lambda: Props())
        self.assertFalse(self.sw.get_mass_properties(include_hidden=True)["success"])

    def test_hidden_setter_ignored(self):
        class Props:
            Mass=1
            @property
            def IncludeHiddenBodiesOrComponents(self): return False
            @IncludeHiddenBodiesOrComponents.setter
            def IncludeHiddenBodiesOrComponents(self,value): pass
        self.doc.Extension=NS(CreateMassProperty=lambda: Props())
        self.assertFalse(self.sw.get_mass_properties(include_hidden=True)["success"])

    def test_part_invalid_boxes(self):
        for box in (None,(),(0,0,0,1,2),(0,0,0,1,2,float("nan")),(1,0,0,0,2,3)):
            body=NS(Name="Broken",GetBodyBox=lambda: box)
            with patch.object(self.sw,"_get_solid_bodies",return_value=[body]):
                self.assertFalse(self.sw.get_bounding_box()["success"])

    def test_part_partial_bounds_rejected(self):
        good=NS(Name="Good",GetBodyBox=lambda: (0,0,0,1,2,3))
        bad=NS(Name="Bad",GetBodyBox=lambda: None)
        with patch.object(self.sw,"_get_solid_bodies",return_value=[good,bad]):
            self.assertFalse(self.sw.get_bounding_box()["success"])
            self.assertTrue(self.sw.get_bounding_box(names=["Good"])["success"])

    def assembly(self, *components):
        self.doc.doc_type=2
        self.doc.GetComponents=lambda top: components
        return patch("solidworks_mcp.automation.config_properties.typed",return_value=None)

    def test_assembly_invalid_boxes(self):
        for box in (None,(0,0,0,1,2),(0,0,0,1,2,float("inf")),(1,0,0,0,2,3)):
            with self.assembly(NS(Name2="Bad",IsSuppressed=False,GetBox=lambda *args: box)):
                self.assertFalse(self.sw.get_bounding_box()["success"])

    def test_assembly_requested_suppressed(self):
        with self.assembly(NS(Name2="Good",IsSuppressed=False,GetBox=lambda *args:(0,0,0,1,2,3)),
                           NS(Name2="Spare",IsSuppressed=True)):
            self.assertFalse(self.sw.get_bounding_box(names=["Good","Spare"])["success"])

    def test_assembly_empty(self):
        with self.assembly():
            self.assertFalse(self.sw.get_bounding_box()["success"])

    def test_assembly_filtered(self):
        with self.assembly(NS(Name2="Good",IsSuppressed=False,GetBox=lambda *args:(0,0,0,1,2,3)),
                           NS(Name2="Other",IsSuppressed=False)):
            self.assertTrue(self.sw.get_bounding_box(names=["Good"])["success"])

    def test_standard_rebuild(self):
        self.doc.EditRebuild3=lambda: True
        self.assertTrue(self.sw.rebuild_document()["success"])

    def test_forced_rebuild(self):
        calls=[]
        self.doc.ForceRebuild3=lambda top: calls.append(top) or True
        self.assertTrue(self.sw.rebuild_document(force=True)["success"])
        self.assertEqual(calls,[False])

    def test_failed_rebuild(self):
        self.doc.EditRebuild3=lambda: False
        self.doc.ForceRebuild3=lambda top: False
        for force in (False,True):
            self.assertFalse(self.sw.rebuild_document(force=force)["success"])

    def test_material_wrong_document(self):
        self.doc.doc_type=2
        self.assertFalse(self.sw.get_material()["success"])
        self.assertFalse(self.sw.set_material("Steel")["success"])

    def test_material_set_exception(self):
        self.doc.SetMaterialPropertyName2=Mock(side_effect=RuntimeError("write"))
        self.assertFalse(self.sw.set_material("Steel")["success"])

    def test_missing_equation_manager_list(self):
        self.doc.GetEquationMgr=lambda: None
        self.assertEqual(self.sw.list_equations()["data"]["equations"],[])

    def test_document_errors_propagate(self):
        err={"success":False,"message":"no document"}
        self.sw.get_active_doc=lambda: (None,err)
        for call in self.operations():
            self.assertEqual(call(),err)

    def test_document_exceptions(self):
        self.sw.get_active_doc=Mock(side_effect=RuntimeError("lost document"))
        for call in self.operations():
            with self.subTest(call=call):
                self.assertFalse(call()["success"])

    def operations(self):
        return [self.sw.list_configurations,lambda:self.sw.activate_configuration("Default"),
                self.sw.list_custom_properties,lambda:self.sw.set_custom_property("A","B"),
                lambda:self.sw.delete_custom_property("A"),self.sw.get_material,
                lambda:self.sw.set_material("Steel"),lambda:self.sw.get_dimension("D1"),
                lambda:self.sw.set_dimension("D1",1),self.sw.list_equations,
                lambda:self.sw.add_equation("x"),lambda:self.sw.set_equation(0,"x"),
                lambda:self.sw.delete_equation(0),self.sw.get_mass_properties,
                self.sw.get_bounding_box,self.sw.rebuild_document]
