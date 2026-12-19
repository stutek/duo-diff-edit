---
type: policy
title: Security
description: What Duo Diff Edit trusts, what it refuses, and how to report a vulnerability privately.
tags: [security, threat-model]
---

# Security

## Report a vulnerability

Report it privately on GitHub: **Security → Report a vulnerability** in [stutek/duo-diff-edit](https://github.com/stutek/duo-diff-edit/security). Please do not open a public issue for it.

## What is trusted

Duo Diff Edit acts on request files in a mailbox directory, so **whoever can write to the mailbox can open files in the diff window**. All IPC directories are therefore private to the user:

- **Location:** `$XDG_RUNTIME_DIR/duo-diff-edit` (Linux: RAM, owned by the user, mode `0700`), otherwise `~/.cache/duo-diff-edit`. Never a shared temp directory such as `/tmp`, where another user could plant requests or symbolic links.
- **Directory checks:** refuses a directory that is a symbolic link or owned by another user, and tightens permissions to mode `0700`.
- **Requests:** only regular files up to 64 KiB ending in a newline are read (no symlinks, FIFOs, or devices). Only `pair <absolute path>`, `git <absolute path>`, `saved <absolute path>`, and `session [<absolute path>] <json>` lines are accepted (session JSON passes the same 16 KiB cap, field allowlist, and URL scheme allowlist as `duo-diff-edit-sessions/`); paths with control characters are refused; requests older than 60 s are dropped.
- **Proposals:** private copies in `$XDG_RUNTIME_DIR/duo-diff-edit-proposals` (mode `0600`), written atomically. Path traversal outside the proposals root is refused. Agents can never modify the working file directly — changes reach disk only when the user accepts/copies them and saves.
- **Events:** `saves` in `$XDG_RUNTIME_DIR/duo-diff-edit-events` (mode `0600`, truncated past 1 MiB) is append-only from Duo Diff Edit and holds only timestamps, event names, line spans, and file paths (no content).
- **Recovery copies (`duo-diff-edit-recovery/`):** unsaved Working-pane text is backed up privately (mode `0700` dir, mode `0600` atomic files, symlinks refused) while modified and flushed on `SIGTERM`/`SIGINT`; deleted on manual save (`Ctrl+S`) and only restored into an unsaved buffer when strictly newer than the file on disk.
- **Git calls:** invoked via `subprocess.run` with explicit argv lists (never through a shell), `core.fsmonitor=false`, and a 5 s timeout. Staging writes only to the git index (`git hash-object -w --stdin`, `git update-index --cacheinfo`), never modifying the working tree.
- **Agent session jump (`duo-diff-edit-sessions/`):** session JSON files are capped at 16 KiB and read from a private `0700` directory (no symlinks). Deep-link URLs are restricted to an explicit scheme allowlist (`vscode://`, `claude://`, `antigravity://`, `cursor://`, `https://`, `http://`) with control characters rejected. Window raising passes strictly JSON-escaped literals to KWin (`qdbus6`) or argv lists to `wmctrl` — no shell commands from session files are ever executed.
- **Markdown Preview (`meld/preview.py`):** runs in-process via WebKit2GTK with no HTTP server and no open localhost ports. Clicking external `http://` or `https://` links opens the system browser rather than navigating the preview webview.

Processes of the same user are trusted, as they are for any local editor.

## The plugin for Claude Code

The **🖋️🖋️** band only writes `pair <absolute path>` request files for existing files named in the agent's last answer, refusing paths with control characters. It notifies the user if no Duo Diff Edit window claims the request within 3 s.

## Releases

Releases are built by GitHub Actions from the tag ([release.yml](.github/workflows/release.yml)) after all checks and Xvfb E2E tests pass, using a read-only token; a separate job publishes the release archive and `.sha256` checksum. Third-party actions are pinned by commit and the Claude Code CLI by version.
