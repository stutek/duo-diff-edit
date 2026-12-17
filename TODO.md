---
type: todo
title: Duo Diff Edit open points
description: Current open points for the Meld-based Duo Diff Edit tool.
tags: [todo, bugs]
---

# Open points

## Fixed (2026-12-16)

- **DiffGrid GTK warning flood & GLib deprecation:** handled `DiffGrid` `"draw"` via `Gtk.Container.do_draw` + resize handles (zero `Drawing a gadget with negative dimensions` warnings) and switched `SIGINT` handler to `GLibUnix.signal_add`.
- **Table-padding whitespace conflict on `Alt+Shift+Right/Left`:** added `protocol.table_padding_adjustment` so word/selection copies inside padded Markdown table cells rebalance trailing spaces before `|` in the same Undo step, eliminating phantom 3-way conflicts.
- **Stuck `✖ ✖` (`ActionMode.Delete`) gutter icons:** cleared `doc.keymask = 0` on window `focus-out-event` and after `Shift+Alt+arrow` shortcuts.
- **Auto-open Markdown Preview:** `.md` / `.markdown` files now open the synced WebKit2 Preview window automatically on startup (`--no-preview` disables).
- **Soft-wrap of wide Markdown table padding:** excess alignment spaces before `|` in Markdown tables are visually collapsed via `Gtk.TextTag(size=1)` (`invisible=False`), eliminating orphan words and empty wrapped lines while preserving 100% of space bytes on disk, in diffs, and in git.
- **Word/fragment staging (`Ctrl+Shift+Alt+→`) & `✓ Stage` (`Ctrl+Shift+G`):** accepting a word highlights it in bright emerald green ready for instant `Ctrl+Shift+Alt+→` staging into the git index (with table-padding rebalance), and `Shift+Alt+→` stages directly when no Proposal diff exists at cursor.
- **VS Code extension retired:** removed `vscode/` and `.vsix` build/CI (preserved in git history); kept `plugin/` (`📖` buttons + `SKILL.md`) for Claude Code integration with the Meld app.

## Open

- **Empty lines not copied by keyboard shortcuts (2026-12-17 10:00:13.180):** user report: »ne prenaša praznih vrstic z tipkovničnimi bljižnicami, s kliki deluje«. Case: proposal inserts one empty line (between `**Na kratko:**` paragraph and the next line) plus a changed line; gutter click copies the block with the empty line, `Alt+→` / `Shift+Alt+→` do not. Next step: reproduce on a two-line chunk where one side is an empty line, compare the chunk range the shortcut handler uses with the gutter handler (likely word/line selection skips zero-length lines).
- **Claude Code pre-write hook:** optional hook refusing `Edit`/`Write` to a user file while an active proposal exists in `$XDG_RUNTIME_DIR/duo-diff-edit-proposals/` (prevents agents without the skill loaded from overwriting user files).
