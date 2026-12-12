import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_v6 import FakeAutomation, FakeAssemblyDoc

MODULE = "solidworks_mcp.automation.assembly."


class MateCreationTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = FakeAssemblyDoc()
        self.sw.doc = self.doc
        self.doc.ClearSelection2 = Mock()
        self.sw._resolve_mate_entity = Mock(return_value=(True, {}))
        self.sw._invoke_add_mate = Mock(return_value=(object(), 1, "typed"))
        self.sw._iter_mate_features = Mock(side_effect=[[], ["Mate1"]])
        self.sw._mate_info = lambda f: {"name": f}
        self.sw._whats_wrong = Mock(return_value=[])

    def add(self, **kwargs):
        args = dict(entity1="A", entity2="B", mate_type="coincident")
        args.update(kwargs)
        return self.sw.add_mate(**args)

    def test_invalid_type(self):
        self.assertFalse(self.add(mate_type="bad")["success"])

    def test_invalid_alignment(self):
        self.assertFalse(self.add(alignment="bad")["success"])

    def test_missing_distance(self):
        self.assertFalse(self.add(mate_type="distance")["success"])

    def test_missing_angle(self):
        self.assertFalse(self.add(mate_type="angle")["success"])

    def test_nonfinite_dimensions(self):
        for args in (dict(distance=float("nan")), dict(angle=float("inf"))):
            self.assertFalse(self.add(**args)["success"])
        self.doc.ClearSelection2.assert_not_called()

    def test_nonnumeric_dimension(self):
        self.assertFalse(self.add(distance="bad")["success"])
        self.doc.ClearSelection2.assert_not_called()

    def test_first_selection_failure(self):
        self.sw._resolve_mate_entity.return_value = (False, {"error": "miss"})
        self.assertFalse(self.add()["success"])
        self.sw._invoke_add_mate.assert_not_called()

    def test_second_selection_failure(self):
        self.sw._resolve_mate_entity.side_effect = [(True, {}), (False, {})]
        self.assertFalse(self.add()["success"])
        self.sw._invoke_add_mate.assert_not_called()

    def test_failed_rebuild(self):
        self.doc.EditRebuild3 = lambda: False
        result = self.add()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["model_changed"])
        self.assertFalse(result["data"]["rebuild_ok"])

    def test_multiple_mates(self):
        self.sw._iter_mate_features.side_effect = [[], ["Mate1", "Mate2"]]
        self.assertFalse(self.add()["success"])

    def test_missing_mate_name(self):
        self.sw._iter_mate_features.side_effect = [[], [None]]
        self.assertFalse(self.add()["success"])

    def test_no_created_mate(self):
        self.sw._iter_mate_features.side_effect = [[], []]
        self.assertFalse(self.add()["success"])

    def test_null_return(self):
        self.sw._invoke_add_mate.return_value = (None, 1, "typed")
        self.assertFalse(self.add()["success"])

    def test_error_status_zero(self):
        self.sw._invoke_add_mate.return_value = (object(), 0, "typed")
        self.assertFalse(self.add()["success"])

    def test_mate_problem(self):
        self.sw._whats_wrong.return_value = [{"feature": "Mate1", "error": 1}]
        self.assertFalse(self.add()["success"])

    def test_rename_success(self):
        self.sw._rename_mate_feature = Mock(return_value="New")
        self.assertEqual(self.add(name="New")["data"]["mate"]["name"], "New")

    def test_rename_failure(self):
        self.sw._rename_mate_feature = Mock(return_value=None)
        self.assertEqual(self.add(name="New")["data"]["mate"]["name"], "Mate1")

    def test_dimension_conversion(self):
        self.assertTrue(self.add(mate_type="distance", distance=20, angle=90, unit="mm")["success"])
        args = self.sw._invoke_add_mate.call_args.args
        self.assertAlmostEqual(args[4], .02)
        self.assertAlmostEqual(args[5], 1.5707963267948966)


class MateApiTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = SimpleNamespace(AddMate5=Mock(return_value="dynamic"),
                                   AddMate3=Mock(return_value="legacy"))
        self.wrapper = SimpleNamespace(AddMate5=Mock(return_value=("typed", 1)))

    def invoke(self, wrapper):
        with patch(MODULE + "typed", return_value=wrapper):
            return self.sw._invoke_add_mate(self.doc, 0, 2, False, 0, 0, False)

    def test_typed_tuple(self):
        self.assertEqual(self.invoke(self.wrapper), ("typed", 1, "typed_AddMate5"))

    def test_typed_scalar(self):
        self.wrapper.AddMate5.return_value = "typed"
        self.assertEqual(self.invoke(self.wrapper), ("typed", None, "typed_AddMate5"))

    def test_typed_exception(self):
        self.wrapper.AddMate5.side_effect = RuntimeError("COM")
        self.assertEqual(self.invoke(self.wrapper), ("dynamic", None, "dynamic_AddMate5"))

    def test_legacy_fallback(self):
        self.doc.AddMate5.side_effect = RuntimeError("COM")
        self.assertEqual(self.invoke(None), ("legacy", None, "dynamic_AddMate3"))

    def test_all_fail(self):
        self.doc.AddMate5.side_effect = RuntimeError("COM")
        self.doc.AddMate3.side_effect = RuntimeError("COM")
        self.assertEqual(self.invoke(None), (None, None, "none"))


class MateDeletionTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = FakeAssemblyDoc()
        self.sw.doc = self.doc
        self.sw._iter_mate_features = Mock(return_value=["Mate1"])
        self.sw._mate_info = lambda f: {"name": f}
        self.doc.Extension.DeleteSelection2 = Mock(return_value=True)

    def test_empty_name(self):
        self.assertFalse(self.sw.delete_mate("")["success"])

    def test_missing_name(self):
        self.assertFalse(self.sw.delete_mate("Missing")["success"])

    def test_selection_failure(self):
        with patch(MODULE + "select_by_id2", return_value=False):
            self.assertFalse(self.sw.delete_mate("Mate1")["success"])
        self.doc.Extension.DeleteSelection2.assert_not_called()

    def test_surviving_mate(self):
        with patch(MODULE + "select_by_id2", return_value=True):
            self.assertFalse(self.sw.delete_mate("Mate1")["success"])

    def test_delete_exception(self):
        self.doc.Extension.DeleteSelection2.side_effect = RuntimeError("COM")
        with patch(MODULE + "select_by_id2", return_value=True):
            self.assertFalse(self.sw.delete_mate("Mate1")["success"])

    def test_verified_removal(self):
        self.sw._iter_mate_features.side_effect = [["Mate1"], []]
        with patch(MODULE + "select_by_id2", return_value=True):
            self.assertTrue(self.sw.delete_mate("Mate1")["success"])
