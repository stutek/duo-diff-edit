---
name: duo-diff-edit
description: Edit a file together with the user in Duo Diff Edit (a 3-pane Meld diff with your proposal on the left, their working file in the middle, git staged index on the right). Open the diff on Duo Diff Edit's command line with your session reference and proposal path, write your proposal into the project's private folder, and review each time the user saves. Use when the user asks to write, review or polish a file together, for "turbo mode" or "duo diff edit", or to configure what a 🖋️🖋️ click starts (skill, model, effort).
license: MIT (SKILL.md); GPL-2.0-or-later (the Meld app in meld/)
compatibility: Linux desktop with Meld 3.22+ (GTK3), the system Python 3, git and bash; experimental on Windows with MSYS2's Meld and Git Bash. The Markdown preview (Linux only) also needs WebKit2GTK 4.1 and markdown-it-py.
---

# Duo Diff Edit

The user and you edit the same file in **Duo Diff Edit** (`meld/duo_meld.py`, a 3-pane Meld frontend). The diff shows **your proposal on the left**, **the user's working file in the middle**, and **the git staged index on the right** (2-pane outside git); the middle is editable, the left is read-only by default (`--writable-proposal` unlocks it; the arrows and copy shortcuts still write it). You never write the user's file: you write only the proposal, and the left side reloads silently without moving the user's cursor or scroll position. The user takes a block of yours with the gutter arrow `→` (`Alt+→`), puts their own text into your proposal with `←` (`Alt+←`), and stages blocks to the git index with `→` on the right divider; `Alt+↑`/`Alt+↓` step by block and `Shift+Alt+arrows` step and copy word by word.

Requires a **Linux desktop** with Meld 3.22+ (Debian / Ubuntu: `sudo apt install meld gir1.2-webkit2-4.1 python3-markdown-it`; ask the user before you install anything), or, experimentally and without the Markdown preview, **Windows** with [MSYS2](https://www.msys2.org) (in its UCRT64 shell: `pacman -S mingw-w64-ucrt-x86_64-meld3 mingw-w64-ucrt-x86_64-python-markdown-it-py`). Run the shell commands below in bash.

The app, `meld/duo_meld.py`, lies next to this file in the stand-alone skill. If this skill's folder has no `meld/` (the Claude Code plugin), use the user's clone of https://github.com/stutek/duo-diff-edit instead; if you do not know where it is, ask the user.

```bash
APP="<this skill's folder>/meld/duo_meld.py"   # or <the user's clone>/meld/duo_meld.py
PY=/usr/bin/python3                    # the system Python
umask 077                              # copies of the user's text stay private
F="$(pwd)/notes.md"                    # the user's file, absolute
R="$(git -C "$(dirname "$F")" rev-parse --show-toplevel 2>/dev/null || dirname "$F")"   # the project root
P="$R/.private/duo-diff-edit/${F#"$R"/}"   # your proposal, inside the project's git-ignored .private/
E="${XDG_RUNTIME_DIR:-$HOME/.cache}/duo-diff-edit-events/saves"   # events Duo Diff Edit appends (read only)
case "$(uname -s)" in MINGW*|MSYS*)     # Windows (Git Bash): C:/… paths, as the app and its events write them
  PY=/c/msys64/ucrt64/bin/python.exe   # MSYS2's Python; its folder if MSYS2 was installed elsewhere
  F="$(cygpath -am "$F")"; R="$(git -C "$(dirname "$F")" rev-parse --show-toplevel 2>/dev/null || dirname "$F")"; R="$(cygpath -am "$R")"
  P="$R/.private/duo-diff-edit/${F#"$R"/}"
  E="$(cygpath -u "$USERPROFILE")/.cache/duo-diff-edit-events/saves"
  export MSYS2_ARG_CONV_EXCL='{' ;;    # hand the session JSON over unchanged
esac
```

You write only `$P`. Never write the user's file, and never write Duo Diff Edit's own directories (`duo-diff-edit-sessions/`, the events file): Duo Diff Edit manages them. `$P` must lie inside `$R/.private/`, which git must ignore (add `.private/` to `.gitignore` if it is missing); Duo Diff Edit refuses any other path, a path through a symbolic link, or a path git does not ignore. Never use a shared temp directory (`/tmp`): another user could read the copies or plant a link where you write.

1. **Open the diff** with your session reference and your proposal path on Duo Diff Edit's command line. Use the Python in `$PY`: a project's `.venv` may lack the GTK bindings (`gi`). If a Duo Diff Edit window is already running, the command hands its arguments to that window and returns; otherwise it starts the window, so run it in the background:
   ```bash
   S='{"app":"claude-code","label":"Claude ('"$(basename "$(pwd)")"')","window_title":"'"$(basename "$(pwd)")"'","resource_class":"code","session_id":"'"${CLAUDE_SESSION_ID:-}"'"}'
   "$PY" "$APP" --session "$S" --proposal "$P" "$F" &
   ```
   Duo Diff Edit validates the session JSON and writes the reference itself; the header button (`↗ <label>`, `Ctrl+Shift+A`) then jumps back to your window. Put only metadata and allowlisted deep links in it (`vscode://`, `claude://`, `antigravity://`, `cursor://`, `https://`), never a shell command. The example is for Claude Code in VS Code; in another agent put its own name in `"app"` and `"label"` and leave out `"session_id"` if it has none. Set `"app"` and `"resource_class"` to your host (`"code"` for VS Code, `"claude"` with `"window_title":"Claude"` for Claude Desktop, `"konsole"` / `"alacritty"` for a terminal, `"antigravity"` for Antigravity, plus `"url"` when a deep link exists). A refused argument exits with status 2 and an error on stderr.
   A proposal that does not exist yet starts as a copy of the file, so nothing differs: open the diff before you write your first proposal. A proposal left from an earlier session (`$P` exists before you open) shows old changes as if new: delete it first (`rm -f "$P"`), unless another session may still be using it (`$P` changed in the last 30 minutes, or `$E` has a recent `ACCEPT` or `PREFER` for the file): then leave it and ask the user. A diff that is already open stays in its tab with cursor and scroll untouched; a different `--proposal` switches that tab to the new proposal. A **🖋️🖋️** click starts your skill with the file's path; you then open the diff as above.
2. **Propose.** Write the whole proposal anew each round: the user's latest file plus your proposals they have not taken yet. Where the user has since edited lines that hold one of your untaken blocks (a table row, a paragraph), start that block from their new text and apply only your own change again: carrying your old block over whole would undo their edit once they take it. Start each round from `cp "$F"`, never from the old proposal: taking a block can rebalance table padding on the right, and an old block then shows as changed with only spaces differing. Before writing, check that every differing block holds a word change (`diff -w "$P.new" "$F"` lists only your proposals). That check cannot see the user's edit inside a line you carry over, so keep the user's file as each round's base (`cp "$F" "$P.base"`) and, before carrying a block, compare its lines in `$P.base` and `$F`: a line that changed is rebuilt from `$F`. Keep the file's line breaks (one paragraph per line stays one line), so the diff marks only what you changed; write to a copy and move it into place, so the side never shows a half-written file; move it only after every edit of the copy succeeded, never in a call that runs alongside them. The move itself checks this: it first greps the copy for a phrase from each edit's new text and refuses otherwise, so a failed edit can never go live unnoticed:
   ```bash
   mkdir -p "$(dirname "$P")" && cp "$F" "$P.new"   # … edit "$P.new" …
   grep -qF '<phrase from edit 1>' "$P.new" && grep -qF '<phrase from edit 2>' "$P.new" || exit 1
   mv "$P.new" "$P" && cksum < "$P" | cut -d' ' -f1   # the sum of your own write: its SAVE line is not the user's
   ```
   **A generated file** (built by a tool from a source, such as a report from an intro and data): port the user's edits into the source, then point the build's output at `$P.new`, never at `$F`. Writing `$F` under the open editor raises »changed on disk«, and the user's next save puts the stale buffer back. The Markdown preview renders the working pane, so it needs no build; exports (HTML, PDF) wait until the document is ready to send.
   There is no freeze: write `$P` whenever a round is ready, and the left side reloads. If the user saved while you built the round, rebuild it: `cmp -s "$P.base" "$F" && mv "$P.new" "$P"`.
   With the left read-only there is no work on it to wait for. Where the user turned that off, do not write while they work on the left: wait until their last `SAVE left` is at least 5 s old. A failed edit ("modified since read") is the right brake: read again and merge.
3. **The user** takes blocks (`→`), puts their text into your proposal (`←`), stages blocks into git (`→` on the right divider), edits the middle working pane, and saves (`Ctrl+S`).
4. **Commit** only when the user asks, and only the user's file; your proposal is never committed. At the end delete it (`rm -f "$P"`) and stop the watcher.

## Review on save

Wake on the user's own Ctrl+S (⌘S), never on a disk watcher or a typing pause. Duo Diff Edit appends to `$E`: `<ISO time> SAVE manual left|right <the user's file>` after a Ctrl+S, `<ISO time> PREFER <first>-<last> <file>` when the user puts their own text into your proposal (**Prefer mine**, a rejection), `<ISO time> RESTORE <first>-<last> <file>` when they copy their staged text from the git index back into Working (a rejection of the change in between), and `<ISO time> ACCEPT <first>-<last> <file>` when they take your block (**Accept suggestion**). Only `SAVE manual`, `PREFER` and `RESTORE` lines wake you; `ACCEPT` and pauses never start a round or a new proposal, so the left side does not move while the user works. Wait with a command that exits at its first event line, and re-arm it after each round (in Claude Code a background command notifies only when it exits; or use the Monitor tool, where each stdout line is an event and `-m1` is not needed):

```bash
exec 3< <(exec tail -n0 -F "$E" 2>/dev/null); T=$!
while IFS= read -r l <&3; do case "$l" in *" SAVE manual left $F"|*" SAVE manual right $F"|*" PREFER "*" $F"|*" RESTORE "*" $F") echo "$l"; break;; esac; done
kill "$T"   # stop tail: a tail left alive keeps the background command open, so it never notifies
```

- `SAVE manual right`: the user's file changed (blocks taken, their own text). Read the lines `ACCEPT`, `PREFER` and `RESTORE` since your last round from the file, judge the change against the project's own criteria, then propose the next round (step 2). `SAVE manual left`: the user kept work on your proposal: keep it, and build the next round on it.
- `PREFER`: rethink that block: propose something better, or say plainly why yours is, and otherwise let theirs stand.
- `RESTORE`: the user went back to their staged text on those lines, rejecting what changed there since (often a block they took from you): do not propose it again unchanged.
- **Learn:** compare what the user took, rewrote or left with your last proposal for the same place. When they rewrite the same kind of proposal a second time, record it as a rule or preference in the project's rules file and say so in your answer.

## Configure: what a 🖋️🖋️ click starts (skill, model, effort)

Only for the Claude Code plugin, which adds the 🖋️🖋️ buttons; the stand-alone skill and other agents have none, so skip this section there.

A 🖋️🖋️ click starts a skill with the file's path as its argument, as if the user typed `/<skill> <path>`; that skill's agent opens the diff (step 1). Without a skill set, the click only shows a notice. Each setting lives in the one place Claude Code reads it; set them when the user asks, and say what you changed.

| Setting       | Where it lives                                                                    | Values                                                                    |
|---------------|-----------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| Skill         | the user's `~/.claude/settings.json`, `pluginConfigs.<plugin id>.options.skill`   | a skill name as typed after the slash; empty (the default): a notice only |
| Model, effort | the frontmatter of that skill's `SKILL.md`: `model:` and `effort:`                | `model`: as for `/model` (`sonnet`, `opus`, `haiku`, a model ID, `inherit`); `effort`: `low`, `medium`, `high`, `xhigh`, `max` |

- **Plugin id:** `duo-diff-edit@duo-diff-edit` when installed from the marketplace; `duo-diff-edit` (or `duo-diff-edit@inline`) when loaded with `--plugin-dir` or `CLAUDE_CODE_PLUGIN_DIRS`. Only the user's settings count: Claude Code ignores `pluginConfigs` in a project's `.claude/settings.json`, so a cloned repository cannot set it. The user can also set it in `/config` (row *Skill a 🖋️🖋️ click starts*).
- **Edit the settings file** by merging into it, never by overwriting it: read it, change only `pluginConfigs`, write it back as valid JSON. The new value applies from the next session or `/reload-plugins`.
  ```json
  { "pluginConfigs": { "duo-diff-edit@duo-diff-edit": { "options": { "skill": "turbo" } } } }
  ```
- **Model and effort** apply for the turn the click starts (Claude Code's `model` and `effort` frontmatter); later rounds, each started by the user's save, run on the session's model and effort. With `context: fork` the whole skill runs in a subagent on that model and effort instead, which suits a single review, not a back-and-forth.
- **Build a skill** for the click (the user's own, so its model and effort are theirs to choose): a folder in `~/.claude/skills/` (all projects) or the project's `.claude/skills/`, holding `SKILL.md`:
  ```markdown
  ---
  name: turbo
  description: Duo Diff Edit on a fast model, started by a 🖋️🖋️ click with the file's path.
  model: sonnet
  effort: low
  disable-model-invocation: true
  ---

  Edit $ARGUMENTS together with the user, following the duo-diff-edit:duo-diff-edit skill.
  ```
  Then set `skill` to `turbo`. A skill name is letters, digits, `.`, `_`, `-`, with one optional `plugin:` prefix; anything else, or a path with quotes, makes the click start nothing and say why.
