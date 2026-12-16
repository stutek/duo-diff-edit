---
type: documentation
title: Duo Diff Edit (Meld frontend)
description: 3-pane Meld frontend for Duo Diff Edit with separate taskbar icon, Markdown syntax highlighting, silent proposal reload, git staging, and agent session jump.
tags: [meld, duo-diff-edit, gtk, 3-pane]
---

# Duo Diff Edit — Meld Frontend

A thin Python wrapper over the system-installed **Meld** (`3.22+`, GTK3 + GtkSourceView 4) implementing the full Duo Diff Edit protocol without forking Meld's source tree.

## 3-Pane Layout

| Pane                | Content                                        | Actions                                                                |
| ------------------- | ---------------------------------------------- | ---------------------------------------------------------------------- |
| **Left** (`0`)      | Agent proposal (`$D/duo-diff-edit-proposals`)  | Read-only typing by default; silently reloads on agent writes; `→` accepts, `←` prefers mine |
| **Middle** (`1`)    | Working file (yours on disk)                   | Editable; `Ctrl+S` saves & emits `SAVE manual right`                   |
| **Right** (`2`)     | Git staged index (`:path`, equals `HEAD` before staging) | Read-only typing; `→` stages block directly into git index without modifying disk; auto-refreshes on `git commit`/`add` |

Files outside a git repository open cleanly in 2-pane mode (`Proposal | Working`).

## Features

- **Separate taskbar icon:** runs with its own `application_id` (`io.github.stutek.DuoDiffEdit`) and custom SVG icon.
- **Markdown syntax highlighting, word wrap, line numbers, narrow dividers:** all 3 panes default to Markdown highlighting, `WORD_CHAR` wrapping, visible line numbers, overlay scrollbars, and compact dividers (`8 px` link map, `13 px` action gutters with `12 px` arrows).
- **Synced Markdown Preview window (`👁 Preview`, `Ctrl+Shift+V`):** opens a second `Gtk.Window` inside the same `DuoApp` process using `WebKit2GTK 4.1` (no HTTP server, no ports) with live DOM updates and bidirectional `data-line` lock scrolling (requires `gir1.2-webkit2-4.1` + `markdown-it-py`).
- **Word-by-word navigation & copy:** `Shift+Alt+↓` / `Shift+Alt+↑` step through changed words with mirror highlight on the other side; `Shift+Alt+→` / `Shift+Alt+←` copy a single changed word.
- **BUSY freeze:** freezes Left pane while the agent computes (`$D/duo-diff-edit-busy/<file>`), emits `BUSY-ACK`, and thaws automatically.
- **Jump to owning agent session:** header button `↗ <label>` (`Ctrl+Shift+A`) raises the window/session registered in `$D/duo-diff-edit-sessions/<file>.json` (KDE Plasma 6 KWin `qdbus6`, safe allowlisted deep-link URIs, or X11 `wmctrl`).

## Usage

Install the desktop entry and separate taskbar icon once:

```bash
python3 meld/duo_meld.py --install-desktop
```

Run watching the mailbox (or open a file directly):

```bash
python3 meld/duo_meld.py
python3 meld/duo_meld.py /path/to/file.md
```

Optional flags: `--writable-proposal`, `--two-pane`, `--no-mailbox`.

## Tests

```bash
python3 test/meld.test.py -v
python3 scripts/e2e-meld.py
```

## License

`meld/` links against GNU GPL-2.0+ Meld and is licensed under **GPL-2.0-or-later**.
