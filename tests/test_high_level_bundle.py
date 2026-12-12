import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from test_v6 import FakeAutomation


class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        for name in ("create_revolved_body", "create_swept_member",
                     "create_multibody_insert", "shell", "mirror_feature",
                     "linear_pattern", "circular_pattern", "execute_cad_plan",
                     "create_parametric_sketch"):
            setattr(self.sw, name, Mock(return_value={"success": True}))

    def test_dispatch(self):
        for kind, name in {
            "revolved_shell": "create_revolved_body",
            "tubular_member": "create_swept_member",
            "clearance_insert": "create_multibody_insert",
            "clearance_pocket": "create_multibody_insert",
            "cap_and_opening": "create_multibody_insert",
            "uniform_shell": "shell", "symmetric_pair": "mirror_feature",
            "linear_feature_array": "linear_pattern",
            "circular_feature_array": "circular_pattern",
        }.items():
            with self.subTest(kind=kind):
                self.assertTrue(self.sw.create_semantic_primitive(kind, {"x": 1})["success"])
                getattr(self.sw, name).assert_called_with(x=1)

    def test_arrays(self):
        for pattern in ("linear", "circular"):
            self.sw.create_semantic_primitive("hole_or_rib_array", {"pattern": pattern, "count": 3})
            getattr(self.sw, pattern + "_pattern").assert_called_with(count=3)

    def test_invalid_array(self):
        self.assertFalse(self.sw.create_semantic_primitive("hole_or_rib_array", {"pattern": "typo"})["success"])
        self.sw.linear_pattern.assert_not_called()

    def test_unknown(self):
        self.assertFalse(self.sw.create_semantic_primitive("unknown", {})["success"])

    def test_hinge_requires_plan(self):
        self.assertFalse(self.sw.create_semantic_primitive("printable_hinge", {})["success"])
        self.sw.execute_cad_plan.assert_not_called()

    def test_hinge_transaction(self):
        operations = [{"id": "a"}]
        self.sw.create_semantic_primitive("printable_hinge", {"operations": operations})
        self.sw.execute_cad_plan.assert_called_once_with(
            "semantic:printable_hinge", operations,
            transaction={"checkpoint_before": True, "rollback_on_failure": True},
            invariants=None)

    def test_capsule(self):
        self.sw.create_semantic_primitive("capsule_profile", {"width": 4, "height": 10})
        args = self.sw.create_parametric_sketch.call_args.kwargs
        self.assertEqual(len(args["entities"]), 4)
        self.assertEqual(args["entities"][0]["start"], [2, -3])
        self.assertTrue(args["validation"]["require_closed"])

    def test_circle_capsule(self):
        self.sw.create_semantic_primitive("capsule_profile", {"width": 4, "height": 4})
        self.assertEqual(self.sw.create_parametric_sketch.call_args.kwargs["entities"],
                         [{"id": "circle", "type": "circle", "center": [0, 0], "radius": 2}])

    def test_invalid_capsules(self):
        for params in ({}, {"width": "bad", "height": 4}, {"width": 0, "height": 4},
                       {"width": 4, "height": 2}, {"width": 4, "height": float("nan")},
                       {"width": -1, "height": 4}):
            with self.subTest(params=params):
                self.assertFalse(self.sw.create_semantic_primitive("capsule_profile", params)["success"])
        self.sw.create_parametric_sketch.assert_not_called()


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.sldprt"
        self.source.write_bytes(b"original")
        self.part = self.root / "out.sldprt"
        self.step = self.root / "out.step"
        self.mesh = self.root / "meshes"
        self.body = SimpleNamespace(Name="Body")
        self.doc = SimpleNamespace(EditRebuild3=lambda: True, GetBodies2=lambda *a: [self.body])
        self.sw.get_active_doc = Mock(return_value=(self.doc, None))
        self.sw._get_doc_path = Mock(return_value=str(self.source))
        self.sw.record_rebuild = Mock()
        self.sw.list_bodies = Mock(return_value={"success": True, "data": {"bodies": [
            {"name": "Body", "face_count": 6, "bbox": {"min": [0,0,0], "max": [1,1,0]}}]}})
        self.sw._save_copy = Mock(side_effect=lambda doc, path: self.write(path, b"native"))
        self.sw.export_file = Mock(side_effect=lambda path: self.write(path, b"step"))
        self.sw._inspect_sldprt = Mock(return_value={})
        self.sw._inspect_step = Mock(return_value={"solid_body_count": 1})
        self.sw._export_body_stl = Mock(side_effect=lambda doc, body, path, settings: self.write(path, b"mesh"))
        self.sw._inspect_stl = Mock(return_value={"bbox": {"min": [0,0,0], "max": [1,1,0]}})

    def write(self, path, data):
        Path(path).write_bytes(data)
        return {"success": True}

    def run_bundle(self, **kwargs):
        args = dict(sldprt_path=str(self.part), step_path=str(self.step),
                    stl_directory=str(self.mesh), unit="mm")
        args.update(kwargs)
        result = self.sw.export_bundle(**args)
        self.assertFalse(list(self.root.rglob(".solidworks-mcp-export-*")))
        self.assertEqual(self.source.read_bytes(), b"original")
        return result

    def test_success(self):
        result = self.run_bundle()
        self.assertTrue(result["success"], result)
        self.assertEqual(self.part.read_bytes(), b"native")
        self.assertEqual(self.step.read_bytes(), b"step")
        self.assertEqual((self.mesh / "Body.stl").read_bytes(), b"mesh")
        self.assertTrue((self.root / "manifest.json").exists())

    def test_no_report(self):
        self.assertTrue(self.run_bundle(report=False, bodies=["Body"])["success"])
        self.assertFalse((self.root / "manifest.json").exists())

    def test_unsaved(self):
        self.sw._get_doc_path.return_value = ""
        self.assertFalse(self.run_bundle()["success"])

    def test_source_protected(self):
        self.assertFalse(self.run_bundle(sldprt_path=str(self.source), overwrite=True)["success"])
        self.sw.record_rebuild.assert_not_called()

    def test_duplicate(self):
        self.assertFalse(self.run_bundle(step_path=str(self.part))["success"])

    def test_existing(self):
        self.part.write_bytes(b"old")
        self.assertFalse(self.run_bundle()["success"])
        self.assertEqual(self.part.read_bytes(), b"old")

    def test_rebuild_failure(self):
        self.doc.EditRebuild3 = lambda: False
        self.assertFalse(self.run_bundle()["success"])
        self.sw._save_copy.assert_not_called()

    def test_missing_body(self):
        self.assertFalse(self.run_bundle(bodies=["missing"])["success"])

    def test_empty_document(self):
        self.doc.GetBodies2 = lambda *a: []
        self.assertFalse(self.run_bundle()["success"])

    def test_unverified_body(self):
        self.sw.list_bodies.return_value = {"success": True, "data": {"bodies": []}}
        self.assertFalse(self.run_bundle()["success"])

    def test_part_failure(self):
        self.sw._save_copy.side_effect = None
        self.sw._save_copy.return_value = {"success": False}
        self.assertFalse(self.run_bundle()["success"])
        self.assertFalse(self.part.exists())

    def test_step_failure(self):
        self.sw.export_file.side_effect = None
        self.sw.export_file.return_value = {"success": False}
        self.assertFalse(self.run_bundle()["success"])
        self.assertFalse(self.part.exists())

    def test_step_count(self):
        self.sw._inspect_step.return_value = {"solid_body_count": 2}
        self.assertFalse(self.run_bundle()["success"])

    def test_stl_failure(self):
        self.sw._export_body_stl.side_effect = RuntimeError("mesh failure")
        self.assertFalse(self.run_bundle()["success"])
        self.assertFalse(self.part.exists())

    def test_commit_failure(self):
        self.sw._commit_export_targets = Mock(side_effect=RuntimeError("commit failure"))
        self.assertFalse(self.run_bundle()["success"])
        self.assertFalse(self.part.exists())

    def test_bad_filename(self):
        self.assertFalse(self.run_bundle(bodies=["Body"], naming={"Body": "../bad"})["success"])
