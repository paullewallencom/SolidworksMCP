import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeDrawingAutomation, FakeDrawingDoc, FakeDrawingView


class DrawingAnnotationGuardTests(unittest.TestCase):
    def setUp(self):
        self.view = FakeDrawingView("Front")
        self.doc = FakeDrawingDoc(views={"Sheet1": [self.view]})
        self.sw = FakeDrawingAutomation(self.doc)
        self.doc.ClearSelection2 = Mock(return_value=True)
        self.count = 0
        self.view.GetAnnotationCount = lambda: self.count
        p = patch("solidworks_mcp.automation.drawings.typed", return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def dimension(self, **kw):
        return self.sw.add_drawing_dimension([[1,2],[3,4]], 10, 20, **kw)

    def note(self, annotation=None, text="hello"):
        self.doc.InsertNote = lambda value: NS(GetAnnotation=lambda: annotation, GetText=lambda: text)
        return self.sw.insert_drawing_note("hello", 10, 20)

    def test_nonfinite_selection(self):
        with patch("solidworks_mcp.automation.drawings.select_by_id2") as select:
            for point in ([float("nan"),1],[1,float("inf")]):
                self.assertFalse(self.sw._select_sheet_point(self.doc,point,"EDGE"))
            select.assert_not_called()

    def test_bad_selection_point(self):
        for point in (None,[],["bad",1]):
            self.assertFalse(self.sw._select_sheet_point(self.doc,point,"EDGE"))

    def test_dimension_partial_selection(self):
        with patch.object(self.sw,"_select_sheet_point",side_effect=[True,False]):
            self.assertFalse(self.dimension()["success"])
        self.assertEqual(self.doc.ClearSelection2.call_count,2)

    def test_center_partial_selection(self):
        self.doc.InsertCenterMark2 = Mock()
        with patch.object(self.sw,"_select_sheet_point",side_effect=[True,False]):
            result=self.sw.insert_center_marks([[1,2],[3,4]])
        self.assertFalse(result["success"])
        self.doc.InsertCenterMark2.assert_not_called()
        self.assertEqual(self.doc.ClearSelection2.call_count,2)

    def test_center_no_selection(self):
        with patch.object(self.sw,"_select_sheet_point",return_value=False):
            self.assertFalse(self.sw.insert_center_marks([[1,2]])["success"])

    def test_note_missing_annotation(self):
        result=self.note()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])

    def test_note_position_failure(self):
        result=self.note(NS(SetPosition=lambda *args: False))
        self.assertFalse(result["success"])
        self.assertFalse(result["data"]["positioned"])

    def test_note_text_unknown(self):
        result=self.note(NS(SetPosition=lambda *args: True),None)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])

    def test_note_text_mismatch(self):
        self.assertFalse(self.note(NS(SetPosition=lambda *args: True),"other")["success"])

    def test_note_success(self):
        self.assertTrue(self.note(NS(SetPosition=lambda *args: True))["success"])

    def test_note_null(self):
        self.doc.InsertNote=lambda text: None
        self.assertFalse(self.sw.insert_drawing_note("hello",1,2)["success"])

    def test_note_leader_miss(self):
        with patch.object(self.sw,"_select_sheet_point",return_value=False):
            self.assertFalse(self.sw.insert_drawing_note("hello",1,2,leader_point=[3,4])["success"])

    def test_bom_exception(self):
        self.view.InsertBomTable4=Mock(side_effect=RuntimeError("bom"))
        self.assertFalse(self.sw.insert_bom_table()["success"])

    def test_bom_unknown_counts(self):
        self.view.bom_table=NS()
        result=self.sw.insert_bom_table()
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["row_count"])

    def test_annotations_invalid_return(self):
        self.doc.InsertModelAnnotations3=lambda *args: 42
        self.assertFalse(self.sw.insert_model_annotations()["success"])

    def test_annotations_exception(self):
        self.doc.InsertModelAnnotations3=Mock(side_effect=RuntimeError("annotations"))
        self.assertFalse(self.sw.insert_model_annotations()["success"])

    def test_balloon_exception(self):
        self.doc.AutoBalloon3=Mock(side_effect=RuntimeError("balloon"))
        self.assertFalse(self.sw.insert_balloons()["success"])

    def test_center_exception(self):
        self.doc.InsertCenterMark2=Mock(side_effect=RuntimeError("center"))
        with patch.object(self.sw,"_select_sheet_point",return_value=True):
            self.assertFalse(self.sw.insert_center_marks([[1,2]])["success"])

    def test_annotation_count_unknown(self):
        self.view.GetAnnotationCount=lambda: None
        self.assertEqual(self.sw._view_annotation_count(self.view),0)

    def test_annotation_details(self):
        annotation=NS(GetPosition=lambda: [1,2],GetType=lambda: 4,
                      GetName=lambda: "D1",GetSpecificAnnotation=lambda: NS(
                          GetText=lambda: "dimension",GetDimension=lambda: NS(
                              GetSystemValue2=lambda config: 0.01,FullName="D1@Sketch1")))
        info=self.sw._annotation_info(annotation)
        self.assertEqual(info["value"],0.01)
        self.assertEqual(info["dimension"],"D1@Sketch1")

    def test_annotation_filter(self):
        self.view.GetAnnotations=lambda: [NS(GetType=lambda: 6),NS(GetType=lambda: 4)]
        result=self.sw.list_drawing_annotations(annotation_type="note")
        self.assertEqual(result["data"]["total"],1)

    def test_dimension_invalid_placement(self):
        for value in (float("nan"),float("inf"),-float("inf")):
            self.assertFalse(self.sw.add_drawing_dimension([[1,2]],value,10)["success"])
        self.doc.ClearSelection2.assert_not_called()
        self.assertEqual(self.view.bom_calls,[])

    def test_note_invalid_placement(self):
        for value in (float("nan"),float("inf"),-float("inf")):
            self.assertFalse(self.sw.insert_drawing_note("hello",10,value)["success"])
        self.doc.ClearSelection2.assert_not_called()
        self.assertEqual(self.view.bom_calls,[])

    def test_bom_invalid_placement(self):
        for value in (float("nan"),float("inf"),-float("inf")):
            self.assertFalse(self.sw.insert_bom_table(x=value)["success"])
        self.doc.ClearSelection2.assert_not_called()
        self.assertEqual(self.view.bom_calls,[])

    def test_dimension_missing_view(self):
        self.assertFalse(self.dimension(view_name="missing")["success"])

    def test_note_missing_view(self):
        self.assertFalse(self.sw.insert_drawing_note("hello",1,2,view_name="missing")["success"])

    def test_center_missing_view(self):
        self.assertFalse(self.sw.insert_center_marks([[1,2]],view_name="missing")["success"])

    def test_balloon_missing_view(self):
        self.assertFalse(self.sw.insert_balloons(view_name="missing")["success"])

    def test_bom_missing_view(self):
        self.assertFalse(self.sw.insert_bom_table(view_name="missing")["success"])

    def test_annotations_missing_view(self):
        self.assertFalse(self.sw.list_drawing_annotations(view_name="missing")["success"])
