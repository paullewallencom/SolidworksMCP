# Engineering backlog and release gates

Baseline: Batch 60, Windows Python 3.11, 3,100 passing tests, 96.65% combined coverage. Mock coverage is not proof of live CAD safety.

All items below remain open unless explicitly marked partial. Close only with a linked implementation commit, regression evidence, and live Windows/SOLIDWORKS evidence where applicable. Update this register in subsequent batches.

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
| NUM-001 | Medium | NumPy scalar subtraction warning | Reproduce and correct nonfinite input handling |
| NUM-002 | Medium | NumPy determinant warning | Reproduce and correct nonfinite matrix handling |
| PERF-001 | High | COM round trips | Reproducible before/after benchmarks |
| PERF-002 | High | Checkpoint overhead | Risk-based protection benchmarked on large assemblies |
| TEST-001 | High | Statement coverage | Zero uncovered statements, no artificial exclusions |
| TEST-002 | High | Branch coverage | Zero partial branches, no artificial exclusions |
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
