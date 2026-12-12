"""Filesystem and job lifecycle regressions for restart-aware CAD admission."""
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from solidworks_mcp.automation import recovery_admission as admission
from solidworks_mcp.automation.jobs import Job


class RecoveryAdmissionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "recovery"
        self.gate = admission.RecoveryAdmission(self.root)

    def claim(self):
        return self.gate.acquire("run_transaction")

    def linked(self):
        claim = self.claim()
        job = Job("job1", "pass")
        self.gate.link_job(claim, job.id)
        manager = Mock()
        manager.get.return_value = job
        return claim, job, manager

    def test_default_root_is_stable_per_user(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}):
            self.assertEqual(admission.RecoveryAdmission().root,
                             self.root / "SolidworksMCP" / "recovery")
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, "home", return_value=self.root):
            self.assertEqual(admission.recovery_root(),
                             self.root / ".local" / "share" / "SolidworksMCP" / "recovery")

    def test_inventory_is_read_only_and_release_allows_new_claim(self):
        self.assertFalse(self.gate.inventory()["blocks_cad_access"])
        self.assertFalse(self.root.exists())
        claim = self.claim()
        self.assertEqual(self.gate.inventory()["record"], claim)
        self.assertTrue(self.gate.inventory()["blocks_cad_access"])
        self.gate.release(claim)
        self.assertFalse(self.gate.inventory()["blocks_cad_access"])
        self.assertNotEqual(self.claim()["admission_id"], claim["admission_id"])

    def test_two_instances_compete_atomically(self):
        barrier = threading.Barrier(2)

        def compete(gate):
            barrier.wait(timeout=5)
            try:
                return gate.acquire("list_bodies")
            except FileExistsError:
                return None

        other = admission.RecoveryAdmission(self.root)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(compete, (self.gate, other)))
        self.assertEqual(sum(x is not None for x in (first, second)), 1)
        self.assertEqual(self.gate.inventory()["record"], first or second)

    def test_restart_cannot_release_inflight_claim(self):
        claim = self.claim()
        restart = admission.RecoveryAdmission(self.root)
        observed = restart.inventory()["record"]
        self.assertEqual(observed, claim)
        with self.assertRaises(FileExistsError):
            restart.acquire("recover_environment")
        with self.assertRaisesRegex(RuntimeError, "not owned"):
            restart.release(observed)
        restart.settle_local_job(Mock())
        self.assertEqual(restart.inventory()["record"], claim)

    def test_preservation_cannot_be_replaced_or_released(self):
        claim = self.claim()
        self.gate.preserve(claim, "failure", transaction_id="tx")
        self.assertEqual(self.gate.inventory()["record"]["reason"], "failure")
        self.assertEqual(self.gate.inventory()["record"]["transaction_id"], "tx")
        with self.assertRaisesRegex(RuntimeError, "cannot be released"):
            self.gate.release(claim)
        with self.assertRaisesRegex(RuntimeError, "cannot be replaced"):
            self.gate.link_job(claim, "other")
        with self.assertRaises(FileExistsError):
            admission.RecoveryAdmission(self.root).acquire("other")

    def test_prepare_failure_leaves_incomplete_claim(self):
        with patch.object(admission, "atomic_json_write", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.claim()
        evidence = self.gate.inventory()
        self.assertTrue(evidence["blocks_cad_access"])
        self.assertIsNone(evidence["record"])
        self.assertIsNotNone(evidence["storage_error"])
        with self.assertRaises(FileExistsError):
            self.claim()

    def test_claim_path_not_directory(self):
        self.root.mkdir()
        self.gate.active.write_text("unexpected")
        self.assertIn("not a directory", self.gate.inventory()["storage_error"])

    def test_record_path_not_regular_file(self):
        self.gate.active.mkdir(parents=True)
        self.gate.record_path.mkdir()
        self.assertIn("not a regular file", self.gate.inventory()["storage_error"])

    def test_oversized_record(self):
        self.claim()
        self.gate.record_path.write_bytes(b" " * 65537)
        self.assertIn("size limit", self.gate.inventory()["storage_error"])

    def test_malformed_record_is_not_clear(self):
        self.claim()
        for value in (None, [], {}, {"schema": admission.SCHEMA},
                      {"schema": admission.SCHEMA, "admission_id": 42},
                      {"schema": admission.SCHEMA, "admission_id": ""},
                      {"schema": admission.SCHEMA, "admission_id": "id", "state": []},
                      {"schema": admission.SCHEMA, "admission_id": "id", "state": "clear"}):
            with self.subTest(value=value):
                self.gate.record_path.write_text(json.dumps(value), encoding="utf-8")
                evidence = self.gate.inventory()
                self.assertTrue(evidence["blocks_cad_access"])
                self.assertIsNone(evidence["record"])
                self.assertIsNotNone(evidence["storage_error"])
        self.gate.record_path.write_bytes(b"{")
        self.assertTrue(self.gate.inventory()["blocks_cad_access"])

    def test_inventory_access_error_fails_closed(self):
        with patch.object(Path, "lstat", side_effect=PermissionError("denied")):
            evidence = self.gate.inventory()
        self.assertTrue(evidence["blocks_cad_access"])
        self.assertEqual(evidence["storage_error"], "denied")

    def test_changed_record_cannot_be_released_or_overwritten(self):
        claim = self.claim()
        updated = dict(claim, pid=-1)
        self.gate.record_path.write_text(json.dumps(updated), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "ownership changed"):
            self.gate.preserve(claim, "failure")
        with self.assertRaisesRegex(RuntimeError, "ownership changed"):
            self.gate.release(claim)
        self.assertEqual(self.gate.inventory()["record"], updated)

    def test_partial_release_does_not_clear_fence(self):
        claim = self.claim()
        with patch.object(Path, "rmdir", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                self.gate.release(claim)
        self.assertFalse(self.gate.record_path.exists())
        self.assertTrue(self.gate.inventory()["blocks_cad_access"])

    def test_update_failure_preserves_prior_evidence(self):
        claim = self.claim()
        with patch.object(admission, "atomic_json_write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.gate.preserve(claim, "failure")
        self.assertEqual(self.gate.inventory()["record"]["state"], "in_flight")

    def test_local_job_waits_for_worker_and_watchdog(self):
        claim, job, manager = self.linked()
        self.gate.settle_local_job(manager)
        self.assertEqual(self.gate.inventory()["record"], claim)
        job.status = "done"
        job.worker_dispatched = True
        job.worker_finished_at = 10
        job.watchdog_thread = Mock()
        job.watchdog_thread.is_alive.return_value = True
        self.gate.settle_local_job(manager)
        self.assertTrue(self.gate.inventory()["blocks_cad_access"])
        job.watchdog_thread.is_alive.return_value = False
        self.gate.settle_local_job(manager)
        self.assertFalse(self.gate.inventory()["blocks_cad_access"])
        self.gate.settle_local_job(manager)

    def test_job_unavailable_is_unresolved(self):
        _, _, manager = self.linked()
        manager.get.return_value = None
        self.gate.settle_local_job(manager)
        self.assertEqual(self.gate.inventory()["record"]["reason"], "local_job_record_missing")

    def test_job_error_after_worker_dispatch_is_unresolved(self):
        _, job, manager = self.linked()
        job.status = "error"
        job.worker_dispatched = True
        self.gate.settle_local_job(manager)
        self.assertEqual(self.gate.inventory()["record"]["reason"], "job_outcome_uncertain")
        self.assertEqual(self.gate.inventory()["record"]["job_status"], "error")

    def test_predispatch_job_rejection_releases(self):
        _, job, manager = self.linked()
        job.status = "blocked"
        self.gate.settle_local_job(manager)
        self.assertFalse(self.gate.inventory()["blocks_cad_access"])

    def test_unconfirmed_worker_completion_preserves(self):
        _, job, manager = self.linked()
        job.status = "done"
        job.worker_dispatched = True
        self.gate.settle_local_job(manager)
        self.assertEqual(self.gate.inventory()["record"]["reason"], "job_completion_unconfirmed")

    def test_unconfirmed_job_with_script_dispatch_preserves(self):
        _, job, manager = self.linked()
        job.status = "blocked"
        job.script_dispatched = True
        self.gate.settle_local_job(manager)
        self.assertEqual(self.gate.inventory()["record"]["reason"], "job_completion_unconfirmed")

    def test_restart_does_not_adopt_even_completed_job(self):
        claim, job, manager = self.linked()
        job.status = "done"
        job.worker_dispatched = True
        job.worker_finished_at = 10
        restart = admission.RecoveryAdmission(self.root)
        restart.settle_local_job(manager)
        self.assertEqual(restart.inventory()["record"], claim)
        with self.assertRaises(FileExistsError):
            restart.acquire("list_bodies")
