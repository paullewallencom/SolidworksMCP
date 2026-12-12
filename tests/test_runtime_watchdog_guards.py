"""Runtime accounting, preference guards and isolated watchdog tests."""
import json
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from solidworks_mcp.automation import runtime as rt, ui_watchdog_worker as wd


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.state = rt.RuntimeState()

    def test_structured_unknown_defaults(self):
        result = rt.structured_error("UNKNOWN","message")
        self.assertEqual(result["stage"],"unknown")
        self.assertFalse(result["recoverable"])

    def test_structured_explicit_overrides(self):
        result = rt.structured_error("BUSY","message",stage="custom",recoverable=False,details={"x":1})
        self.assertEqual(result["stage"],"custom")
        self.assertFalse(result["recoverable"])
        self.assertEqual(result["details"],{"x":1})

    def test_legacy_mappings(self):
        for message,code in [("0 faces","FEATURE_DEAD"),("outside the expected","FEATURE_WRONG_BBOX"),("merged unexpectedly","UNEXPECTED_BODY_MERGE"),("interference","BODY_INTERFERENCE"),("modal dialog","MODAL_DIALOG_BLOCKING"),("self-intersect","SKETCH_SELF_INTERSECTION"),("not closed","SKETCH_OPEN_CONTOUR"),("save failed","DOCUMENT_UNSAVED"),("freeze bar","FREEZE_BAR_STATE_INVALID"),("already exists","FILE_EXISTS"),("require a part","WRONG_DOCUMENT_TYPE"),("does not match the active document type","WRONG_DOCUMENT_TYPE")]:
            with self.subTest(message=message):
                result = rt.enrich_legacy_error({"success":False,"message":message})
                self.assertEqual(result["data"]["error"]["code"],code)

    def test_legacy_existing_error_preserved(self):
        result = {"success":False,"data":{"error":{"code":"custom"}}}
        self.assertIs(rt.enrich_legacy_error(result),result)
        self.assertEqual(result["data"]["error"]["code"],"custom")

    def test_legacy_name_fallback(self):
        for name,code in rt.LEGACY_NAME_CODES.items():
            result = rt.enrich_legacy_error({"success":False,"error_name":name})
            self.assertEqual(result["data"]["error"]["code"],code)

    def test_observe_com(self):
        self.state.observe_com("get","Name")
        self.assertEqual(self.state.report()["com_operations"],1)

    def test_tool_failure_counts_deleted_features(self):
        token = self.state.begin_tool("delete",{},{"feature_count":3})
        self.state.finish_tool(token,False,{"feature_count":1})
        report = self.state.report()
        self.assertEqual(report["features_deleted"],2)
        self.assertEqual(report["per_tool"]["delete"]["failures"],1)
        self.assertIsNone(report["last_safe_operation"])

    def test_tool_success_counts_created_features_and_body(self):
        token = self.state.begin_tool("create",{},{"feature_count":1,"solid_body_count":0})
        self.state.finish_tool(token,True,{"feature_count":3,"solid_body_count":1})
        report = self.state.report()
        self.assertEqual(report["features_created"],2)
        self.assertIsNotNone(report["seconds_since_last_new_solid_body"])
        self.assertEqual(report["last_safe_operation"]["tool"],"create")

    def test_argument_hash_stable(self):
        a = self.state.begin_tool("x",{"a":1,"b":2})
        b = self.state.begin_tool("x",{"b":2,"a":1})
        self.assertEqual(a["arguments_hash"],b["arguments_hash"])

    def test_entities_scoped_by_document(self):
        self.state.register_entities("doc1","Sketch1",{"line":1})
        self.assertEqual(self.state.get_entities("doc1","Sketch1"),{"line":1})
        self.assertEqual(self.state.get_entities("doc2","Sketch1"),{})

    def test_idempotency_isolated_copies(self):
        result = {"data":[1]}
        self.state.idempotent_put("key",result)
        result["data"].append(2)
        read = self.state.idempotent_get("key")
        read["data"].append(3)
        self.assertEqual(self.state.idempotent_get("key"),{"data":[1]})
        self.assertIsNone(self.state.idempotent_get("missing"))
        self.state.idempotent_put(None,result)
        self.assertIsNone(self.state.idempotent_get(None))

    def test_report_checkpoint_and_ratio(self):
        self.state.last_checkpoint_at = rt.time.time()
        self.state.increment("verification_artifacts",6)
        self.state.increment("cad_result_files",2)
        report = self.state.report()
        self.assertEqual(report["verification_to_cad_result_ratio"],3)
        self.assertIsNotNone(report["seconds_since_last_checkpoint"])

    def test_budget_saved_body_anchor(self):
        self.state.last_saved_body_at = 90
        with patch.object(rt.time,"time",return_value=100):
            result = self.state.budget_violation({"max_elapsed_without_saved_body_sec":5,"warn_only":True})
        self.assertEqual(result["actual"],10)
        self.assertTrue(result["warn_only"])

    def test_budget_boundaries(self):
        self.assertIsNone(self.state.budget_violation({"max_rebuilds_per_sketch":2},rebuilds=2))
        self.assertEqual(self.state.budget_violation({"max_solver_time_per_sketch_sec":1},solver_time=2)["limit"],"max_solver_time_per_sketch_sec")
        self.assertEqual(self.state.budget_violation({"max_rollbacks_per_component":0},rollbacks=1)["limit"],"max_rollbacks_per_component")

    def test_invalid_guard_policy(self):
        with self.assertRaises(ValueError):
            rt.DimensionInputGuard(None,self.state,"invalid")

    def test_guard_disable_rejected(self):
        with patch.object(rt,"resolve_solidworks_constant",return_value=1),patch.object(rt,"com_get",side_effect=[True,False,True]):
            with self.assertRaisesRegex(RuntimeError,"Could not disable"):
                rt.DimensionInputGuard(None,self.state).__enter__()

    def test_guard_readback_still_enabled(self):
        with patch.object(rt,"resolve_solidworks_constant",return_value=1),patch.object(rt,"com_get",side_effect=[True,True,True]):
            with self.assertRaisesRegex(RuntimeError,"read-back"):
                rt.DimensionInputGuard(None,self.state).__enter__()

    def test_guard_false_setter_but_disabled(self):
        with patch.object(rt,"resolve_solidworks_constant",return_value=1),patch.object(rt,"com_get",side_effect=[True,False,False]):
            with rt.DimensionInputGuard(None,self.state,"leave_disabled") as guard:
                self.assertTrue(guard.disabled_verified)
        self.assertFalse(guard.restored)

    def test_guard_session_preserves_first_original(self):
        self.state.session_preferences["swInputDimValOnCreate"] = True
        with patch.object(rt,"resolve_solidworks_constant",return_value=1),patch.object(rt,"com_get",side_effect=[False,True,False]):
            with rt.DimensionInputGuard(None,self.state,"session_scoped"):
                pass
        self.assertTrue(self.state.session_preferences["swInputDimValOnCreate"])

    def test_guard_restore_failure(self):
        with patch.object(rt,"resolve_solidworks_constant",return_value=1),patch.object(rt,"com_get",side_effect=[True,True,False,False,False]):
            with self.assertRaisesRegex(RuntimeError,"Could not restore"):
                with rt.DimensionInputGuard(None,self.state):
                    pass

    def test_guard_restore_failure_preserves_original_exception(self):
        with patch.object(rt,"resolve_solidworks_constant",return_value=1),patch.object(rt,"com_get",side_effect=[True,True,False,False,False]):
            with self.assertRaisesRegex(ValueError,"original"):
                with rt.DimensionInputGuard(None,self.state):
                    raise ValueError("original")

    def test_atomic_json_replaces_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"nested"/"state.json"
            rt.atomic_json_write(path,{"old":True})
            self.assertEqual(rt.atomic_json_write(path,{"new":"value"}),str(path))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),{"new":"value"})
            self.assertEqual(list(path.parent.iterdir()),[path])

    def test_default_state_directory(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(rt.tempfile,"gettempdir",return_value=tmp):
            self.assertTrue(rt.default_state_dir().is_dir())


    def test_tool_unchanged_features(self):
        token = self.state.begin_tool("inspect",{},{"feature_count":3})
        self.state.finish_tool(token,True,{"feature_count":3})
        report = self.state.report()
        self.assertEqual(report["features_created"],0)
        self.assertEqual(report["features_deleted"],0)

    def test_guard_exit_without_enter_does_not_modify_preferences(self):
        guard = rt.DimensionInputGuard(None,self.state)
        with patch.object(rt,"com_get") as read:
            self.assertFalse(guard.__exit__(None,None,None))
        read.assert_not_called()
        self.assertIsNone(guard.restored)


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = {"stop_path":str(self.root/"stop"),"ready_path":str(self.root/"ready"),"event_path":str(self.root/"event"),"com_state_path":str(self.root/"com"),"job_id":"test","capture_screenshot":False,"dialog_detail_wait_sec":0,"auto_resolve_known":["dimension_modify"]}
        self.config_path = self.root/"config"
        self.clear = {"modal":False}
        self.known = {"modal":True,"window_details":[{"classification":"dimension_modify"}]}

    def execute(self, scans, resolution=None):
        self.config_path.write_text(json.dumps(self.config),encoding="utf-8")
        with patch.object(wd,"detect_modal_dialog",side_effect=scans),patch.object(wd.time,"sleep"),patch.object(wd,"resolve_known_dialog",return_value=resolution or {"resolved":False}) as resolve:
            code = wd.run(self.config_path)
        return code,resolve

    def event(self):
        return json.loads(Path(self.config["event_path"]).read_text(encoding="utf-8"))

    def test_stop_file(self):
        Path(self.config["stop_path"]).touch()
        self.assertEqual(self.execute([])[0],0)

    def test_timeout(self):
        self.config["max_runtime_sec"] = -1
        self.assertEqual(self.execute([])[0],2)
        self.assertEqual(self.event()["state"],"TIMEOUT")

    def test_ready_written_then_modal(self):
        code,_ = self.execute([self.clear,self.clear,self.known,self.known])
        self.assertEqual(code,3)
        self.assertTrue(json.loads(Path(self.config["ready_path"]).read_text())["ready"])

    def test_modal_disappears_before_detail_scan(self):
        code,_ = self.execute([self.known,self.clear,self.known,self.known])
        self.assertEqual(code,3)

    def test_known_dialog_recovered(self):
        code,resolve = self.execute([self.known,self.known],{"resolved":True})
        self.assertEqual(code,0)
        self.assertEqual(self.event()["state"],"UI_RECOVERED")
        resolve.assert_called_once()

    def test_causal_mismatch_prevents_resolution(self):
        self.config["caused_by"] = {"com_method":"Expected"}
        Path(self.config["com_state_path"]).write_text(json.dumps({"com_method":"Other","started_at":0}))
        code,resolve = self.execute([self.known,self.known])
        self.assertEqual(code,3)
        resolve.assert_not_called()
        self.assertFalse(self.event()["event"]["causal_identity_match"])

    def test_multiple_dialogs_never_auto_resolved(self):
        modal = {"modal":True,"window_details":[{},{}]}
        code,resolve = self.execute([modal,modal])
        self.assertEqual(code,3)
        resolve.assert_not_called()

    def test_deferred_screenshot_persisted(self):
        self.config["capture_screenshot"] = True
        with patch.object(wd,"capture_ui_problem_screenshot",return_value={"_deferred_image":object()}),patch.object(wd,"persist_ui_problem_screenshot",return_value={"path":"saved.png"}) as persist:
            code,_ = self.execute([self.known,self.known],{"resolved":True})
        self.assertEqual(code,0)
        persist.assert_called_once()
        self.assertEqual(self.event()["event"]["screenshot"],"saved.png")

    def test_unknown_dialog_screenshot(self):
        self.config["capture_screenshot"] = True
        modal = {"modal":True,"window_details":[{"classification":"unknown"}]}
        with patch.object(wd,"capture_ui_problem_screenshot",return_value={"path":"blocked.png"}) as capture:
            code,_ = self.execute([modal,modal])
        self.assertEqual(code,3)
        capture.assert_called_once()
        self.assertEqual(self.event()["event"]["screenshot"],"blocked.png")

    def test_invalid_json_returns_none(self):
        path = self.root/"invalid"
        path.write_text("{")
        self.assertIsNone(wd._read_json(path))

    def test_modal_disappears_during_detail_wait(self):
        self.config["dialog_detail_wait_sec"] = 1
        pending = {"modal":True,"window_details":[]}
        with patch.object(wd.time,"monotonic",return_value=0):
            code,_ = self.execute([pending,pending,self.clear,self.known,self.known])
        self.assertEqual(code,3)
        self.assertEqual(self.event()["event"]["dialog"],self.known["window_details"][0])

    def test_detail_wait_skipped_when_stop_requested(self):
        self.config["dialog_detail_wait_sec"] = 1
        pending = {"modal":True,"window_details":[]}
        self.config_path.write_text(json.dumps(self.config),encoding="utf-8")
        def scan(include_controls):
            if include_controls:
                Path(self.config["stop_path"]).touch()
            return pending
        with patch.object(wd,"detect_modal_dialog",side_effect=scan) as detect,patch.object(wd.time,"monotonic",return_value=0):
            code = wd.run(self.config_path)
        self.assertEqual(code,3)
        self.assertEqual(detect.call_count,2)

    def test_cli_requires_config_argument(self):
        import warnings
        with patch.object(wd.sys,"argv",["ui_watchdog_worker"]),warnings.catch_warnings():
            warnings.filterwarnings("ignore",category=RuntimeWarning,message=".*found in sys.modules.*")
            with self.assertRaisesRegex(SystemExit,"Usage:"):
                runpy.run_module(wd.__name__,run_name="__main__")

    def test_cli_returns_worker_exit_code(self):
        import warnings
        Path(self.config["stop_path"]).touch()
        self.config_path.write_text(json.dumps(self.config),encoding="utf-8")
        with patch.object(wd.sys,"argv",["ui_watchdog_worker",str(self.config_path)]),warnings.catch_warnings():
            warnings.filterwarnings("ignore",category=RuntimeWarning,message=".*found in sys.modules.*")
            with self.assertRaises(SystemExit) as raised:
                runpy.run_module(wd.__name__,run_name="__main__")
        self.assertEqual(raised.exception.code,0)
