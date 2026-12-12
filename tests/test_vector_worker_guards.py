import json
import os
import runpy
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

from solidworks_mcp import vector_worker as worker


class VectorWorkerGuards(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.request = self.root / "request.json"
        self.response = self.root / "output" / "response.json"
        self.progress = self.root / "progress.jsonl"
        env = patch.dict(os.environ, {"SOLIDWORKS_MCP_WORKER_PROGRESS": str(self.progress)})
        env.start()
        self.addCleanup(env.stop)

    def invoke(self, name, arguments=None, result=None):
        self.request.write_text(json.dumps({"name": name, "arguments": arguments}), encoding="utf-8")
        if result is None:
            result = {"success": True, "data": {"label": "geometry"}}
        with patch.object(worker, "SolidWorksAutomation") as factory, patch.object(worker, "dispatch_new_tool", return_value=result) as dispatch:
            self.assertEqual(worker.main(str(self.request), str(self.response)), 0)
            dispatch.assert_called_once_with(factory.return_value, name, arguments or {})
        self.assertEqual(json.loads(self.response.read_text(encoding="utf-8")), result)
        self.assertFalse(self.response.with_name("response.json.tmp").exists())

    def reject(self, name, arguments, message):
        self.request.write_text(json.dumps({"name": name, "arguments": arguments}), encoding="utf-8")
        with patch.object(worker, "dispatch_new_tool") as dispatch:
            with self.assertRaisesRegex(ValueError, message):
                worker.main(str(self.request), str(self.response))
            dispatch.assert_not_called()
        self.assertFalse(self.response.exists())

    def test_analyze_only(self):
        self.invoke("image_to_sketch", {"commit": {"mode": "analyze_only"}})
        records = [json.loads(line) for line in self.progress.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["stage"] for r in records], ["request_read_start", "request_read_complete", "analysis_start", "analysis_complete", "response_committed"])
        self.assertTrue(records[-2]["success"])

    def test_preview(self):
        self.invoke("image_to_sketch", {"commit": {"mode": "preview"}})

    def test_default_commit_rejected(self):
        self.reject("image_to_sketch", None, "may not perform")

    def test_force_commit_rejected(self):
        self.reject("image_to_sketch", {"commit": {"mode": "force_commit"}}, "may not perform")

    def test_unknown_operation(self):
        self.reject("connect", {}, "Unsupported offline")

    def test_reference_comparison(self):
        self.invoke("compare_sketch_to_reference", {"geometry_payload": {}})

    def test_reference_comparison_missing_geometry(self):
        self.reject("compare_sketch_to_reference", {}, "geometry_payload")

    def test_body_comparison(self):
        self.invoke("compare_body_silhouette_to_image", {"capture_screenshot": False})

    def test_body_capture_rejected(self):
        self.reject("compare_body_silhouette_to_image", {"capture_screenshot": True}, "pre-captured")

    def test_compare_sketches(self):
        self.invoke("compare_sketches", {"reference_geometry": {}, "candidate_geometry": {}})

    def test_compare_missing_reference(self):
        self.reject("compare_sketches", {"candidate_geometry": {}}, "both exported")

    def test_compare_missing_candidate(self):
        self.reject("compare_sketches", {"reference_geometry": {}}, "both exported")

    def test_failed_analysis_response(self):
        self.invoke("compare_sketches", {"reference_geometry": {}, "candidate_geometry": {}}, {"success": False})
        records = [json.loads(line) for line in self.progress.read_text(encoding="utf-8").splitlines()]
        self.assertFalse(records[-2]["success"])

    def test_progress_disabled(self):
        with patch.dict(os.environ, {"SOLIDWORKS_MCP_WORKER_PROGRESS": ""}):
            worker._progress("disabled")
        self.assertFalse(self.progress.exists())

    def test_progress_write_failure(self):
        with patch.dict(os.environ, {"SOLIDWORKS_MCP_WORKER_PROGRESS": str(self.root / "missing" / "progress")}):
            worker._progress("unwritable")
        self.assertFalse(self.progress.exists())

    def test_cli_usage(self):
        with patch.object(sys, "argv", ["vector_worker"]), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            with self.assertRaisesRegex(SystemExit, "Usage:"):
                runpy.run_module("solidworks_mcp.vector_worker", run_name="__main__")

    def test_cli_success(self):
        self.request.write_text(json.dumps({"name": "image_to_sketch", "arguments": {"commit": {"mode": "preview"}}}), encoding="utf-8")
        with patch.object(sys, "argv", ["vector_worker", str(self.request), str(self.response)]), patch("solidworks_mcp.automation.SolidWorksAutomation"), patch("solidworks_mcp.tool_registry.dispatch_new_tool", return_value={"success": True}), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            with self.assertRaises(SystemExit) as caught:
                runpy.run_module("solidworks_mcp.vector_worker", run_name="__main__")
        self.assertEqual(caught.exception.code, 0)
        self.assertEqual(json.loads(self.response.read_text(encoding="utf-8")), {"success": True})
