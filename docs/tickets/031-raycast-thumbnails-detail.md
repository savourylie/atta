# [TICKET-031] Raycast — Thumbnails, Detail View, Collections Section

## Status
`pending`

## Dependencies
- Requires: #030 ✅

## Description
Make the results visual — for an image-search tool, seeing *is* the search experience (M3). Each image row gets a real thumbnail (Raycast renders file-path icons natively — explicitly no thumbnail-cache infrastructure, which would drift toward the §3.2-banned DAM territory), a metadata detail pane, and collection results render as their own section, never interleaved with images (§7.2).

## Acceptance Criteria
- [ ] Every image row shows its thumbnail via `icon: { source: <file path> }` (Raycast's native file rendering — no pre-generated thumbnail cache, no temp files)
- [ ] A detail pane (`List.Item.Detail`) shows a larger preview plus metadata: caption, tags, collection title, dimensions, and path; toggleable so the list stays compact by default
- [ ] `collections[]` from the JSON renders as a separate "Collections" section below "Images", showing title + summary snippet; selecting a collection opens its folder in Finder
- [ ] A query whose JSON has empty `collections` shows no Collections section (no empty header)

## Visual Reference
Search results now show small thumbnail squares to the left of each caption. Pressing the detail toggle splits the view: list on the left, a larger image preview with caption/tags/collection/path metadata on the right. Below the image rows, a "Collections" section header groups folder-level hits, each showing the AI title with its summary as subtitle. It looks like search over *your pictures*, not over filenames.

## Implementation Notes
- Files: `raycast/src/search.tsx` (extend), possibly `raycast/src/types.ts` for the §7.3 response types
- `List.Section` for Images vs Collections; `isShowingDetail` state toggled by an action (formalized into the action panel in #032)
- HEIC/large files: Raycast handles file icons/preview rendering itself — if a format renders poorly, note it; do not build conversion infrastructure (scope guard)
- Collection rows have no score-worthy visual beyond title/summary — keep them quiet, images are the primary results (§7.2 separate presentation)

## Testing
- `npx ray develop`; verify thumbnails on jpg/png/heic results, detail pane content, and a folder-level zh-Hant query (e.g. 「JRPG 角色 參考」) showing the Collections section; empty-collections query shows none
