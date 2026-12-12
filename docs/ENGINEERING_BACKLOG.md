# Engineering backlog and release gates

Baseline: Batch 106, Windows Python 3.11, 3,449 passing tests in 44.709 s; 17,344 statements and 6,450 branches covered, zero missing or partial, 100.00% combined. Mock coverage is not proof of live CAD safety.

All items below remain open unless explicitly marked partial or closed. Close only with a linked implementation commit, regression evidence, and live Windows/SOLIDWORKS evidence where applicable. Update this register in subsequent batches.

| ID | Priority | Concern / affected area | Acceptance evidence |
|---|---|---|---|
| SAFE-001 | Critical | Automatic pre-mutation checkpoints; server dispatch and transactions | Every mutating route classified; checkpoint failure prevents dispatch |
| SAFE-002 | Critical | Cancellation after CAD dispatch | No false claim of cancellation or rollback; terminal outcome reconciled |
| SAFE-003 | Critical | Write isolation during uncertain outcome | Concurrent and subsequent writes rejected until verified recovery |
| SAFE-004 | Critical | Assembly and external-reference recovery | Restore all affected documents and reference identities |
| SAFE-005 | Critical | Unsaved user changes | Checkpoint includes dirty state without overwriting original |
| SAFE-006 | Critical | Rollback identity and verification | Original path, configuration, features and geometry verified; reopening a copy alone is insufficient |
| SAFE-007 | Critical | Agent approval/cancellation race (partial: Batch 58 API backend guard) | Both backends and multi-tool turns tested; no dispatch after cancellation |
| SAFE-008 | High | False-success COM responses | Verify actual postconditions and report mismatch |
| SAFE-009 | High | Modal dialog readiness | Detect blocked CAD without unsafe dismissal or retry |
| SAFE-010 | High | Durable transaction journal | Recover pending checkpoints after process crash |
| SAFE-011 | High | Configuration isolation | Verify active configuration and unchanged unrelated configurations |
| REL-001 | High | COM thread and object lifecycle | Live STA ownership and cleanup tests |
| REL-002 | High | MCP transport shutdown (partial: Batch 57) | Pending futures resolve; noncooperative transport handled; no stale session |
| REL-003 | High | Concurrent reconnect | No overlapping ownership or stale results |
| REL-004 | High | Jobs cancellation and timeout | Terminal state and mutation outcome distinguished |
| REL-005 | High | Checkpoint retention and disk space | Never prune unresolved recovery data; test disk full and permissions |
| NUM-001 | Medium | NumPy scalar subtraction warning (implemented: Batch 108; awaiting Windows verification) | Both-empty and one-sided missing boundaries return explicit undefined-distance sentinels; finite metrics unchanged; strict warning run passes |
| NUM-002 | Medium | NumPy determinant warning (implemented: Batch 108; awaiting Windows verification) | Invalid calibration rejected before determinant/inverse/rasterization as appropriate; valid metric scale and inverse preserved; strict warning run passes |
| PERF-001 | High | COM round trips | Reproducible before/after benchmarks |
| PERF-002 | High | Checkpoint overhead | Risk-based protection benchmarked on large assemblies |
| TEST-001 | High | Statement coverage (closed: Batch 106) | Zero uncovered statements, no artificial exclusions |
| TEST-002 | High | Branch coverage (closed: Batch 106) | Zero partial branches, no artificial exclusions |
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
| SAFE-012 | Critical | Checkpoint save validation improved in Batch 88 (6386df2b9c0461f156608bb5cef39e8dc94e2cc5); reject false status, errors and empty files. Still verify checkpoint hash, reopenability, original identity, legacy SaveAs3 copy semantics and side effects before retry. |
| SAFE-013 | Critical | Snapshot and rollback: suppressed COM failures, bounded feature traversal, coarse bounding-box/face comparisons, ignored rebuild result, original closed before checkpoint reopen, copy identity substituted. Require complete snapshot, verified rebuild and original identity; retain dirty state and checkpoint on uncertainty. |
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
| REL-006 | Critical | Timed-out/blocked job may continue CAD writes and be pruned while alive. Retain live worker and checkpoint, block writes until reconciled, distinguish watchdog terminal status from actual thread termination. |
| REL-007 | High | Jobs use process-global stdout/stderr, unsynchronized state, wall-clock deadlines; worker errors can overwrite watchdog diagnostics; initialization outside try and silent subprocess termination failures. Test concurrent jobs, capacity, COM init failure and monotonic deadlines. |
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

## Batch 108 — numerical warning remediation (implemented, awaiting Windows verification)

Implementation commit: `3b2149063c275781a2a5c6b54950c2f9eab2161b` (NUM-001, NUM-002). The supplied Windows diagnostic promoted RuntimeWarning to errors and ran 3,449 tests in 56.522 s with exactly two errors, both in VectorizationComparisonGuards:

- **NUM-001:** `test_empty_mask_metrics` reached `_mask_metrics`, which passed a one-element infinite sentinel to `np.percentile`. NumPy's interpolation subtracted infinity from infinity. If only one edge set existed, the distance transform to the absent edge also computed meaningless distances. Both-empty, one-sided empty and edge-free full-frame inputs now explicitly return positive infinity for mean, p95, Hausdorff and maximum distance; IoU, area and perimeter remain independently calculated. Finite edge-to-edge distance and percentile calculations are unchanged. Ordinary finite quality thresholds reject these missing-boundary comparisons.
- **NUM-002:** `test_invalid_metric_scale` supplied a NaN calibration; determinant validation previously happened after inverse calculation and rasterization. Both explicit and saved calibrations now require a convertible finite numeric 3x3 matrix, positive finite determinant-derived metric scale and finite inverse before segmentation or rasterization. Singular matrices and floating-point failures (including determinant overflow) return a structured IMAGE_LOW_CONFIDENCE failure. A locally scoped NumPy error mode raises numerical faults, which are handled as failures; no warnings are filtered or globally disabled. Valid transforms retain the original determinant-derived scale and inverse formula.

Thirteen new regression tests and a strengthened existing empty-mask test cover missing boundaries, ordinary silhouette areas/perimeters, nonzero interpolated offsets, failed blank comparison diagnostics, invalid explicit/saved matrices, malformed dimensions/conversions, singular metric scale and full matrix, determinant overflow, nonfinite inverse, and scaled/mirrored valid transforms. Isolated Linux smoke checks reproduced both original warnings, exercised the new numerical paths with actual NumPy/SciPy and a mock OpenCV boundary interface, and confirmed unchanged finite metrics in the sampled cases; these checks are not the real Windows regression suite or live CAD validation. Expected Windows discovery count: 3,462. Required Windows evidence: all tests pass with `-W error::RuntimeWarning` and combined 100.00% statement and branch coverage; inspect the targeted vectorization report. Keep NUM-001 and NUM-002 awaiting verification until this evidence is provided.

Additional findings from the numerical audit (open, not resolved by this batch):

| ID | Priority | Finding and acceptance criteria |
|---|---|---|
| NUM-003 | High | Comparison and vectorization quality gates accept caller-provided nonfinite thresholds; an infinite allowed deviation with relaxed overlap/support may incorrectly accept an undefined distance. Require finite nonnegative tolerance values and independently reject undefined/nonfinite metrics at every quality gate (including reverse-raster and committed-CAD checks); test absent edges, malicious/invalid thresholds and unchanged finite threshold behavior. |
| NUM-004 | High | Calibration semantics/raster bounds: `_apply_matrix` drops the homogeneous component rather than performing projective division; general finite 3x3 matrices, severe ill-conditioning, overflow in downstream scaled area, and transformed coordinates outside representable raster pixel ranges are not fully validated. Define and enforce supported affine calibration semantics, condition/scale bounds and finite safe projection before integer conversion. Verify rotation, reflection, translation, physical units, near-singular transforms and extreme coordinates. |
| NUM-005 | Medium | Undefined-boundary metrics use an intentional internal Infinity sentinel, also used by line metrics. `atomic_json_write` uses Python's default permissive JSON encoding, which can emit nonstandard Infinity/NaN in reports. Define a versioned portable representation (e.g. null plus explicit unavailable status) without converting undefined metrics to zero or permitting a false pass; test strict JSON parsing and MCP/worker transport interoperability. |

Next remediation: complete Windows verification of NUM-001/002, then begin the critical mutation dispatch/checkpoint/job lifecycle audit (SAFE-001–006, SAFE-012–016, REL-006), prioritizing write isolation while outcomes are uncertain.
