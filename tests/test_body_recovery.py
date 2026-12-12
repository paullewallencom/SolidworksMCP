import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import bodies as bo
from test_v6 import FakeSolidAutomation


class BodyRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.a=NS(Name="A",Visible=True,Select2=Mock(return_value=True))
        self.b=NS(Name="B",Visible=True,Select2=Mock(return_value=True))
        self.doc.bodies=[self.a,self.b]
        self.doc.GraphicsRedraw2=Mock()
        for name,value in [("typed",None),("create_select_data",None),("VARIANT",None)]:
            p=patch.object(bo,name,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def operations(self):
        return [("list_bodies",()),("set_body_visibility",("A",False)),("rename_body",("A","C")),("set_body_transparency",("A",.5)),("set_body_color",("A",[1,0,0])),("body_volume",()),("check_clearance",("A","B"))]

    def test_disconnected(self):
        error={"success":False}
        self.sw.get_active_doc=lambda:(None,error)
        for name,args in self.operations():
            self.assertIs(getattr(self.sw,name)(*args),error)

    def test_outer_exceptions(self):
        self.sw.get_active_doc=Mock(side_effect=RuntimeError("COM"))
        for name,args in self.operations():
            self.assertFalse(getattr(self.sw,name)(*args)["success"])

    def test_nonpart(self):
        self.doc.GetType=lambda:2
        self.assertFalse(self.sw.list_bodies()["success"])

    def test_body_enumeration_exception(self):
        self.doc.GetBodies2=Mock(side_effect=RuntimeError("bodies"))
        self.assertEqual(self.sw._get_solid_bodies(self.doc),[])

    def test_empty_body_enumeration(self):
        self.doc.bodies=[]
        self.assertEqual(self.sw._get_solid_bodies(self.doc,False),[])

    def test_typed_body_info(self):
        wrapped=NS(Name="Typed",Visible=False,GetFaceCount=6,GetBodyBox=[0,0,0,.01,.02,.03])
        bo.typed.return_value=wrapped
        result=self.sw._body_info(self.a,"mm")
        self.assertEqual(result["bbox"]["max"],[10,20,30])
        self.assertFalse(result["visible"])

    def test_body_info_read_errors(self):
        with patch.object(bo,"com_get",side_effect=["A",True,RuntimeError("faces"),RuntimeError("box")]):
            result=self.sw._body_info(self.a)
        self.assertIsNone(result["face_count"])
        self.assertIsNone(result["bbox"])

    def test_missing_bodies(self):
        for name,args in [("set_body_visibility",("X",False)),("rename_body",("X","C")),("set_body_transparency",("X",.5)),("set_body_color",("X",[1,0,0])),("body_volume",("X",)),("check_clearance",("X","B"))]:
            result=getattr(self.sw,name)(*args)
            self.assertFalse(result["success"])
            self.assertEqual(result["data"]["existing_bodies"],["A","B"])

    def test_visibility_silent_rejection(self):
        self.a.HideBody=Mock()
        self.doc.GraphicsRedraw2.side_effect=RuntimeError("redraw")
        self.assertFalse(self.sw.set_body_visibility("A",False)["success"])

    def test_visibility_missing_readback(self):
        del self.a.Visible
        self.a.HideBody=Mock()
        self.assertTrue(self.sw.set_body_visibility("A",True)["success"])

    def test_rename_empty_and_collision(self):
        for name in ("","  ","B"):
            self.assertFalse(self.sw.rename_body("A",name)["success"])
        self.assertEqual(self.a.Name,"A")

    def test_rename_same_name(self):
        self.assertTrue(self.sw.rename_body("A","A")["success"])

    def test_rename_readback_failure(self):
        self.sw._find_body=Mock(side_effect=[self.a,None,None])
        self.assertFalse(self.sw.rename_body("A","C")["success"])

    def test_material_invalid_and_short(self):
        self.a.MaterialPropertyValues2=["bad"]
        self.assertIsNone(self.sw._read_material_props(self.a))
        self.a.MaterialPropertyValues2=[.2,.3]
        self.assertEqual(self.sw._read_material_props(self.a),[.2,.3]+[0.0]*7)

    def test_material_write_missing_readback(self):
        self.doc.GraphicsRedraw2.side_effect=RuntimeError("redraw")
        result=self.sw._write_material_props(self.doc,self.a,[.5]*9)
        self.assertFalse(result["verified"])

    def test_transparency_default_and_failed_write(self):
        self.sw._write_material_props=Mock(return_value={"verified":False})
        self.assertFalse(self.sw.set_body_transparency("A",2)["success"])
        props=self.sw._write_material_props.call_args.args[2]
        self.assertEqual(props[:3],bo.DEFAULT_MATERIAL_PROPS[:3])
        self.assertEqual(props[7],1)

    def test_color_default_and_failed_write(self):
        self.sw._write_material_props=Mock(return_value={"verified":False})
        self.assertFalse(self.sw.set_body_color("A",[255,128,0],.4)["success"])
        self.assertAlmostEqual(self.sw._write_material_props.call_args.args[2][1],128/255)

    def test_invalid_rgb(self):
        self.assertFalse(self.sw.set_body_color("A",[1,2])["success"])

    def test_mass_typed_fallback(self):
        bo.typed.return_value=NS(GetMassProperties=lambda density:[0,0,0,1e-6,1e-4])
        self.assertAlmostEqual(self.sw._body_mass_props(self.a,"mm")["volume"],1000)

    def test_mass_typed_failure(self):
        bo.typed.return_value=NS(GetMassProperties=Mock(side_effect=RuntimeError("mass")))
        self.assertIsNone(self.sw._body_mass_props(self.a,"mm"))

    def test_mass_initial_exception(self):
        with patch.object(bo,"com_get",side_effect=RuntimeError("mass")):
            self.assertIsNone(self.sw._body_mass_props(self.a,"mm"))

    def test_volume_unavailable(self):
        result=self.sw.body_volume("A")
        self.assertIn("error",result["data"]["bodies"][0])

    def test_clearance_measure_creation_failure(self):
        bo.typed.return_value=NS(CreateMeasure=Mock(side_effect=RuntimeError("measure")))
        self.sw._intersect_bodies=Mock(return_value=None)
        self.assertFalse(self.sw.check_clearance("A","B")["success"])

    def test_clearance_calculation_failure(self):
        bo.typed.return_value=NS(CreateMeasure=lambda:NS(Calculate=Mock(side_effect=RuntimeError("calc"))))
        self.sw._intersect_bodies=Mock(return_value=None)
        self.assertFalse(self.sw.check_clearance("A","B")["success"])

    def test_clearance_selection_and_intersection_exception(self):
        self.a.Select2.side_effect=RuntimeError("select")
        self.sw._intersect_bodies=Mock(side_effect=RuntimeError("intersect"))
        self.assertFalse(self.sw.check_clearance("A","B")["success"])

    def test_clearance_unknown_distance(self):
        self.sw._intersect_bodies=Mock(return_value={"volume":0,"bbox":None})
        result=self.sw.check_clearance("A","B",min_clearance=1)
        self.assertFalse(result["success"])
        self.assertIsNone(result["data"]["clearance_ok"])

    def test_clearance_overlap_without_threshold(self):
        self.sw._intersect_bodies=Mock(return_value={"volume":1,"bbox":None})
        result=self.sw.check_clearance("A","B")
        self.assertTrue(result["success"])
        self.assertTrue(result["data"]["interference"])

    def test_copy_fallback_and_failure(self):
        body=NS(Copy2=Mock(side_effect=RuntimeError("copy2")),Copy=Mock(return_value=self.a))
        self.assertIs(self.sw._copy_body(body),self.a)
        body.Copy.side_effect=RuntimeError("copy")
        self.assertIsNone(self.sw._copy_body(body))

    def test_intersection_copy_failure(self):
        self.sw._copy_body=Mock(return_value=None)
        self.assertIsNone(self.sw._intersect_bodies(self.a,self.b,1))

    def test_intersection_typed_exception(self):
        self.sw._copy_body=Mock(return_value=self.a)
        bo.typed.return_value=NS(Operations2=Mock(side_effect=RuntimeError("op")))
        self.assertIsNone(self.sw._intersect_bodies(self.a,self.b,1))

    def test_intersection_dynamic_exception(self):
        self.sw._copy_body=Mock(return_value=self.a)
        self.a.Operations2=Mock(side_effect=RuntimeError("op"))
        self.assertIsNone(self.sw._intersect_bodies(self.a,self.b,1))

    def test_intersection_typed_error_empty_result(self):
        self.sw._copy_body=Mock(return_value=self.a)
        bo.typed.return_value=NS(Operations2=lambda *args:([],2))
        self.assertEqual(self.sw._intersect_bodies(self.a,self.b,1),{"volume":0.0,"bbox":None})

    def test_intersection_invalid_result_volume(self):
        self.a.GetMassProperties=lambda density:[0,0,0,1]
        self.b.GetMassProperties=lambda density:[0,0,0,1]
        self.sw._copy_body=Mock(return_value=self.a)
        bo.typed.return_value=NS(Operations2=lambda *args:[NS(GetMassProperties=lambda density:[0,0,0,2])])
        self.assertIsNone(self.sw._intersect_bodies(self.a,self.b,1))


class BodyCompletionTests(unittest.TestCase):
    setUp=BodyRecoveryTests.setUp

    def test_clearance_rejected_selection(self):
        self.b.Select2.return_value=False
        self.doc.ClearSelection2=Mock()
        self.sw._intersect_bodies=Mock(return_value=None)
        result=self.sw.check_clearance("A","B")
        self.assertFalse(result["success"])
        bo.typed.assert_not_called()
        self.assertEqual(self.doc.ClearSelection2.call_count,2)

    def test_clearance_missing_interference_readback(self):
        bo.typed.return_value=NS(CreateMeasure=lambda:NS(Calculate=lambda arg:True,Distance=.002))
        self.sw._intersect_bodies=Mock(return_value=None)
        result=self.sw.check_clearance("A","B",unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["min_distance"],2)
        self.assertIsNone(result["data"]["interference"])

    def test_intersection_source_volume_conversion_failure(self):
        self.a.GetMassProperties=lambda density:[0,0,0,"invalid"]
        self.b.GetMassProperties=lambda density:[0,0,0,1]
        self.sw._copy_body=Mock(return_value=self.a)
        rb=NS(GetMassProperties=lambda density:[0,0,0,.5])
        bo.typed.return_value=NS(Operations2=lambda *args:[rb])
        self.assertEqual(self.sw._intersect_bodies(self.a,self.b,1),{"volume":.5,"bbox":None})

    def test_intersection_missing_result_mass(self):
        self.sw._copy_body=Mock(return_value=self.a)
        rb=NS(GetMassProperties=lambda density:None,GetBodyBox=[0,0,0,1,2,3])
        bo.typed.return_value=NS(Operations2=lambda *args:[rb])
        self.assertEqual(self.sw._intersect_bodies(self.a,self.b,1),{"volume":0.0,"bbox":{"min":[0,0,0],"max":[1,2,3]}})

    def test_intersection_invalid_result_mass_and_box(self):
        self.sw._copy_body=Mock(return_value=self.a)
        rb=NS(GetMassProperties=lambda density:[0,0,0,"invalid"],GetBodyBox=object())
        bo.typed.return_value=NS(Operations2=lambda *args:[rb])
        self.assertEqual(self.sw._intersect_bodies(self.a,self.b,1),{"volume":0.0,"bbox":None})
