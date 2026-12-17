---
type: documentation
title: Duo Diff Edit (Meld frontend)
description: Architecture and CLI reference for the 3-pane Meld frontend of Duo Diff Edit.
tags: [meld, duo-diff-edit, gtk, 3-pane]
---

# Duo Diff Edit — Meld Frontend

A thin Python wrapper over the system-installed **Meld** (`3.22+`, GTK3 + GtkSourceView 4) implementing the full Duo Diff Edit protocol without forking Meld's source tree. See the root [README.md](../README.md) for user guide, protocol, and install instructions.

## Modules

- `duo_meld.py`: `DuoApp`, `DuoWindowController`, `DuoDiffController` (3-pane layout, silent reload, BUSY freeze, word-by-word copy with table-padding rebalance, `DiffGrid` draw fix, narrow `4 px` / `13 px` dividers, `1 px` line-number padding, overlay scrollbars, agent session jump, desktop installer).
- `preview.py`: in-process `WebKit2GTK 4.1` Markdown preview window with `markdown-it-py` `data-line` bidirectional scroll sync (auto-opens for `.md` files unless `--no-preview`).
- `protocol.py`: pure-Python mailbox/proposal/events/BUSY/session I/O, git index staging, word diff, and Markdown table-padding adjustment.

## CLI

```bash
python3 meld/duo_meld.py --install-desktop
python3 meld/duo_meld.py [OPTIONS] [FILES...]
```

Options: `--writable-proposal`, `--two-pane`, `--no-mailbox`, `--no-preview`, `--install-desktop`.

## License

`meld/` links against GNU GPL-2.0+ Meld and is licensed under **GPL-2.0-or-later**.
