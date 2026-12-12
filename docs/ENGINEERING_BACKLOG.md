# Engineering backlog and release gates

Baseline: Batch 110, Windows Python 3.11, 3,522 passing tests in 45.849 s with RuntimeWarning promoted to errors; 17,469 statements and 6,492 branches covered, zero missing or partial, 100.00% combined. Mock coverage is not proof of live CAD safety.

All items below remain open unless explicitly marked partial or closed. Close only with a linked implementation commit, regression evidence, and live Windows/SOLIDWORKS evidence where applicable. Update this register in subsequent batches.

| ID | Priority | Concern / affected area | Acceptance evidence |
|---|---|---|---|
| SAFE-001 | Critical | Automatic pre-mutation checkpoints; server dispatch and transactions | Every mutating route classified; checkpoint failure prevents dispatch |
| SAFE-002 | Critical | Cancellation after CAD dispatch (partial: Batch 109 separates watchdog outcomes from actual worker termination; cancellation/reconciliation not implemented) | No false claim of cancellation or rollback; terminal outcome reconciled |
| SAFE-003 | Critical | Write isolation during uncertain outcome (partial: Batch 109 process-local server/job fence; Windows unit-regression verified) | Concurrent and subsequent writes rejected until verified recovery |
| SAFE-004 | Critical | Assembly and external-reference recovery | Restore all affected documents and reference identities |
| SAFE-005 | Critical | Unsaved user changes | Checkpoint includes dirty state without overwriting original |
| SAFE-006 | Critical | Rollback identity and verification (partial: Batch 111 defers destructive automatic rollback and reports identity/hash observations; awaiting Windows verification) | Original path, configuration, features and geometry verified; reopening a copy alone is insufficient |
| SAFE-007 | Critical | Agent approval/cancellation race (partial: Batch 58 API backend guard) | Both backends and multi-tool turns tested; no dispatch after cancellation |
| SAFE-008 | High | False-success COM responses | Verify actual postconditions and report mismatch |
| SAFE-009 | High | Modal dialog readiness | Detect blocked CAD without unsafe dismissal or retry |
| SAFE-010 | High | Durable transaction journal (partial: Batch 110 persists prepared checkpoint identity and reported outcomes; Windows unit-regression verified; startup reconciliation and fencing not implemented) | Recover pending checkpoints after process crash |
| SAFE-011 | High | Configuration isolation | Verify active configuration and unchanged unrelated configurations |
| REL-001 | High | COM thread and object lifecycle | Live STA ownership and cleanup tests |
| REL-002 | High | MCP transport shutdown (partial: Batch 57) | Pending futures resolve; noncooperative transport handled; no stale session |
| REL-003 | High | Concurrent reconnect | No overlapping ownership or stale results |
| REL-004 | High | Jobs cancellation and timeout (partial: Batch 109 reports worker liveness and retains uncertainty; no forced cancellation) | Terminal state and mutation outcome distinguished |
| REL-005 | High | Checkpoint retention and disk space (partial: Batch 110 defers all automatic checkpoint deletion; Windows unit-regression verified; disk-space monitoring and verified cleanup open) | Never prune unresolved recovery data; test disk full and permissions |
| NUM-001 | Medium | NumPy scalar subtraction warning (closed: Batch 108 Windows unit-regression verified) | Both-empty and one-sided missing boundaries return explicit undefined-distance sentinels; finite metrics unchanged; strict warning run passes |
| NUM-002 | Medium | NumPy determinant warning (closed: Batch 108 Windows unit-regression verified) | Invalid calibration rejected before determinant/inverse/rasterization as appropriate; valid metric scale and inverse preserved; strict warning run passes |
| PERF-001 | High | COM round trips | Reproducible before/after benchmarks |
| PERF-002 | High | Checkpoint overhead | Risk-based protection benchmarked on large assemblies |
| TEST-001 | High | Statement coverage (verified through Batch 110; subsequent release gate) | Zero uncovered statements, no artificial exclusions |
| TEST-002 | High | Branch coverage (verified through Batch 110; subsequent release gate) | Zero partial branches, no artificial exclusions |
| TEST-003 | Critical | Live SOLIDWORKS integration | Parts, assemblies, drawings, configurations and references |
| TEST-004 | High | Fault injection | Crash, timeout, disconnect, modal dialog, failed rollback |
| TEST-005 | High | Large assembly stress | Time, memory, responsiveness and recovery verified |

## Recovery design constraints

Existing transactions.py provides snapshots, save-copy checkpoints, checksums, manifests, rollback and retention. Extend it rather than create a parallel transaction engine. Audit server dispatch and nested operations before enabling automatic wrapping. Native undo is a possible fast path, not a durability guarantee. Do not restore while an operation may still be executing. Preserve checkpoints for unresolved transactions. Never silently overwrite originals or discard unsaved edits. Treat multi-document recovery and external references as separate acceptance gates.

## Release policy

100% unit coverage is a milestone, not production readiness. Critical items require resolution or an explicit fail-closed restriction. Record unavoidable platform limitations and evidence in release documentation.

## Batch 59 progress (pending Windows verification)

API agent clears pending approvals on turn teardown; multi-tool cancellation and abandoned stream regressions added. SAFE-007 remains open for Claude Code and live validation. Both NumPy warnings reproduced in Batch 58. Automatic checkpoint dispatch audit remains open.

## Batch 60 (pending Windows verification)

API reset cancels the active turn and isolates the old transcript from the new conversation. Added cancellation, cleanup and summary regressions. SAFE-007 remains open for live validation and Claude Code. Reset during active CAD does not reverse geometry. Settings and effort coverage deferred to a subsequent batch.

## Batch 61 (pending Windows verification)

Batch 60 verified MCP client and approval at 100%, API agent at 99.20%. Added desktop settings persistence, effort scoring and agent event-loop regression tests. No production changes. Both numerical warnings persist. Transaction recovery and Claude Code safety remain open.

## Batch 62 (pending Windows verification)

Batch 61 verified 3,110 tests, 96.74% coverage; API agent, settings and effort complete. Claude Code permission registration precedes publication; cancellation guards, captured interrupt target, failed connection cleanup and reader teardown added. SDK callback/session isolation and live validation remain open. Both NumPy warnings persist.

## Batch 62 corrective patch

Windows ran 3,117 tests with one failure: the permission denial response lost its explicit do-not-repeat instruction. Restored that instruction without weakening the existing regression test. Measured coverage 96.77% is provisional until the suite passes; last green baseline Batch 61 (96.74%).

## Batch 63 (pending Windows verification)

Batch 62.1 verified 3,117 tests, 96.77% combined coverage. Added session generation guards, abandoned turn-start cleanup and startup queue cleanup. Retired callbacks already awaiting approval and asynchronous disconnect completion require further audit. Live SDK validation remains open.

## Batch 64 (pending Windows verification)

Batch 63 verified 3,122 tests and 96.79% coverage. Permission callbacks now recheck session generation after suspension and avoid retiring approvals in a newer generation. Added seven lifecycle regressions. Asynchronous disconnect completion, duplicate approval IDs within a generation and live CAD recovery remain open.

## Batch 107 — coverage milestone and consolidated remediation register

Windows verified Batch 106 at commit 3170e87fae8d0b8c30bad87eda817fad03b640a7 (endpoint simplification 45733b022c0de21b8a9205e4b941befecd41f42e). TEST-001 and TEST-002 are closed for this baseline only; maintain coverage on subsequent changes. Both NumPy warnings remain open. The following register consolidates findings from Batches 65–106; these are audit findings or suspected risks requiring reproduction, not claims of live CAD failures. Existing parent gates remain open.

| ID | Priority | Finding and acceptance criteria |
|---|---|---|
| SAFE-012 | Critical | Checkpoint save validation improved in Batch 88 (6386df2b9c0461f156608bb5cef39e8dc94e2cc5); reject false status, errors and empty files. Batch 110 records and rechecks hashes (Windows unit-regression verified). Batch 111 checks captured source metadata and copy hash in recovery diagnostics; native reopenability, original identity, legacy SaveAs3 copy semantics and side effects still require verification. |
| SAFE-013 | Critical | Snapshot and rollback: suppressed COM failures, bounded feature traversal, coarse bounding-box/face comparisons. Batch 111 removes name-based automatic deletion, rebuild and original-close/checkpoint-open fallback; no verified restoration claim is made (partial; awaiting Windows verification). Complete snapshot, verified rebuild, feature provenance, dependencies and native original identity remain required. |
| SAFE-014 | Critical | Assembly insertion fallback may duplicate component after partial AddComponent5 failure; verify path, configuration, placement and identity before success or fallback. |
| SAFE-015 | Critical | Dependency enumeration can return empty on COM failure; distinguish unavailable, incomplete and genuinely empty dependencies; verify direct versus transitive edges before assembly recovery. |
| SAFE-016 | Critical | Export rollback may silently lose original backup; verify original hashes, detect missing backup, journal multi-file commits, retain unresolved artifacts, report recovery-required rather than rolled back. Test crash at every commit stage. |
| SAFE-017 | High | Transaction preflight ignores active-document error after save; verify document identity, unknown invariants, sketch analysis success, file integrity and final-save failure semantics. Recovery must not report success after failed selection/sketch cleanup. |
| SAFE-018 | High | Drawing creation can leave partial views/sketches after failure; verify view activation, sheet-qualified identity, scale, rename, annotation placement and actual count. Reject unknown document type and incomplete enumeration. |
| SAFE-019 | High | Assembly diagnostics: ignored rebuild, unbounded or incomplete mate traversal, unavailable diagnostics treated as no errors, selection cleanup and rename failures; verify complete dependency scan and actual configuration of exploded views. Preload fallback may omit read-only flag. |
| SAFE-020 | High | Sweep/profile validation: missing arc endpoints treated closed, plane contact not actual profile contact, custom planes unverified, sampled curvature may miss violations, localized plane names, nonfinite inputs and scale-sensitive tolerances. Verify actual geometry and rollback after feature deletion; verify merge geometry, not just named body. |
| SAFE-021 | High | Insert/pocket scope and transaction results: missing scope metadata or verification steps must not imply success. Validate offset worker finite closed polygon, numeric inputs, unit consistency, budgets and forwarded ui_guard/recovery. |
| SAFE-022 | High | Export integrity: native signature and STEP textual counts insufficient; verify reopenable files and solid geometry; canonicalize filesystem aliases, validate tessellation connectivity and finite normals; handle Unicode STL names and residual backups. |
| SAFE-023 | High | Native body silhouette isolation/restoration improved in Batch 90 (3ed2e2551bd2f42ea264cd3fffd6cf53fdfe1f6d); live verification of viewport, selection, visibility, document identity and COM read-back overhead still required. |
| SAFE-024 | High | Geometry probe AddToDB guard: setter may mutate then raise; sketch activation/orientation precede validation. Verify original state and cleanup on all failures. |
| SAFE-025 | High | Tool registry silently filters arguments, ignores unknown schema constraints and dynamically resolves methods; explicit dispatch allowlist, strict validation and mutation classification required. |
| REL-006 | Critical | Timed-out/blocked job may continue CAD writes and be pruned while alive (partial: Batch 109 retains live/unreconciled jobs and fences process-local admission; Windows unit-regression verified). Checkpoint linkage, durable state, verified recovery and live COM behavior remain open. |
| REL-007 | High | Job terminal status publication synchronized, primary watchdog error preserved, initialization inside try, cleanup uncertainty retained in Batch 109 (partial; Windows unit-regression verified). Process-global stdout/stderr, remaining telemetry races, wall-clock deadlines, child-process fault handling and MCP transport integration remain open. |
| REL-008 | High | Agent retired turns may update new session state; Claude Code stale callbacks, duplicate approval IDs and asynchronous disconnect completion remain open. Verify generation-scoped queues, approvals and teardown for both backends. |
| REL-009 | High | MCP start lock can delay stop; noncooperative transport and live CAD dispatch cancellation remain uncertain. Verify bounded shutdown and reconnect isolation. |
| REL-010 | Medium | SolidWorks discovery checks existence not executable validity, hardcoded template paths omit 2026, registry sorting lexical, recursive discovery costly. Test numeric versions and valid installation paths. |
| REL-011 | Medium | Constants silently default unknown planes/views and rely on English names; verify explicit rejection/localization and live type library compatibility. |
| REL-012 | Medium | Units silently default invalid units, global mutable converter, nonfinite reverse conversion and overflow; validate all entry points and isolate unit state. |
| REL-013 | Medium | Reference scan limits before filename filtering, lacks cancellation, misclassifies empty assemblies. Verify complete bounded scans and diagnostics. |
| REL-014 | Medium | Offset worker fixed timeout, no explicit input/output size bounds; enforce transaction budget and resource limits. Segment-grid path validation can allocate excessive buckets for large coordinates; benchmark and bound work. |
| REL-015 | Medium | Server logging fallback assumes writable temporary directory; report startup failure if neither destination is usable. |

## Remediation sequence

1. Reproduce NUM-001 and NUM-002 with RuntimeWarning promoted to errors; fix root causes without suppressing warnings or weakening tests.
2. Audit mutation dispatch, checkpoint and job lifecycle together (SAFE-001–006, SAFE-012–016, REL-006); fail closed while outcome uncertain.
3. Implement durable recovery journal, verified original identity and dependency-aware recovery; preserve unresolved checkpoints and unsaved changes.
4. Resolve remaining COM, agent, drawing, geometry, export and configuration findings with regression and live evidence.
5. Benchmark COM round trips and checkpoint overhead, then run live integration, crash injection and large assembly stress gates.

This register is a consolidation of known findings, not an exhaustive audit or release approval. Reconcile each item against current source before implementation; link evidence and keep unresolved items open.

## Batch 108 — numerical warning remediation (Windows unit-regression verified)

Implementation commit: `3b2149063c275781a2a5c6b54950c2f9eab2161b` (NUM-001, NUM-002). The supplied Windows diagnostic promoted RuntimeWarning to errors and ran 3,449 tests in 56.522 s with exactly two errors, both in VectorizationComparisonGuards:

- **NUM-001:** `test_empty_mask_metrics` reached `_mask_metrics`, which passed a one-element infinite sentinel to `np.percentile`. NumPy's interpolation subtracted infinity from infinity. If only one edge set existed, the distance transform to the absent edge also computed meaningless distances. Both-empty, one-sided empty and edge-free full-frame inputs now explicitly return positive infinity for mean, p95, Hausdorff and maximum distance; IoU, area and perimeter remain independently calculated. Finite edge-to-edge distance and percentile calculations are unchanged. Ordinary finite quality thresholds reject these missing-boundary comparisons.
- **NUM-002:** `test_invalid_metric_scale` supplied a NaN calibration; determinant validation previously happened after inverse calculation and rasterization. Both explicit and saved calibrations now require a convertible finite numeric 3x3 matrix, positive finite determinant-derived metric scale and finite inverse before segmentation or rasterization. Singular matrices and floating-point failures (including determinant overflow) return a structured IMAGE_LOW_CONFIDENCE failure. A locally scoped NumPy error mode raises numerical faults, which are handled as failures; no warnings are filtered or globally disabled. Valid transforms retain the original determinant-derived scale and inverse formula.

Thirteen new regression tests and a strengthened existing empty-mask test cover missing boundaries, ordinary silhouette areas/perimeters, nonzero interpolated offsets, failed blank comparison diagnostics, invalid explicit/saved matrices, malformed dimensions/conversions, singular metric scale and full matrix, determinant overflow, nonfinite inverse, and scaled/mirrored valid transforms. Isolated Linux smoke checks reproduced both original warnings, exercised the new numerical paths with actual NumPy/SciPy and a mock OpenCV boundary interface, and confirmed unchanged finite metrics in the sampled cases; these checks are not the real Windows regression suite or live CAD validation. Windows verification received: 3,462 tests in 54.162 s, OK with `-W error::RuntimeWarning`; vectorization.py 1,988 statements and 724 branches, zero missing/partial, 100.00%; combined 17,358 statements and 6,454 branches, zero missing/partial, 100.00%. NUM-001 and NUM-002 are closed for the warning regressions; NUM-003–005 and the live CAD gates remain open.

Additional findings from the numerical audit (open, not resolved by this batch):

| ID | Priority | Finding and acceptance criteria |
|---|---|---|
| NUM-003 | High | Comparison and vectorization quality gates accept caller-provided nonfinite thresholds; an infinite allowed deviation with relaxed overlap/support may incorrectly accept an undefined distance. Require finite nonnegative tolerance values and independently reject undefined/nonfinite metrics at every quality gate (including reverse-raster and committed-CAD checks); test absent edges, malicious/invalid thresholds and unchanged finite threshold behavior. |
| NUM-004 | High | Calibration semantics/raster bounds: `_apply_matrix` drops the homogeneous component rather than performing projective division; general finite 3x3 matrices, severe ill-conditioning, overflow in downstream scaled area, and transformed coordinates outside representable raster pixel ranges are not fully validated. Define and enforce supported affine calibration semantics, condition/scale bounds and finite safe projection before integer conversion. Verify rotation, reflection, translation, physical units, near-singular transforms and extreme coordinates. |
| NUM-005 | Medium | Undefined-boundary metrics use an intentional internal Infinity sentinel, also used by line metrics. `atomic_json_write` uses Python's default permissive JSON encoding, which can emit nonstandard Infinity/NaN in reports. Define a versioned portable representation (e.g. null plus explicit unavailable status) without converting undefined metrics to zero or permitting a false pass; test strict JSON parsing and MCP/worker transport interoperability. |

Next remediation: critical mutation dispatch/checkpoint/job lifecycle audit (SAFE-001–006, SAFE-012–016, REL-006), beginning with Batch 109 process-local admission fencing.

## Batch 109 — asynchronous job admission and uncertainty fence (Windows unit-regression verified)

Implementation commit: `baa49428829a0406ca1378b897afc9589735f582`. Audit of server.py, jobs.py, transactions.py and tool_registry.py found that a terminal timeout/blocked status did not prove the COM worker stopped; _prune_locked could discard that live job. The server admitted additional tools and even job polls took COM/UI snapshots. Async submission also ran COM postflight and snapshots after the worker started. A watchdog terminal event could be overwritten by worker entry, and a worker exception could overwrite the primary watchdog error.

- All non-job-diagnostic MCP calls now pass an exclusive process-local dispatch lock and job fence **before** COM snapshots, UI preflight, implicit save, operation dispatch or retry. JobManager separately reserves admission under its lock and rejects another submission if any job blocks CAD access. This includes nominal reads with possible selection/UI side effects; only get_job_result/list_jobs bypass the fence. Those diagnostics do not call SOLIDWORKS or runtime/UI preflight. Async submission no longer runs COM postflight (including its exception path); the response explicitly marks postflight deferred rather than claiming verified CAD state.
- Job records report worker_dispatched, script_dispatched, worker_alive, worker_lost, watchdog_alive, worker_finished_at, recovery_required and blocks_cad_access separately from status. Terminal status publication is job-locked. A pre-entry or context-setup terminal event prevents subsequent script dispatch; after script dispatch a timeout is not cancellation. Late script results/errors retain the original terminal status and error; late blocking watchdog evidence is recorded separately. A worker lost before cleanup, abnormal dispatched outcome, or uncertain worker/watchdog cleanup conservatively requires reconciliation. Pre-dispatch block with no live worker/watchdog and no cleanup uncertainty is not latched. A normal job only stops blocking admission after actual worker/watchdog threads exit. Submission and polling do not report success when a known recovery obligation exists.
- Pruning now retains active, live and unreconciled jobs regardless of retention capacity. Waiting on a job checks actual thread liveness rather than terminal status, preventing a join on an unstarted thread. No forced thread termination, automatic rollback, checkpoint deletion, verified recovery claim or public clear-fence override is introduced. A dispatched failure conservatively latches even if COM initialization failed; fail-closed over availability until safe reconciliation exists.

29 new regressions in test_job_admission.py, plus strengthened existing lifecycle/watchdog tests and updated server submission fixtures to use real Job records. Actual Linux source checks with pywin32 stubs and SDK 1.29 ran 342 related tests including the 29 new tests successfully with RuntimeWarning promoted to errors. Event-based tests exercised a real background worker that timed out, continued running and finally exited while remaining fenced, as well as blocked COM cleanup. These are mocked COM checks, not Windows SDK 1.30 or live SOLIDWORKS evidence. Windows verification received: 3,491 tests in 44.780 s, OK with `-W error::RuntimeWarning`; jobs.py 416 statements and 112 branches, server.py 903 statements and 478 branches, zero missing/partial, 100.00% each; combined 17,444 statements and 6,480 branches, zero missing/partial, 100.00%. SAFE-002/003, REL-004/006/007 remain partial; TEST-003/004 remain open.

### Additional critical audit findings (open)

| ID | Priority | Finding and required evidence |
|---|---|---|
| SAFE-026 | Critical | Raw scripts can access arbitrary documents, direct COM calls and unmanaged background activity; successful script return is not verified CAD completion. Define explicit mutation/dependency scope and automatic pre-dispatch protection or fail-closed restrictions, and require verified postconditions. Batch 109 has no ability to fence external actors or unmanaged script child threads. |
| SAFE-027 | Critical | PLAN_OPERATIONS includes higher-level tools that themselves call run_transaction; nested calls previously overwrote RuntimeState.active_transaction_id and cleared it on child exit; checkpoint retention pruned by age without tracking active parent or unresolved snapshots. Batch 110 preserves parent identity, persists parent/child IDs and disables automatic pruning (partial; Windows unit-regression verified). Cross-process coordination, nested recovery semantics and live evidence remain open. |
| REL-016 | Critical | Async context obtains a fresh app/doc but _build_exec_context exposes the global server sw_automation instance as 'automation', potentially crossing COM apartments via its existing pointers. Build worker-owned automation and COM connections, separate per-apartment object lifetime from shared coordination, and verify native operations and cleanup on live Windows STA threads. |

Existing SAFE-010/REL-005/REL-006: the admission fence and job registry are process-local, so process restart or another server instance can lose/bypass the fence; no durable reconciliation or checkpoint linkage currently exists. Do not treat restart as proof of restoration. Synchronous operations that return uncertain partial failures and external CAD actions are not covered by the job fence. Existing checkpoint.save_copy/manifest/retention behavior needs a durable state journal before automatic wrapping. No changes to original user document or rollback logic in this batch.

Next remediation: design and implement durable transaction journal and fail-closed checkpoint retention/recovery ownership (SAFE-010, SAFE-012–013, SAFE-027, REL-005/006), before enabling automatic pre-mutation checkpoints or a reconciliation path that can release the fence.


## Batch 110 — checkpoint journal and non-destructive retention (Windows unit-regression verified)

Implementation commit: `9a220b16b03b28200d025028b4598788f16d711e`. Audit of transactions.py confirms that the existing retention policy treated checkpoint ownership and age as sufficient deletion evidence, even though parent transactions and unresolved failures could still need the copy. It also found that nested high-level calls could clear the parent transaction's active ID.

- Checkpoint manifests retain their existing checkpoint/v1 schema and now record a stable transaction ID, parent transaction ID, checkpoint SHA-256 and a prepared journal state before whitelisted operation dispatch. Default checkpoint names include a unique transaction ID to avoid same-tick collisions. An existing manifest (even an orphan) is not overwritten. A disappeared copy or failed manifest write prevents operation dispatch; preserve the copy and expose available artifact details. The existing source hash is retained separately from the checkpoint hash.
- The journal is atomically updated to completed_saved (reported successful execution and final save), completed_unsaved (no final save), or recovery_required (operation, invariant, budget, exception, final-save or continued-step failure, including cases where legacy rollback reports success). A process that exits before finalization leaves the prepared record. These states describe reported outcomes, not proof of original document restoration or saved-model identity. Finalization validates manifest ownership and hashes the checkpoint again; changed/missing/malformed evidence is not overwritten. If finalization fails after CAD reported completion, return TRANSACTION_JOURNAL_FAILED with the reported commit evidence and non-retryable structured error, without another CAD save or rollback. Preserve primary failure details if the operation already failed. Cache the reported outcome (including journal errors) under the supplied process-local idempotency key to avoid replay of a completed mutation using that key.
- Nested run_transaction calls record the active parent ID and restore it on all exits, including rejected checkpoints, exceptions and interruption. Retention is intentionally fail-closed: no checkpoint deletion is attempted for **any** state, legacy manifest, malformed/missing sidecar or unrelated native part. The keep_last_n/keep_last_n_checkpoints fields are still accepted for compatibility, but retention_removed is empty and retention_deferred is true. Even completed_saved does not authorize deletion. Disk usage can grow; a verified retention/reconciliation policy, capacity guard and user-visible diagnostics are required before reinstating automatic cleanup.

31 new regression tests in tests/test_checkpoint_journal.py; three existing retention tests updated to assert the stronger preservation behavior, not weakened or removed. Actual Linux production-source and mocked COM checks (SDK 1.29, pywin32 stubs) passed 301 transaction/checkpoint/high-level regression tests with RuntimeWarning promoted to errors, including all 31 new tests; compile checks passed. An attempted broader high-level run reported 35 errors solely due to missing OpenCV (cv2) in the sandbox; image-dependent tests await the real Windows environment. Windows verification received: 3,522 tests in 45.849 s, OK with `-W error::RuntimeWarning`; transactions.py 515 statements and 210 branches, zero missing/partial, 100.00%; combined 17,469 statements and 6,492 branches, zero missing/partial, 100.00%. No live SOLIDWORKS or forced process-crash/power-loss evidence yet. SAFE-010/012/027 and REL-005/006 remain partial/open; no automatic restart fence, rollback rewrite or cross-instance locking was introduced.

### Remaining and newly identified risks

| ID | Priority | Finding and required evidence |
|---|---|---|
| SAFE-028 | Critical | Initial save_path and save_before can write the original before checkpoint preparation. SaveAs copy semantics and current document identity are not proven by a file hash. Require protection before any write, validate re-acquired source identity, and test preservation of dirty/unsaved documents and paths. Explicit checkpoint-disabled transactions also have no journal. |
| SAFE-029 | Critical | Prepared/outcome manifests do not yet drive startup admission. A separate process or external actor can race an ownership read and atomic replacement, checkpoint-copy creation or manifest creation; process-local IDs are not cross-instance locks. Require durable storage ownership, atomic claims, job/transaction linkage, conservative scanning of incomplete/orphan records and a recovery gate; test concurrent instances and crashes at each stage. |
| REL-017 | High | Checkpoints default to a temporary-directory state root; configured checkpoint_dir is not used by transaction checkpoint creation. Temp cleanup, low disk space, interrupted writes and lack of durable storage discovery risk recovery evidence; define a persistent configurable root, disk-space guard, permission tests and recovery inventory. Atomic JSON file flush/replace is not proof of filesystem power-loss durability. |

Existing SAFE-006/013 remains critical: rollback may delete newly created features, close the original and reopen a checkpoint without verified original identity or complete snapshot/geometry equivalence. Journal hashes are not yet validated before the rollback open path; outcomes deliberately do not mark a rollback as verified, including a nominally successful rollback. Existing transaction errors/continue_on_failure semantics and uncheckpointed paths still need recovery admission integration.

Next remediation: verify rollback identity and prevent unsafe checkpoint reopen/false restoration claims (SAFE-006/012/013), then implement restart-aware recovery inventory and admission fencing (SAFE-010/029, REL-005/006/017). Continue with STA ownership (REL-016), operation scope and automatic pre-mutation protection only after those prerequisites.


## Batch 111 — non-destructive rollback diagnostics and retry guard (implemented, awaiting Windows verification)

Implementation commit: `363700596fa31d6ac5598d9acdfe5b8160879982`. SAFE-006/012/013, SAFE-003, SAFE-017 and REL-005/006 remain partial/open. The existing transaction rollback deleted allegedly created features by name or persistent-ID difference with delete_absorbed=True, called rebuild without verifying its result, then closed the original before attempting checkpoint open. A coarse snapshot match against the reopened copy could be reported as document_restored=true even if the source document identity or pre-existing edits were lost. Neither name nor persistent-ID differences alone establish transaction-owned provenance. Moreover, server auto_recover ignored the structured recoverable flag.

- Remove the destructive automatic rollback path entirely until verified recovery is implemented. Failure produces rolled_back=false, document_restored=false, recovery_required=true and automatic_rollback_deferred=true; no feature deletion, rebuild, close, save, activation or checkpoint open is attempted by transaction rollback. Existing coarse snapshots remain diagnostic only, never proof of restoration. Compare only an already-captured post-operation snapshot; after a failed dispatch or a failed snapshot read do not repeat feature/body enumeration. Report changed_objects=null when no post-snapshot exists. Counting deferred recovery is separate from the rollbacks metric.
- Capture pre-dispatch document path, title, document type and active configuration in the checkpoint manifest and returned record; outcome validation also compares source metadata and path against the captured record. For recovery diagnostics require consistent nonempty saved part/assembly metadata and observed UI_READY before inspecting ActiveDoc directly (no reconnect). Distinguish absent/unknown original or active identity, modal or unknown UI, metadata mismatch, matching metadata through a different wrapper, matching observed wrapper/metadata, and inspection exceptions. Even observed_match is not native COM identity or proof of geometry/dependency/dirty-state restoration. Drawing and unsaved document identities remain unverified. Recheck the checkpoint record, its association with the before snapshot and SHA-256; distinguish missing, unverified, invalid and hash_matches. No hash match authorizes an open or restore. Preserve changed artifacts without overwriting them.
- Transaction step/invariant/exception/final-save failures and failed outcome journaling expose a non-retryable recovery obligation (including explicit leave_partial). Cache reported post-preparation outcomes, including unresolved failures, under the supplied process-local idempotency key; a replay of the same key returns the outcome instead of dispatching CAD. A different key, another process or an explicit recovery call is not fenced by this cache. Pre-preparation failures remain uncached.
- MCP server automatic recovery now requires structured recoverable=true plus the existing allowlist/opt-in and rejects explicit recovery_required evidence even when a contradictory recoverable=true hint is present. A recovery-required result, including one returned by an opted-in retry, defers CAD postflight and an additional COM snapshot. Keep the original error if a budget or telemetry issue arises while reporting the recovery obligation; emit the postprocessing diagnostic rather than performing more COM reads. This is per-call protection, not a restart-aware or cross-call admission fence.

35 new tests (25 rollback identity/checkpoint/transaction regressions and 10 server recovery regressions). Nine existing rollback regressions and two auto-recovery fixture tests updated to assert preservation and explicit retry authorization rather than the removed unsafe behavior; no test cases deleted. Actual production source checks with Linux mock COM stubs and SDK 1.29 passed 670 selected tests (including all 35 new tests) with RuntimeWarning promoted to errors; compile checks passed. A separate standard-library line trace over those same tests executed all 124 changed executable lines in transactions.py and 20 changed executable lines in server.py. This is not Windows coverage.py branch evidence. Image-dependent tests still require the unavailable OpenCV/Windows dependencies. Expected Windows full count: 3,557. Require strict-warning full discovery and targeted transactions.py/server.py and total zero missing/partial coverage. Live COM failure behavior, document identity, geometry and recovery remain unverified.

### Additional open risks

| ID | Priority | Finding / gate |
|---|---|---|
| SAFE-030 | Critical | Synchronous recovery_required results now stop same-call retry and same-key replay, but subsequent tools with a different key and explicit recover_environment or raw script can still write. Startup/ongoing admission must consult durable unresolved transaction and job evidence, expose read-only recovery inventory, and fail closed until verified resolution; no public bypass or restart-as-clear. |
| SAFE-031 | Critical | continue_on_failure can continue plan mutations and eventually report success or save after a failed step, including a nested transaction that reports recovery_required. A captured identity is not enforced before every plan step or final save, so a focus/configuration switch can redirect subsequent operations. Require explicit verified scope, reject recovery-required continuation, verify original active native identity before mutating each scoped document and final save, and handle multi-document plans with dependency-aware design. |
| SAFE-032 | High | Recovery identity reads are intentionally lightweight and modal/UI-gated, but UI_READY and matching Python wrapper/metadata cannot prove STA/liveness or native IUnknown equality; filenames can alias or change and filesystem path comparison is conservative. Need live fault injection, canonical/physical file and native instance identity, complete configuration/sheet/dependency and geometry/dirty-state checks, and no COM read while a worker may still mutate. |

Next remediation: durable recovery inventory and restart-aware admission fencing (SAFE-010/029/030, REL-005/006/017). Integrate durable synchronous failure evidence and job linkage before allowing any verified release of the recovery fence. Then enforce plan mutation scope and continuation safety (SAFE-031), STA ownership (REL-016), and live recovery/geometry verification. Keep checkpoint retention and destructive automatic rollback disabled until those release gates are met.
