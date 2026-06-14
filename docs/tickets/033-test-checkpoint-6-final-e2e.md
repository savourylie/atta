# [TICKET-033] TEST: Checkpoint 6 — Final E2E: The Three Magic Moments

## Status
`deferred`

> **Deferred (2026-06-14):** The final manual gate — walks PRD §2's three magic
> moments verbatim on Calvin's real machine + real library, through the Raycast
> GUI (hotkey → query → preview/reveal/copy). Cannot be executed by an agent. All
> the code it exercises (M0–M3, #001–#032) is implemented; the earlier checkpoint
> gates (#017 ✅ M0, plus #021/#025/#029 deferred for the same reason) frame what
> remains for Calvin to run.

## Dependencies
- Requires: #032 ✅

## Description
The final gate: walk PRD §2 verbatim on the real machine with the real library. Everything v0 promised reduces to three magic moments — M1 (hotkey → zh-Hant query → right image, fast), M2 (folder dropped → system understands it, zero input), M3 (results are actionable: preview, reveal, into other apps). All three passing means v0 is done; the PRD's only lasting success metric ("Calvin 三個月後還在用") starts counting from here.

Also includes a regression sweep so the M2/M3 work demonstrably didn't degrade the retrieval quality that Checkpoint 3 certified.

## Acceptance Criteria
- [ ] **M1**: Raycast hotkey → type 「黑貓日曆 logo」 (and 4 more golden-set queries of different types) → correct image visible in the top results; warm daemon, and `atta search` socket timing over 10 repeats confirms p50 < 500 ms (§2 M1, §7.2)
- [ ] **M2**: drop a fresh ~400-image reference folder into a watched dir; with zero typed input, it is later searchable and its collection carries a correct-feeling title/summary (the "這是 JRPG 角色設定參考包" test, §2 M2)
- [ ] **M3**: from Raycast results — Quick Look previews full-size, Reveal in Finder lands on the file, Copy File pastes the image into another app (§2 M3)
- [ ] Regression sweep: `atta bench` re-run on the full golden set scores ≥ the Checkpoint-3 recorded numbers (no quality regression from M2/M3 changes); `atta stats` clean; daemon idle-unloads (RSS check) after the session
- [ ] Sign-off recorded in this file + INDEX notes: v0 complete; leftover annoyances filed as backlog notes (NOT new v0 tickets — §3.2/§12 guardrail), e.g. candidates for v0.x: 乙-in-production if Checkpoint 3 said yes, perceptual-hash dedupe, 以圖搜圖

## Implementation Notes
- This is a manual test execution ticket — no code changes unless bugs are found during testing.
- Run it as a real day-one user would: reboot first (proves launchd RunAtLoad + TCC survive), use Raycast only (CLI allowed solely for the timing/bench measurements).
- Common failure modes at this stage are integration seams: Raycast preference pointing at a stale binary path, daemon socket present but daemon hung (client timeout/fallback should mask it — verify it does), golden-set paths drifted since M1.

## Testing
- Execute the three magic moments in order, then the regression sweep; check boxes with measured numbers pasted in. Done = all three moments pass on the real library. あった！
