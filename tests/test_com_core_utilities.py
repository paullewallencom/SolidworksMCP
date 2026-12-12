import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import com_utils as cu


class CoreUtilitiesTests(unittest.TestCase):
    def test_none_default(self):
        self.assertEqual(cu.com_get(None,"X",default=42),42)

    def test_none_raises(self):
        with self.assertRaises(ValueError):
            cu.com_get(None,"X")

    def test_callable_property(self):
        class Dispatch:
            def __call__(self):
                raise AssertionError("COM property must not be invoked")
        value = Dispatch()
        self.assertIs(cu.com_get(NS(X=value),"X"),value)

    def test_method_arguments(self):
        self.assertEqual(cu.com_get(NS(X=lambda a,b:a+b),"X",2,3),5)

    def test_flag_as_method(self):
        class Dynamic:
            flagged = False
            def _FlagAsMethod(self,name):
                self.flagged = True
            @property
            def X(self):
                if not self.flagged:
                    raise RuntimeError("property failure")
                return lambda a:a+1
        self.assertEqual(cu.com_get(Dynamic(),"X",4),5)

    def test_flag_failure_preserves_original(self):
        class Dynamic:
            def _FlagAsMethod(self,name):
                raise RuntimeError("fallback")
            @property
            def X(self):
                raise ValueError("original")
        with self.assertRaisesRegex(ValueError,"original"):
            cu.com_get(Dynamic(),"X")

    def test_missing_default(self):
        self.assertIsNone(cu.com_get(NS(),"X",default=None))

    def test_observer_failure(self):
        with patch.object(cu,"_com_observer",Mock(side_effect=RuntimeError("observer"))):
            self.assertEqual(cu.com_get(NS(X=7),"X"),7)

    def test_adapter(self):
        observer = Mock()
        with patch.object(cu,"_com_observer",None):
            adapter = cu.ComAdapter(observer)
            self.assertEqual(adapter.read(NS(X=3),"X"),3)
            self.assertEqual(adapter.call_verified(NS(X=lambda:4),"X",verifier=lambda v:v==4),4)
            with self.assertRaises(RuntimeError):
                adapter.call_verified(NS(X=lambda:4),"X",verifier=lambda v:False)
        observer.assert_any_call("read","X")

    def test_adapter_observer_failure(self):
        adapter = cu.ComAdapter(Mock(side_effect=RuntimeError("observer")))
        self.assertEqual(adapter.read(NS(X=3),"X"),3)

    def test_face_count_invalid(self):
        self.assertEqual(cu.feature_face_count(NS(GetFaces=42)),0)

    def test_variants(self):
        with patch.object(cu,"VARIANT",side_effect=lambda kind,value:(kind,value)):
            self.assertEqual(cu.null_dispatch(),(cu.pythoncom.VT_DISPATCH,None))
            self.assertEqual(cu.out_i4("3"),(cu.pythoncom.VT_BYREF|cu.pythoncom.VT_I4,3))
            self.assertEqual(cu.array_r8([1,"2"]),(cu.pythoncom.VT_ARRAY|cu.pythoncom.VT_R8,[1.,2.]))
            self.assertEqual(cu.array_string([1,"a"]),(cu.pythoncom.VT_ARRAY|cu.pythoncom.VT_BSTR,["1","a"]))
            self.assertEqual(cu.array_dispatch(iter([1,2])),(cu.pythoncom.VT_ARRAY|cu.pythoncom.VT_DISPATCH,[1,2]))

    def test_typed_success(self):
        raw = object()
        wrapper = Mock(return_value="wrapped")
        with patch.object(cu,"get_typed_module",return_value=NS(IFoo=wrapper)):
            self.assertEqual(cu.typed(NS(_oleobj_=raw),"IFoo"),"wrapped")
        wrapper.assert_called_once_with(raw)

    def test_typed_unavailable(self):
        with patch.object(cu,"get_typed_module",return_value=None):
            self.assertIsNone(cu.typed(object(),"IFoo"))

    def test_typed_bad_interface(self):
        with patch.object(cu,"get_typed_module",return_value=NS()):
            self.assertIsNone(cu.typed(object(),"IFoo"))

    def test_modeler_success(self):
        with patch.object(cu,"typed",return_value=NS(GetModeler=lambda:"modeler")):
            self.assertEqual(cu.get_modeler(object()),"modeler")

    def test_modeler_failure(self):
        with patch.object(cu,"typed",return_value=NS(GetModeler=Mock(side_effect=RuntimeError("COM")))):
            self.assertIsNone(cu.get_modeler(object()))

    def test_select_id_failure(self):
        doc = NS(Extension=NS(SelectByID2=Mock(side_effect=RuntimeError("COM"))))
        self.assertFalse(cu.select_by_id2(doc,"Face","FACE"))

    def test_select_ray_arguments(self):
        select = Mock(return_value=True)
        doc = NS(Extension=NS(SelectByRay=select))
        self.assertTrue(cu.select_by_ray(doc,(1,2,3),(0,3,4),mark=32,append=True))
        select.assert_called_once_with(1,2,3,0.,.6,.8,1e-5,2,True,32,0)

    def test_select_ray_invalid(self):
        select = Mock()
        doc = NS(Extension=NS(SelectByRay=select))
        for origin,direction,radius in [
            ((0,0),(1,0,0),1),((math.nan,0,0),(1,0,0),1),
            ((0,0,0),(0,0,0),1),((0,0,0),(1,0,0),0),
            ((0,0,0),(1,0,0),math.inf)]:
            with self.subTest(origin=origin,direction=direction,radius=radius):
                self.assertFalse(cu.select_by_ray(doc,origin,direction,radius_m=radius))
        select.assert_not_called()

    def test_select_ray_exception(self):
        doc = NS(Extension=NS(SelectByRay=Mock(side_effect=RuntimeError("COM"))))
        self.assertFalse(cu.select_by_ray(doc,(0,0,0),(1,0,0)))

    def test_select_data_mark(self):
        data = NS(Mark=0)
        doc = NS(SelectionManager=NS(CreateSelectData=lambda:data))
        self.assertIs(cu.create_select_data(doc,32),data)
        self.assertEqual(data.Mark,32)

    def test_select_data_rejected_mark(self):
        class Data:
            @property
            def Mark(self):
                return 0
            @Mark.setter
            def Mark(self,value):
                pass
        doc = NS(SelectionManager=NS(CreateSelectData=lambda:Data()))
        self.assertIsNone(cu.create_select_data(doc,32))

    def test_select_data_exception(self):
        doc = NS(SelectionManager=NS(CreateSelectData=lambda:object()))
        self.assertIsNone(cu.create_select_data(doc,32))

    def test_normalize_large(self):
        self.assertEqual(cu.normalize((1e300,0,0)),(1.,0.,0.))

    def test_normalize_invalid(self):
        for v in [(0,0,0),(math.nan,0,0),(math.inf,0,0),(1,0,0,0)]:
            with self.subTest(v=v), self.assertRaises(ValueError):
                cu.normalize(v)

    def test_transform_scale_translation(self):
        data = [1,0,0,0,1,0,0,0,1,10,20,30,2,0,0,0]
        self.assertEqual(cu.transform_point(data,(1,2,3)),(12,24,36))

    def test_transform_rotation(self):
        data = [0,1,0,-1,0,0,0,0,1,0,0,0,1,0,0,0]
        self.assertEqual(cu.transform_point(data,(1,0,0)),(0,1,0))

    def test_orientation_vertical(self):
        data = cu.build_view_orientation_data((0,1,0))
        r,u,t = data[0:9:3],data[1:9:3],data[2:9:3]
        self.assertAlmostEqual(cu.dot(r,u),0)
        self.assertAlmostEqual(cu.dot(u,t),0)
        self.assertEqual(cu.cross(r,u),tuple(t))

    def test_orientation_parallel_up(self):
        with self.assertRaises(ValueError):
            cu.build_view_orientation_data((0,1,0),(0,1,0))
