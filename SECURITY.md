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

Duo Diff Edit takes requests **only on its command line** (`duo_meld.py [--session <json>] [--proposal <path>] <file>`; a second launch hands its arguments to the running window over the session D-Bus of `Gio.Application`). There is no mailbox directory, and the proposal is never frozen or locked: the agent may rewrite it at any time and the Left pane reloads silently.

- **Command line:** exactly one existing regular file when `--session` or `--proposal` is given; arguments with control characters are refused. A refused launch exits with status 2 and changes nothing.
- **Proposals:** `--proposal` must resolve inside `<project root>/.private/` (the git root of the file, else its folder), not `.private` itself and not the user's file; no component of the path may be a symbolic link, the target must be a regular file if it exists, and git must ignore it (`git check-ignore`). Without `--proposal` the proposal is `<project root>/.private/duo-diff-edit/<file relative to the root>`. Duo Diff Edit creates missing directories with mode `0700` and the file with mode `0600`, atomically. Agents never modify the working file directly: changes reach disk only when the user accepts them and saves.
- **Session reference:** the `--session` JSON passes a 16 KiB cap, a field allowlist, and the URL scheme allowlist below; Duo Diff Edit writes `duo-diff-edit-sessions/<file>.json` itself, so agents need no write access there.
- **Events:** `saves` in `$XDG_RUNTIME_DIR/duo-diff-edit-events` (mode `0600`, truncated past 1 MiB) is append-only from Duo Diff Edit and holds only timestamps, event names, line spans, and file paths (no content).
- **Recovery copies (`duo-diff-edit-recovery/`):** unsaved Working-pane text is backed up privately (mode `0700` dir, mode `0600` atomic files, symlinks refused) while modified and flushed on `SIGTERM`/`SIGINT`; deleted on manual save (`Ctrl+S`) and only restored into an unsaved buffer when strictly newer than the file on disk.
- **Git calls:** invoked via `subprocess.run` with explicit argv lists (never through a shell), `core.fsmonitor=false`, and a 5 s timeout. Staging writes only to the git index (`git hash-object -w --stdin`, `git update-index --cacheinfo`), never modifying the working tree.
- **Agent session jump (`duo-diff-edit-sessions/`):** session JSON files are capped at 16 KiB and read from a private `0700` directory (no symlinks). Deep-link URLs are restricted to an explicit scheme allowlist (`vscode://`, `claude://`, `antigravity://`, `cursor://`, `https://`, `http://`) with control characters rejected. Window raising passes strictly JSON-escaped literals to KWin (`qdbus6`) or argv lists to `wmctrl` — no shell commands from session files are ever executed.
- **Markdown Preview (`meld/preview.py`):** runs in-process via WebKit2GTK with no HTTP server and no open localhost ports. Clicking external `http://` or `https://` links opens the system browser rather than navigating the preview webview.

- **Windows:** there are no file modes. Events, sessions, recovery copies and the git copy live in `%USERPROFILE%\.cache`, which other users cannot read by the profile's default access list; Duo Diff Edit refuses a directory outside the profile, and refuses directory junctions like symbolic links. A proposal inherits the access rights of the project folder it lies in, the same as the user's own file. The agent's window is raised through the Windows API, never a shell.

Processes of the same user are trusted, as they are for any local editor.

## The plugin for Claude Code

The **🖋️🖋️** band writes no file. A click only starts the skill set in `/config` as `/<skill> <absolute path>`, for existing files named in the agent's last answer: paths with control characters get no button, a path with quotes or backticks starts nothing (a path with spaces is passed in double quotes), and a skill option that is not a skill name starts nothing. Without a valid skill a click shows a notice.

## Releases

Releases are built by GitHub Actions from the tag ([release.yml](.github/workflows/release.yml)) after all checks and Xvfb E2E tests pass, using a read-only token; a separate job publishes the release archive and `.sha256` checksum. Third-party actions are pinned by commit and the Claude Code CLI by version.
