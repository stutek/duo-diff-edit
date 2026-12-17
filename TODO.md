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

- **Claude Code pre-write hook:** optional hook refusing `Edit`/`Write` to a user file while an active proposal exists in `$XDG_RUNTIME_DIR/duo-diff-edit-proposals/` (prevents agents without the skill loaded from overwriting user files).
- **Phone number / Markdown link wrapper not painted half-yellow/half-green in Working (2026-12-17 22:05:50.601001469):** user report (screenshot on line 115): Left has `[+386 59 055 950](tel:+38659055950)`, Working has `+386 59 055 950`, Git omits the line; expected `+386 59 055 950` in Working to show the two-half (yellow/green) background. Cause: (1) `protocol.diff_words` matches `386 59 055 950` (4 words, >2-word `_semantic_cleanup` limit) as equal tokens between Left and Working, so only `+` (1 char) vs `[+` and empty vs `](tel:...)` are in `_word_cache`; (2) when `_stage_tags[1]` (`duo-stage-ready`) is active over the line, `_draw_both_halves` skips it (`if any(s.has_tag(t) for t in busy_tags): continue`). Blocks: deciding whether `diff_words` should fold a Markdown link `[label](url)` wrapping an otherwise-equal `label` into one change (which also lets `Shift+Alt+Right` accept the whole link in one press) and whether `_draw_both_halves` should still show over `_stage_tags`.
