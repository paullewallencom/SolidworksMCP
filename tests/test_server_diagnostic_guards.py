import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp import server
from solidworks_mcp.automation.jobs import Job


class ServerDiagnosticGuards(unittest.TestCase):
    def setUp(self):
        self.sw = Mock()
        p = patch.object(server, "sw_automation", self.sw)
        p.start()
        self.addCleanup(p.stop)

    def test_absolute_log_path_is_preserved(self):
        from pathlib import Path
        path = Path.cwd() / "custom.log"
        self.assertEqual(server._resolve_log_file(str(path)), path)

    def test_unknown_schema_does_not_report_spurious_arguments(self):
        with patch.object(server, "_SCHEMA_PROPERTIES", {"known": {"x"}}):
            self.assertEqual(server._ignored_arguments("unknown", {"x": 1}), [])

    def test_legacy_feature_type_fallback(self):
        feat = NS(Name="Legacy", GetTypeName2=None, GetTypeName="Boss",
                  IsSuppressed=True, GetNextFeature=None)
        self.sw.get_active_doc.return_value = (NS(FirstFeature=feat), None)
        result = server._list_features_fixed()
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["features"],
                         [{"name": "Legacy", "type": "Boss", "suppressed": True}])

    def test_feature_metadata_failure_preserves_other_features(self):
        tail = NS(Name="Good", GetTypeName2="Boss", GetNextFeature=None)
        head = NS(GetNextFeature=tail)
        self.sw.get_active_doc.return_value = (NS(FirstFeature=head), None)
        original = server.com_get
        def read(obj, name, *args, **kwargs):
            if obj is head and name == "Name":
                raise RuntimeError("metadata unavailable")
            return original(obj, name, *args, **kwargs)
        with patch.object(server, "com_get", side_effect=read):
            result = server._list_features_fixed()
        self.assertEqual(result["data"]["count"], 2)
        self.assertEqual(result["data"]["features"][0]["name"], "<error>")
        self.assertEqual(result["data"]["features"][1]["name"], "Good")

    def test_completed_job_without_output(self):
        job = NS(id="abc", status="done", to_dict=lambda: {
            "stdout": "", "stderr": "", "result": None})
        with patch.object(server.job_manager, "wait", return_value=job) as wait:
            result = server._get_job_result("abc", None)
        wait.assert_called_once_with("abc", 0.0)
        self.assertTrue(result["success"])
        self.assertEqual(result["message"], "Job abc: done")

    def test_freeze_handler_connects_before_operation(self):
        self.sw.is_connected = False
        self.sw.connect.return_value = {"success": True}
        self.sw.ensure_features_not_frozen.return_value = {"enabled": False}
        result = server._fix_freeze_bar_handler()
        self.assertTrue(result["success"])
        self.sw.connect.assert_called_once_with()
        self.sw.ensure_features_not_frozen.assert_called_once_with()

    def test_environment_without_document(self):
        self.sw.is_connected = True
        self.sw.app = NS(ActiveDoc=None)
        self.sw._runtime.report.return_value = {"rebuilds": 0}
        self.sw.ensure_features_not_frozen.side_effect = RuntimeError("no document")
        with patch.object(server, "get_typed_module", return_value=None), patch.object(server, "get_modeler", return_value=None), patch.object(server, "detect_modal_dialog", return_value={"state": "ready"}):
            result = server._get_environment_status()
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["active_document"])
        self.assertIsNone(result["data"]["freeze_bar"])
        self.assertFalse(result["data"]["modeler_available"])

    def test_environment_connection_exception(self):
        self.sw.is_connected = False
        self.sw.connect.side_effect = RuntimeError("connection lost")
        result = server._get_environment_status()
        self.assertFalse(result["success"])
        self.assertIn("connection lost", result["message"])
        self.sw.ensure_features_not_frozen.assert_not_called()

    def test_async_worker_connection_fallback_and_budget(self):
        app = NS(ActiveDoc=None)
        client = NS(GetObject=Mock(side_effect=RuntimeError("not running")),
                    Dispatch=Mock(return_value=app))
        with patch.dict(sys.modules, {"win32com": NS(client=client), "win32com.client": client}), patch.object(server.job_manager, "submit", return_value=Job("abc", "pass")) as submit, patch.object(server, "_build_exec_context", return_value={"context": True}) as build:
            result = server._execute_python_async("pass", budget={"max_elapsed_sec": 8})
            factory = submit.call_args.args[1]
            self.assertEqual(factory(), {"context": True})
        self.assertTrue(result["success"])
        self.assertEqual(submit.call_args.kwargs["watchdog"]["max_runtime_sec"], 8)
        client.Dispatch.assert_called_once_with("SldWorks.Application")
        build.assert_called_once_with(app, None)
