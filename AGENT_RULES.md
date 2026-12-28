---
type: guidelines
title: Duo Diff Edit agent rules
description: Rules for AI agents working on this repository: layout, checks before a commit, versioning, publishing.
tags: [agent-rules, workflow]
---

# Agent rules

Binding on every AI agent working on this repository. `CLAUDE.md`, `AGENTS.md` and `GEMINI.md` only point here.

* **Layout:** `meld/` the 3-pane Meld frontend (`duo_meld.py`, `protocol.py`, `preview.py`, icon and `.desktop` template); `plugin/` the Claude Code plugin (mod `hooks/register.tsx`, skill `skills/duo-diff-edit/SKILL.md`); `.claude-plugin/marketplace.json` makes the repository a plugin marketplace; `test/meld.test.py` unit tests; `scripts/` checks (`check.py`, `e2e-meld.py`, `ci-local.py`); `.github/workflows/` CI and release.
* **Thin wrapper, no fork:** `meld/` wraps the system-installed Meld (GTK3 + GtkSourceView 4) via composition controllers (`DuoWindowController`, `DuoDiffController`) and standard library Python (plus optional `WebKit2` 4.1 + `markdown-it-py` for Preview). Do not fork Meld's source tree; keep the protocol and skill plain shell and git.
* **Checks before a commit:** `/usr/bin/python3 scripts/check.py` (the system Python: a `python3` from another project's `.venv` lacks `markdown_it` and `gi`, and the preview tests then fail falsely) (`CLAUDE=<path>` when `claude` is not on PATH); any change in UI or diff behaviour also `--e2e` (`scripts/e2e-meld.py` on a virtual display via `xvfb-run`). New behaviour gets a unit test in `test/meld.test.py` and/or an E2E check in `scripts/e2e-meld.py`; key- and pane-dependent behaviour is checked for every key mode in every pane it acts from, both before the key press and right after it (what the screen offers next). A change in what is drawn is also looked at on a screenshot from the virtual display, with wrapped text and with a span that ends at the start of the next line. Before a push, `.githooks/pre-push` can run `scripts/ci-local.py` in Docker.
* **Security:** [SECURITY.md](SECURITY.md) is the threat model; any change touching the command line, proposals, events, recovery copies, git calls, or agent session jump keeps all invariants intact (no shell execution from session data, private `0700`/`0600` paths, no symlink traversal, proposal paths only inside the project's git-ignored `.private/`, allowlisted deep-link schemes).
* **Running window safety:** never kill, terminate, or restart a running `duo_meld.py` window without the owner's explicit confirmation (unsaved edits live in the middle Working buffer).
* **Versioning:** tracked in `plugin/.claude-plugin/plugin.json`. A release is a pushed git tag `v<version>` matching `plugin.json`; GitHub Actions publishes the source tarball and `.sha256`.
* **Publishing:** the repository is public; the owner approves every push and release.
* **Language:** English in code, comments, commit messages, and documents.
