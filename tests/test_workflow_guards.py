"""Workflow failure handling and state verification."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import workflow as wf, jobs
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class WorkflowGuardTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.doc.SelectionManager = NS(GetSelectedObjectCount2=lambda mark: 1)

    def test_disconnected_operations_propagate_error(self):
        error = {"success":False,"message":"disconnected"}
        self.sw.get_active_doc = lambda: (None,error)
        for name,args in [
            ("clear_selection",()),("get_selection",()),("select_by_name",("Rail",)),
            ("undo",()),("suppress_feature",("Rail",)),("unsuppress_feature",("Rail",)),
            ("set_rollback",()),("list_rebuild_errors",()),("add_configuration",("New",)),
            ("delete_configuration",("New",)),("get_document_units",()),("measure",())]:
            with self.subTest(name=name):
                self.assertIs(getattr(self.sw,name)(*args),error)

    def test_document_lookup_exception(self):
        self.sw.get_active_doc = Mock(side_effect=RuntimeError("COM"))
        for name,args in [
            ("clear_selection",()),("get_selection",()),("select_by_name",("Rail",)),
            ("undo",()),("suppress_feature",("Rail",)),("unsuppress_feature",("Rail",)),
            ("set_rollback",()),("list_rebuild_errors",()),("add_configuration",("New",)),
            ("delete_configuration",("New",)),("get_document_units",()),("measure",())]:
            with self.subTest(name=name):
                self.assertFalse(getattr(self.sw,name)(*args)["success"])

    def test_selection_count_invalid(self):
        self.doc.SelectionManager.GetSelectedObjectCount2 = lambda mark: "bad"
        self.assertEqual(self.sw._selection_count(self.doc),-1)

    def test_selection_type_invalid(self):
        self.doc.SelectionManager.GetSelectedObjectType3 = lambda *a: "bad"
        self.doc.SelectionManager.GetSelectedObject6 = lambda *a: None
        item = self.sw.get_selection()["data"]["items"][0]
        self.assertIsNone(item["type_code"])
        self.assertIsNone(item["name"])

    def test_selection_name_nonstring(self):
        self.doc.SelectionManager.GetSelectedObject6 = lambda *a: NS(Name=42)
        self.assertIsNone(self.sw.get_selection()["data"]["items"][0]["name"])

    def test_selection_name_read_exception(self):
        original = wf.com_get
        def read(obj,name,*args,**kwargs):
            if name == "GetSelectedObject6":
                raise RuntimeError("COM")
            return original(obj,name,*args,**kwargs)
        with patch.object(wf,"com_get",side_effect=read):
            self.assertIsNone(self.sw.get_selection()["data"]["items"][0]["name"])

    def test_clear_unknown_initial_count(self):
        self.sw._selection_count = Mock(side_effect=[-1,0])
        self.doc.ClearSelection2 = Mock()
        self.assertEqual(self.sw.clear_selection()["data"]["cleared"],0)

    def test_select_replaces_selection(self):
        with patch.object(wf,"select_by_id2",return_value=True) as select:
            result = self.sw.select_by_name("Rail","face")
        self.assertTrue(result["success"])
        select.assert_called_once_with(self.doc,"Rail","FACE",append=False)

    def test_select_false_even_with_existing_selection(self):
        with patch.object(wf,"select_by_id2",return_value=False):
            self.assertFalse(self.sw.select_by_name("Rail")["success"])

    def test_feature_count_exception(self):
        self.sw._feature_names = Mock(side_effect=RuntimeError("COM"))
        self.assertEqual(self.sw._feature_count(self.doc),-1)

    def test_undo_changed_count(self):
        self.sw._feature_count = Mock(side_effect=[3,2])
        self.doc.EditUndo2 = Mock(return_value=True)
        result = self.sw.undo(1)
        self.assertTrue(result["data"]["changed"])
        self.doc.EditUndo2.assert_called_once_with(1)

    def test_suppression_set_exception_readback(self):
        feat = NS(IsSuppressed=False)
        self.sw._find_feature = lambda *a: feat
        original = wf.com_get
        def read(obj,name,*args,**kwargs):
            if name == "SetSuppression2":
                raise RuntimeError("COM")
            return original(obj,name,*args,**kwargs)
        with patch.object(wf,"com_get",side_effect=read):
            self.assertFalse(self.sw.suppress_feature("Rail")["success"])

    def test_suppression_replaced_feature_readback(self):
        before,after = NS(IsSuppressed=False),NS(IsSuppressed=True)
        self.sw._find_feature = Mock(side_effect=[before,after])
        self.assertTrue(self.sw.suppress_feature("Rail")["success"])

    def test_rollback_missing_manager(self):
        self.doc.FeatureManager = None
        self.assertFalse(self.sw.set_rollback()["success"])

    def test_rollback_default_position(self):
        self.doc.FeatureManager = NS(EditRollback=lambda *a: True)
        self.assertEqual(self.sw.set_rollback(None)["data"]["position"],"end")

    def test_rollback_missing_feature_name(self):
        self.assertFalse(self.sw.set_rollback("before")["success"])

    def test_rebuild_errors_empty(self):
        self.sw._whats_wrong = lambda d: []
        self.assertEqual(self.sw.list_rebuild_errors()["data"]["count"],0)

    def test_rebuild_errors_present(self):
        self.sw._whats_wrong = lambda d: [{"feature":"Rail"}]
        self.assertEqual(self.sw.list_rebuild_errors()["data"]["problems"],[{"feature":"Rail"}])

    def test_configuration_names_empty(self):
        self.doc.GetConfigurationNames = lambda: None
        self.assertEqual(self.sw._configuration_names(self.doc),[])

    def test_configuration_add_no_previous(self):
        names = []
        self.doc.GetConfigurationNames = lambda: names[:]
        self.doc.ConfigurationManager = None
        self.doc.AddConfiguration3 = lambda name,*a: names.append(name)
        result = self.sw.add_configuration("New")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["configurations"],["New"])

    def test_configuration_restore_failure_reported(self):
        names = ["Default"]
        mgr = NS(ActiveConfiguration=NS(Name="Default"))
        self.doc.ConfigurationManager = mgr
        self.doc.GetConfigurationNames = lambda: names[:]
        def add(name,*args):
            names.append(name)
            mgr.ActiveConfiguration.Name = name
        self.doc.AddConfiguration3 = add
        self.doc.ShowConfiguration2 = lambda name: False
        result = self.sw.add_configuration("New")
        self.assertFalse(result["data"]["previous_active_restored"])
        self.assertEqual(result["data"]["active"],"New")

    def test_delete_only_configuration_without_active(self):
        self.doc.GetConfigurationNames = lambda: ["Default"]
        self.doc.ConfigurationManager = None
        self.doc.DeleteConfiguration2 = Mock()
        self.assertFalse(self.sw.delete_configuration("Default")["success"])
        self.doc.DeleteConfiguration2.assert_not_called()

    def test_units_unknown_codes(self):
        self.doc.GetUserPreferenceIntegerValue = lambda code: 999
        data = self.sw.get_document_units()["data"]
        self.assertEqual(data["linear"],999)
        self.assertEqual(data["angular"],999)

    def test_units_missing_angular(self):
        self.doc.GetUserPreferenceIntegerValue = lambda code: 0 if code == 47 else None
        data = self.sw.get_document_units()["data"]
        self.assertIsNone(data["angular"])
        self.assertIsNone(data["angular_code"])

    def test_measure_calculation_rejected(self):
        ext = NS(CreateMeasure=lambda: NS(Calculate=lambda arg: False))
        with patch.object(wf,"typed",return_value=ext):
            self.assertFalse(self.sw.measure()["success"])

    def test_measure_successful_selection_sequence(self):
        self.doc.ClearSelection2 = Mock()
        ext = NS(CreateMeasure=lambda: NS(Calculate=lambda arg: True,Distance=.01,Angle=-1))
        with patch.object(wf,"typed",return_value=ext), patch.object(wf,"select_by_id2",return_value=True) as select:
            result = self.sw.measure([{"name":"A"},{"name":"B","type":"edge"}],unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["distance"],10)
        self.assertNotIn("angle_deg",result["data"])
        self.assertEqual(select.call_args_list[0].kwargs,{"append":False})
        self.assertEqual(select.call_args_list[1].kwargs,{"append":True})

    def test_measure_invalid_numeric_value(self):
        ext = NS(CreateMeasure=lambda: NS(Calculate=lambda arg: True,Distance="bad"))
        with patch.object(wf,"typed",return_value=ext):
            self.assertFalse(self.sw.measure()["success"])


class JobCleanupTests(unittest.TestCase):
    def test_screenshot_window_inspection_exception(self):
        import sys
        gui = NS(ShowWindow=Mock(side_effect=RuntimeError("window")),
                 BringWindowToTop=Mock(),GetWindowRect=Mock(side_effect=RuntimeError("bounds")))
        with patch.dict(sys.modules,{"win32gui":gui,"win32con":NS(SW_SHOW=5)}), patch.object(jobs.time,"sleep"):
            result = jobs.capture_ui_problem_screenshot({"main_window_hwnd":1},"test")
        self.assertFalse(result["captured"])
        self.assertEqual(result["error"],"bounds")
