import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from test_v6 import FakeAutomation
from solidworks_mcp.automation.high_level import HighLevelOperations as Ops

MODULE = "solidworks_mcp.automation.high_level."


class SweepFailureTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = SimpleNamespace(SketchManager=SimpleNamespace(ActiveSketch=None),
                                   ClearSelection2=Mock(), FeatureManager=object())
        self.sw.get_active_doc = Mock(return_value=(self.doc, None))
        self.sw.ensure_features_not_frozen = Mock()
        self.path = SimpleNamespace(Select2=Mock(return_value=True))
        self.profile = SimpleNamespace(Select2=Mock(return_value=True))
        self.sw._find_sketch_feature = Mock(side_effect=lambda doc, name: {"Path": self.path, "Profile": self.profile}.get(name))
        self.sw.list_bodies = Mock(return_value={"success": True, "data": {"bodies": []}})
        self.fm = Mock()
        self.data = Mock()
        self.feat = SimpleNamespace(Name="Sweep1")
        self.fm.CreateDefinition.return_value = self.data
        self.fm.CreateFeature.return_value = self.feat
        self.sw._delete_feature_object = Mock(return_value=True)
        self.sw._rename_new_body = Mock(return_value={"success": True})
        self.sw.verify_named_body = Mock(return_value={"success": True})
        self.sw._rename_feature_safe = Mock(return_value=("Named", None))
        for name, value in (("typed", self.fm), ("resolve_solidworks_constant", 1),
                            ("select_by_id2", False), ("feature_face_count", 6)):
            p = patch(MODULE + name, return_value=value)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)

    def sweep(self, **kwargs):
        args = dict(path_sketch="Path", profile_type="sketch", body_name="Body",
                    profile_sketch="Profile")
        args.update(kwargs)
        return self.sw.create_sweep_feature(**args)

    def test_document_failure(self):
        failure = {"success": False}
        self.sw.get_active_doc.return_value = (None, failure)
        self.assertIs(self.sweep(), failure)

    def test_stuck_sketch(self):
        self.doc.SketchManager.ActiveSketch = object()
        self.doc.SketchManager.InsertSketch = Mock()
        self.assertFalse(self.sweep()["success"])
        self.sw._find_sketch_feature.assert_not_called()

    def test_sketch_close_exception(self):
        self.doc.SketchManager.ActiveSketch = object()
        self.doc.SketchManager.InsertSketch = Mock(side_effect=RuntimeError("COM"))
        self.assertFalse(self.sweep()["success"])
        self.sw._find_sketch_feature.assert_not_called()

    def test_sketch_closes(self):
        self.doc.SketchManager.ActiveSketch = object()
        self.doc.SketchManager.InsertSketch = lambda flag: setattr(self.doc.SketchManager, "ActiveSketch", None)
        self.assertFalse(self.sweep(path_sketch="Missing")["success"])
        self.assertIsNone(self.doc.SketchManager.ActiveSketch)

    def test_missing_path(self):
        self.assertFalse(self.sweep(path_sketch="Missing")["success"])

    def test_native_circle_disabled(self):
        self.assertFalse(self.sweep(profile_type="circle", profile_sketch=None)["success"])

    def test_missing_profile(self):
        self.assertFalse(self.sweep(profile_sketch="Missing")["success"])

    def test_listing_failure(self):
        failure = {"success": False}
        self.sw.list_bodies.return_value = failure
        self.assertIs(self.sweep(), failure)

    def test_profile_selection_failure(self):
        self.profile.Select2.return_value = False
        self.assertFalse(self.sweep()["success"])
        self.fm.CreateDefinition.assert_not_called()

    def test_path_selection_exception(self):
        self.path.Select2.side_effect = RuntimeError("COM")
        self.assertFalse(self.sweep()["success"])
        self.select_by_id2.assert_called_with(self.doc, "Path", "SKETCH", append=True, mark=4)

    def test_no_typed_manager(self):
        self.typed.return_value = None
        self.assertFalse(self.sweep()["success"])

    def test_no_definition(self):
        self.fm.CreateDefinition.return_value = None
        self.assertFalse(self.sweep()["success"])

    def test_creation_exception(self):
        self.fm.CreateFeature.side_effect = RuntimeError("COM")
        self.assertFalse(self.sweep()["success"])
        self.doc.ClearSelection2.assert_called_with(True)

    def test_no_feature(self):
        self.fm.CreateFeature.return_value = None
        self.assertFalse(self.sweep()["success"])
        self.sw._delete_feature_object.assert_not_called()

    def test_dead_feature(self):
        self.feature_face_count.return_value = 0
        self.assertFalse(self.sweep()["success"])
        self.sw._delete_feature_object.assert_called_once_with(self.doc, self.feat, "Sweep1", True)

    def test_rename_failure(self):
        failure = {"success": False}
        self.sw._rename_new_body.return_value = failure
        self.assertIs(self.sweep(feature_name="Named"), failure)
        self.sw._delete_feature_object.assert_called_once_with(self.doc, self.feat, "Named", True)

    def test_verification_failure(self):
        self.sw.verify_named_body.return_value = {"success": False}
        self.assertFalse(self.sweep()["success"])
        self.sw._delete_feature_object.assert_called_once_with(self.doc, self.feat, "Sweep1", True)


class RevolveTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.sw.list_bodies = Mock(return_value={"success": True, "data": {"bodies": [{"name": "Old"}]}})
        self.sw.run_transaction = Mock(return_value={"success": False})

    def test_listing_failure(self):
        failure = {"success": False}
        self.sw.list_bodies.return_value = failure
        self.assertIs(self.sw.create_revolved_body({}, {}, "New"), failure)

    def test_duplicate_body(self):
        self.assertFalse(self.sw.create_revolved_body({}, {}, "Old")["success"])
        self.sw.run_transaction.assert_not_called()

    def test_merge_rejected(self):
        self.assertFalse(self.sw.create_revolved_body({}, {"merge": True}, "New")["success"])
        self.sw.run_transaction.assert_not_called()

    def test_transaction_failure(self):
        failure = {"success": False}
        self.sw.run_transaction.return_value = failure
        self.assertIs(self.sw.create_revolved_body({}, {}, "New", feature_name="Named"), failure)
        args = self.sw.run_transaction.call_args.kwargs
        self.assertEqual(args["operations"][1]["args"]["feature_name"], "Named")
        self.assertFalse(args["operations"][1]["args"]["merge"])
        self.assertEqual(args["invariants"]["solid_body_count"], 2)


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "mesh.stl"
        self.ops = Ops()
        self.ops._write_stl(str(self.path), [((0,0,1),(1,2,3),(4,5,6),(7,8,9))], True, "test")

    def test_invalid_orientation(self):
        with self.assertRaises(ValueError):
            self.ops._silhouette_projection("diagonal")

    def test_no_mesh(self):
        with self.assertRaisesRegex(ValueError, "requires"):
            self.ops._load_projected_mesh([], "front")

    def test_missing_mesh(self):
        with self.assertRaisesRegex(ValueError, "not found"):
            self.ops._load_projected_mesh([str(self.path) + ".missing"], "front")

    def test_combined_budget(self):
        with self.assertRaisesRegex(ValueError, "Combined"):
            self.ops._load_projected_mesh([str(self.path)] * 2, "front", 1)

    def test_projection_axes(self):
        for orientation, expected in (("front", [1,2]), ("back", [-1,2]),
                                      ("right", [-3,2]), ("left", [3,2]),
                                      ("top", [1,-3]), ("bottom", [1,3])):
            with self.subTest(orientation=orientation):
                projected, metadata = self.ops._load_projected_mesh([str(self.path)], orientation)
                np.testing.assert_allclose(projected[0,0], expected)
                self.assertEqual(metadata["triangle_count"], 1)
