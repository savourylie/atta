# [TICKET-021] TEST: Checkpoint 3 — M1 Gate: zh-Hant Retrieval Quality

## Status
`deferred`

> **Deferred (2026-06-14):** This gate has a hard dependency on user data — a
> complete 30–50-query golden set built from Calvin's real 500–1000-image library,
> hand-recorded Spotlight baselines, and a human go/no-go decision. The ticket
> itself states "this gate cannot be executed by an agent alone." The benchmark
> *machinery* it depends on (#018–#020) is complete and verified, so this gate is
> ready for Calvin to run whenever the real golden set is finished. Downstream M2/M3
> code tickets were implemented ahead of this decision per the working directive;
> if the M1 go/no-go is negative, PRD §9 says to stop and rethink before adopting them.

## Dependencies
- Requires: #020 ✅

## Description
The project's kill-switch. PRD §9 is explicit: "如果 M1 的繁中檢索品質不行，後面都不用蓋" — if zh-Hant retrieval quality isn't there, the daemon (M2) and Raycast (M3) phases don't get built. This checkpoint runs the full §10 benchmark on the real golden set and makes that call with data.

Verifies the M1 magic moment (§2): typing 「黑貓日曆 logo」 finds the right image even though the caption is English. **Hard dependency on user data**: the 30–50-query golden set built from Calvin's real library (started at Checkpoint 2) must be complete — this gate cannot be executed by an agent alone.

## Acceptance Criteria
- [ ] Golden set complete: ≥30 real zh-Hant queries with expected answers, covering all four §10 types, at `docs/bench/golden.yaml`; the target library (500–1000 real images) is indexed
- [ ] Full bench matrix runs clean: arms 甲 / 乙 / 甲+乙 plus route ablations, all saved as labeled runs; markdown report generated
- [ ] M1 magic moment passes: 「黑貓日曆 logo」-class object/style queries hit a correct image in the top 10 (latency explicitly NOT gated — cold CLI is allowed to be slow until M2)
- [ ] Spotlight baseline recorded by hand for every golden query (found / not-found, §10 對照組 4) and entered in the report — Atta must beat Spotlight overall or the wedge premise fails
- [ ] Go/no-go decision recorded at the bottom of the report: proceed to M2 yes/no; adopt 乙 in production yes/no (per §7.2, data decides); chosen embedding model confirmed; if no-go — stop and rethink per §9, with §11's fallbacks (路徑乙, bilingual captions) as the next experiments

## Implementation Notes
- This is a manual test execution ticket — no code changes unless bugs are found during testing.
- No fixed Recall@10 threshold is pre-pinned (the PRD sets none); judge against the M1 wording — the magic-moment queries must *feel* found — and record the achieved numbers as the bar future changes must not regress below.
- Common failure modes: golden expected-paths drifting after re-index (paths, not ids, should be stored — verify), 乙 translations answering instead of translating, one query type dragging the average (read per-type numbers, not just overall).

## Testing
- Execute criteria in order; check boxes; the benchmark report (with decision section filled in) is this ticket's deliverable. Done = decision documented, whatever the decision is.
