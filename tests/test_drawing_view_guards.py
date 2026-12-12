import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation.drawings import DrawingOperations
from test_v6 import FakeDrawingAutomation, FakeDrawingDoc, FakeDrawingView


class DrawingViewGuardTests(unittest.TestCase):
    def setUp(self):
        self.view = FakeDrawingView("Front")
        self.doc = FakeDrawingDoc(views={"Sheet1": [self.view]})
        self.sw = FakeDrawingAutomation(self.doc)
        p = patch("solidworks_mcp.automation.drawings.typed", return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def preload(self, path="model.sldprt"):
        return DrawingOperations._preload_drawing_model(self.sw, path)

    def app(self, modern=None, legacy=None):
        spec = NS()
        self.sw._sw_app = NS(GetOpenDocSpec=Mock(return_value=spec),
                              OpenDoc7=Mock(return_value=modern),
                              OpenDoc6=Mock(return_value=legacy))
        return spec

    def test_modern_preload(self):
        spec = self.app(modern=object())
        self.assertTrue(self.preload())
        self.assertTrue(spec.Silent)
        self.assertTrue(spec.ReadOnly)
        self.sw._sw_app.OpenDoc6.assert_not_called()

    def test_null_modern_fallback(self):
        self.app(legacy=object())
        self.assertTrue(self.preload())
        self.sw._sw_app.OpenDoc6.assert_called_once_with("model.sldprt",1,3,"",0,0)

    def test_assembly_preload(self):
        self.app(legacy=object())
        self.assertTrue(self.preload("model.SLDASM"))
        self.sw._sw_app.OpenDoc6.assert_called_once_with("model.SLDASM",2,3,"",0,0)

    def test_missing_specification(self):
        self.app(legacy=object())
        self.sw._sw_app.GetOpenDocSpec.return_value = None
        self.assertTrue(self.preload())
        self.sw._sw_app.OpenDoc7.assert_not_called()

    def test_modern_exception(self):
        self.app(legacy=object())
        self.sw._sw_app.OpenDoc7.side_effect = RuntimeError("modern")
        self.assertTrue(self.preload())

    def test_legacy_exception(self):
        self.app()
        self.sw._sw_app.OpenDoc6.side_effect = RuntimeError("legacy")
        self.assertFalse(self.preload())

    def test_both_null(self):
        self.app()
        self.assertFalse(self.preload())

    def test_preload_failure_blocks_view(self):
        with patch("solidworks_mcp.automation.drawings.os.path.exists", return_value=True), patch.object(self.sw,"_preload_drawing_model",return_value=False):
            self.assertFalse(self.sw.insert_drawing_view(model_path="model.sldprt")["success"])
        self.assertEqual(self.doc.calls, [])

    def test_explicit_model_success(self):
        with patch("solidworks_mcp.automation.drawings.os.path.exists", return_value=True):
            self.assertTrue(self.sw.insert_drawing_view(model_path="model.sldprt")["success"])
        self.assertEqual(len(self.sw.preloaded),1)

    def test_invalid_position(self):
        for x,y in [(float("nan"),1),(1,float("inf"))]:
            self.assertFalse(self.sw.insert_drawing_view(x=x,y=y)["success"])
        self.assertEqual(self.doc.calls,[])

    def test_invalid_insert_scale(self):
        for n,d in [(1,None),(None,1),(0,1),(1,-1),(float("inf"),1),(1,float("nan"))]:
            self.assertFalse(self.sw.insert_drawing_view(scale_numerator=n,scale_denominator=d)["success"])
        self.assertEqual(self.doc.calls,[])

    def test_invalid_existing_scale(self):
        for n,d in [(0,1),(1,0),(-1,1),(float("nan"),1),(1,float("inf")),("bad",1)]:
            self.assertFalse(self.sw.set_view_scale("Front",n,d)["success"])
        self.assertTrue(self.view.UseSheetScale)

    def test_scale_missing_readback(self):
        class View:
            UseSheetScale = True
            @property
            def ScaleRatio(self): return None
            @ScaleRatio.setter
            def ScaleRatio(self,value): pass
        self.assertFalse(self.sw._apply_view_scale(View(),1,2))

    def test_scale_short_readback(self):
        class View:
            UseSheetScale = True
            @property
            def ScaleRatio(self): return [1]
            @ScaleRatio.setter
            def ScaleRatio(self,value): pass
        self.assertFalse(self.sw._apply_view_scale(View(),1,2))

    def test_sheet_scale_still_enabled(self):
        class View:
            @property
            def UseSheetScale(self): return True
            @UseSheetScale.setter
            def UseSheetScale(self,value): pass
        self.assertFalse(self.sw._apply_view_scale(View(),1,2))

    def test_scale_mismatch(self):
        class View:
            UseSheetScale = True
            @property
            def ScaleRatio(self): return [1,3]
            @ScaleRatio.setter
            def ScaleRatio(self,value): pass
        self.assertFalse(self.sw._apply_view_scale(View(),1,2))

    def test_insert_scale_failure_reports_mutation(self):
        with patch.object(self.sw,"_apply_view_scale",return_value=False):
            result=self.sw.insert_drawing_view(scale_numerator=1,scale_denominator=2)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])

    def test_partial_standard_views(self):
        self.doc.next_views=[FakeDrawingView("Only one")]
        self.assertFalse(self.sw.insert_standard_views()["success"])

    def test_standard_view_exception(self):
        self.doc.Create3rdAngleViews2=Mock(side_effect=RuntimeError("failed"))
        self.assertFalse(self.sw.insert_standard_views()["success"])

    def test_single_view_exception(self):
        self.doc.CreateDrawViewFromModelView3=Mock(side_effect=RuntimeError("failed"))
        self.assertFalse(self.sw.insert_drawing_view()["success"])

    def test_section_selection_false(self):
        self.doc.SketchManager.CreateLine=Mock(return_value=NS(Select4=Mock(return_value=False)))
        result=self.sw.insert_section_view("Front",[0,0],[10,0],100,100)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])
        self.assertFalse(any(c[0]=="CreateSectionViewAt5" for c in self.doc.calls))

    def test_section_selection_exception(self):
        self.doc.SketchManager.CreateLine=Mock(return_value=NS(Select4=Mock(side_effect=RuntimeError("select"))))
        self.assertFalse(self.sw.insert_section_view("Front",[0,0],[10,0],100,100)["success"])

    def test_detail_selection_false(self):
        self.doc.SketchManager.CreateCircleByRadius=Mock(return_value=NS(Select4=Mock(return_value=False)))
        result=self.sw.insert_detail_view("Front",[10,10],5,100,100)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])
        self.assertFalse(any(c[0]=="CreateDetailViewAt3" for c in self.doc.calls))

    def test_detail_selection_exception(self):
        self.doc.SketchManager.CreateCircleByRadius=Mock(return_value=NS(Select4=Mock(side_effect=RuntimeError("select"))))
        self.assertFalse(self.sw.insert_detail_view("Front",[10,10],5,100,100)["success"])

    def test_section_line_exception(self):
        self.doc.SketchManager.CreateLine=Mock(side_effect=RuntimeError("line"))
        self.assertFalse(self.sw.insert_section_view("Front",[0,0],[10,0],100,100)["success"])

    def test_detail_circle_exception(self):
        self.doc.SketchManager.CreateCircleByRadius=Mock(side_effect=RuntimeError("circle"))
        self.assertFalse(self.sw.insert_detail_view("Front",[10,10],5,100,100)["success"])

    def test_section_api_exception(self):
        self.doc.CreateSectionViewAt5=Mock(side_effect=RuntimeError("section"))
        self.assertFalse(self.sw.insert_section_view("Front",[0,0],[10,0],100,100)["success"])

    def test_detail_api_exception(self):
        self.doc.CreateDetailViewAt3=Mock(side_effect=RuntimeError("detail"))
        self.assertFalse(self.sw.insert_detail_view("Front",[10,10],5,100,100)["success"])

    def test_missing_section_endpoints(self):
        self.assertFalse(self.sw.insert_section_view("Front",[],[10,0],100,100)["success"])

    def test_empty_view_listing(self):
        self.doc.GetViews=lambda: None
        self.assertEqual(self.sw.list_drawing_views()["data"]["views"],[])
