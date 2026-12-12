"""Durable admission evidence for MCP CAD access; no automatic recovery API."""
from __future__ import annotations

import json
import os
import stat
import time
import uuid
from pathlib import Path

from .runtime import atomic_json_write


SCHEMA = "solidworks-mcp/admission/v1"
STATES = {"in_flight", "async_pending", "recovery_required"}


def recovery_root():
    """Keep recovery evidence outside temporary directories and the checkout."""
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / ".local" / "share"
    return base / "SolidworksMCP" / "recovery"


class RecoveryAdmission:
    """One exclusive durable claim across cooperating server instances.

    The mkdir claim must precede any CAD access. A missing/partial record inside
    an existing claim directory is uncertainty, not permission to proceed.
    Only the instance owning the exact record can release a known terminal
    outcome. No PID/age based stale-lock removal or public clear operation.
    """

    def __init__(self, root=None):
        self.root = Path(root) if root is not None else recovery_root()
        self.active = self.root / "active"
        self.record_path = self.active / "record.json"
        self._claim = None
        self._async_claim = None

    def inventory(self):
        """Inspect durable evidence without touching COM or changing files."""
        evidence = {"root": str(self.root), "record_path": str(self.record_path),
                    "blocks_cad_access": True, "record": None, "storage_error": None}
        try:
            mode = self.active.lstat().st_mode
        except FileNotFoundError:
            evidence["blocks_cad_access"] = False
            return evidence
        except OSError as exc:
            evidence["storage_error"] = str(exc)
            return evidence
        try:
            if not stat.S_ISDIR(mode):
                raise ValueError("Admission claim is not a directory")
            # A malformed or oversized artifact is never interpreted as clear.
            if not stat.S_ISREG(self.record_path.lstat().st_mode):
                raise ValueError("Admission record is not a regular file")
            with self.record_path.open("rb") as handle:
                raw = handle.read(65537)
            if len(raw) > 65536:
                raise ValueError("Admission record exceeds size limit")
            record = json.loads(raw)
            if (not isinstance(record, dict) or record.get("schema") != SCHEMA or
                    not isinstance(record.get("admission_id"), str) or
                    not record["admission_id"] or record.get("state") not in STATES):
                raise ValueError("Invalid admission record")
            evidence["record"] = record
        except (OSError, ValueError, TypeError) as exc:
            evidence["storage_error"] = str(exc)
        return evidence

    def acquire(self, tool):
        """Make a durable exclusive reservation before dispatch."""
        self.root.mkdir(parents=True, exist_ok=True)
        self.active.mkdir()  # Atomic cross-process claim; existing means blocked.
        record = {"schema": SCHEMA, "admission_id": uuid.uuid4().hex,
                  "tool": tool, "pid": os.getpid(), "state": "in_flight",
                  "created_at": time.time()}
        # If this fails, deliberately leave the claim directory in place.
        atomic_json_write(self.record_path, record)
        self._claim = record
        return record

    def _check_owner(self, claim):
        if self._claim is not claim:
            raise RuntimeError("Admission claim is not owned by this server")
        evidence = self.inventory()
        if evidence["record"] != claim:
            raise RuntimeError("Admission record missing, unreadable or ownership changed")

    def _update(self, claim, **updates):
        self._check_owner(claim)
        if claim["state"] == "recovery_required":
            raise RuntimeError("Unresolved recovery evidence cannot be replaced")
        record = dict(claim, **updates)
        atomic_json_write(self.record_path, record)
        claim.update(record)

    def preserve(self, claim, reason, **details):
        self._update(claim, state="recovery_required", reason=reason,
                     observed_at=time.time(), **details)

    def release(self, claim):
        self._check_owner(claim)
        if claim["state"] == "recovery_required":
            raise RuntimeError("Unresolved recovery evidence cannot be released")
        # Removing our own known-complete admission marker is not checkpoint
        # deletion. If either operation fails, the directory still blocks.
        self.record_path.unlink()
        self.active.rmdir()
        self._claim = None

    def link_job(self, claim, job_id):
        self._update(claim, state="async_pending", job_id=job_id)
        self._async_claim = claim

    def settle_local_job(self, manager):
        """Only a locally tracked, genuinely quiescent job may release a claim.

        A reconstructed server has no local claim, even if a PID was reused.
        Polling/inspection never clears persisted uncertain jobs.
        """
        claim = self._async_claim
        if claim is None:
            return
        job = manager.get(claim["job_id"])
        if job is None:
            self.preserve(claim, "local_job_record_missing")
        else:
            activity = job.activity()
            if activity["recovery_required"]:
                self.preserve(claim, "job_outcome_uncertain",
                              job_status=activity["status"])
            elif activity["blocks_cad_access"]:
                return
            elif (activity["status"] == "done" and activity["worker_dispatched"]
                  and activity["worker_finished_at"] is not None):
                self.release(claim)
            elif (not activity["worker_dispatched"] and not activity["script_dispatched"]
                  and activity["status"] in {"blocked", "error", "timeout"}):
                self.release(claim)
            else:
                self.preserve(claim, "job_completion_unconfirmed",
                              job_status=activity["status"])
        self._async_claim = None
