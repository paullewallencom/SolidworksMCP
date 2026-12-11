import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeSolidAutomation


class ParametricRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.feature=NS(Name="Sketch1")
        self.doc.ClearSelection2=Mock()
        self.doc.Extension.DeleteSelection2=Mock(return_value=True)
        self.add_dimension=Mock(return_value=NS(GetDimension2=lambda i:None))
        self.doc.AddDimension2=lambda *args:self.add_dimension(*args)

    def batch(self,requests=None,**kwargs):
        with patch.object(self.sw,"_find_sketch_feature",return_value=self.feature),patch.object(self.sw,"_activate_sketch_feature",return_value=True),patch.object(self.sw,"_dimension_position_model_m",return_value=(0,0,0)),patch.object(self.sw,"_select_com_object",return_value=True),patch("solidworks_mcp.automation.com_utils.detect_modal_dialog",return_value={"modal":False}):
            return self.sw.add_dimensions_batch("Sketch1",requests or [{}],suppress_modify_dialog=False,**kwargs)

    def test_failed_dimension_is_deleted(self):
        result=self.batch()
        self.assertFalse(result["success"])
        self.doc.Extension.DeleteSelection2.assert_called_once_with(0)

    def test_rollback_disabled(self):
        self.assertFalse(self.batch(rollback_on_failure=False)["success"])
        self.doc.Extension.DeleteSelection2.assert_not_called()

    def test_delete_failure(self):
        self.doc.Extension.DeleteSelection2.return_value=False
        self.assertFalse(self.batch()["success"])
        self.doc.Extension.DeleteSelection2.assert_called_once()

    def test_delete_exception(self):
        self.doc.Extension.DeleteSelection2.side_effect=RuntimeError("COM")
        self.assertFalse(self.batch()["success"])

    def test_missing_display(self):
        self.add_dimension.return_value=None
        self.assertFalse(self.batch()["success"])
        self.doc.Extension.DeleteSelection2.assert_not_called()

    def good_display(self):
        return NS(GetDimension2=lambda i:NS(SystemValue=0,FullName="D1",DrivenState=2))

    def test_second_dimension_failure(self):
        self.add_dimension.side_effect=[self.good_display(),NS(GetDimension2=lambda i:None)]
        self.assertFalse(self.batch([{},{}])["success"])
        self.assertEqual(self.doc.Extension.DeleteSelection2.call_count,2)

    def test_rebuild_failure(self):
        self.add_dimension.return_value=self.good_display()
        self.doc.EditRebuild3=lambda:False
        self.assertFalse(self.batch()["success"])
        self.doc.Extension.DeleteSelection2.assert_called_once()

    def test_no_rebuild(self):
        self.add_dimension.return_value=self.good_display()
        self.doc.EditRebuild3=Mock(return_value=False)
        self.assertTrue(self.batch(rebuild="none")["success"])
        self.doc.EditRebuild3.assert_not_called()

    def test_delete_reverse_order(self):
        with patch.object(self.sw,"_select_com_object",return_value=True) as select:
            self.assertEqual(self.sw._delete_objects(self.doc,["first","second"]),2)
        self.assertEqual([c.args[0] for c in select.call_args_list],["second","first"])

    def test_delete_selection_failure(self):
        with patch.object(self.sw,"_select_com_object",return_value=False):
            self.assertEqual(self.sw._delete_objects(self.doc,[object()]),0)
        self.doc.Extension.DeleteSelection2.assert_not_called()

    def test_clear_selection_failure(self):
        self.doc.ClearSelection2.side_effect=RuntimeError("COM")
        self.assertEqual(self.sw._delete_objects(self.doc,[object()]),0)

    def test_wait_timeout(self):
        self.doc.SketchManager.ActiveSketch=None
        self.assertEqual(self.sw._wait_for_active_sketch(self.doc,0),(self.doc,None))

    def test_wait_refresh(self):
        self.doc.SketchManager.ActiveSketch=None
        sketch=NS()
        refreshed=NS(SketchManager=NS(ActiveSketch=sketch))
        with patch.object(self.sw,"get_active_doc",return_value=(refreshed,None)),patch("solidworks_mcp.automation.parametric.time.sleep"):
            self.assertEqual(self.sw._wait_for_active_sketch(self.doc),(refreshed,sketch))

    def test_feature_snapshot(self):
        last=NS(Name="New",GetTypeName2="ProfileFeature")
        first=NS(Name="Old",GetTypeName2="ProfileFeature",GetNextFeature=last)
        doc=NS(FirstFeature=first)
        self.assertEqual(self.sw._snapshot_feature_names_parametric(doc),{"Old","New"})
        self.assertIs(self.sw._find_new_sketch_feature(doc,{"Old"}),last)

    def test_no_new_sketch(self):
        doc=NS(FirstFeature=NS(Name="Boss",GetTypeName2="Boss"))
        self.assertIsNone(self.sw._find_new_sketch_feature(doc,set()))

    def test_rollback_missing_feature(self):
        self.assertFalse(self.sw._rollback_created_sketch(None,"Sketch1"))

    def test_rollback_verified_absent(self):
        self.doc.SketchManager.ActiveSketch=None
        with patch.object(self.sw,"_find_sketch_feature",return_value=None):
            self.assertTrue(self.sw._rollback_created_sketch(self.feature,"Sketch1"))

    def test_rollback_delete_verified(self):
        self.doc.SketchManager.ActiveSketch=None
        with patch.object(self.sw,"_find_sketch_feature",side_effect=[self.feature,self.feature,None]),patch.object(self.sw,"delete_feature") as delete:
            self.assertTrue(self.sw._rollback_created_sketch(self.feature,"Sketch1"))
        delete.assert_called_once_with("Sketch1",delete_absorbed=True)

    def test_rollback_delete_not_verified(self):
        self.doc.SketchManager.ActiveSketch=None
        with patch.object(self.sw,"_find_sketch_feature",return_value=self.feature),patch.object(self.sw,"delete_feature",return_value={"success":True}):
            self.assertFalse(self.sw._rollback_created_sketch(self.feature,"Sketch1"))

    def test_create_empty(self):
        self.assertFalse(self.sw.create_parametric_sketch("Empty",entities=[])["success"])

    def test_create_duplicate_ids(self):
        self.assertFalse(self.sw.create_parametric_sketch("New",entities=[{"id":"a"},{"id":"a"}])["success"])

    def test_create_budget(self):
        self.assertFalse(self.sw.create_parametric_sketch("New",entities=[{"id":"a"}],validation={"max_entities":0})["success"])

    def test_create_existing_feature(self):
        with patch.object(self.sw,"_find_sketch_feature",return_value=self.feature):
            self.assertFalse(self.sw.create_parametric_sketch("Sketch1",entities=[{"id":"a"}])["success"])
