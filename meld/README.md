---
type: documentation
title: Duo Diff Edit (Meld frontend)
description: Architecture and CLI reference for the 3-pane Meld frontend of Duo Diff Edit.
tags: [meld, duo-diff-edit, gtk, 3-pane]
---

# Duo Diff Edit — Meld Frontend

A thin Python wrapper over the system-installed **Meld** (`3.22+`, GTK3 + GtkSourceView 4) implementing the full Duo Diff Edit protocol without forking Meld's source tree. See the root [README.md](../README.md) for user guide, protocol, and install instructions.

## Modules

- `duo_meld.py`: `DuoApp`, `DuoWindowController`, `DuoDiffController` (3-pane layout, 2-way Proposal coloring, silent reload, command-line requests (`--session`, `--proposal`), VS Code-style clickable sticky Markdown headings, permanent yellow/green/half-split word colors, source/sink frames on held Alt and on gutter-arrow hover with the matching arrow enlarged and animated, word-by-word copy/staging/restore with table-padding rebalance and visual pad collapse, unsaved Working-pane crash recovery, `DiffGrid` draw fix, narrow `4 px` / `13 px` dividers, `1 px` line-number padding, overlay scrollbars, commit request to the agent (`⎇ Commit`), agent session jump, desktop installer).
- `preview.py`: in-process `WebKit2GTK 4.1` Markdown preview window with `markdown-it-py` `data-line` bidirectional scroll sync, sqrt-weighted balanced table columns, `Ctrl+F` search bar with match count, zoom (`Ctrl+`/`-`/`0`, `Ctrl+scroll`), link tooltips, and Wayland-aware external links (auto-opens for `.md` files unless `--no-preview`).
- `protocol.py`: pure-Python proposal-path validation (`.private/`, no symlinks, git-ignored), events/recovery/session I/O, git index staging, word diff (with Markdown link wrapper folding), Markdown heading hierarchy parser for sticky headers, and table-padding adjustment.

## CLI

```bash
python3 meld/duo_meld.py --install-desktop
python3 meld/duo_meld.py [OPTIONS] [FILES...]
```

Options: `--session <json>`, `--proposal <path>` (inside the project's git-ignored `.private/`; with either, exactly one file), `--writable-proposal`, `--two-pane`, `--no-preview`, `--install-desktop`. A second launch hands its arguments to the running window; a refused argument exits with status 2.

## License

`meld/` links against GNU GPL-2.0+ Meld and is licensed under **GPL-2.0-or-later**.
