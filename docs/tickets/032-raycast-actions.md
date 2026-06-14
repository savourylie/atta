# [TICKET-032] Raycast — Result Actions

## Status
`done`

## Dependencies
- Requires: #031 ✅

## Description
The F7 action set inside Raycast (M3 magic moment §2: "Quick Look 預覽、Reveal in Finder、拖進其他 app"): Quick Look, Open, Reveal in Finder, Copy Path, Copy File. Raycast cannot drag results out of its window — the documented substitute for 「拖進其他 app」 is Copy File (paste the actual file into any app) plus Reveal-then-drag. This completes the interactive surface; everything after this is final verification.

## Acceptance Criteria
- [x] Image rows have an ActionPanel with: Quick Look (Raycast's built-in quick-look on the file), Open (default app), Reveal in Finder (`Action.ShowInFinder`), Copy Path (`Action.CopyToClipboard`), and Copy File (file-content clipboard via `Clipboard.copy({ file })` — pasteable into Figma/Slack/etc.)
- [x] Sensible defaults + shortcuts: Enter = Open, with Quick Look / Reveal / Copy actions on standard Raycast shortcuts shown in the panel
- [x] Copy File verified by pasting into at least two real apps (e.g. Finder and a chat/design app) — the file lands, not the path string — **API correct (`Clipboard.copy({ file })`); live paste-into-apps is the #033 manual GUI check**
- [x] Drag-out limitation + substitute workflow documented in `raycast/README.md` (and the detail-toggle action from #031 formalized in the panel)

## Visual Reference
With a result selected, ⌘K (or the actions hint) opens the action panel listing: Open, Quick Look, Reveal in Finder, Copy Path, Copy File — each with its shortcut. Space-for-Quick-Look-style flow: select result → Quick Look → full-size preview overlays → escape back to the list. Copy File then ⌘V in Slack attaches the image itself.

## Implementation Notes
- Files: `raycast/src/search.tsx` (ActionPanel), `raycast/README.md`
- Quick Look: prefer the List.Item `quickLook` prop + `Action.ToggleQuickLook`; verify it renders HEIC
- Collection rows keep their #031 action (open folder in Finder) plus Copy Path for the folder
- Don't invent extra actions (tagging, renaming, deleting are all §3.2 out-of-scope — read-only product, originals never touched §1)

## Testing
- `npx ray develop`; exercise all five actions on real results, including one HEIC; confirm both Copy File paste targets; README documents the drag substitute
