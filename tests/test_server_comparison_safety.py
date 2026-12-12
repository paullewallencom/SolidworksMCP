"""Server comparison safety: no screenshot or worker on unverified COM state."""
import copy
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, call, patch

from solidworks_mcp import server


def error(code, message, **kwargs):
    return {"success": False, "message": message,
            "data": {"error": {"code": code, **kwargs}}}


class Body:
    def __init__(self, name, visible):
        self.Name = name
        self.Visible = visible
        self.HideBody = Mock(side_effect=self.hide)

    def hide(self, hidden):
        self.Visible = not hidden


class ServerComparisonSafetyTests(unittest.TestCase):
    def setUp(self):
        self.sw = Mock()
        self.sw._error.side_effect = error
        self.a = Body("A", False)
        self.b = Body("B", True)
        self.doc = NS(GetBodies2=Mock(return_value=[self.b, self.a]),
                      GraphicsRedraw2=Mock())
        self.sw.get_active_doc.return_value = (self.doc, None)
        self.sw._resolve_stl_settings.return_value = {"preserve_origin": True}
        self.sw.take_screenshot.return_value = {"success": True, "data": {}}
        self.paths = []

        def export(doc, body, path, settings):
            self.assertIs(doc, self.doc)
            self.paths.append(Path(path))
            Path(path).write_bytes(b"native mesh")

        self.sw._export_body_stl.side_effect = export
        self.worker = self.enterContext(patch.object(
            server, "_dispatch_offline_worker",
            return_value={"success": True, "data": {}}))
        self.args = {"reference_image": "reference.png",
                     "screenshot_path": "candidate.png", "bodies": ["A"],
                     "budget": {"max_elapsed_sec": 10}}

    def compare(self, **changes):
        return server._dispatch_two_phase_body_comparison(
            self.sw, {**self.args, **changes})

    def assert_error(self, result, code):
        self.assertFalse(result["success"], result)
        self.assertEqual(result["data"]["error"]["code"], code)
        self.worker.assert_not_called()
        return result["data"]["error"].get("details", {})

    def assert_original_visibility(self):
        self.assertFalse(self.a.Visible)
        self.assertTrue(self.b.Visible)

    def assert_no_mutation(self):
        self.a.HideBody.assert_not_called()
        self.b.HideBody.assert_not_called()
        self.sw.take_screenshot.assert_not_called()
        self.sw._export_body_stl.assert_not_called()
        self.worker.assert_not_called()

    def test_invalid_budget_is_rejected_before_com(self):
        for value in (None, "invalid"):
            with self.subTest(value=value):
                self.assert_error(self.compare(budget={"max_elapsed_sec": value}),
                                  "INVALID_PLAN")
        self.sw.get_active_doc.assert_not_called()
        self.assert_no_mutation()

    def test_nonfinite_budget_is_rejected_before_com(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            with self.subTest(value=value):
                self.assert_error(self.compare(budget={"max_elapsed_sec": value}),
                                  "BUDGET_EXCEEDED")
        self.sw.get_active_doc.assert_not_called()
        self.assert_no_mutation()

    def test_mesh_must_preserve_cad_origin(self):
        self.sw._resolve_stl_settings.return_value = {"preserve_origin": False}
        self.assert_error(self.compare(), "INVALID_PLAN")
        self.sw.get_active_doc.assert_not_called()
        self.assert_no_mutation()

    def test_active_document_failure_does_not_modify_visibility(self):
        failure = error("NO_DOCUMENT", "Missing document")
        self.sw.get_active_doc.return_value = (None, failure)
        self.assertIs(self.compare(), failure)
        self.assert_no_mutation()

    def test_requested_missing_body_aborts_before_visibility_changes(self):
        details = self.assert_error(self.compare(bodies=["Absent"]), "INVARIANT_FAILED")
        self.assertEqual(details["existing_bodies"], ["A", "B"])
        self.assert_no_mutation()

    def test_empty_body_list_aborts_before_screenshot(self):
        self.doc.GetBodies2.return_value = []
        self.assert_error(self.compare(bodies=[]), "INVARIANT_FAILED")
        self.assert_no_mutation()

    def test_unreadable_original_visibility_prevents_all_body_mutations(self):
        self.a.Visible = None
        # B is enumerated before A; even B must not be touched.
        details = self.assert_error(self.compare(), "INVARIANT_FAILED")
        self.assertEqual(details["body"], "A")
        self.assert_no_mutation()

    def test_silent_hide_failure_prevents_capture_and_restores_visibility(self):
        # B should be hidden for capture, but the COM method silently no-ops.
        self.b.HideBody.side_effect = lambda hidden: None
        details = self.assert_error(self.compare(), "IMAGE_LOW_CONFIDENCE")
        self.assertIn("isolated visibility", details["screenshot"]["message"])
        self.assertTrue(details["visibility_restored"])
        self.assert_original_visibility()
        self.sw.take_screenshot.assert_not_called()
        self.sw._export_body_stl.assert_not_called()

    def test_unreadable_isolated_visibility_prevents_capture(self):
        def hide(hidden):
            self.b.Visible = None if hidden else True
        self.b.HideBody.side_effect = hide
        details = self.assert_error(self.compare(), "IMAGE_LOW_CONFIDENCE")
        self.assertIn("isolated visibility", details["screenshot"]["message"])
        self.assertTrue(details["visibility_restored"])
        self.assert_original_visibility()
        self.sw.take_screenshot.assert_not_called()

    def test_isolation_exception_restores_previously_changed_body(self):
        # B is hidden first; A then throws on the attempted show.
        def hide(hidden):
            if not hidden:
                raise RuntimeError("show failed")
            self.a.hide(hidden)
        self.a.HideBody.side_effect = hide
        details = self.assert_error(self.compare(), "IMAGE_LOW_CONFIDENCE")
        self.assertTrue(details["visibility_restored"])
        self.assert_original_visibility()
        self.assertEqual(self.b.HideBody.call_args_list, [call(True), call(False)])
        self.sw.take_screenshot.assert_not_called()

    def test_screenshot_exception_restores_original_visibility(self):
        self.sw.take_screenshot.side_effect = RuntimeError("capture failed")
        details = self.assert_error(self.compare(), "IMAGE_LOW_CONFIDENCE")
        self.assertIn("capture failed", details["screenshot"]["message"])
        self.assertTrue(details["visibility_restored"])
        self.assert_original_visibility()
        self.sw._export_body_stl.assert_not_called()

    def test_unreadable_screenshot_restores_visibility_before_failure(self):
        self.sw.take_screenshot.return_value = {
            "success": True, "data": {"frame_unreadable": True}}
        details = self.assert_error(self.compare(), "IMAGE_LOW_CONFIDENCE")
        self.assertTrue(details["screenshot"]["data"]["frame_unreadable"])
        self.assertTrue(details["visibility_restored"])
        self.assert_original_visibility()
        self.sw._export_body_stl.assert_not_called()

    def test_restore_exception_prevents_native_export(self):
        def hide(hidden):
            if hidden:
                raise RuntimeError("restore denied")
            self.a.hide(hidden)
        self.a.HideBody.side_effect = hide
        details = self.assert_error(self.compare(), "IMAGE_LOW_CONFIDENCE")
        self.assertFalse(details["visibility_restored"])
        restoration = details["screenshot"]["data"]["visibility_isolation"]
        self.assertIn("A: restore denied", restoration["restore_errors"])
        self.assertTrue(self.b.Visible)
        self.sw._export_body_stl.assert_not_called()

    def test_silent_restore_failure_is_not_reported_as_success(self):
        def hide(hidden):
            if not hidden:
                self.a.hide(hidden)
        self.a.HideBody.side_effect = hide
        details = self.assert_error(self.compare(), "IMAGE_LOW_CONFIDENCE")
        self.assertFalse(details["visibility_restored"])
        self.assertTrue(self.a.Visible)
        self.assertIn("A: visibility read-back mismatch",
                      details["screenshot"]["data"]["visibility_isolation"]["restore_errors"])
        self.sw._export_body_stl.assert_not_called()

    def test_unreadable_restored_visibility_is_failure(self):
        def hide(hidden):
            self.a.Visible = None if hidden else True
        self.a.HideBody.side_effect = hide
        details = self.assert_error(self.compare(), "IMAGE_LOW_CONFIDENCE")
        self.assertFalse(details["visibility_restored"])
        self.sw._export_body_stl.assert_not_called()

    def test_redraw_exception_is_tolerated_only_with_verified_visibility(self):
        self.doc.GraphicsRedraw2.side_effect = RuntimeError("redraw unavailable")
        result = self.compare()
        self.assertTrue(result["success"], result)
        self.assert_original_visibility()
        self.assertEqual(self.doc.GraphicsRedraw2.call_count, 2)
        self.worker.assert_called_once()
        self.assertTrue(all(not path.exists() for path in self.paths))

    def test_default_body_selection_is_sorted_and_temporary_meshes_are_cleaned(self):
        def worker(instance, name, args):
            self.assertIs(instance, self.sw)
            self.assertEqual(name, "compare_body_silhouette_to_image")
            self.assertEqual(args["bodies"], ["A", "B"])
            self.assertEqual(args["mesh_settings"]["body_names"], ["A", "B"])
            self.assertTrue(all(Path(path).is_file() for path in args["mesh_paths"]))
            isolation = args["screenshot_data"]["visibility_isolation"]
            self.assertEqual(isolation["previous_visibility"], {"A": False, "B": True})
            self.assertTrue(isolation["restored"])
            self.assert_original_visibility()
            return {"success": True}
        self.worker.side_effect = worker
        result = self.compare(bodies=[])
        self.assertTrue(result["success"], result)
        self.assertEqual(len(self.paths), 2)
        self.assertTrue(all(not path.exists() for path in self.paths))
        self.assert_original_visibility()

    def test_screenshot_budget_exhaustion_stops_before_mesh_export(self):
        with patch.object(server.time, "monotonic", side_effect=[0, 11]):
            details = self.assert_error(self.compare(), "BUDGET_EXCEEDED")
        self.assertEqual(details["elapsed_sec"], 11)
        self.assert_original_visibility()
        self.sw._export_body_stl.assert_not_called()

    def test_failed_native_export_cleans_partial_mesh_and_preserves_visibility(self):
        def export(doc, body, path, settings):
            self.paths.append(Path(path))
            Path(path).write_bytes(b"partial")
            raise RuntimeError("tessellation failed")
        self.sw._export_body_stl.side_effect = export
        details = self.assert_error(self.compare(), "INVARIANT_FAILED")
        self.assertEqual(details["stage"], "com_native_mesh_export")
        self.assertEqual(details["body_names"], ["A"])
        self.assertEqual(len(self.paths), 1)
        self.assertFalse(self.paths[0].exists())
        self.assert_original_visibility()

    def test_invalid_exported_mesh_is_never_sent_to_worker(self):
        self.sw._inspect_stl.side_effect = ValueError("invalid mesh")
        details = self.assert_error(self.compare(), "INVARIANT_FAILED")
        self.assertEqual(details["backend"], "solidworks_itessellation")
        self.assertEqual(len(self.paths), 1)
        self.assertFalse(self.paths[0].exists())
        self.assert_original_visibility()

    def test_mesh_export_budget_exhaustion_cleans_files_and_skips_worker(self):
        with patch.object(server.time, "monotonic", side_effect=[0, 1, 11]):
            details = self.assert_error(self.compare(), "BUDGET_EXCEEDED")
        self.assertEqual(details["elapsed_sec"], 11)
        self.assertEqual(len(self.paths), 1)
        self.assertFalse(self.paths[0].exists())
        self.assert_original_visibility()

    def test_body_comparison_counts_only_existing_string_artifacts(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "report.json"
            path.write_text("{}", encoding="utf-8")
            result = self.compare(outputs={"report": str(path),
                                           "missing": str(path) + ".missing",
                                           "value": None})
            self.assertTrue(result["success"], result)
        self.sw._runtime.increment.assert_called_once_with("verification_artifacts")


class ServerWorkerDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.sw = Mock()
        self.sw._error.side_effect = error
        self.geometry = {"entities": [{"id": 1}], "contours": []}

    def test_worker_timeout_carries_bounded_progress_and_output(self):
        def run(command, **kwargs):
            progress = Path(kwargs["env"]["SOLIDWORKS_MCP_WORKER_PROGRESS"])
            progress.write_text("x" * 5000 + "last stage", encoding="utf-8")
            raise subprocess.TimeoutExpired(command, 1, output="o" * 3000, stderr="diagnostic")

        with patch.object(server.subprocess, "run", side_effect=run):
            result = server._dispatch_offline_worker(self.sw, "image_to_sketch",
                                                      {"budget": {"max_elapsed_sec": 1}})
        details = result["data"]["error"]["details"]
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["error"]["code"], "BUDGET_EXCEEDED")
        self.assertEqual(len(details["progress_tail"]), 4000)
        self.assertTrue(details["progress_tail"].endswith("last stage"))
        self.assertEqual(len(details["stdout_tail"]), 2000)
        self.assertEqual(details["stderr_tail"], "diagnostic")

    def test_sketch_reference_counts_only_existing_output_files(self):
        self.sw._load_geometry_payload.return_value = ({"success": True}, self.geometry)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "report.json"
            path.write_text("{}", encoding="utf-8")
            args = {"sketch_name": "A", "reference_image": "ref.png",
                    "outputs": {"report": str(path), "missing": str(path) + ".missing",
                                "unset": None}}
            original = copy.deepcopy(args)
            with patch.object(server, "_dispatch_offline_worker",
                              return_value={"success": True}):
                result = server._dispatch_two_phase_sketch_comparison(self.sw, args)
            self.assertTrue(result["success"], result)
            self.assertEqual(args, original)
        self.sw._runtime.increment.assert_called_once_with("verification_artifacts")

    def test_direct_sketch_zero_budget_never_reads_geometry(self):
        args = {"reference_sketch": "A", "candidate_sketch": "B",
                "budget": {"max_elapsed_sec": 0}}
        with patch.object(server, "_dispatch_offline_worker") as worker:
            result = server._dispatch_two_phase_sketches_comparison(self.sw, args)
        self.assertEqual(result["data"]["error"]["code"], "BUDGET_EXCEEDED")
        self.sw._load_geometry_payload.assert_not_called()
        worker.assert_not_called()

    def test_direct_sketch_reference_failure_prevents_candidate_export(self):
        failure = error("GEOMETRY_UNAVAILABLE", "Reference missing")
        self.sw._load_geometry_payload.return_value = (failure, None)
        with patch.object(server, "_dispatch_offline_worker") as worker:
            result = server._dispatch_two_phase_sketches_comparison(
                self.sw, {"reference_sketch": "A", "candidate_sketch": "B"})
        self.assertIs(result, failure)
        self.sw._load_geometry_payload.assert_called_once()
        worker.assert_not_called()

    def test_direct_sketch_export_budget_prevents_worker_start(self):
        self.sw._load_geometry_payload.return_value = ({"success": True}, self.geometry)
        args = {"reference_sketch": "A", "candidate_sketch": "B",
                "budget": {"max_elapsed_sec": 1}}
        with patch.object(server.time, "monotonic", side_effect=[0, 2]), \
             patch.object(server, "_dispatch_offline_worker") as worker:
            result = server._dispatch_two_phase_sketches_comparison(self.sw, args)
        self.assertEqual(result["data"]["error"]["code"], "BUDGET_EXCEEDED")
        self.assertEqual(self.sw._load_geometry_payload.call_count, 2)
        worker.assert_not_called()

    def test_direct_sketch_report_counts_real_artifact(self):
        self.sw._load_geometry_payload.return_value = ({"success": True}, self.geometry)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "report.json"
            path.write_text("{}", encoding="utf-8")
            with patch.object(server, "_dispatch_offline_worker",
                              return_value={"success": True}):
                result = server._dispatch_two_phase_sketches_comparison(
                    self.sw, {"reference_sketch": "A", "candidate_sketch": "B",
                              "report_path": str(path)})
            self.assertTrue(result["success"], result)
        self.sw._runtime.increment.assert_called_once_with("verification_artifacts")


if __name__ == "__main__":
    unittest.main()
