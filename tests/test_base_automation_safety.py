"""Regression coverage for safe connection and base UI boundaries."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import Mock, call, patch

from solidworks_mcp.automation.base import SolidWorksAutomation
from solidworks_mcp.constants import SwErrors

MODULE = "solidworks_mcp.automation.base"


class BaseAutomationSafetyTests(unittest.TestCase):
    def setUp(self):
        with patch(MODULE + ".set_com_observer"):
            self.sw = SolidWorksAutomation()
        self.app = NS(RevisionNumber="34.5.2", ActiveDoc=NS(GetTitle=lambda: "Part"))
        self.sw._config = NS(exe_path="auto", startup_timeout=2,
                             connection_retry_interval=0.1)

    def attach(self):
        self.sw._sw_app = self.app
        self.sw._connected = True

    def assert_code(self, response, code):
        self.assertFalse(response["success"])
        self.assertEqual(response["data"]["error"]["code"], code)

    def test_connection_health_property(self):
        self.attach()
        self.assertTrue(self.sw.is_connected)
        self.assertIs(self.sw.app, self.app)

    def test_stale_connection_is_cleared(self):
        self.attach()
        self.app.RevisionNumber = lambda: (_ for _ in ()).throw(RuntimeError("dead"))
        self.assertFalse(self.sw.is_connected)
        self.assertIsNone(self.sw.app)

    def test_connect_already_connected_does_not_change_preferences(self):
        self.attach()
        self.sw.ensure_features_not_frozen = Mock()
        result = self.sw.connect()
        self.assertTrue(result["success"])
        self.assertTrue(result["data"]["already_connected"])
        self.sw.ensure_features_not_frozen.assert_not_called()

    def test_connection_attaches_without_freeze_changes(self):
        self.sw._try_connect_com = Mock(side_effect=lambda: (self.attach() or True))
        self.sw.ensure_features_not_frozen = Mock()
        result = self.sw.connect()
        self.assertTrue(result["success"])
        self.assertFalse(result["data"]["launched"])
        self.sw.ensure_features_not_frozen.assert_not_called()

    def test_attachment_failure_does_not_launch_missing_executable(self):
        self.sw._try_connect_com = Mock(return_value=False)
        with patch(MODULE + ".find_solidworks", return_value=None), patch(MODULE + ".os.startfile", create=True) as launch:
            result = self.sw.connect()
        self.assertEqual(result["error_code"], SwErrors.swSolidWorksNotFound)
        launch.assert_not_called()

    def test_com_connection_fallback_after_rejection(self):
        with patch(MODULE + ".pythoncom.CoInitialize"), patch(MODULE + ".win32com.client.GetObject", side_effect=RuntimeError("busy")), patch(MODULE + ".win32com.client.Dispatch", return_value=self.app) as dispatch, patch(MODULE + ".win32com.client.dynamic.Dispatch", side_effect=AttributeError("raw not available")):
            self.assertTrue(self.sw._try_connect_com())
        dispatch.assert_called_once()
        self.assertIs(self.sw.app, self.app)

    def test_all_com_connection_methods_fail_without_partial_attachment(self):
        with patch(MODULE + ".pythoncom.CoInitialize", side_effect=RuntimeError("COM")):
            self.assertFalse(self.sw._try_connect_com())
        self.assertFalse(self.sw._connected)
        self.assertIsNone(self.sw.app)

    def test_com_none_object_is_not_valid_connection(self):
        with patch(MODULE + ".pythoncom.CoInitialize"), patch(MODULE + ".win32com.client.GetObject", return_value=None), patch(MODULE + ".win32com.client.Dispatch", return_value=None), patch(MODULE + ".win32com.client.dynamic.Dispatch", return_value=None), patch(MODULE + ".win32com.client.GetActiveObject", return_value=None):
            self.assertFalse(self.sw._try_connect_com())
        self.assertIsNone(self.sw.app)

    def test_com_revision_failure_disallows_attachment(self):
        bad = NS(RevisionNumber=lambda: (_ for _ in ()).throw(RuntimeError("invalid")))
        with patch(MODULE + ".pythoncom.CoInitialize"), patch(MODULE + ".win32com.client.GetObject", return_value=bad), patch(MODULE + ".win32com.client.Dispatch", return_value=bad), patch(MODULE + ".win32com.client.dynamic.Dispatch", side_effect=AttributeError("raw not available")), patch(MODULE + ".win32com.client.GetActiveObject", return_value=bad):
            self.assertFalse(self.sw._try_connect_com())
        self.assertIsNone(self.sw.app)

    def test_launch_retries_and_reports_elapsed_time(self):
        self.sw._config.exe_path = "C:/SOLIDWORKS.exe"
        attempts = iter([False, True])
        def attempt():
            result = next(attempts)
            if result:
                self.attach()
            return result
        self.sw._try_connect_com = Mock(side_effect=attempt)
        clock = iter([0, 0, 0.1, 0.1, 0.2])
        with patch(MODULE + ".os.path.exists", return_value=True), patch(MODULE + ".os.startfile", create=True) as launch, patch(MODULE + ".time.monotonic", side_effect=lambda: next(clock)), patch(MODULE + ".time.sleep") as sleep:
            result = self.sw.connect()
        self.assertTrue(result["success"], result)
        self.assertTrue(result["data"]["launched"])
        launch.assert_called_once()
        sleep.assert_called_once()

    def test_invalid_retry_interval_does_not_launch(self):
        self.sw._config.exe_path = "C:/SOLIDWORKS.exe"
        self.sw._config.connection_retry_interval = 0
        self.sw._try_connect_com = Mock(return_value=False)
        with patch(MODULE + ".os.path.exists", return_value=True), patch(MODULE + ".os.startfile", create=True) as launch:
            result = self.sw.connect()
        self.assertFalse(result["success"])
        launch.assert_not_called()

    def test_get_active_doc_returns_no_document(self):
        self.attach()
        self.app.ActiveDoc = None
        doc, error = self.sw.get_active_doc()
        self.assertIsNone(doc)
        self.assertEqual(error["error_code"], SwErrors.swNoActiveDocument)

    def test_get_active_doc_accepts_callable_wrapper(self):
        self.attach()
        self.app.ActiveDoc = lambda: "Part"
        self.assertEqual(self.sw.get_active_doc(), ("Part", None))

    def test_get_active_doc_handles_com_failure(self):
        self.attach()
        self.app.ActiveDoc = lambda: (_ for _ in ()).throw(RuntimeError("COM"))
        doc, error = self.sw.get_active_doc()
        self.assertIsNone(doc)
        self.assertEqual(error["error_code"], SwErrors.swConnectionError)

    def test_get_active_doc_preserves_connection_error(self):
        self.sw.connect = Mock(return_value=self.sw._result(False, "failed", SwErrors.swConnectionError))
        self.assertEqual(self.sw.get_active_doc()[1]["message"], "failed")

    def test_non_mutating_preflight_skips_modal_scan(self):
        with patch(MODULE + ".detect_modal_dialog", side_effect=AssertionError("scanned")):
            self.assertIsNone(self.sw.ui_preflight("inspect"))

    def test_ui_preflight_ready(self):
        with patch(MODULE + ".detect_modal_dialog", return_value={"state": "UI_READY", "modal": False}):
            self.assertIsNone(self.sw.ui_preflight("extrude", mutating=True))

    def test_ui_preflight_modal(self):
        with patch(MODULE + ".detect_modal_dialog", return_value={"state": "UI_BLOCKED", "modal": True}):
            self.assert_code(self.sw.ui_preflight("extrude", mutating=True), "MODAL_DIALOG_BLOCKING")

    def test_ui_preflight_unknown_state(self):
        with patch(MODULE + ".detect_modal_dialog", return_value={"state": "UI_UNKNOWN", "modal": False}):
            self.assert_code(self.sw.ui_preflight("extrude", mutating=True), "UI_STATE_UNKNOWN")

    def test_ui_preflight_missing_state_fails_closed(self):
        with patch(MODULE + ".detect_modal_dialog", return_value={"modal": False}):
            self.assert_code(self.sw.ui_preflight("extrude", mutating=True), "UI_STATE_UNKNOWN")

    def test_ui_preflight_exception_fails_closed(self):
        with patch(MODULE + ".detect_modal_dialog", side_effect=OSError("Win32")):
            self.assert_code(self.sw.ui_preflight("extrude", mutating=True), "UI_STATE_UNKNOWN")

    def test_ui_preflight_invalid_scan_fails_closed(self):
        with patch(MODULE + ".detect_modal_dialog", return_value=None):
            self.assert_code(self.sw.ui_preflight("extrude", mutating=True), "UI_STATE_UNKNOWN")

    def test_ui_postflight_ready_keeps_result(self):
        result = {"success": True}
        with patch(MODULE + ".detect_modal_dialog", return_value={"state": "UI_READY", "modal": False}):
            self.assertIs(self.sw.ui_postflight("extrude", result, mutating=True), result)

    def test_ui_postflight_exception_preserves_partial_result(self):
        result = {"success": True, "data": {"feature": "Boss"}}
        with patch(MODULE + ".detect_modal_dialog", side_effect=RuntimeError("scan")):
            error = self.sw.ui_postflight("extrude", result, mutating=True)
        self.assert_code(error, "UI_STATE_UNKNOWN")
        self.assertEqual(error["data"]["error"]["details"]["partial_result"], result)

    def test_ui_postflight_non_mutating_skips_scan(self):
        result = {"success": True}
        with patch(MODULE + ".detect_modal_dialog", side_effect=AssertionError("scanned")):
            self.assertIs(self.sw.ui_postflight("inspect", result), result)

    def test_disconnect_does_not_close_application(self):
        self.attach()
        self.sw.restore_session_preferences = Mock()
        self.assertTrue(self.sw.disconnect()["success"])
        self.sw.restore_session_preferences.assert_called_once()
        self.assertIsNone(self.sw.app)

    def test_restore_session_preference_verified(self):
        values = {"current": False}
        self.sw._sw_app = NS(
            SetUserPreferenceToggle=lambda key, value: values.update(current=value),
            GetUserPreferenceToggle=lambda key: values["current"])
        self.sw._runtime.session_preferences["swInputDimValOnCreate"] = True
        with patch(MODULE + ".resolve_solidworks_constant", return_value=3):
            self.sw.restore_session_preferences()
        self.assertTrue(values["current"])
        self.assertNotIn("swInputDimValOnCreate", self.sw._runtime.session_preferences)

    def test_ui_postflight_missing_state_preserves_partial_result(self):
        result = {"success": False, "data": {"partial": True}}
        with patch(MODULE + ".detect_modal_dialog", return_value={"modal": False}):
            error = self.sw.ui_postflight("extrude", result, mutating=True)
        self.assert_code(error, "UI_STATE_UNKNOWN")
        self.assertEqual(error["data"]["error"]["details"]["partial_result"], result)

    def test_ui_postflight_modal_reports_blocked_without_screenshot(self):
        result = {"success": True}
        self.sw.take_screenshot = Mock(side_effect=OSError("unavailable"))
        with patch(MODULE + ".detect_modal_dialog", return_value={
                "state": "UI_BLOCKED_KNOWN_DIALOG", "modal": True}):
            error = self.sw.ui_postflight("extrude", result, mutating=True)
        self.assert_code(error, "MODAL_DIALOG_BLOCKING")
        self.assertEqual(error["data"]["error"]["details"]["partial_result"], result)

    def test_document_snapshot_handles_missing_active_doc(self):
        self.sw._sw_app = NS(ActiveDoc=None)
        self.assertEqual(self.sw._document_snapshot(),
                         {"document": None, "feature_count": 0,
                          "solid_body_count": 0})

    def test_document_snapshot_counts_available_geometry(self):
        doc = NS(GetTitle=lambda: "Part1", GetPathName=lambda: "C:/Part1",
                 GetFeatureCount=lambda: 3, GetBodies2=lambda *args: [1, 2],
                 SketchManager=NS(ActiveSketch=NS(
                     GetFeature=lambda: NS(Name="Sketch1"))))
        snapshot = self.sw._document_snapshot(doc)
        self.assertEqual(snapshot["feature_count"], 3)
        self.assertEqual(snapshot["solid_body_count"], 2)
        self.assertEqual(snapshot["active_sketch"], "Sketch1")

    def test_document_snapshot_is_best_effort_for_com_failures(self):
        def broken(*args):
            raise RuntimeError("COM")
        doc = NS(GetTitle=lambda: "Part1", GetPathName=lambda: "",
                 GetFeatureCount=broken, GetBodies2=broken,
                 SketchManager=NS(ActiveSketch=None))
        snapshot = self.sw._document_snapshot(doc)
        self.assertEqual(snapshot["feature_count"], 0)
        self.assertEqual(snapshot["solid_body_count"], 0)

    def test_result_helper_preserves_error_enum_and_data(self):
        response = self.sw._result(False, "Not found", SwErrors.swNoActiveDocument,
                                   {"reason": "empty"})
        self.assertEqual(response["error_code"], int(SwErrors.swNoActiveDocument))
        self.assertEqual(response["data"], {"reason": "empty"})

    def test_disconnect_idempotent(self):
        self.assertTrue(self.sw.disconnect()["success"])
        self.assertFalse(self.sw.is_connected)

    def test_restore_session_preference_failure_retains_retry_state(self):
        self.sw._sw_app = NS(SetUserPreferenceToggle=lambda *args: False,
                             GetUserPreferenceToggle=lambda key: False)
        self.sw._runtime.session_preferences["swInputDimValOnCreate"] = True
        with patch(MODULE + ".resolve_solidworks_constant", return_value=3):
            self.sw.restore_session_preferences()
        self.assertIn("swInputDimValOnCreate", self.sw._runtime.session_preferences)

    def test_units_property_returns_configured_converter(self):
        self.assertIs(self.sw.units, self.sw._units)

    def test_document_snapshot_handles_active_doc_property_failure(self):
        class UnavailableApp:
            @property
            def ActiveDoc(self):
                raise RuntimeError("COM disconnected")

        self.sw._sw_app = UnavailableApp()
        self.assertEqual(self.sw._document_snapshot(),
                         {"document": None, "feature_count": 0,
                          "solid_body_count": 0})

    def test_document_snapshot_handles_invalid_count_and_missing_sketch_manager(self):
        doc = NS(GetTitle=lambda: "Part1", GetPathName=lambda: "",
                 GetFeatureCount=lambda: "invalid",
                 GetBodies2=lambda *args: None)
        snapshot = self.sw._document_snapshot(doc)
        self.assertEqual(snapshot["document"], "Part1")
        self.assertEqual(snapshot["feature_count"], 0)
        self.assertEqual(snapshot["solid_body_count"], 0)
        self.assertIsNone(snapshot["active_sketch"])

    def test_ui_postflight_invalid_scan_fails_closed(self):
        result = {"success": True, "data": {"feature": "Boss"}}
        with patch(MODULE + ".detect_modal_dialog", return_value=None):
            error = self.sw.ui_postflight("extrude", result, mutating=True)
        self.assert_code(error, "UI_STATE_UNKNOWN")
        self.assertEqual(error["data"]["error"]["details"]["partial_result"], result)

    def test_ui_postflight_modal_includes_existing_screenshot(self):
        result = {"success": True}
        with TemporaryDirectory() as directory:
            def capture(path, **kwargs):
                Path(path).write_bytes(b"mock screenshot")
                return {"success": True}

            self.sw.take_screenshot = Mock(side_effect=capture)
            with patch(MODULE + ".detect_modal_dialog", return_value={
                    "state": "UI_BLOCKED_KNOWN_DIALOG", "modal": True}), patch(
                    "solidworks_mcp.automation.runtime.default_state_dir",
                    return_value=Path(directory)):
                error = self.sw.ui_postflight("extrude", result, mutating=True)
            self.assert_code(error, "MODAL_DIALOG_BLOCKING")
            payload = error["data"]["error"]
            self.assertEqual(len(payload["debug_artifacts"]), 1)
            screenshot = Path(payload["debug_artifacts"][0])
            self.assertEqual(screenshot.parent, Path(directory))
            self.assertTrue(screenshot.is_file())
            self.sw.take_screenshot.assert_called_once_with(
                str(screenshot), full_window=True, compress=True)
            self.assertEqual(payload["details"]["partial_result"], result)
            self.assertEqual(self.sw._runtime.metrics["verification_artifacts"], 1)

    def test_ui_postflight_modal_does_not_report_nonexistent_screenshot(self):
        self.sw.take_screenshot = Mock(return_value={"success": True})
        with TemporaryDirectory() as directory, patch(
                MODULE + ".detect_modal_dialog", return_value={
                    "state": "UI_BLOCKED_KNOWN_DIALOG", "modal": True}), patch(
                "solidworks_mcp.automation.runtime.default_state_dir",
                return_value=Path(directory)):
            error = self.sw.ui_postflight("extrude", {"success": True}, mutating=True)
        self.assert_code(error, "MODAL_DIALOG_BLOCKING")
        self.assertEqual(error["data"]["error"]["debug_artifacts"], [])
        self.assertEqual(self.sw._runtime.metrics["verification_artifacts"], 0)

    def test_rebuild_without_timing_only_increments_rebuild_count(self):
        self.sw.record_rebuild(0.25)
        self.sw.record_rebuild()
        self.assertEqual(self.sw._runtime.metrics["rebuilds"], 2)
        self.assertEqual(self.sw._runtime.metrics["solver_time_sec"], 0.25)

    def test_com_blank_revision_is_not_valid_connection(self):
        for revision in (None, "", "   "):
            with self.subTest(revision=revision):
                invalid = NS(RevisionNumber=revision)
                with patch(MODULE + ".pythoncom.CoInitialize"), patch(
                        MODULE + ".win32com.client.GetObject", return_value=invalid), patch(
                        MODULE + ".win32com.client.Dispatch", return_value=invalid), patch(
                        MODULE + ".win32com.client.dynamic.Dispatch", return_value=invalid), patch(
                        MODULE + ".win32com.client.GetActiveObject", return_value=invalid):
                    self.assertFalse(self.sw._try_connect_com())
                self.assertIsNone(self.sw.app)
                self.assertFalse(self.sw._connected)

    def test_launch_timeout_uses_cached_path_and_bounds_retry_sleep(self):
        self.sw._sw_exe_path = "C:/SOLIDWORKS.exe"
        self.sw._config.startup_timeout = 1
        self.sw._config.connection_retry_interval = 0.75
        self.sw._try_connect_com = Mock(return_value=False)
        with patch(MODULE + ".find_solidworks") as finder, patch(
                MODULE + ".os.path.exists", return_value=True), patch(
                MODULE + ".os.startfile", create=True) as launch, patch(
                MODULE + ".time.monotonic", side_effect=[0, 0, 0.75, 1]), patch(
                MODULE + ".time.sleep") as sleep:
            result = self.sw.connect()
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], SwErrors.swConnectionError)
        self.assertIn("Timeout after 1s", result["message"])
        self.assertEqual(self.sw._try_connect_com.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(0.75), call(0.25)])
        launch.assert_called_once_with("C:/SOLIDWORKS.exe")
        finder.assert_not_called()
        self.assertIsNone(self.sw.app)
        self.assertFalse(self.sw._connected)

    def test_plane_resolution_falls_back_when_tree_unavailable(self):
        doc = NS(FeatureManager=NS(GetFeatures=Mock(
            side_effect=RuntimeError("COM"))))
        from solidworks_mcp.constants import SwPlanes
        for plane in ("front", "top", "right"):
            with self.subTest(plane=plane):
                self.assertEqual(self.sw.resolve_plane_name(doc, plane),
                                 SwPlanes.get(plane))
        self.assertIsNone(self.sw.resolve_plane_name(doc, "missing custom plane"))

    def test_get_active_doc_returns_document_after_auto_connect(self):
        def connect():
            self.attach()
            return self.sw._result(True, "connected")

        self.sw.connect = Mock(side_effect=connect)
        document, error = self.sw.get_active_doc()
        self.assertIs(document, self.app.ActiveDoc)
        self.assertIsNone(error)
        self.sw.connect.assert_called_once_with()

    def test_freeze_bar_reports_preference_write_failure(self):
        edit = Mock(return_value=True)
        doc = NS(FeatureManager=NS(EditFreeze=edit))
        self.sw._sw_app = NS(SetUserPreferenceToggle=Mock(
            side_effect=RuntimeError("access denied")))
        result = self.sw.ensure_features_not_frozen(doc)
        self.assertEqual(result, {"option_disabled": False,
                                  "bar_moved_to_top": True})
        edit.assert_called_once()

    def test_freeze_bar_handles_missing_active_document(self):
        setter = Mock(return_value=True)
        self.sw._sw_app = NS(SetUserPreferenceToggle=setter, ActiveDoc=None)
        result = self.sw.ensure_features_not_frozen()
        self.assertEqual(result, {"option_disabled": True,
                                  "bar_moved_to_top": False})
        setter.assert_called_once()

    def test_freeze_bar_reports_edit_exception(self):
        edit = Mock(side_effect=RuntimeError("COM"))
        self.sw._sw_app = NS(SetUserPreferenceToggle=lambda *args: True,
                             ActiveDoc=NS(FeatureManager=NS(EditFreeze=edit)))
        result = self.sw.ensure_features_not_frozen()
        self.assertEqual(result, {"option_disabled": True,
                                  "bar_moved_to_top": False})
        edit.assert_called_once()
