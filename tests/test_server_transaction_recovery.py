"""MCP boundary must preserve unresolved transaction failures without CAD retries."""
import unittest

import test_server_dispatch as fixtures


class ServerTransactionRecoveryTests(unittest.TestCase):
    setUp = fixtures.ServerDispatchTests.setUp
    invoke = fixtures.ServerDispatchTests.invoke

    def configure(self, **error):
        self.sw.PLAN_OPERATIONS = {"list_bodies"}
        self.sw.list_bodies.return_value = self.sw._error("FEATURE_DEAD", "Original failure", **error)
        self.sw.recover_environment.return_value = {
            "data": {"retry": {"success": True, "message": "Unexpected retry"}}}

    def invoke_recovery(self):
        return self.invoke("list_bodies", {"recovery": {"auto_recover": True}})

    def assert_original_preserved(self, header, data):
        self.assertIn("Original failure", header)
        self.assertEqual(data["error"]["code"], "FEATURE_DEAD")
        self.assertTrue(data["error"]["details"]["recovery_required"])
        self.assertTrue(data["cad_postflight_deferred"])
        self.sw.ui_postflight.assert_not_called()
        self.sw._document_snapshot.assert_called_once()

    def test_explicitly_nonrecoverable_failure_never_retries(self):
        self.configure(recoverable=False)
        header, data = self.invoke_recovery()
        self.assertIn("Original failure", header)
        self.sw.recover_environment.assert_not_called()
        self.sw.ui_postflight.assert_called_once()

    def test_missing_recoverable_hint_does_not_authorize_retry(self):
        self.configure()
        header, data = self.invoke_recovery()
        self.assertIn("Original failure", header)
        self.sw.recover_environment.assert_not_called()

    def test_unresolved_transaction_overrides_even_true_retry_hint(self):
        self.configure(recoverable=True, details={"recovery_required": True})
        self.assert_original_preserved(*self.invoke_recovery())
        self.sw.recover_environment.assert_not_called()

    def test_unresolved_nonrecoverable_failure_skips_postflight_and_snapshot(self):
        self.configure(recoverable=False, details={"recovery_required": True})
        self.assert_original_preserved(*self.invoke_recovery())
        self.sw.recover_environment.assert_not_called()
        self.runtime.finish_tool.assert_called_once_with(
            self.runtime.begin_tool.return_value, False, self.sw._document_snapshot.return_value)

    def test_initially_recoverable_retry_can_result_in_unresolved_transaction(self):
        self.configure(recoverable=True)
        self.sw.recover_environment.return_value = {"data": {"retry": self.sw._error(
            "FEATURE_DEAD", "Original failure", recoverable=False,
            details={"recovery_required": True})}}
        header, data = self.invoke_recovery()
        self.assert_original_preserved(header, data)
        self.assertTrue(data["automatic_recovery"]["attempted"])
        self.sw.recover_environment.assert_called_once()

    def test_hard_budget_preserves_original_recovery_obligation(self):
        self.configure(recoverable=False, details={"recovery_required": True})
        self.runtime.budget_violation.return_value = {"limit": "max_rebuilds", "warn_only": False}
        header, data = self.invoke_recovery()
        self.assert_original_preserved(header, data)
        self.assertEqual(data["warnings"][0]["code"], "BUDGET_EXCEEDED")

    def test_postprocessing_error_never_replaces_recovery_obligation(self):
        self.configure(recoverable=False, details={"recovery_required": True})
        self.runtime.budget_violation.side_effect = RuntimeError("metrics failed")
        header, data = self.invoke_recovery()
        self.assert_original_preserved(header, data)
        self.assertIn("metrics failed", data["server_postprocessing_error"])

    def test_persistent_finish_failure_does_not_trigger_com_reads(self):
        self.configure(recoverable=False, details={"recovery_required": True})
        self.runtime.finish_tool.side_effect = RuntimeError("telemetry failed")
        header, data = self.invoke_recovery()
        self.assert_original_preserved(header, data)
        self.assertIn("telemetry failed", data["server_postprocessing_error"])

    def test_transient_finish_failure_preserves_recovery_obligation(self):
        self.configure(recoverable=False, details={"recovery_required": True})
        self.runtime.finish_tool.side_effect = [RuntimeError("telemetry failed"), 0.0]
        header, data = self.invoke_recovery()
        self.assert_original_preserved(header, data)
        self.assertEqual(self.runtime.finish_tool.call_count, 2)

    def test_non_mapping_error_details_are_not_recovery_evidence(self):
        self.configure(recoverable=True, details=["legacy details"])
        header, data = self.invoke_recovery()
        self.assertIn("Unexpected retry", header)
        self.sw.recover_environment.assert_called_once()
        self.sw.ui_postflight.assert_called_once()


if __name__ == "__main__":
    unittest.main()
