"""Exercise MCP tool dispatch while replacing the live SOLIDWORKS session."""
import asyncio
import json
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from solidworks_mcp import server


class ServerDispatchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.admission = server.RecoveryAdmission(directory.name)
        admission = patch.object(server, "_recovery_admission", self.admission)
        admission.start()
        self.addCleanup(admission.stop)
        self.sw = Mock()
        self.runtime = self.sw._runtime
        self.runtime.report.return_value = {"rebuilds": 0, "solver_time_sec": 0, "rollbacks": 0}
        self.runtime.budget_violation.return_value = None
        self.runtime.finish_tool.return_value = 0.012345
        self.sw._document_snapshot.return_value = {"solid_body_count": 1}
        self.sw.ui_preflight.return_value = None
        self.sw.ui_postflight.side_effect = lambda name, result, mutating: result
        self.sw._get_doc_path.return_value = ""
        self.sw._error.side_effect = lambda code, message, **kw: {
            "success": False, "message": message, "error_code": 1, "error_name": code,
            "data": {"error": {"code": code, **kw}}}
        swap = patch.object(server, "sw_automation", self.sw)
        swap.start()
        self.addCleanup(swap.stop)

    def invoke(self, name, args):
        block, = asyncio.run(server.call_tool(name, args))
        self.assertEqual(block.type, "text")
        header, _, payload = block.text.partition("\nDetails: ")
        return header, json.loads(payload) if payload else {}

    def test_body_query_passes_filters_and_reports_server_milliseconds(self):
        self.sw.list_bodies.return_value = {"success": True, "message": "Listed", "data": {"count": 23}}
        header, data = self.invoke("list_bodies", {"include_hidden": False, "unit": "mm"})
        self.assertEqual(header, "[SUCCESS] Listed")
        self.assertEqual(data["count"], 23)
        self.assertEqual(data["server_elapsed_ms"], 12.345)
        self.sw.list_bodies.assert_called_once_with(False, "mm")

    def test_preflight_failure_finishes_without_invoking_operation(self):
        self.sw.ui_preflight.return_value = self.sw._error("BLOCKED", "Blocked by dialog")
        header, _ = self.invoke("create_sketch", {})
        self.assertIn("[ERROR] Blocked by dialog", header)
        self.sw.create_sketch.assert_not_called()
        self.runtime.finish_tool.assert_called_once_with(
            self.runtime.begin_tool.return_value, False, self.sw._document_snapshot.return_value)

    def test_unsaved_first_sketch_requires_explicit_decision(self):
        header, data = self.invoke("create_sketch", {})
        self.assertIn("[ERROR]", header)
        self.assertEqual(data["error"]["code"], "DOCUMENT_UNSAVED")
        self.sw.save_document.assert_not_called()
        self.sw.create_sketch.assert_not_called()

    def test_failed_save_aborts_sketch_creation(self):
        self.sw.save_document.return_value = self.sw._error("SAVE_FAILED", "Could not save")
        _, data = self.invoke("create_sketch", {"save_path": "C:/parts/test.SLDPRT"})
        self.assertEqual(data["error"]["code"], "SAVE_FAILED")
        self.sw.save_document.assert_called_once_with("C:/parts/test.SLDPRT")
        self.sw.create_sketch.assert_not_called()

    def test_requested_save_happens_before_first_sketch(self):
        self.sw.save_document.return_value = {"success": True}
        self.sw.create_sketch.return_value = {"success": True, "message": "Created"}
        path = "C:/parts/test.SLDPRT"
        header, _ = self.invoke("create_sketch", {"save_path": path, "plane": "Top"})
        self.assertEqual(header, "[SUCCESS] Created")
        relevant = [c for c in self.sw.method_calls if c[0] in ("save_document", "create_sketch")]
        self.assertEqual(relevant, [call.save_document(path), call.create_sketch("Top")])

    def test_explicit_unsaved_opt_in_skips_save(self):
        self.sw.create_sketch.return_value = {"success": True, "message": "Created"}
        header, _ = self.invoke("create_sketch", {"allow_unsaved_document": True})
        self.assertEqual(header, "[SUCCESS] Created")
        self.sw.save_document.assert_not_called()
        self.sw.create_sketch.assert_called_once_with("Front")

    def test_budget_warning_preserves_body_result_and_uses_metric_deltas(self):
        self.runtime.report.side_effect = [
            {"rebuilds": 7, "solver_time_sec": 12, "rollbacks": 2},
            {"rebuilds": 9, "solver_time_sec": 15, "rollbacks": 3}]
        self.runtime.budget_violation.return_value = {"limit": "max_rebuilds", "warn_only": True}
        self.sw.list_bodies.return_value = {"success": True, "message": "Listed", "data": {"count": 23}}
        budget = {"max_rebuilds": 1}
        header, data = self.invoke("list_bodies", {"budget": budget})
        self.runtime.budget_violation.assert_called_once_with(budget, rebuilds=2, solver_time=3, rollbacks=1)
        self.assertEqual(header, "[SUCCESS] Listed")
        self.assertEqual(data["count"], 23)
        self.assertIn("BUDGET_EXCEEDED", [w["code"] for w in data["warnings"]])

    def test_successful_save_tracks_file_and_body_progress(self):
        self.sw.save_document.return_value = {"success": True, "message": "Saved"}
        header, _ = self.invoke("save_document", {"filepath": "sample.SLDPRT", "copy": True})
        self.assertEqual(header, "[SUCCESS] Saved")
        self.sw.save_document.assert_called_once_with("sample.SLDPRT", False, copy=True, save_referenced=False)
        self.runtime.increment.assert_called_once_with("files_saved")
        self.assertGreater(self.runtime.last_saved_body_at, 0)
