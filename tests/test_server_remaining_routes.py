import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch, AsyncMock

from solidworks_mcp import server
from solidworks_mcp.automation.jobs import Job
import test_server_dispatch as fixtures


class RemainingRoutes(unittest.TestCase):
    setUp = fixtures.ServerDispatchTests.setUp
    invoke = fixtures.ServerDispatchTests.invoke

    def test_discovery_found_and_missing(self):
        for found in (True, False):
            with self.subTest(found=found), patch.object(server, "get_solidworks_info", return_value={"found": found}):
                header, data = self.invoke("get_solidworks_info", {})
                self.assertIn("[SUCCESS]" if found else "[ERROR]", header)
                self.assertIs(data["found"], found)

    def test_empty_scripts_never_dispatch(self):
        self.sw._result.return_value = self.sw._error("INVALID_INPUT", "Code is required")
        with patch.object(server, "_execute_python_fixed") as sync, patch.object(server, "_execute_python_async") as async_exec:
            for name in ("execute_python", "execute_python_async"):
                header, _ = self.invoke(name, {"code": ""})
                self.assertIn("Code is required", header)
            sync.assert_not_called()
            async_exec.assert_not_called()

    def test_list_features_route(self):
        with patch.object(server, "_list_features_fixed", return_value={"success": True, "message": "Listed", "data": {"count": 2}}) as handler:
            header, data = self.invoke("list_features", {})
        handler.assert_called_once_with()
        self.assertEqual(data["count"], 2)

    def test_drawing_view_arguments(self):
        self.sw.insert_drawing_view.return_value = {"success": True, "message": "Inserted"}
        header, _ = self.invoke("insert_drawing_view", {"view_name": "*Top", "x": 20, "y": 30, "model_path": "part.SLDPRT", "scale_numerator": 1, "scale_denominator": 2, "name": "Top", "unit": "mm"})
        self.assertIn("[SUCCESS]", header)
        self.sw.insert_drawing_view.assert_called_once_with("*Top", 20, 30, "part.SLDPRT", 1, 2, "Top", "mm")

    def test_recovery_without_retry_preserves_original_failure(self):
        self.sw.PLAN_OPERATIONS = {"list_bodies"}
        self.sw.list_bodies.return_value = self.sw._error("FAILED", "Original failure", recoverable=True)
        self.sw.recover_environment.return_value = {"data": {"recovered": False}}
        header, data = self.invoke("list_bodies", {"recovery": {"auto_recover": True}})
        self.assertIn("Original failure", header)
        self.assertEqual(data["error"]["code"], "FAILED")
        self.sw.list_bodies.assert_called_once()

    def test_failure_before_runtime_token(self):
        with patch.object(server, "_is_effectively_mutating", side_effect=RuntimeError("classification failed")):
            header, data = self.invoke("list_bodies", {})
        self.assertIn("classification failed", header)
        self.runtime.finish_tool.assert_not_called()
        self.sw.list_bodies.assert_not_called()


class DiagnosticContracts(unittest.TestCase):
    def test_formatter_without_details(self):
        self.assertEqual(server.format_result({"success": True, "message": "Ready"}), "[SUCCESS] Ready")

    def test_sketch_manager_failure_and_unrelated_feature(self):
        class Doc:
            FirstFeature = NS(GetTypeName2="ReferencePlane", GetNextFeature=None)
            @property
            def SketchManager(self):
                raise RuntimeError("unavailable")
        sw = Mock()
        sw.get_active_doc.return_value = (Doc(), None)
        with patch.object(server, "sw_automation", sw):
            result = server._get_sketch_status_handler()
        self.assertTrue(result["success"])
        self.assertFalse(result["data"]["has_active_sketch"])
        self.assertEqual(result["data"]["feature_count"], 1)
        self.assertEqual(result["data"]["extrusion_count"], 0)

    def test_feature_type_failure_does_not_prevent_next_feature(self):
        head = NS(GetNextFeature=NS(GetTypeName2="Extrusion", GetNextFeature=None))
        sw = Mock()
        sw.get_active_doc.return_value = (NS(SketchManager=NS(ActiveSketch=None), FirstFeature=head), None)
        original = server.com_get
        def read(obj, name, *args, **kwargs):
            if obj is head and name == "GetTypeName2":
                raise RuntimeError("unavailable")
            return original(obj, name, *args, **kwargs)
        with patch.object(server, "sw_automation", sw), patch.object(server, "com_get", side_effect=read):
            result = server._get_sketch_status_handler()
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["extrusion_count"], 1)

    def test_run_invokes_async_main(self):
        with patch.object(server, "main", new_callable=AsyncMock) as main:
            server.run()
        main.assert_awaited_once_with()


    def test_successful_connection_executes_script(self):
        sw = Mock(is_connected=False, app=None)
        sw.connect.return_value = {"success": True}
        with patch.object(server, "sw_automation", sw), patch.object(server, "_build_exec_context", return_value={}) as build:
            result = server._execute_python_fixed("result = 42")
        sw.connect.assert_called_once_with()
        build.assert_called_once_with(None, None)
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["result"], "42")

    def test_budget_without_elapsed_limit_preserves_watchdog(self):
        with patch.object(server.job_manager, "submit", return_value=Job("job", "pass")) as submit:
            result = server._execute_python_async("pass", {"max_runtime_sec": 7}, {"max_rebuilds": 2})
        self.assertTrue(result["success"])
        self.assertEqual(submit.call_args.kwargs["watchdog"], {"max_runtime_sec": 7})


class ServerInitializationContracts(unittest.TestCase):
    def test_direct_entrypoint_with_log_fallback(self):
        import logging
        import tempfile
        from pathlib import Path

        # Execute the actual module source in an independent namespace.
        # Never reload the shared server or start a real stdio transport.
        source = Path(server.__file__)
        config = Mock(log_file="custom.log")
        handler = Mock()
        transport = Mock()
        transport.list_tools.return_value = lambda fn: fn
        transport.call_tool.return_value = lambda fn: fn
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("solidworks_mcp.config.get_config", return_value=config), patch("solidworks_mcp.automation.SolidWorksAutomation"), patch("solidworks_mcp.automation.jobs.JobManager"), patch("mcp.server.Server", return_value=transport), patch("logging.FileHandler", side_effect=[OSError("denied"), handler]) as file_handler, patch("logging.basicConfig") as configure, patch("tempfile.gettempdir", return_value=directory), patch("asyncio.run") as run:
                namespace = {"__name__": "__main__", "__package__": "solidworks_mcp", "__file__": str(source)}
                try:
                    exec(compile(source.read_bytes(), str(source), "exec"), namespace)
                    self.assertEqual(namespace["LOG_FILE"], root / "SolidworksMCP" / "custom.log")
                    self.assertEqual(file_handler.call_count, 2)
                    self.assertEqual(configure.call_args.kwargs["handlers"], [handler])
                    run.assert_called_once()
                finally:
                    if run.called:
                        run.call_args.args[0].close()


class GenericDispatchContracts(unittest.TestCase):
    setUp = fixtures.ServerDispatchTests.setUp
    invoke = fixtures.ServerDispatchTests.invoke

    def test_generic_capability_route(self):
        expected = {"success": True, "message": "Capabilities", "data": {"version": "test"}}
        with patch.object(server, "dispatch_new_tool", return_value=expected) as dispatch:
            header, data = self.invoke("get_capabilities", {})
        dispatch.assert_called_once_with(self.sw, "get_capabilities", {})
        self.assertEqual(header, "[SUCCESS] Capabilities")
        self.assertEqual(data["version"], "test")
