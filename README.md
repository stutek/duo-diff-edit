---
type: overview
title: Duo Diff Edit
description: Write together with an AI agent in a 3-pane Meld diff (Agent proposal | Working file | Git index) with synced Markdown preview and Claude Code plugin.
tags: [meld, claude-code-plugin, diff, ai-pair-writing, markdown]
---

# Duo Diff Edit

Write a file together with an AI agent without the agent ever touching your file.

Duo Diff Edit wraps the system-installed [Meld](https://meld.app/) (Python 3, GTK3, GtkSourceView 4) into a **3-pane collaborative diff** with a separate taskbar icon, Markdown syntax highlighting, VS Code-style sticky Markdown headings, an in-process synced Markdown Preview window with `Ctrl+F` search, word-by-word copy and staging, crash recovery, and a one-click jump back to the owning agent session.

![Duo Diff Edit 3-pane Meld diff and synced Markdown Preview](docs/duo-diff-edit-showcase.png)

*3-pane diff (Left: Agent proposal, Middle: your Working file, Right: Git staged index) with stacked sticky Markdown headings, yellow/green/half-split word diffs, and the synced in-process WebKit2 Preview window with `Ctrl+F` search.*

## 3-Pane Layout

| Pane                | Content                                        | Role                                                                                                |
| ------------------- | ---------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| **Left** (`0`)      | Agent proposal (`.private/duo-diff-edit/`)     | Read-only typing by default (`--writable-proposal` unlocks); silently reloads on agent writes       |
| **Middle** (`1`)    | Working file (yours on disk)                   | Editable; `Ctrl+S` saves and logs `SAVE manual right`                                               |
| **Right** (`2`)     | Git staged index (`:path`, `HEAD` pre-staging) | Read-only typing; `→` stages a block directly into the git index without modifying the working file |

Files outside a git repository open cleanly in 2-pane mode (`Proposal | Working`).

## Key Features

- **Separate taskbar icon:** runs with its own Wayland/X11 `application_id` (`io.github.stutek.DuoDiffEdit`) and custom SVG icon (`--install-desktop`).
- **Markdown-ready defaults:** syntax highlighting, `WORD_CHAR` line wrapping, line numbers, synced scrolling across panes, overlay scrollbars, and compact `30 px` dividers (`4 px` link map + `2 × 13 px` action gutters with `12 px` arrows) and `1 px` line-number padding.
- **VS Code-style sticky Markdown headings:** pins the enclosing `#`–`####` heading hierarchy at the top of each pane (ignoring `#` inside fenced code blocks) with a drop shadow; click any sticky heading row to jump straight back to that section.
- **Synced Markdown Preview window:** opens automatically for `.md` files (toggle with `👁 Preview` or `Ctrl+Shift+V`, disable auto-open with `--no-preview`) as a second `Gtk.Window` inside the same process using `WebKit2GTK 4.1` and `markdown-it-py` — zero HTTP server, live DOM updates, bidirectional `data-line` lock scrolling, balanced table column widths, **`Ctrl+F` search bar** with match counter (`Enter` / `Shift+Enter` / `F3` / `Ctrl+G`, `Esc`), zoom (`Ctrl+`/`-`/`0` or `Ctrl+scroll`), link hover tooltips, and in-page `#anchor` scrolling.
- **Word colours:** every word that differs between Proposal and Working is pale yellow, every word that differs between Working and the git index pale green; a Middle word that differs from both is half yellow (top) and half green (bottom); the change the next shortcut takes (stepped to or just accepted) is brighter (and bold when it is ready to be staged); the frame under the held keys shows exactly what they would move. The Left (Proposal) pane highlights only 2-way Proposal ↔ Working diffs (never painting equal lines from a 3-way conflict), red instead of blue where the block differs in all three panes, as in Middle; and Markdown link wrappers (`[label](url)` vs `label`) fold into a single change. A transfer recomputes the colours at once; typing does so after 250 ms.
- **Stepping stays in its pane:** in Middle, `Shift+Alt+↓`/`↑` and `Alt+↓`/`↑` stop at both yellow and green changes; in Left only at yellow, in Right only at green. Neither stepping nor a transfer moves the keyboard focus to another pane. After `Shift+Alt+→` accepts a Proposal word the cursor stays on it: the arrow and frame point at the git index, the same keys again stage it, and `Shift+Alt+↓` goes on to the next word.
- **Block and word-by-word transfer:**

| Action                                        | Mouse                        | Keys                                                    |
| --------------------------------------------- | ---------------------------- | ------------------------------------------------------- |
| Accept proposal block (Left → Middle)         | `→` in left divider          | `Alt+→` (from Left or Middle)                           |
| Prefer your block (Middle → Left)             | `←` in left divider          | `Alt+←` (from Left or Middle)                           |
| Stage block into git index (Middle → Right)   | `→` in right divider         | `Ctrl+Alt+→` (or `Alt+→` when Left == Middle)           |
| Insert block above / below                    | `Ctrl` + click divider arrow | —                                                       |
| Step to next / previous changed block         | `↑` / `↓` in header          | `Alt+↓` / `Alt+↑`                                       |
| Step to next / previous changed word          | —                            | `Shift+Alt+↓` / `Shift+Alt+↑`                           |
| Copy changed word (or highlighted fragment)   | —                            | `Shift+Alt+→` / `Shift+Alt+←`                           |
| Stage word/fragment (Middle → Right)          | —                            | `Ctrl+Shift+Alt+→` (or `Shift+Alt+→` when no Left diff) |
| Restore staged word/fragment (Right → Middle) | —                            | `Ctrl+Shift+Alt+←` (from Middle or Right)               |
| Stage all agreed lines                        | `✓ Stage` in header          | `Ctrl+Shift+G`                                          |
| Ask the agent to commit the file              | `⎇ Commit` in header         | —                                                       |
| Toggle Markdown Preview window                | `👁 Preview` in header       | `Ctrl+Shift+V`                                          |
| Search / zoom inside Markdown Preview         | `Ctrl+scroll` (zoom)         | `Ctrl+F` (`Enter`/`Shift+Enter`/`F3`), `Ctrl+`/`-`/`0`  |
| Jump to owning agent session                  | `↗ <label>` in header        | `Ctrl+Shift+A`                                          |

With text selected, `Alt+→`, `Alt+←` and `Ctrl+Alt+→` copy the selected lines (always whole lines) as one block instead of the block at the cursor. Inside a changed block, lines pair up by their position in it; a selection that reaches the end of a block takes the rest of the other side.

While `Alt` (blocks) or `Shift+Alt` (words) is held, a frame replaces the cursor around what the arrow keys would move, at both ends; releasing brings the cursor back. With `Ctrl+Alt`, with `Ctrl+Shift+Alt` in the git pane (restore only), and with the mouse over a gutter arrow, only one direction is possible: the source frame is solid and the sink dashed. A cursor alone frames nothing. Meanwhile the divider shows only the arrow of that transfer: enlarged, in the frame's colour and growing towards the sink (two arrows, one each way, where the keys work both ways); the other arrows are hidden until the keys or the mouse let go. Frames and arrows are yellow between Proposal and Working (accept or reject) and green between Working and the git index (stage or restore).

- **Table-padding preservation & clean wrapping:** copying a word or selection inside a space-padded Markdown table cell rebalances trailing spaces before `|` atomically in the same Undo step, avoiding phantom whitespace conflicts. Excess table-alignment spaces before `|` are also visually collapsed (`size=1` Pango tag, `invisible=False`) so long padded table rows wrap naturally without orphan words while every space byte stays intact on disk, in diffs, and in git.
- **Unsaved Working-pane crash recovery:** unsaved Working edits are persisted atomically to a private mode-`0600` recovery file under `~/.local/state/duo-diff-edit-recovery/` (flushed on `SIGTERM`/`SIGINT`; it survives a reboot), restored into an unsaved buffer on reopen when strictly newer than disk, and removed automatically on manual `Ctrl+S`. If the file changed on disk in the meantime, the copy is not restored but kept there as `<name>.superseded`.
- **Commit by the agent:** `⎇ Commit` saves the file and asks the agent to commit it; the agent reads the diff and writes the message. With blocks staged, only those are committed, otherwise the whole file; the Right pane shows exactly what goes in, and neither text written after the click nor other files' staged changes join it. The button itself shows the request, then the new commit's hash, or `⚠ Commit: no agent` after 90 s (message and details in its tooltip). The button never pushes and is hidden outside git.
- **Agent session jump:** an agent passes its session reference with `--session <json>`; Duo Diff Edit validates it and writes `<dir>/duo-diff-edit-sessions/<file>.json` itself, so `↗ <label>` (`Ctrl+Shift+A`) raises the originating window (KDE Plasma 6 KWin via `qdbus6`, safe deep-link URIs, or X11 `wmctrl`).
- **Claude Code plugin (`plugin/`):** teaches any shell-capable agent the protocol ([SKILL.md](plugin/skills/duo-diff-edit/SKILL.md)) and provides a band of **🖋️🖋️** buttons above the prompt: a click starts the configured skill for a file from the last answer, and that skill's agent opens it in Duo Diff Edit.

## Install (Linux)

### 1. System dependencies (Debian / Ubuntu)

```bash
sudo apt install meld gir1.2-webkit2-4.1 python3-markdown-it
```

### 2. Desktop entry and taskbar icon (once)

```bash
python3 meld/duo_meld.py --install-desktop
```

### 3. Run Duo Diff Edit

```bash
/usr/bin/python3 meld/duo_meld.py                      # an empty window
/usr/bin/python3 meld/duo_meld.py /path/to/file.md     # open a file (a second launch opens it in the running window)
/usr/bin/python3 meld/duo_meld.py --session '<json>' --proposal "$P" "$F"   # how an agent opens a diff
```

Use the system Python: a project's virtual environment may lack the GTK bindings (`gi`). Flags: `--session <json>` (the agent's session reference), `--proposal <path>` (inside the project's git-ignored `.private/`), `--writable-proposal`, `--two-pane`, `--no-preview`, `--install-desktop`. With `--session` or `--proposal`, give exactly one file. A refused argument exits with status 2.

### 4. VS Code right-click menu (optional)

`vscode/` is a tiny local extension (no dependencies, no build, no mailbox): one command, **Open in Duo Diff Edit**, in the Explorer, editor and editor-tab context menus and in the Command Palette. It starts `/usr/bin/python3 meld/duo_meld.py <file>`; a running window takes the file over. Duo Diff Edit reads the file on disk, so save first. Install by symlink, then run **Developer: Reload Window**:

```bash
ln -s "$PWD/vscode" ~/.vscode/extensions/stutek.duo-diff-edit-open-0.1.0
```

### 5. Plugin for Claude Code (optional)

```bash
claude plugin marketplace add stutek/duo-diff-edit
claude plugin install duo-diff-edit@duo-diff-edit
```

## Protocol

Requests arrive only on the command line (a second launch hands them to the running window over D-Bus); there is no mailbox and no freeze. Duo Diff Edit's own files live under `<dir>`, where `<dir>` is `$XDG_RUNTIME_DIR` (RAM, mode `0700`) or `~/.cache` (recovery copies alone are on disk, under `~/.local/state`); agents only read them:

- **Command line:** `duo_meld.py --session <json> --proposal <path> <absolute path>`.
- **Proposals (`<project>/.private/duo-diff-edit/<path from project root>`, or the `--proposal` path):** the only file an agent writes; private (mode `0600`) inside the project's git-ignored `.private/`, so it is never committed. Duo Diff Edit refuses a path outside `.private/`, through a symbolic link, or not ignored by git. Agents write atomically (`cp` + `mv`) at any time; the Left pane reloads silently without moving the Middle pane's cursor or scroll position.
- **Events (`<dir>/duo-diff-edit-events/saves`):** appends `<ISO time> <EVENT> <your file>` for `SAVE manual right|left`, `ACCEPT <first>-<last>`, `PREFER <first>-<last>`, `RESTORE <first>-<last>` (staged text copied back into Working), `STAGE <first>-<last>`, and `COMMIT <blob>` (the user asks for a commit of that git blob, the file's entry in the index; the save it includes gets no `SAVE` line). There is no reply message: the window sees the commit in `HEAD`.
- **Sessions (`<dir>/duo-diff-edit-sessions/<absolute path>.json`):** written by Duo Diff Edit from `--session`: JSON metadata (`label`, `app`, `window_title`, `resource_class`, `pid`, `url`) powering the `↗ <label>` header button.

Security boundaries and refused inputs: [SECURITY.md](SECURITY.md).

## Platforms

| Platform                      | Status                                                                                                                         |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Linux, KDE Plasma 6 (Wayland) | Used daily; passes full Xvfb end-to-end suite (150+ checks) including WebKit2 Preview, sticky headings, and KWin session jump. |
| Linux, other desktops         | Works with system Meld 3.22+ (GTK3); X11 session jump falls back to `wmctrl`.                                                  |

## Test from source

```bash
python3 scripts/check.py         # version, syntax, Meld unit tests, Claude Code plugin validate + test
python3 scripts/check.py --e2e   # also runs scripts/e2e-meld.py on Xvfb (Linux)
python3 scripts/ci-local.py      # runs the Linux CI jobs in Docker matching GitHub's ubuntu-latest runner
```

## License

- Protocol, skill, and Claude Code plugin (`plugin/`): [MIT](LICENSE).
- Meld frontend (`meld/`): **GPL-2.0-or-later** (links against GNU GPL-2.0+ Meld).
