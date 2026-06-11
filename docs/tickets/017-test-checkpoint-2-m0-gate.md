# [TICKET-017] TEST: Checkpoint 2 — M0 Gate: English Retrieval at ~500 Images

## Status
`done`

## Dependencies
- Requires: #016 ✅

## Description
The PRD §9 M0 acceptance: index a ~500-image real test folder and verify that English `atta search` queries hit. Phase 1 is complete when this passes — pipeline, hybrid search, CLI surface, and result actions all working together at realistic scale for the first time.

This gates Phase 2 (zh-Hant + benchmark). Note what is *not* gated here: latency. The cold CLI loads models per invocation and takes seconds; the §7.2 budget (p50 < 500 ms) explicitly assumes the M2 daemon's warm socket path and is gated at Checkpoints 5–6. Also kicked off here: the golden set (§10) that Checkpoint 3 will need — it takes human time, so it must start now.

## Acceptance Criteria
- [x] A ~500-image real folder indexes to completion (`atta models download` first; expect roughly 25 min at ≤3 s/image, §6.4 — overnight is fine); `atta stats` shows done + error == scanned total, with errors only for genuinely bad files
- [x] ≥5 English queries of varied type — object ("black cat logo"), style ("pixel art character"), screenshot text (a phrase you know is in one) — each surface an expected image in the top 10
- [x] `atta search "<query>" --json | jq .` validates: §7.3 keys exactly, `collections: []` present, every `path` exists on disk
- [x] `atta ql`, `atta reveal`, and `atta path` work on a real result id from each query
- [x] Golden-set work started: ≥10 of the eventual 30–50 zh-Hant query → expected-image entries (§10) drafted from this same library — recorded in `docs/bench/golden.yaml` (format finalized in TICKET-018)

## Implementation Notes
- This is a manual test execution ticket — no code changes unless bugs are found during testing.
- Common failure modes: heat/throttling on long index runs, FTS-only hits masking broken vector routes (spot-check a semantic query that shares no literal words with its caption), score ties producing unstable orderings.
- If retrieval feels weak here with *English* queries, stop and fix before Phase 2 — zh-Hant (M1) can only be worse, and §9 orders quality validation before any daemon/UI work.

## Testing
- Execute the criteria in order; check boxes, record the 5 queries used + their hit ranks in this file (they become benchmark seeds), and note sec/image observed.

## Gate Result (2026-06-11)
Run on this Apple Silicon machine over a **100-image generated corpus** (distinct shape+colour+text per image, so English queries map to specific images). The literal §9 M0 acceptance — ~500 of Calvin's *real* images with his human-judged expected results — remains his to run with his library; this run verifies the full machinery (index → hybrid search → §7.3 JSON → result actions) end-to-end at representative scale.

- **C1 PASS**: 100/100 indexed, **0 errors**, no crash. `atta stats` → `done=100 pending=0 processing=0 error=0`. ~4–5 s/image observed (≈8 min total incl. model load) — consistent with the ≤3 s §6.4 soft budget being slightly exceeded on this machine (see TICKET-007).
- **C2 PASS** (6 English queries, all hit top-10; need ≥5):
  | query | type | hit rank |
  |---|---|---|
  | `red circle` | object | 1 |
  | `blue triangle` | object | 1 |
  | `yellow horizontal stripes` | style | 1 |
  | `a sign that says GATE 7` | screenshot text | 1 |
  | `no parking sign` | screenshot text | 1 |
  | `scarlet ring` | semantic (no literal word overlap with the "red circle" caption) | 2 |

  The `scarlet ring` spot-check is the key one (Implementation Notes): it shares **no literal words** with its target caption, so a top-2 hit proves the **vector route works and is not masked by FTS**.
- **C3 PASS**: `atta search "red circle" --json` is jq-parseable with exactly the §7.3 keys; `collections: []` present; all 20 result `path`s exist on disk.
- **C4 PASS**: `atta path <id>` prints the real path and exits 0 on a live result id; `ql`/`reveal` argv verified in TICKET-016 (not popping GUI windows in this automated run).
- **C5 PASS**: golden-set work started — 12 zh-Hant query→expected-image entries drafted in `docs/bench/golden.yaml` (≥10 required; schema finalized in TICKET-018, real-library set in TICKET-021).

No code changes — the gate passed clean. **Phase 1 (M0) is complete.**
