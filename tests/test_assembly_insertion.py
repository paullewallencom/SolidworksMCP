import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from test_v6 import FakeAutomation, FakeAssemblyDoc


class InsertionTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = FakeAssemblyDoc()
        self.sw.doc = self.doc
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "Wheel.SLDPRT"
        self.path.write_bytes(b"part")
        self.sw._preload_component_document = Mock(return_value=False)
        self.sw.activate_document = Mock(return_value={"success": True})
        self.component = SimpleNamespace(Name2="Wheel-1", IsFixed=False)
        self.doc.AddComponent5 = Mock(side_effect=self.add)
        self.doc.AddComponent4 = Mock(return_value=None)

    def add(self, *args):
        self.doc.components.append(self.component)
        return self.component

    def insert(self, **kwargs):
        return self.sw.insert_component(str(self.path), **kwargs)

    def test_empty_path(self):
        self.assertFalse(self.sw.insert_component("")["success"])

    def test_invalid_coordinates(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            self.assertFalse(self.insert(x=value)["success"])
        self.sw._preload_component_document.assert_not_called()

    def test_nonnumeric_coordinates(self):
        self.assertFalse(self.insert(x="bad")["success"])

    def test_configuration_and_units(self):
        self.assertTrue(self.insert(configuration="Default", x=10, y=20, z=30, unit="mm")["success"])
        args = self.doc.AddComponent5.call_args.args
        self.assertEqual(args[1], 2)
        self.assertEqual(args[4], "Default")
        self.assertEqual(args[-3:], (.01,.02,.03))

    def test_reactivation_success(self):
        self.sw._preload_component_document.return_value = True
        self.assertTrue(self.insert()["success"])
        self.sw.activate_document.assert_called_once_with("Assem1.SLDASM")

    def test_reactivation_failure(self):
        self.sw._preload_component_document.return_value = True
        self.sw.activate_document.return_value = {"success": False}
        self.assertFalse(self.insert()["success"])
        self.doc.AddComponent5.assert_not_called()

    def test_reactivation_wrong_type(self):
        self.sw._preload_component_document.return_value = True
        def activate(*args):
            self.doc.doc_type = 1
            return {"success": True}
        self.sw.activate_document.side_effect = activate
        self.assertFalse(self.insert()["success"])
        self.doc.AddComponent5.assert_not_called()

    def test_reactivation_wrong_assembly(self):
        self.sw._preload_component_document.return_value = True
        def activate(*args):
            self.sw.doc = FakeAssemblyDoc(title="Other.SLDASM")
            return {"success": True}
        self.sw.activate_document.side_effect = activate
        self.assertFalse(self.insert()["success"])
        self.doc.AddComponent5.assert_not_called()

    def test_same_title_wrong_path(self):
        self.sw._preload_component_document.return_value = True
        def activate(*args):
            self.doc.GetPathName = lambda: "D:/other/Assem1.SLDASM"
            return {"success": True}
        self.sw.activate_document.side_effect = activate
        self.assertFalse(self.insert()["success"])
        self.doc.AddComponent5.assert_not_called()

    def test_failed_preload_changes_document(self):
        def preload(*args):
            self.sw.doc = FakeAssemblyDoc(title="Other.SLDASM")
            return False
        self.sw._preload_component_document.side_effect = preload
        self.assertFalse(self.insert()["success"])
        self.doc.AddComponent5.assert_not_called()

    def test_fallback_after_exception(self):
        self.doc.AddComponent5.side_effect = RuntimeError("COM")
        self.doc.AddComponent4.side_effect = self.add
        self.assertTrue(self.insert()["success"])

    def test_fallback_after_null(self):
        self.doc.AddComponent5.side_effect = None
        self.doc.AddComponent5.return_value = None
        self.doc.AddComponent4.side_effect = self.add
        self.assertTrue(self.insert()["success"])

    def test_both_apis_fail(self):
        self.doc.AddComponent5.side_effect = RuntimeError("COM")
        self.doc.AddComponent4.side_effect = RuntimeError("COM")
        self.assertFalse(self.insert()["success"])

    def test_multiple_added(self):
        def add(*args):
            self.doc.components.extend([self.component, SimpleNamespace(Name2="Wheel-2")])
            return self.component
        self.doc.AddComponent5.side_effect = add
        result = self.insert()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])

    def test_missing_added_name(self):
        self.component.Name2 = None
        self.assertFalse(self.insert()["success"])

    def test_fix_success(self):
        self.sw._set_component_fix_state = Mock(return_value=True)
        result = self.insert(fix=True)
        self.assertTrue(result["success"])
        self.assertTrue(result["data"]["component"]["fix_applied"])

    def test_fix_failure(self):
        self.sw._set_component_fix_state = Mock(return_value=False)
        result = self.insert(fix=True)
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])

    def test_fix_unknown(self):
        self.sw._set_component_fix_state = Mock(return_value=None)
        self.assertFalse(self.insert(fix=True)["success"])


class PreloadTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.spec = SimpleNamespace()
        self.app = SimpleNamespace(GetOpenDocSpec=Mock(return_value=self.spec),
                                   OpenDoc7=Mock(return_value=object()),
                                   OpenDoc6=Mock(return_value=object()))
        self.sw._sw_app = self.app

    def test_spec_configuration(self):
        self.assertTrue(self.sw._preload_component_document("Wheel.SLDPRT", "Default"))
        self.assertTrue(self.spec.Silent)
        self.assertTrue(self.spec.ReadOnly)
        self.assertEqual(self.spec.ConfigurationName, "Default")
        self.app.OpenDoc6.assert_not_called()

    def test_null_spec(self):
        self.app.GetOpenDocSpec.return_value = None
        self.assertTrue(self.sw._preload_component_document("Sub.SLDASM"))
        self.assertEqual(self.app.OpenDoc6.call_args.args[1], 2)

    def test_null_open7(self):
        self.app.OpenDoc7.return_value = None
        self.assertTrue(self.sw._preload_component_document("Wheel.SLDPRT"))
        self.app.OpenDoc6.assert_called_once()

    def test_open7_exception(self):
        self.app.OpenDoc7.side_effect = RuntimeError("COM")
        self.assertTrue(self.sw._preload_component_document("Wheel.SLDPRT"))

    def test_both_null(self):
        self.app.OpenDoc7.return_value = None
        self.app.OpenDoc6.return_value = None
        self.assertFalse(self.sw._preload_component_document("Wheel.SLDPRT"))

    def test_both_raise(self):
        self.app.GetOpenDocSpec.side_effect = RuntimeError("COM")
        self.app.OpenDoc6.side_effect = RuntimeError("COM")
        self.assertFalse(self.sw._preload_component_document("Wheel.SLDPRT"))
