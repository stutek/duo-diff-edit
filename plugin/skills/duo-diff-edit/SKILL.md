---
name: duo-diff-edit
description: Edit a file together with the user in Duo Diff Edit (3-pane Meld diff: your proposal on the left, their working file in the middle, git staged index on the right). Open the diff with a request file, register your agent session, write your proposal into its own private file, and review each time the user saves. Use when the user asks to write, review or polish a file together, for "turbo mode" or "duo diff edit", or to configure what a 📖 click starts (skill, model, effort).
---

# Duo Diff Edit

The user and you edit the same file in **Duo Diff Edit** (`meld/duo_meld.py`, a 3-pane Meld frontend). The diff shows **your proposal on the left**, **the user's working file in the middle**, and **the git staged index on the right** (2-pane outside git); the middle is editable, the left is read-only by default (`--writable-proposal` unlocks it; the arrows and copy shortcuts still write it). You never write the user's file: you write only the proposal, and the left side reloads silently without moving the user's cursor or scroll position. The user takes a block of yours with the gutter arrow `→` (`Alt+→`), puts their own text into your proposal with `←` (`Alt+←`), and stages blocks to the git index with `→` on the right divider; `Alt+↑`/`Alt+↓` step by block and `Shift+Alt+arrows` step and copy word by word.

Requires Duo Diff Edit (`python3 meld/duo_meld.py`, https://github.com/stutek/duo-diff-edit). Run the shell commands below in bash.

The mailbox and the proposals live in the directories Duo Diff Edit watches:

```bash
D="${XDG_RUNTIME_DIR:-$HOME/.cache}"   # Linux: RAM (tmpfs), private to the user; elsewhere the home directory
umask 077                              # requests and copies of the user's text stay private
F="$(pwd)/notes.md"                    # the user's file, absolute (Git Bash: /c/Users/…)
P="$D/duo-diff-edit-proposals$F"       # your proposal for it: the file's absolute path under that directory
```

Never use a shared temp directory (`/tmp`) for either: another user could read the copies or plant a link where you write.

1. **Open the diff.** Write a file with any name into `$D/duo-diff-edit/`, one line per file, each ending in a newline: `pair <absolute path>`. The running Duo Diff Edit window claims the request and deletes it. A proposal that does not exist yet starts as a copy of the file, so nothing differs. Open the diff before you write your first proposal, so the user sees both sides equal and then your changes arrive; a proposal left from an earlier session (`$P` exists before you open) shows old changes as if new: delete it first (`rm -f "$P"`), unless another session may still be using it (`$P` changed in the last 30 minutes, or the events file has a recent `BUSY-ACK`, `ACCEPT` or `PREFER` for the file): then leave it and ask the user. If the request file is still there after 3 s, no Duo Diff Edit window took it: tell the user to start `python3 meld/duo_meld.py`. A diff that is already open stays in its existing tab with cursor and scroll untouched; a request older than 60 s is dropped. A **📖** click writes the same request.
   ```bash
   mkdir -p "$D/duo-diff-edit" && echo "pair $F" > "$D/duo-diff-edit/$(date +%s)-$$-$RANDOM"
   ```
   **Register your agent session (on start or when taking over turbo mode).** Add a `session <json>` line right after `pair $F` in the same mailbox request file (or standalone `session $F <json>`) so Duo Diff Edit itself validates and writes `$D/duo-diff-edit-sessions$F.json` — no separate write permission to `duo-diff-edit-sessions/` needed! You can also write `$D/duo-diff-edit-sessions$F.json` directly. Either way, the Meld header button (`↗ <label>`, `Ctrl+Shift+A`) jumps straight back to the owning window/session (never put shell commands in it; only safe metadata and optional allowlisted deep-link URIs: `vscode://`, `claude://`, `antigravity://`, `cursor://`, `https://`):
   ```bash
   mkdir -p "$D/duo-diff-edit" && cat > "$D/duo-diff-edit/$(date +%s)-$$-$RANDOM" <<EOF
   pair $F
   session {"app":"claude-code","label":"Claude ($(basename "$(pwd)"))","window_title":"$(basename "$(pwd)")","resource_class":"code","session_id":"${CLAUDE_SESSION_ID:-}"}
   EOF
   ```
   Set `"app"` and `"resource_class"` to match your host (`"code"` for VS Code, `"claude"` for Claude Desktop, `"konsole"` / `"alacritty"` for a Codex or CLI terminal, `"antigravity"` for Antigravity, plus `"url"` when a deep link exists).
2. **Propose.** Write the whole proposal anew each round: the user's latest file plus your proposals they have not taken yet. Where the user has since edited lines that hold one of your untaken blocks (a table row, a paragraph), start that block from their new text and apply only your own change again: carrying your old block over whole would undo their edit once they take it. Start each round from `cp "$F"`, never from the old proposal: taking a block can rebalance table padding on the right, and an old block then shows as changed with only spaces differing. Before writing, check that every differing block holds a word change (`diff -w "$P.new" "$F"` lists only your proposals). That check cannot see the user's edit inside a line you carry over, so keep the user's file as each round's base (`cp "$F" "$P.base"`) and, before carrying a block, compare its lines in `$P.base` and `$F`: a line that changed is rebuilt from `$F`. Keep the file's line breaks (one paragraph per line stays one line), so the diff marks only what you changed; write to a copy and move it into place, so the side never shows a half-written file; move it only after every edit of the copy succeeded, never in a call that runs alongside them. The move itself checks this: it first greps the copy for a phrase from each edit's new text and refuses otherwise, so a failed edit can never go live unnoticed:
   ```bash
   mkdir -p "$(dirname "$P")" && cp "$F" "$P.new"   # … edit "$P.new" …
   grep -qF '<phrase from edit 1>' "$P.new" && grep -qF '<phrase from edit 2>' "$P.new" || exit 1
   mv "$P.new" "$P" && cksum < "$P" | cut -d' ' -f1   # the sum of your own write: its SAVE line is not the user's
   ```
   **Freeze the left side while you compute** (so the user's save cannot overwrite the proposal with an "overwrite" warning): create a signal file for the file, wait for the extension's acknowledgement, build and write the proposal, delete the signal. The extension then saves any unsaved text on the left (so your next read sees it), makes the left side read-only, greys it with two turning gears, and writes `<ISO time> BUSY-ACK <the user's file>` to the events file; it undoes all of it when the signal is gone. A signal older than 10 minutes counts as dead (you crashed); with no diff open nothing acknowledges, so wait at most 5 s and go on:
   ```bash
   B="$D/duo-diff-edit-busy$F"; mkdir -p "$(dirname "$B")"
   n=$(grep -c " BUSY-ACK $F\$" "$D/duo-diff-edit-events/saves" 2>/dev/null)   # acknowledgements so far
   : > "$B"                                                                # you start computing
   for i in $(seq 25); do [ "$(grep -c " BUSY-ACK $F\$" "$D/duo-diff-edit-events/saves" 2>/dev/null)" -gt "${n:-0}" ] && break; sleep 0.2; done
   # … read both sides (the left now holds the user's last text), build "$P.new" …
   mv "$P.new" "$P"; rm -f "$B"                                            # write the proposal, then release the left side
   ```
   Keep the freeze short: it dims the left side and blocks transfers while the user works. With the left side read-only, build `$P.new` from `$F` before freezing (keep the `$F` you built from as `$P.base`), then freeze only to swap it in: `cmp -s "$P.base" "$F" && mv "$P.new" "$P"`, and rebuild if the user saved meanwhile.
   Always delete the signal, also when the round fails (`trap 'rm -f "$B"' EXIT` in a script). Without the extension's new version nothing acknowledges and nothing freezes: the loop ends after 5 s and the old rule below still applies.
   With the left read-only there is no work on it to wait for. Where the user turned that off, do not write while they work on the left: wait until their last `SAVE left` is at least 5 s old. A failed edit ("modified since read") is the right brake: read again and merge.
3. **The user** takes blocks (`→`), puts their text into your proposal (`←`), stages blocks into git (`→` on the right divider), edits the middle working pane, and saves (`Ctrl+S`).
4. **Commit** only when the user asks, and only the user's file; your proposal is never committed. At the end delete it (`rm -f "$P"`) and stop the watcher.

## Review on save

Wake on the user's own Ctrl+S (⌘S), never on autosave: with `files.autoSave` every typing pause writes the file, so a disk watcher wakes you mid-sentence. After the file is saved, the extension writes `<ISO time> SAVE manual left|right <the user's file>` to `$D/duo-diff-edit-events/saves` (File → Save and saves by other extensions or autoSave write nothing: VS Code reports them like a Ctrl+S, so only the key is trusted). The same file has `<ISO time> PREFER <first>-<last> <file>` when the user puts their own text into your proposal (**Prefer mine**) and `<ISO time> ACCEPT <first>-<last> <file>` when they take your block (**Accept suggestion**). Only `SAVE manual` and `PREFER` lines wake you; autosave, `ACCEPT` and pauses never start a round or a new proposal, so the left side does not move while the user works. Wait with a command that exits at its first event line, and re-arm it after each round (in Claude Code a background command notifies only when it exits; or use the Monitor tool, where each stdout line is an event and `-m1` is not needed):

```bash
exec 3< <(exec tail -n0 -F "$D/duo-diff-edit-events/saves" 2>/dev/null); T=$!
while IFS= read -r l <&3; do case "$l" in *" SAVE manual left $F"|*" SAVE manual right $F"|*" PREFER "*" $F") echo "$l"; break;; esac; done
kill "$T"   # stop tail: a tail left alive keeps the background command open, so it never notifies
```

- `SAVE manual right`: the user's file changed (blocks taken, their own text). Read the lines `ACCEPT` and `PREFER` since your last round from the file, judge the change against the project's own criteria, then propose the next round (step 2). `SAVE manual left`: the user kept work on your proposal: keep it, and build the next round on it.
- `PREFER`: rethink that block: propose something better, or say plainly why yours is, and otherwise let theirs stand.
- **Fallback, only for an extension too old to write `SAVE manual`** (no such line ever appears in the events file): a watcher prints one line when a side has not changed for 3 s (it cannot tell a deliberate save from autosave, so review sparingly). Skip `SAVE left` with the sum of your own write:

```bash
s() { cksum 2>/dev/null | cut -d' ' -f1; }
el=$(s < "$P"); er=$(s < "$F"); cl=$el; cr=$er; tl=0; tr=0
while sleep 1; do
  n=$(s < "$P"); if [ "$n" != "$cl" ]; then cl=$n; tl=0; else tl=$((tl+1)); fi
  if [ "$cl" != "$el" ] && [ $tl -ge 3 ]; then echo "SAVE left $cl"; el=$cl; fi
  n=$(s < "$F"); if [ "$n" != "$cr" ]; then cr=$n; tr=0; else tr=$((tr+1)); fi
  if [ "$cr" != "$er" ] && [ $tr -ge 3 ]; then echo "SAVE right $cr"; er=$cr; fi
done
```
- **Learn:** compare what the user took, rewrote or left with your last proposal for the same place. When they rewrite the same kind of proposal a second time, record it as a rule or preference in the project's rules file and say so in your answer.

## Index mode (git)

The older mode shows the git index (stage) on the left and the user's editor buffer on the right; the user stages their own text with **Stage Block** (+), which also rejects your proposal for that block. Open it with `git <absolute path>` (on Windows `pwd -W` gives the `C:/…` form), or the user right-clicks a file: **Open in Duo Diff Edit (stage ↔ buffer)**. If no window has the project open, the focused window opens the project's folder in a new window, which takes it. A file outside git history enters the index empty, so all its content shows as new. Paths in git commands are relative to the repository root.

1. **Propose.** Take the current index version and its hash, edit the copy, then write it back only if the user has not staged in the meantime:
   ```bash
   C="$D/duo-diff-edit-copies/<session>"; mkdir -p "$C"
   git show :<path> > "$C/<name>"; base=$(git rev-parse :<path>)
   # … edit "$C/<name>" …
   [ "$(git rev-parse :<path>)" = "$base" ] && git update-index --cacheinfo 100644,$(git hash-object -w "$C/<name>"),<path>
   ```
   If the hash differs, the user staged meanwhile: take a fresh copy and redo the edit. The left side refreshes when the Visual Studio Code window has focus.
2. **Review on stage.** A stage marks a finished part. A watcher prints `STAGE <path> <hash>` on each change; skip the hash of your own proposal, and judge only the staged part (`git diff --word-diff=porcelain <old> <new>`):
   ```bash
   z=; while sleep 2; do n=$(git ls-files -s -- <path>); [ "$n" != "$z" ] && [ -n "$z" ] && echo "STAGE <path> $(cut -d' ' -f2 <<<"$n")"; z=$n; done
   ```
3. **Commit** only when the user asks, and take the saved file (`git commit -- <path>`); proposals the user did not accept are dropped. At the end delete `$C` and stop the watcher.

## Configure: what a 📖 click starts (skill, model, effort)

A 📖 click always opens the diff. It can also start a skill with the file's path as its argument, as if the user typed `/<skill> <path>`. Each setting lives in the one place Claude Code reads it; set them when the user asks, and say what you changed.

| Setting       | Where it lives                                                                    | Values                                                                    |
|---------------|-----------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| Skill         | the user's `~/.claude/settings.json`, `pluginConfigs.<plugin id>.options.skill`   | a skill name as typed after the slash; empty (the default): diff only     |
| Model, effort | the frontmatter of that skill's `SKILL.md`: `model:` and `effort:`                | `model`: as for `/model` (`sonnet`, `opus`, `haiku`, a model ID, `inherit`); `effort`: `low`, `medium`, `high`, `xhigh`, `max` |

- **Plugin id:** `duo-diff-edit@duo-diff-edit` when installed from the marketplace; `duo-diff-edit` (or `duo-diff-edit@inline`) when loaded with `--plugin-dir` or `CLAUDE_CODE_PLUGIN_DIRS`. Only the user's settings count: Claude Code ignores `pluginConfigs` in a project's `.claude/settings.json`, so a cloned repository cannot set it. The user can also set it in `/config` (row *Skill a 📖 click starts*).
- **Edit the settings file** by merging into it, never by overwriting it: read it, change only `pluginConfigs`, write it back as valid JSON. The new value applies from the next session or `/reload-plugins`.
  ```json
  { "pluginConfigs": { "duo-diff-edit@duo-diff-edit": { "options": { "skill": "turbo" } } } }
  ```
- **Model and effort** apply for the turn the click starts (Claude Code's `model` and `effort` frontmatter); later rounds, each started by the user's save, run on the session's model and effort. With `context: fork` the whole skill runs in a subagent on that model and effort instead, which suits a single review, not a back-and-forth.
- **Build a skill** for the click (the user's own, so its model and effort are theirs to choose): a folder in `~/.claude/skills/` (all projects) or the project's `.claude/skills/`, holding `SKILL.md`:
  ```markdown
  ---
  name: turbo
  description: Duo Diff Edit on a fast model, started by a 📖 click with the file's path.
  model: sonnet
  effort: low
  disable-model-invocation: true
  ---

  Edit $ARGUMENTS together with the user, following the duo-diff-edit:duo-diff-edit skill.
  ```
  Then set `skill` to `turbo`. A skill name is letters, digits, `.`, `_`, `-`, with one optional `plugin:` prefix; anything else, or a path with spaces or quotes, makes the click start nothing and say why.
