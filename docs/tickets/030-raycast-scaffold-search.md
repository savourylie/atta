# [TICKET-030] Raycast Extension — Scaffold & Search Command

## Status
`blocked`

## Dependencies
- Requires: #029

## Description
The hotkey entry point (PRD F6, M3): a local Raycast extension (TypeScript) whose "Search Atta" command shells out to `atta search --json` and renders the results. Raycast is the chosen entry precisely so no GUI shell gets built (§3.2); the extension stays a thin client over the §7.3 JSON contract — all intelligence lives behind the CLI/socket.

## Acceptance Criteria
- [ ] `raycast/` contains a dev extension (own `package.json`, `@raycast/api`) that `ray develop` loads; a "Search Atta" command exists with a search bar
- [ ] Typing (≥2 chars, debounced ~250 ms) invokes `atta search "<text>" --json --limit 20` and renders `images[]` as a List — caption as title, file path as subtitle, RRF score as accessory; zh-Hant input works end-to-end
- [ ] The `atta` binary path is a Raycast preference (default `~/.local/bin/atta`); with the daemon up results feel instant (socket path), with it down the command still works via the CLI's in-process fallback (slow, loading indicator shown)
- [ ] Failures are humane: binary missing / non-zero exit / JSON parse error → Raycast toast with an actionable message (e.g. "atta CLI not found — set its path in extension preferences")

## Visual Reference
Open Raycast (hotkey) → type "Search Atta" → in the command, type 「黑貓」: within ~half a second (warm daemon) a list of image results appears, each row showing the English caption as the title and the file's path in dimmed subtitle text. Clearing the query empties the list; typing nonsense shows a friendly empty state.

## Implementation Notes
- Files: `raycast/package.json`, `raycast/src/search.tsx`, `raycast/tsconfig.json` (scaffold via `ray create` may add a few config files — fine; keep generated boilerplate uncommitted-noise minimal)
- Use `useExec` from `@raycast/utils` (handles debounce/abort of stale invocations); `execFile`, never shell-interpolate the query
- Local dev extension only — not for store publication; README note on `npm install && npx ray develop`
- Thumbnails/detail/actions are #031/#032 — keep this ticket to scaffold + live search list

## Testing
- `cd raycast && npm install && npx ray develop`; type zh-Hant and English queries against the M2 index; kill the daemon and confirm the fallback path + spinner
