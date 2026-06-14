# Atta — Raycast extension

The hotkey entry point for [atta](../) (PRD F6, M3): a local, unpublished Raycast
extension whose **Search Atta** command shells out to `atta search --json` and
renders the results. It's a thin client over the §7.3 JSON contract — all the
intelligence lives behind the CLI and the daemon's warm query socket.

## Develop

```sh
cd raycast
npm install
npx ray develop      # loads the dev extension into Raycast
```

Then open Raycast, run **Search Atta**, and type a query (繁中 or English), e.g.
`黑貓日曆`. With the daemon running (`atta daemon start`) results come back over
the warm socket and feel instant; with it down the command still works via the
CLI's in-process fallback (slower — a loading indicator shows).

## Preferences

- **atta CLI Path** — path to the `atta` executable (default `~/.local/bin/atta`).
  Set this if `atta` lives elsewhere (e.g. a `uv` venv `bin/`).

## Result actions (F7)

With a result selected, ⌘K opens the action panel:

- **Open** (Enter) — open in the default app
- **Quick Look** (⌘Y) — full-size preview overlay; Escape returns to the list
- **Reveal in Finder**
- **Copy Path** (⌘⇧C)
- **Copy File** (⌘⇧F) — copies the *file itself* (not the path); paste it straight
  into Figma, Slack, Messages, etc.

Collection rows offer Open Folder / Reveal in Finder / Copy Path.

### Dragging into other apps

Raycast can't drag a result out of its window, so the PRD's 「拖進其他 app」 is
served two ways: **Copy File** then paste into the target app, or **Reveal in
Finder** and drag from there. The product is read-only — there are deliberately
no tag/rename/delete actions; originals are never touched.

## Notes

- `ray develop`/`ray build` require the Raycast app and a `command-icon.png` in
  `assets/` (Raycast's `ray create` scaffolds a default one; drop any 512×512 PNG
  there). The TypeScript sources typecheck without it.
- The query is passed via `execFile` (never shell-interpolated), so arbitrary
  query text — including spaces and CJK — is safe.
- Commands: search (#030), thumbnails + detail + collections (#031), result
  actions — Quick Look / Open / Reveal / Copy (#032).
