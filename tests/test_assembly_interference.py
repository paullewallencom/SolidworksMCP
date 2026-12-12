import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from test_v6 import FakeAutomation, FakeAssemblyDoc

MODULE = "solidworks_mcp.automation.assembly."


class InterferenceTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.a = NS(Name2="A-1")
        self.b = NS(Name2="B-1")
        self.doc = FakeAssemblyDoc(components=[self.a, self.b])
        self.sw.doc = self.doc
        self.api = NS(ToolsCheckInterference2=Mock(return_value=(0, [], [])))

    def check(self, **kwargs):
        with patch(MODULE + "typed", return_value=self.api):
            return self.sw.check_assembly_interference(**kwargs)

    def test_empty(self):
        self.doc.components = []
        self.assertTrue(self.check()["success"])
        self.api.ToolsCheckInterference2.assert_not_called()

    def test_single(self):
        self.doc.components = [self.a]
        self.assertTrue(self.check()["success"])

    def test_unavailable_components(self):
        self.doc.GetComponents = lambda *a: None
        self.assertFalse(self.check()["success"])

    def test_nested_enumeration(self):
        calls = []
        def get(top):
            calls.append(top)
            return [self.a, self.b]
        self.doc.GetComponents = get
        self.assertTrue(self.check()["success"])
        self.assertEqual(calls, [False])

    def test_no_typed(self):
        self.api = None
        self.assertFalse(self.check()["success"])

    def test_api_exception(self):
        self.api.ToolsCheckInterference2.side_effect = RuntimeError("COM")
        self.assertFalse(self.check()["success"])

    def test_zero_tuple(self):
        self.assertTrue(self.check()["success"])

    def test_zero_scalar(self):
        self.api.ToolsCheckInterference2.return_value = 0
        self.assertTrue(self.check()["success"])

    def test_missing_counts(self):
        for value in (None, (), (None,), False, (False,)):
            with self.subTest(value=value):
                self.api.ToolsCheckInterference2.return_value = value
                self.assertFalse(self.check()["success"])

    def test_invalid_counts(self):
        for value in (-1, (-1,), 0.5, (1.5,), "bad", float("nan")):
            with self.subTest(value=value):
                self.api.ToolsCheckInterference2.return_value = value
                self.assertFalse(self.check()["success"])

    def test_scalar_collision(self):
        self.api.ToolsCheckInterference2.return_value = 1
        result = self.check()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["interference_count"], 1)

    def test_face_area(self):
        self.api.ToolsCheckInterference2.return_value = (1, [self.a, self.b], [NS(GetArea=lambda: .000004)])
        result = self.check(unit="mm", coincident_is_interference=True)
        self.assertFalse(result["success"])
        entry = result["data"]["interferences"][0]
        self.assertEqual(entry["components"], ["A-1", "B-1"])
        self.assertAlmostEqual(entry["face_area"], 4)
        self.api.ToolsCheckInterference2.assert_called_once_with(0, None, True)

    def test_bad_face_area(self):
        self.api.ToolsCheckInterference2.return_value = (1, [self.a, None], [NS(GetArea=lambda: "bad")])
        result = self.check()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["interference_count"], 1)

    def test_short_tuple(self):
        self.api.ToolsCheckInterference2.return_value = (1,)
        self.assertFalse(self.check()["success"])


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "New.SLDPRT")
        Path(self.path).touch()
        self.a = NS(Name2="Old-1", GetPathName=lambda: "Old.SLDPRT")
        self.b = NS(Name2="New-1", GetPathName=lambda: self.path)
        self.doc = FakeAssemblyDoc(components=[self.a, self.b])
        self.sw.doc = self.doc
        self.sw._preload_component_document = Mock(return_value=False)
        self.sw._select_components = Mock(return_value=([self.a], []))
        self.sw._whats_wrong = Mock(return_value=[])
        self.doc.ReplaceComponents2 = Mock()

    def replace(self, name="Old-1", path=None, **kwargs):
        with patch(MODULE + "typed", return_value=None):
            return self.sw.replace_component(name, self.path if path is None else path, **kwargs)

    def test_empty_name(self):
        self.assertFalse(self.replace(name="")["success"])

    def test_missing_file(self):
        self.assertFalse(self.replace(path=self.path+"missing")["success"])

    def test_missing_component(self):
        self.assertFalse(self.replace(name="Missing")["success"])

    def test_already_references(self):
        self.assertFalse(self.replace(name="New-1")["success"])

    def test_selection_failure(self):
        self.sw._select_components.return_value = ([], ["Old-1"])
        self.assertFalse(self.replace()["success"])
        self.doc.ReplaceComponents2.assert_not_called()

    def test_existing_target_not_success(self):
        self.assertFalse(self.replace()["success"])

    def test_api_exception(self):
        self.doc.ReplaceComponents2.side_effect = RuntimeError("COM")
        self.assertFalse(self.replace()["success"])

    def test_verified_replacement(self):
        self.doc.ReplaceComponents2.side_effect = lambda *a: setattr(self.a, "GetPathName", lambda: self.path)
        result = self.replace(configuration="Default", all_instances=True)
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["instances_replaced"], 1)
        self.doc.ReplaceComponents2.assert_called_once_with(self.path, "Default", True, True, True)


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = FakeAssemblyDoc()
        self.sw.doc = self.doc

    def test_mate_metadata(self):
        mate = NS(Type=5, Alignment=0, Flipped=True, GetMateEntityCount=lambda: 2,
                  DisplayDimension=NS(GetDimension2=lambda i: NS(SystemValue=.025)))
        info = self.sw._mate_info(NS(Name="Mate1", GetSpecificFeature2=lambda: mate, IsSuppressed=lambda: True))
        self.assertEqual(info["value"], .025)
        self.assertEqual(info["entity_count"], 2)
        self.assertTrue(info["suppressed"])

    def test_unknown_metadata(self):
        info = self.sw._mate_info(NS(Name="Mate1", GetSpecificFeature2=lambda: NS(Type=999, Alignment=999)))
        self.assertEqual(info["type"], 999)
        self.assertEqual(info["alignment"], 999)

    def test_diagnostic_count_exception(self):
        ext = NS(GetWhatsWrongCount=Mock(side_effect=RuntimeError("COM")))
        with patch(MODULE + "typed", return_value=ext):
            self.assertEqual(self.sw._whats_wrong(self.doc), [])

    def test_diagnostic_details_exception(self):
        ext = NS(GetWhatsWrongCount=lambda: 2, GetWhatsWrong=Mock(side_effect=RuntimeError("COM")))
        with patch(MODULE + "typed", return_value=ext):
            self.assertEqual(self.sw._whats_wrong(self.doc)[0]["count"], 2)

    def test_diagnostic_details(self):
        ext = NS(GetWhatsWrongCount=lambda: 1, GetWhatsWrong=lambda: (["Mate1"], [2], [False], None))
        with patch(MODULE + "typed", return_value=ext):
            self.assertEqual(self.sw._whats_wrong(self.doc), [{"feature":"Mate1","error":2,"warning":False}])

    def test_mate_rename(self):
        feature = NS(Name="Old")
        self.sw._iter_mate_features = lambda doc: [feature]
        self.assertEqual(self.sw._rename_mate_feature(self.doc, "Old", "New"), "New")

    def test_mate_rename_missing(self):
        self.sw._iter_mate_features = lambda doc: [NS(Name="Other")]
        self.assertIsNone(self.sw._rename_mate_feature(self.doc, "Old", "New"))

    def test_component_selection_fallback(self):
        c = NS(Name2="Part-1", Select4=Mock(return_value=False), Select2=lambda *a: True)
        self.doc.components = [c]
        with patch(MODULE + "typed", return_value=None):
            found, missing = self.sw._select_components(self.doc, ["Part-1", "Missing"], mark=1)
        self.assertEqual(found, [c])
        self.assertEqual(missing, ["Missing"])

    def test_mate_reference(self):
        c = NS(Name2="Part-1")
        mate = NS(GetMateEntityCount=lambda: 1, MateEntity=lambda i: NS(ReferenceComponent=c))
        self.sw._iter_mate_features = lambda doc: [NS(Name="Mate1", GetSpecificFeature2=lambda: mate)]
        self.assertEqual(self.sw._mates_referencing(self.doc, c), ["Mate1"])
