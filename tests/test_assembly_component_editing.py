import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_v6 import FakeAutomation, FakeAssemblyDoc

MODULE = "solidworks_mcp.automation.assembly."


class EditingTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.component = SimpleNamespace(Name2="Wheel-1", GetSuppression=lambda: 2)
        self.doc = FakeAssemblyDoc(components=[self.component])
        self.sw.doc = self.doc
        self.sw._select_components = Mock(return_value=([self.component], []))
        self.sw._mates_referencing = Mock(return_value=["Mate1"])
        self.doc.ClearSelection2 = Mock()
        self.doc.Extension.DeleteSelection2 = Mock()

    def test_delete_empty_name(self):
        self.assertFalse(self.sw.delete_component("")["success"])

    def test_delete_missing(self):
        self.assertFalse(self.sw.delete_component("Missing")["success"])

    def test_delete_dry_run(self):
        result = self.sw.delete_component("Wheel", dry_run=True)
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["mates"], ["Mate1"])
        self.doc.Extension.DeleteSelection2.assert_not_called()

    def test_delete_selection_failure(self):
        self.sw._select_components.return_value = ([], ["Wheel"])
        self.assertFalse(self.sw.delete_component("Wheel")["success"])
        self.doc.Extension.DeleteSelection2.assert_not_called()

    def test_delete_surviving_exact_instance(self):
        self.doc.Extension.DeleteSelection2.side_effect = lambda *a: self.doc.components.append(SimpleNamespace(Name2="Wheel-2"))
        self.assertFalse(self.sw.delete_component("Wheel")["success"])

    def test_delete_exception(self):
        self.doc.Extension.DeleteSelection2.side_effect = RuntimeError("COM")
        self.assertFalse(self.sw.delete_component("Wheel")["success"])

    def test_delete_children(self):
        self.doc.Extension.DeleteSelection2.side_effect = lambda *a: self.doc.components.clear()
        self.assertTrue(self.sw.delete_component("Wheel", delete_children=True)["success"])
        self.doc.Extension.DeleteSelection2.assert_called_once_with(1)

    def test_suppression_invalid(self):
        self.assertFalse(self.sw.set_component_suppression("Wheel", "bad")["success"])

    def test_suppression_missing(self):
        self.assertFalse(self.sw.set_component_suppression("Missing")["success"])

    def test_suppression_selection_failure(self):
        self.sw._select_components.return_value = ([], ["Wheel"])
        self.assertFalse(self.sw.set_component_suppression("Wheel")["success"])

    def test_suppression_exception(self):
        self.doc.SetComponentSuppression = Mock(side_effect=RuntimeError("COM"))
        with patch(MODULE + "typed", return_value=None):
            result = self.sw.set_component_suppression("Wheel", "suppressed")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"], "COM")

    def test_suppression_unknown(self):
        self.doc.SetComponentSuppression = lambda *a: self.doc.components.clear()
        with patch(MODULE + "typed", return_value=None):
            self.assertFalse(self.sw.set_component_suppression("Wheel")["success"])

    def test_resolved_equivalence(self):
        self.doc.SetComponentSuppression = Mock()
        with patch(MODULE + "typed", return_value=None):
            self.assertTrue(self.sw.set_component_suppression("Wheel", "fully_resolved")["success"])


class PatternTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = FakeAssemblyDoc()
        self.sw.doc = self.doc
        self.doc.ClearSelection2 = Mock()
        self.sw._select_direction = Mock(return_value=True)
        self.sw._select_components = Mock(return_value=([object()], []))
        self.doc.FeatureManager = SimpleNamespace(FeatureLinearPattern5=Mock(), FeatureCircularPattern5=Mock())
        self.sw._whats_wrong = Mock(return_value=[])

    def pattern(self, **kwargs):
        args = dict(components=["Wheel-1"], direction_entity="Axis1")
        args.update(kwargs)
        with patch(MODULE + "typed", return_value=None):
            return self.sw.pattern_components(**args)

    def test_invalid_type(self):
        self.assertFalse(self.pattern(pattern_type="bad")["success"])

    def test_empty_seeds(self):
        self.assertFalse(self.pattern(components=[])["success"])

    def test_missing_direction(self):
        self.assertFalse(self.pattern(direction_entity=None)["success"])

    def test_invalid_count(self):
        self.assertFalse(self.pattern(count=1)["success"])

    def test_first_direction_failure(self):
        self.sw._select_direction.return_value = False
        self.assertFalse(self.pattern()["success"])

    def test_missing_second_direction(self):
        self.assertFalse(self.pattern(count2=2)["success"])
        self.doc.FeatureManager.FeatureLinearPattern5.assert_not_called()

    def test_second_direction_failure(self):
        self.sw._select_direction.side_effect = [True, False]
        self.assertFalse(self.pattern(count2=2, direction2_entity="Axis2")["success"])
        self.doc.FeatureManager.FeatureLinearPattern5.assert_not_called()

    def test_partial_seeds(self):
        self.sw._select_components.return_value = ([object()], ["Missing"])
        self.assertFalse(self.pattern()["success"])
        self.assertEqual(self.doc.ClearSelection2.call_count, 2)

    def test_pattern_exception(self):
        self.doc.FeatureManager.FeatureLinearPattern5.side_effect = RuntimeError("COM")
        self.assertFalse(self.pattern()["success"])

    def test_circular_success(self):
        def create(*args):
            self.doc.components.append(SimpleNamespace(Name2="Wheel-2"))
            return SimpleNamespace(Name="Pattern1")
        self.doc.FeatureManager.FeatureCircularPattern5.side_effect = create
        self.assertTrue(self.pattern(pattern_type="circular", feature_name="New")["success"])


class ExplodedTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = FakeAssemblyDoc()
        self.sw.doc = self.doc
        self.sw._exploded_view_names = Mock(return_value=["ExplView1"])
        self.doc.ShowExploded2 = Mock()
        self.doc.ShowExploded = Mock()

    def show(self, **kwargs):
        with patch(MODULE + "typed", return_value=None):
            return self.sw.show_exploded(**kwargs)

    def test_no_views(self):
        self.sw._exploded_view_names.return_value = []
        self.assertFalse(self.show()["success"])

    def test_missing_view(self):
        self.assertFalse(self.show(name="Missing")["success"])

    def test_unknown_state(self):
        self.assertFalse(self.show()["success"])

    def test_wrong_state(self):
        self.doc.IsExploded = False
        self.assertFalse(self.show()["success"])

    def test_fallback(self):
        self.doc.ShowExploded2.side_effect = RuntimeError("COM")
        self.doc.IsExploded = True
        self.assertTrue(self.show()["success"])
        self.doc.ShowExploded.assert_called_once_with(True)

    def test_both_fail(self):
        self.doc.ShowExploded2.side_effect = RuntimeError("COM")
        self.doc.ShowExploded.side_effect = RuntimeError("COM")
        self.assertFalse(self.show()["success"])

    def test_explode_exception(self):
        self.doc.AutoExplode = Mock(side_effect=RuntimeError("COM"))
        with patch(MODULE + "typed", return_value=None):
            self.assertFalse(self.sw.explode_assembly()["success"])
