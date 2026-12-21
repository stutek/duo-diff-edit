---
type: todo
title: Duo Diff Edit open points
description: Current open points for the Meld-based Duo Diff Edit tool.
tags: [todo, bugs]
---

# Open points

- [ ] **E2E preview checks fail on HEAD too (2026-12-21, Asistent session):** `preview: in-page link scrolls`, `preview: outside link opens outside`, `preview find: counted 11 matches for 'VRSTICA 19'` (163 pass, 3 fail, same on 3c2c774 in a clean worktree). Not investigated.
- [x] **Pad-collapse hides table alignment (2026-12-21 13:37:15.300, Asistent session).** Fixed: `protocol.table_pad_collapse_spans` collapses only rows wider than the pane; refresh on width change. `_refresh_table_pad_collapse` (`meld/duo_meld.py`, tag `duo-pad-collapse`, size=1) shrinks every run of 2+ spaces before `|` in every Markdown table row, so a table padded for plain-text reading shows ragged in all panes although the file on disk is aligned. Simon (screenshot of a 4-column table): »to niso lepo poravnane tabele«. Fix: collapse only rows that would soft-wrap (row width in chars > visible columns of the pane), or make it a toggle defaulting to off; unit test for an aligned table that fits.
- [ ] **Simon: uninstall the retired VS Code extension (2026-12-19 12:58:42.823625945, Menopower session).** The code no longer uses a mailbox (see Fixed 2026-12-20), but the installed extension still watches the old mailbox directory and would open the legacy stage↔buffer mode for any stray request. Find its id with `code --list-extensions | grep -i duo`, then run `code --uninstall-extension <id>`. Also check `~/.claude/skills/turbo-pregled/SKILL.md` (outside git) for a leftover `pair` request or `BUSY` step.
- [ ] **Flaky e2e check »save: Working file written to disk« (2026-12-19 22:27:58.554234617, Menopower session).** CI run 50539812668 (a4da7b5, TODO-only) failed once, passed on rerun. Cause (diagnosed from HEAD, not reproduced): step 12 of `scripts/e2e-meld.py` waits for `" SAVE manual right " in events_file()`, which the step-11 save already wrote, so `wait_until` returns at once and the file check can run before the async GtkSource save finishes (the two log lines are 0.05 ms apart). The app emits SAVE only after `save_finish` (`meld/duo_meld.py` `_file_saved_cb`), so it is a test bug. Fix: count `SAVE manual right` lines before `tab.save_file(1)` and wait for the count to grow, or wait for the file content as step 11 does. Not applied here: another session has uncommitted changes in `scripts/e2e-meld.py`.
- [ ] **Suspected: `PREFER` removed a paragraph from the proposal that the user's side still holds (2026-12-19 22:06:24.938892314, Menopower session).** Event `2026-12-19T21:05:52.228Z PREFER 104-104 …/posiljatelji-dmarc.md`, right after `ACCEPT 106-110` (a table whose new column had shifted the lines). Before it the proposal (built 22:05:06) held the paragraph »Prevzem pošte iz drugega računa …« as line 104, equal to the user's line 104; after it the proposal lacked that paragraph and its blank line, while the user's file still had both. Copies: the agent's scratchpad `dmarc-after-prefer.md`. A second `PREFER 103-103` (21:08:55Z) did the same. More likely cause: the user deleted the paragraph in the unsaved Working buffer and Prefer mine copied that buffer, so the disk still held it; if so, no bug, but the agent cannot tell an unsaved deletion from a fault. Next: confirm with the user; if confirmed, consider writing the Working text of the block into the `PREFER` event (or saving Working first), so the agent sees what was preferred.
- [ ] **`Ctrl+Shift+A` does not reach Claude Desktop (2026-12-19, Menopower session).** The skill's session example sets `window_title` to the project folder name; the Claude Desktop window caption is just `Claude` (class `com.anthropic.Claude`), so the KWin score is 0 and nothing is raised. Simon: »ctrl + shift +a ne deluje«. Fixed for this session by writing `window_title: "Claude"`. Next: in `SKILL.md` use `"window_title":"Claude"` for Claude Desktop, and in `build_kwin_raise_script` fall back to a class/pid match when no caption matches the title.

## Fixed (2026-12-16)

- **DiffGrid GTK warning flood & GLib deprecation:** handled `DiffGrid` `"draw"` via `Gtk.Container.do_draw` + resize handles (zero `Drawing a gadget with negative dimensions` warnings) and switched `SIGINT` handler to `GLibUnix.signal_add`.
- **Table-padding whitespace conflict on `Alt+Shift+Right/Left`:** added `protocol.table_padding_adjustment` so word/selection copies inside padded Markdown table cells rebalance trailing spaces before `|` in the same Undo step, eliminating phantom 3-way conflicts.
- **Stuck `✖ ✖` (`ActionMode.Delete`) gutter icons:** cleared `doc.keymask = 0` on window `focus-out-event` and after `Shift+Alt+arrow` shortcuts.
- **Auto-open Markdown Preview:** `.md` / `.markdown` files now open the synced WebKit2 Preview window automatically on startup (`--no-preview` disables).
- **Soft-wrap of wide Markdown table padding:** excess alignment spaces before `|` in Markdown tables are visually collapsed via `Gtk.TextTag(size=1)` (`invisible=False`), eliminating orphan words and empty wrapped lines while preserving 100% of space bytes on disk, in diffs, and in git.
- **Word/fragment staging (`Ctrl+Shift+Alt+→`) & `✓ Stage` (`Ctrl+Shift+G`):** accepting a word highlights it in bright emerald green ready for instant `Ctrl+Shift+Alt+→` staging into the git index (with table-padding rebalance), and `Shift+Alt+→` stages directly when no Proposal diff exists at cursor.
- **VS Code extension retired:** removed `vscode/` and `.vsix` build/CI (preserved in git history); kept `plugin/` (`📖` buttons + `SKILL.md`) for Claude Code integration with the Meld app.

## Fixed (2026-12-17)

- **Phone number / Markdown link wrapper painted half-yellow/half-green in Working:** folded Markdown link wrappers (`[label](url)` vs `label`) into one `protocol.diff_words` change and preserved two-half yellow/green painting over active `duo-stage-ready` spans in `meld/duo_meld.py`.

## Fixed (2026-12-18 15:54:13.211)

- **`Ctrl+Shift+A` raised the wrong VS Code window:** all VS Code windows share one pid and class, and `window_title` was a substring test, so `Projects` also hit `doc.md (/home/simon/Projects/…) - Menopower - Visual Studio Code`; the first window in stacking order won. `protocol.build_kwin_raise_script` now scores windows (title equal to a whole ` - ` caption segment > substring > pid/class) and raises the best. Running Meld windows pick it up after their next start.
- **Agent session reference passed on the command line:** the agent opens the diff with `duo_meld.py --session <json> --proposal <path> <file>` (a second launch hands the arguments to the running window over D-Bus); Duo Diff Edit validates the JSON (`protocol.parse_session_json`) and writes `duo-diff-edit-sessions/<file>.json` itself, so agents need no write access to that directory. The mailbox and the BUSY freeze are gone. Simon: »opustiva zamrzovanje proposal dokumenta, referenco na okno agenta podaj kot parameter cli, nabiralnik odstrani, agent naj poda tudi lokacijo predloga v parameter, ki bo prevzeto v .private«.

## Fixed (2026-12-20 21:59:00.083)

- **Stale yellow word highlight on the Left after a block ACCEPT** (reported by the »Prijava za Poni Lur« session: after `ACCEPT 150-150` and `STAGE 150-150` both sides showed »Files are identical«, yet the Left still highlighted »že danes sproti izdelajo dobre rešitve, kmalu pa bodo še boljši«). Cause: a word step (Shift+Alt+Up/Down) tags the change on the other pane with `duo-word-mirror`; block transfers (`replace_chunk`, `copy_chunk`, `delete_chunk`) never cleared it, and `_refresh_word_colors` does not touch that tag. Fix: `_after_chunk_op` calls `_clear_word_mirror()`. E2E step 18 checks it.
- **Cursor jumped to line 4 when the same file was opened again:** `_silent_replace_buffer` queued a `restore()` that put the Working cursor back to where it was when the replace started, so a cursor moved afterwards (by the user, or the e2e test placing it on line 151) was pulled back. `restore()` now moves the cursor only if Meld reset it to the start meanwhile.
- **Retired VS Code extension claimed mailbox requests; skills pointed agents at the old proposal path:** resolved by code. Duo Diff Edit no longer reads a mailbox, the 🖋️🖋️ click writes no request, and `SKILL.md` opens the diff with `--proposal "$P"` under the project's `.private/`. Left for Simon: uninstall the extension, see Open.

## Open

- **Claude Code pre-write hook:** optional hook refusing `Edit`/`Write` to a user file while an active proposal exists in `$XDG_RUNTIME_DIR/duo-diff-edit-proposals/` (prevents agents without the skill loaded from overwriting user files).
