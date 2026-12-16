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
- **VS Code extension retired:** removed `vscode/` and `.vsix` build/CI (preserved in git history); kept `plugin/` (`📖` buttons + `SKILL.md`) for Claude Code integration with the Meld app.

## Open

- **Claude Code pre-write hook:** optional hook refusing `Edit`/`Write` to a user file while an active proposal exists in `$XDG_RUNTIME_DIR/duo-diff-edit-proposals/` (prevents agents without the skill loaded from overwriting user files).
- **Soft-wrap of very wide Markdown table padding:** Pango (GTK) and Monaco follow Unicode UAX #14 (no line break before space), so cells with 60–90 trailing alignment spaces still wrap the last word early; only avoidable by reducing table padding or disabling wrap when viewing wide tables.
