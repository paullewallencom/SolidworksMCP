"""Checkpoint saves must be trustworthy before any CAD mutation."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from solidworks_mcp.automation import transactions as tx
import test_transaction_safety


class CheckpointSaveIntegrityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "checkpoint.SLDPRT"
        self.errors = NS(value=0)
        self.warnings = NS(value=0)
        self.enterContext(patch.object(tx, "out_i4", side_effect=[self.errors, self.warnings]))
        self.enterContext(patch.object(tx, "null_dispatch", return_value=None))
        self.sw = tx.TransactionOperations()
        self.doc = NS(Extension=NS(SaveAs=Mock()), SaveAs3=Mock())

    def primary(self, status=True, payload=b"checkpoint", errors=0, warnings=0):
        def save(path, version, options, export, error_ref, warning_ref):
            if payload is not None:
                Path(path).write_bytes(payload)
            error_ref.value = errors
            warning_ref.value = warnings
            return status
        self.doc.Extension.SaveAs.side_effect = save

    def legacy(self, status, payload=b"checkpoint"):
        self.doc.Extension.SaveAs.side_effect = RuntimeError("COM binding unavailable")

        def save(path, version, options):
            if payload is not None:
                Path(path).write_bytes(payload)
            return status
        self.doc.SaveAs3.side_effect = save

    def save(self):
        return self.sw._save_copy(self.doc, str(self.path))

    def test_success_requires_nonempty_file_and_no_error_flags(self):
        self.primary(warnings=2)
        result = self.save()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["size_bytes"], len(b"checkpoint"))
        self.assertEqual(result["errors"], 0)
        self.assertEqual(result["warnings"], 2)
        self.doc.Extension.SaveAs.assert_called_once_with(
            str(self.path), 0, int(tx.SwSaveAsOptions.swSaveAsOptions_Copy),
            None, self.errors, self.warnings)
        self.doc.SaveAs3.assert_not_called()

    def test_false_status_with_nonempty_file_is_failure(self):
        self.primary(status=False, payload=b"partial")
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(result["size_bytes"], 7)
        self.assertEqual(self.path.read_bytes(), b"partial")
        self.doc.SaveAs3.assert_not_called()

    def test_positive_status_with_error_flags_is_failure(self):
        self.primary(errors=8)
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(result["errors"], 8)
        self.doc.SaveAs3.assert_not_called()

    def test_success_status_without_file_is_failure(self):
        self.primary(payload=None)
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(result["size_bytes"], 0)
        self.assertFalse(self.path.exists())
        self.doc.SaveAs3.assert_not_called()

    def test_success_status_with_empty_file_is_failure(self):
        self.primary(payload=b"")
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(result["size_bytes"], 0)
        self.assertTrue(self.path.is_file())
        self.doc.SaveAs3.assert_not_called()

    def test_directory_does_not_count_as_checkpoint(self):
        def save(path, *args):
            Path(path).mkdir()
            return True
        self.doc.Extension.SaveAs.side_effect = save
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(result["size_bytes"], 0)
        self.assertTrue(self.path.is_dir())

    def test_generated_binding_success_and_warning(self):
        self.primary(status=(True, 0, 4), warnings=2)
        result = self.save()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["warnings"], 6)
        self.doc.SaveAs3.assert_not_called()

    def test_generated_binding_false_status_is_not_truthy_success(self):
        self.primary(status=(False, 0, 0))
        self.assertFalse(self.save()["success"])
        self.doc.SaveAs3.assert_not_called()

    def test_generated_binding_error_flags_are_not_ignored(self):
        self.primary(status=(True, 8, 0), errors=2)
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(result["errors"], 10)

    def test_generated_binding_invalid_error_type_fails_closed(self):
        self.primary(status=(True, "0", 0))
        self.assertFalse(self.save()["success"])
        self.doc.SaveAs3.assert_not_called()

    def test_unrecognized_primary_response_fails_closed(self):
        self.primary(status=(True, 0))
        self.assertFalse(self.save()["success"])
        self.doc.SaveAs3.assert_not_called()

    def test_exception_after_writing_never_retries_over_partial_file(self):
        def save(path, *args):
            Path(path).write_bytes(b"partial")
            raise RuntimeError("COM disconnected after write")
        self.doc.Extension.SaveAs.side_effect = save
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(self.path.read_bytes(), b"partial")
        self.doc.SaveAs3.assert_not_called()

    def test_exception_with_error_flags_does_not_retry(self):
        def save(path, version, options, export, error_ref, warning_ref):
            error_ref.value = 16
            raise RuntimeError("Save denied")
        self.doc.Extension.SaveAs.side_effect = save
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(result["errors"], 16)
        self.assertFalse(self.path.exists())
        self.doc.SaveAs3.assert_not_called()

    def test_legacy_zero_integer_is_success(self):
        self.legacy(0)
        result = self.save()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["errors"], 0)
        self.doc.SaveAs3.assert_called_once_with(
            str(self.path), 0, int(tx.SwSaveAsOptions.swSaveAsOptions_Copy))

    def test_legacy_nonzero_integer_is_failure_even_with_file(self):
        self.legacy(8, payload=b"partial")
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(result["errors"], 8)
        self.assertEqual(self.path.read_bytes(), b"partial")

    def test_legacy_false_boolean_is_not_integer_zero_success(self):
        self.legacy(False)
        self.assertFalse(self.save()["success"])

    def test_legacy_unrecognized_status_fails_closed(self):
        self.legacy(None)
        self.assertFalse(self.save()["success"])

    def test_legacy_exception_after_write_is_failure(self):
        self.legacy(0)
        def save(path, *args):
            Path(path).write_bytes(b"partial")
            raise RuntimeError("legacy save failed")
        self.doc.SaveAs3.side_effect = save
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(self.path.read_bytes(), b"partial")
        self.doc.SaveAs3.assert_called_once()

    def test_existing_destination_is_never_overwritten(self):
        self.path.write_bytes(b"original")
        result = self.save()
        self.assertFalse(result["success"], result)
        self.assertEqual(self.path.read_bytes(), b"original")
        self.doc.Extension.SaveAs.assert_not_called()
        self.doc.SaveAs3.assert_not_called()

    def test_failed_checkpoint_stops_transaction_before_cad_mutation(self):
        fixture = test_transaction_safety.TransactionSafetyTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        sw = fixture.sw
        del sw._create_checkpoint
        sw.get_active_doc = Mock(return_value=(self.doc, None))
        self.primary(status=False, payload=b"partial", errors=8)
        with patch.object(tx, "atomic_json_write") as write:
            result = sw.run_transaction("checkpoint failure", [{"op": "shell"}],
                                        checkpoint={"path": str(self.path)})
        self.assertFalse(result["success"], result)
        self.assertEqual(result["data"]["error"]["code"], "TRANSACTION_ROLLBACK_FAILED")
        self.assertIsNone(sw._runtime.active_transaction_id)
        sw._call_operation.assert_not_called()
        sw.save_document.assert_not_called()
        sw._rollback_transaction.assert_not_called()
        write.assert_not_called()
        self.assertFalse(Path(str(self.path) + ".manifest.json").exists())
        self.assertEqual(self.path.read_bytes(), b"partial")

    def test_valid_checkpoint_is_manifested_before_operation_dispatch(self):
        fixture = test_transaction_safety.TransactionSafetyTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        sw = fixture.sw
        del sw._create_checkpoint
        sw.get_active_doc = Mock(return_value=(self.doc, None))
        self.primary(warnings=4)
        manifest_path = Path(str(self.path) + ".manifest.json")

        def operation(name, args):
            self.assertEqual(name, "shell")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["checkpoint"]["path"], str(self.path))
            self.assertEqual(manifest["checkpoint"]["warnings"], 4)
            self.assertTrue(manifest["checkpoint"]["success"])
            return {"success": True, "data": {}}

        sw._call_operation.side_effect = operation
        result = sw.run_transaction("checkpoint success", [{"op": "shell"}],
                                    checkpoint={"path": str(self.path)},
                                    save_policy={"save_after_success": False})
        self.assertTrue(result["success"], result)
        self.assertTrue(result["data"]["committed"])
        self.assertIsNone(sw._runtime.active_transaction_id)
        sw._call_operation.assert_called_once_with("shell", {})
        sw.save_document.assert_not_called()
        sw._rollback_transaction.assert_not_called()


if __name__ == "__main__":
    unittest.main()
