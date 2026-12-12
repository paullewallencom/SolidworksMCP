import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_v6 import FakeAutomation, FakeAssemblyDoc

MODULE = "solidworks_mcp.automation.assembly."


class ComponentGuards(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.a = SimpleNamespace(Name2="Wheel-1", IsFixed=False)
        self.b = SimpleNamespace(Name2="Wheel-2", IsFixed=False)
        self.doc = FakeAssemblyDoc(components=[self.a, self.b])
        self.sw.doc = self.doc

    def test_ambiguous_stem(self):
        self.assertIsNone(self.sw._find_component(self.doc, "Wheel"))

    def test_exact_name(self):
        self.assertIs(self.sw._find_component(self.doc, "Wheel-2"), self.b)

    def test_unique_stem(self):
        self.doc.components = [None, self.a]
        self.assertIs(self.sw._find_component(self.doc, "Wheel"), self.a)

    def test_empty_name(self):
        self.assertIsNone(self.sw._find_component(self.doc, ""))

    def test_unknown_type(self):
        self.doc.doc_type = None
        self.assertFalse(self.sw.list_components()["success"])

    def test_missing_component(self):
        self.assertFalse(self.sw.set_component_fixed("Missing")["success"])

    def test_ambiguous_fix(self):
        self.doc.FixComponent = Mock()
        self.assertFalse(self.sw.set_component_fixed("Wheel")["success"])
        self.doc.FixComponent.assert_not_called()

    def test_empty_components(self):
        self.doc.components = []
        self.assertEqual(self.sw.list_components()["data"]["components"], [])

    def test_component_info_unknown(self):
        info = self.sw._component_info(SimpleNamespace(Name2="Part-1"))
        self.assertIsNone(info["suppressed"])
        self.assertIsNone(info["file"])

    def test_component_info_suppressed(self):
        self.a.GetSuppression = lambda: 0
        self.assertTrue(self.sw._component_info(self.a)["suppressed"])

    def test_failed_selection(self):
        self.a.Select4 = Mock(return_value=False)
        self.doc.UnfixComponent = Mock()
        self.doc.ClearSelection2 = Mock()
        with patch(MODULE + "create_select_data", return_value=None):
            self.assertFalse(self.sw.set_component_fixed("Wheel-1", False)["success"])
        self.doc.UnfixComponent.assert_not_called()
        self.assertEqual(self.doc.ClearSelection2.call_count, 2)

    def test_fix_exception(self):
        self.a.Select4 = Mock(return_value=True)
        self.doc.FixComponent = Mock(side_effect=RuntimeError("COM"))
        self.doc.ClearSelection2 = Mock()
        with patch(MODULE + "create_select_data", return_value=None):
            self.assertFalse(self.sw.set_component_fixed("Wheel-1")["success"])
        self.assertEqual(self.doc.ClearSelection2.call_count, 2)

    def test_unknown_readback(self):
        del self.a.IsFixed
        self.a.Select4 = Mock(return_value=True)
        self.doc.UnfixComponent = Mock()
        with patch(MODULE + "create_select_data", return_value=None):
            self.assertFalse(self.sw.set_component_fixed("Wheel-1", False)["success"])

    def test_successful_fix(self):
        self.a.Select4 = Mock(return_value=True)
        self.doc.FixComponent = lambda: setattr(self.a, "IsFixed", True)
        with patch(MODULE + "create_select_data", return_value=None):
            self.assertTrue(self.sw.set_component_fixed("Wheel-1")["success"])

    def test_successful_float(self):
        self.a.IsFixed = True
        self.a.Select4 = Mock(return_value=True)
        self.doc.UnfixComponent = lambda: setattr(self.a, "IsFixed", False)
        with patch(MODULE + "create_select_data", return_value=None):
            self.assertTrue(self.sw.set_component_fixed("Wheel-1", False)["success"])


class MateReferenceTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = FakeAssemblyDoc(components=[SimpleNamespace(Name2="Part-1")])
        self.sw.doc = self.doc

    def resolve(self, spec):
        return self.sw._resolve_mate_entity(self.doc, spec, 1, False)

    def test_invalid_spec(self):
        self.assertFalse(self.resolve(123)[0])

    def test_missing_reference(self):
        self.assertFalse(self.resolve({})[0])

    def test_missing_component(self):
        self.assertFalse(self.resolve({"component": "Missing", "plane": "Front Plane"})[0])

    def test_missing_component_entity(self):
        self.assertFalse(self.resolve({"component": "Part-1"})[0])

    def test_component_reference_types(self):
        for key, value, expected in (("axis", "Axis1", "AXIS"),
                                      ("origin", True, "EXTSKETCHPOINT"),
                                      ("face", "Face1", "FACE"),
                                      ("edge", "Edge1", "EDGE")):
            with self.subTest(key=key):
                with patch(MODULE + "select_by_id2", return_value=True) as select:
                    ok, info = self.resolve({"component": "Part-1", key: value})
                    self.assertTrue(ok)
                    self.assertEqual(info["selected_as"], expected)
                    self.assertEqual(select.call_args.args[2], expected)

    def test_assembly_plane(self):
        with patch(MODULE + "select_by_id2", return_value=True):
            ok, info = self.resolve({"assembly_plane": "Front Plane"})
        self.assertTrue(ok)
        self.assertEqual(info["name"], "Front Plane@Assem1")

    def test_shorthand_retry(self):
        with patch(MODULE + "select_by_id2", side_effect=[False, True]):
            ok, info = self.resolve("Front Plane@Part-1")
        self.assertTrue(ok)
        self.assertEqual(info["name"], "Front Plane@Part-1@Assem1")

    def test_selection_failure(self):
        with patch(MODULE + "select_by_id2", return_value=False):
            ok, info = self.resolve("Front Plane@Part-1")
        self.assertFalse(ok)
        self.assertIn("error", info)

    def test_ray_failure(self):
        with patch(MODULE + "select_by_ray", return_value=False) as ray:
            ok, info = self.resolve({"ray": {"origin": [10,20,30], "unit": "mm"}})
        self.assertFalse(ok)
        self.assertEqual(ray.call_args.args[1], [.01,.02,.03])
        self.assertEqual(info["selected_as"], "ray")

    def test_ray_success(self):
        with patch(MODULE + "select_by_ray", return_value=True):
            self.assertTrue(self.resolve({"ray": {"direction": [1,0,0]}})[0])
