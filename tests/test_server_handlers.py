import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch, AsyncMock
from solidworks_mcp import server
from solidworks_mcp.automation.jobs import Job
from test_server_dispatch import ServerDispatchTests


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.sw=Mock()
        self.sw.is_connected=True
        self.doc=NS(SketchManager=NS(ActiveSketch=None),FirstFeature=None,GetTitle="Part")
        self.sw.app=NS(ActiveDoc=self.doc)
        self.sw.get_active_doc.return_value=(self.doc,None)
        self.sw._result.return_value={"success":False}
        p=patch.object(server,"sw_automation",self.sw)
        p.start()
        self.addCleanup(p.stop)

    def test_close_delegates(self):
        self.sw.exit_sketch.return_value={"success":False}
        self.assertFalse(server._close_sketch_handler()["success"])
        self.sw.exit_sketch.assert_called_once_with()

    def test_features_and_sketch_status(self):
        tail=NS(Name="Boss",GetTypeName2="Extrusion",GetNextFeature=None)
        self.doc.FirstFeature=NS(Name="Sketch1",GetTypeName2="ProfileFeature",GetNextFeature=tail)
        self.doc.SketchManager.ActiveSketch=NS(Name="Sketch1")
        self.assertEqual(server._list_features_fixed()["data"]["count"],2)
        data=server._get_sketch_status_handler()["data"]
        self.assertEqual(data["sketch_names"],["Sketch1"])
        self.assertEqual(data["extrusion_count"],1)
        self.assertTrue(data["has_active_sketch"])

    def test_document_failure(self):
        failure={"success":False}
        self.sw.get_active_doc.return_value=(None,failure)
        self.assertIs(server._list_features_fixed(),failure)
        self.assertIs(server._get_sketch_status_handler(),failure)

    def test_diagnostic_exceptions(self):
        self.sw.get_active_doc.side_effect=RuntimeError("COM")
        self.assertFalse(server._list_features_fixed()["success"])
        self.assertFalse(server._get_sketch_status_handler()["success"])

    def test_freeze_bar(self):
        self.sw.ensure_features_not_frozen.return_value={"enabled":False}
        self.assertTrue(server._fix_freeze_bar_handler()["success"])
        self.sw.ensure_features_not_frozen.side_effect=RuntimeError("COM")
        self.assertFalse(server._fix_freeze_bar_handler()["success"])

    def test_connection_failure(self):
        self.sw.is_connected=False
        failure={"success":False}
        self.sw.connect.return_value=failure
        self.assertIs(server._fix_freeze_bar_handler(),failure)
        self.assertIs(server._execute_python_fixed("result=1"),failure)
        self.assertFalse(server._get_environment_status()["success"])

    def test_environment(self):
        self.sw._runtime.report.return_value={}
        self.sw.ensure_features_not_frozen.return_value={}
        with patch.object(server,"get_typed_module",return_value=object()), patch.object(server,"get_modeler",return_value=object()), patch.object(server,"detect_modal_dialog",return_value={"state":"ready"}):
            data=server._get_environment_status()["data"]
        self.assertEqual(data["active_document"],"Part")
        self.assertTrue(data["modeler_available"])

    def test_python_execution(self):
        result=server._execute_python_fixed("import sys; print('hello'); print('warning',file=sys.stderr); result=math.sqrt(9)")
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["result"],"3.0")
        self.assertIn("hello",result["data"]["stdout"])
        self.assertIn("warning",result["data"]["stderr"])

    def test_python_no_output(self):
        self.assertTrue(server._execute_python_fixed("pass")["success"])

    def test_python_errors(self):
        self.assertEqual(server._execute_python_fixed("if")["data"]["error_type"],"SyntaxError")
        self.assertEqual(server._execute_python_fixed("raise ValueError('test')")["data"]["error_type"],"ValueError")

    def test_async_submit(self):
        with patch.object(server.job_manager,"submit",return_value=Job("abc", "pass")) as submit:
            result=server._execute_python_async("result=1",{"max_runtime_sec":4},{"max_elapsed_sec":8})
        self.assertEqual(result["data"]["job_id"],"abc")
        self.assertEqual(submit.call_args.kwargs["watchdog"]["max_runtime_sec"],4)

    def test_job_missing(self):
        self.assertFalse(server._get_job_result("")["success"])
        with patch.object(server.job_manager,"wait",return_value=None):
            self.assertFalse(server._get_job_result("missing")["success"])

    def test_job_statuses(self):
        for status in ("pending","running","done","error","blocked","timeout"):
            job=NS(id="abc",status=status,error="failure",to_dict=lambda:{"stdout":"out","stderr":"err","result":3})
            with patch.object(server.job_manager,"wait",return_value=job):
                result=server._get_job_result("abc",1)
            self.assertEqual(result["success"],status in ("pending","running","done"))
            if status=="done":
                self.assertIn("=== Result ===",result["message"])

    def test_main_stdio(self):
        manager=Mock()
        manager.__aenter__=AsyncMock(return_value=("read","write"))
        manager.__aexit__=AsyncMock(return_value=False)
        with patch.object(server,"stdio_server",return_value=manager), patch.object(server.server,"run",new_callable=AsyncMock) as run:
            asyncio.run(server.main())
        self.assertEqual(run.call_args.args[:2],("read","write"))


class ExtraDispatchTests(unittest.TestCase):
    setUp=ServerDispatchTests.setUp
    invoke=ServerDispatchTests.invoke

    def test_helper_routes(self):
        for name,helper,args,expected in [
            ("close_sketch","_close_sketch_handler",{},()),
            ("get_sketch_status","_get_sketch_status_handler",{},()),
            ("fix_freeze_bar","_fix_freeze_bar_handler",{},()),
            ("get_environment_status","_get_environment_status",{},()),
            ("execute_python","_execute_python_fixed",{"code":"pass"},("pass",)),
            ("execute_python_async","_execute_python_async",{"code":"pass"},("pass",None,None)),
            ("get_job_result","_get_job_result",{"job_id":"abc","timeout":1},("abc",1)),
        ]:
            result = {"success": True, "message": "ok"}
            if name == "execute_python_async":
                result["data"] = Job("abc", "pass").activity()
            with self.subTest(name=name), patch.object(server,helper,return_value=result) as fn:
                self.assertIn("[SUCCESS]",self.invoke(name,args)[0])
                fn.assert_called_once_with(*expected)

    def test_unknown_tool(self):
        self.sw._result.return_value=self.sw._error("UNKNOWN","unknown")
        self.assertIn("[ERROR]",self.invoke("not_a_tool",{})[0])

    def test_dispatch_exception(self):
        self.sw.list_bodies.side_effect=RuntimeError("COM")
        self.assertIn("[ERROR]",self.invoke("list_bodies",{})[0])
        self.runtime.finish_tool.assert_called_once()

    def test_hard_budget(self):
        self.sw.list_bodies.return_value={"success":True,"message":"ok"}
        self.runtime.budget_violation.return_value={"limit":"max_rebuilds","warn_only":False}
        _,data=self.invoke("list_bodies",{})
        self.assertEqual(data["error"]["code"],"BUDGET_EXCEEDED")

    def test_recovery(self):
        self.sw.PLAN_OPERATIONS={"list_bodies"}
        self.sw.list_bodies.return_value=self.sw._error("FAILED","failed", recoverable=True)
        self.sw.recover_environment.return_value={"data":{"retry":{"success":True,"message":"recovered"}}}
        header,data=self.invoke("list_bodies",{"recovery":{"auto_recover":True}})
        self.assertIn("[SUCCESS]",header)
        self.assertTrue(data["automatic_recovery"]["attempted"])
        self.assertNotIn("retry",data["automatic_recovery"]["recovery"])

    def test_ignored_argument(self):
        self.sw.list_bodies.return_value={"success":True,"message":"ok"}
        _,data=self.invoke("list_bodies",{"typo_argument":1})
        self.assertIn("IGNORED_ARGUMENTS",[w["code"] for w in data["warnings"]])

    def test_units(self):
        with patch.object(server,"set_default_unit") as setter:
            _,data=self.invoke("set_units",{"unit":"mm"})
        setter.assert_called_once_with("mm")
        self.assertEqual(data["unit"],"mm")

    def test_list_jobs(self):
        with patch.object(server.job_manager,"list",return_value=[]):
            _,data=self.invoke("list_jobs",{})
        self.assertEqual(data["jobs"],[])

    def test_new_tool_routes(self):
        cases=[("image_to_sketch",{"commit":{"mode":"preview"}},"_dispatch_offline_worker"),
               ("image_to_sketch",{"allow_unsaved_document":True},"_dispatch_two_phase_vector_commit"),
               ("compare_sketch_to_reference",{},"_dispatch_two_phase_sketch_comparison"),
               ("compare_body_silhouette_to_image",{},"_dispatch_two_phase_body_comparison"),
               ("compare_sketches",{},"_dispatch_two_phase_sketches_comparison")]
        for name,args,helper in cases:
            with self.subTest(name=name), patch.object(server,helper,return_value={"success":True,"message":"ok"}) as fn:
                self.assertIn("[SUCCESS]",self.invoke(name,args)[0])
                fn.assert_called_once()
