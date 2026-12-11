import unittest
from types import SimpleNamespace
from unittest.mock import patch

from solidworks_mcp.automation.workflow import WorkflowOperations
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.count = 2
        self.doc.SelectionManager = SimpleNamespace(
            GetSelectedObjectCount2=lambda mark: self.count,
            GetSelectedObjectType3=lambda index, mark: 2,
            GetSelectedObject6=lambda index, mark: SimpleNamespace(Name=f"Face{index}"))
        self.doc.ClearSelection2 = self.clear
        self.feature = SimpleNamespace(IsSuppressed=False)
        self.sw._find_feature = lambda doc, name: self.feature if name == "Rail" else None
        self.sw._feature_names = lambda doc: ["Rail"]

    def clear(self, all_items):
        self.count = 0

    def test_selection_read_and_clear(self):
        data = self.sw.get_selection()["data"]
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["items"][1]["name"], "Face2")
        self.assertEqual(self.sw.clear_selection()["data"]["cleared"], 2)

    def test_unknown_selection_count(self):
        self.doc.SelectionManager = None
        self.assertFalse(self.sw.get_selection()["success"])
        self.assertFalse(self.sw.clear_selection()["success"])

    def test_clear_rejected(self):
        self.doc.ClearSelection2 = lambda flag: None
        self.assertFalse(self.sw.clear_selection()["success"])

    def test_select_by_name_readback(self):
        def select(*args, **kwargs):
            self.count += 1
            return True
        with patch("solidworks_mcp.automation.workflow.select_by_id2", side_effect=select):
            self.assertEqual(self.sw.select_by_name("Rail", "bodyfeature", True)["data"]["selected_count"], 3)
        with patch("solidworks_mcp.automation.workflow.select_by_id2", return_value=True):
            self.assertFalse(self.sw.select_by_name("Rail", append=True)["success"])
        self.assertFalse(self.sw.select_by_name("")["success"])

    def test_undo_rejected_or_raises(self):
        self.doc.EditUndo2 = lambda steps: False
        self.assertFalse(self.sw.undo()["success"])
        def fail(steps):
            raise RuntimeError("COM rejected")
        self.doc.EditUndo2 = fail
        self.assertFalse(self.sw.undo()["success"])
        self.assertFalse(self.sw.undo(51)["success"])

    def test_undo_without_feature_count_change(self):
        self.doc.EditUndo2 = lambda steps: None
        result = self.sw.undo(2)
        self.assertTrue(result["success"])
        self.assertFalse(result["data"]["changed"])

    def test_suppression_readback(self):
        def change(action, config, names):
            self.feature.IsSuppressed = action == 0
        self.feature.SetSuppression2 = change
        self.assertTrue(self.sw.suppress_feature("Rail")["success"])
        self.assertFalse(self.sw.suppress_feature("Rail")["data"]["changed"])
        self.assertTrue(self.sw.unsuppress_feature("Rail")["success"])
        self.assertFalse(self.feature.IsSuppressed)

    def test_suppression_unverified(self):
        self.feature.SetSuppression2 = lambda *args: None
        self.assertFalse(self.sw.suppress_feature("Rail")["success"])
        self.feature.IsSuppressed = None
        self.assertFalse(self.sw.suppress_feature("Rail")["success"])
        self.assertFalse(self.sw.suppress_feature("Missing")["success"])
        self.assertFalse(self.sw.suppress_feature("")["success"])

    def test_rollback_results(self):
        calls = []
        def move(code, name):
            calls.append((code, name))
            return True
        self.doc.FeatureManager = SimpleNamespace(EditRollback=move)
        for position, name, code in (("end", "", 1), ("before", "Rail", 3), ("after", "Rail", 4)):
            self.assertTrue(self.sw.set_rollback(position, name)["success"])
            self.assertEqual(calls[-1], (code, name))
        self.doc.FeatureManager.EditRollback = lambda *args: False
        self.assertFalse(self.sw.set_rollback()["success"])
        self.assertFalse(self.sw.set_rollback("invalid")["success"])
        self.assertFalse(self.sw.set_rollback("before", "Missing")["success"])

    def setup_configs(self):
        self.names = ["Default", "Spare"]
        mgr = SimpleNamespace(ActiveConfiguration=SimpleNamespace(Name="Default"))
        self.doc.ConfigurationManager = mgr
        self.doc.GetConfigurationNames = lambda: self.names[:]
        def activate(name):
            mgr.ActiveConfiguration.Name = name
            return True
        def add(name, desc, alt, flags):
            self.names.append(name)
            activate(name)
        self.doc.AddConfiguration3 = add
        self.doc.ShowConfiguration2 = activate
        self.doc.DeleteConfiguration2 = lambda name: self.names.remove(name)

    def test_configuration_add_restore_delete(self):
        self.setup_configs()
        result = self.sw.add_configuration("Science")
        self.assertTrue(result["success"], result)
        self.assertTrue(result["data"]["previous_active_restored"])
        self.assertEqual(self.doc.ConfigurationManager.ActiveConfiguration.Name, "Default")
        self.assertTrue(self.sw.delete_configuration("Science")["success"])
        self.assertFalse(self.sw.delete_configuration("Default")["success"])

    def test_configuration_rejected_changes(self):
        self.setup_configs()
        self.doc.AddConfiguration3 = lambda *args: None
        self.doc.DeleteConfiguration2 = lambda *args: None
        for name in ("", "Default", "New"):
            self.assertFalse(self.sw.add_configuration(name)["success"])
        for name in ("Missing", "Spare"):
            self.assertFalse(self.sw.delete_configuration(name)["success"])

    def test_document_units(self):
        self.doc.GetUserPreferenceIntegerValue = lambda code: {47: 3, 51: 3}[code]
        data = self.sw.get_document_units()["data"]
        self.assertEqual(data["linear"], "in")
        self.assertEqual(data["angular"], "radians")
        self.doc.GetUserPreferenceIntegerValue = lambda code: None
        self.assertFalse(self.sw.get_document_units()["success"])

    def test_measure_scaling_and_invalid_values(self):
        measure = SimpleNamespace(Calculate=lambda arg: True, Distance=.025,
                                  Area=.0002, Volume=.000001, Angle=0,
                                  Radius=-1, Length=float("inf"))
        ext = SimpleNamespace(CreateMeasure=lambda: measure)
        with patch("solidworks_mcp.automation.workflow.typed", return_value=ext):
            result = self.sw.measure(unit="mm")
        self.assertTrue(result["success"], result)
        data = result["data"]
        self.assertEqual(data["distance"], 25)
        self.assertEqual(data["area"], 200)
        self.assertEqual(data["volume"], 1000)
        self.assertNotIn("radius", data)
        self.assertNotIn("length", data)

    def test_invalid_measure_input_preserves_selection(self):
        with patch("solidworks_mcp.automation.workflow.select_by_id2") as select:
            result = self.sw.measure([{"name": "Face1"}, {}])
        self.assertFalse(result["success"])
        self.assertEqual(self.count, 2)
        select.assert_not_called()

    def test_measure_selection_failure_clears_partial_selection(self):
        with patch("solidworks_mcp.automation.workflow.select_by_id2", side_effect=[True, False]):
            result = self.sw.measure([{"name": "Face1"}, {"name": "Missing"}])
        self.assertFalse(result["success"])
        self.assertEqual(self.count, 0)

    def test_measure_unavailable(self):
        with patch("solidworks_mcp.automation.workflow.typed", return_value=None):
            self.assertFalse(self.sw.measure()["success"])
        self.count = 0
        self.assertFalse(self.sw.measure()["success"])
