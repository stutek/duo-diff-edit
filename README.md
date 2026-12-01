---
type: overview
title: Duo Diff Edit
description: Write together with an AI agent in Visual Studio Code, as in Meld; the agent's proposal on the left, your file on the right, blocks copied across either way.
tags: [vscode-extension, claude-code-plugin, diff, meld, ai-pair-writing]
---

# Duo Diff Edit

Write a file together with an AI agent without the agent ever touching your file.

The diff shows **the agent's proposal on the left** and **your file on the right**, as in [Meld](https://meldmerge.org/), and the right side is yours to edit. The left side is read-only by default (setting `duoDiffEdit.proposalReadOnly`, default on; set it to `false` to type on the left as a working surface): you take or put blocks with the arrows and Copy Block Left / Right, which write it regardless. The agent writes only its proposal, a private copy; the left side updates the moment it does, without a reload prompt. You move blocks across either way:

| To                                                                                    | Mouse                                                       | Keys (macOS)                           |
|---------------------------------------------------------------------------------------|-------------------------------------------------------------|----------------------------------------|
| take a proposal (left → right)                                                        | **→** in the middle strip (gutter), or the context menu     | Alt+→ (Ctrl+Alt+→)                     |
| prefer your text: it goes into the proposal, and the agent rethinks it (right → left) | **←** in the middle strip (gutter), or the context menu     | Alt+← (Ctrl+Alt+←)                     |
| go to the next or previous block                                                      | ↑ ↓ in the title                                            | Alt+↓ Alt+↑ (Ctrl+Alt+↓ ↑)             |
| the same, word by word, inside a line too                                             | right-click the word, then **Duo Diff Edit**; or Command Palette | Shift+Alt+arrow (Ctrl+Shift+Alt+arrow) |

In the gutter beside each block, hovered, **←** and **→** copy that block, as in Meld. Visual Studio Code gives an extension that place only through a proposed API, which you turn on once: add `"enable-proposed-api": ["stutek.duo-diff-edit"]` to `~/.vscode/argv.json` (Command Palette: *Preferences: Configure Runtime Arguments*) and restart Visual Studio Code. When `~/.vscode/argv.json` exists without this entry, the extension offers a one-time prompt to add it for you on click (never silently, with a *Don't ask again* option). A proposed API may change with any Visual Studio Code release; without it the gutter keeps Visual Studio Code's own → (Revert Block), and Visual Studio Code logs two errors about the proposal at start. The copy commands have no buttons in the title and no floating hover popups covering text: they live in the gutter strip, the context menu and the keys. The same strip holds the four diagonal **Insert** arrows (**↗ ↘ ↖ ↙**: the block goes above or below the other side's block instead of replacing it, also in the right-click submenu) and **+** (Stage, for a file in git). Visual Studio Code has no API to draw between the two sides, so Meld's funnels are not drawn.

Right-click in the diff: the submenu **Duo Diff Edit**, first in the menu, holds the copies of the words and the block you right-clicked, and **Stage Agreed Lines**. Going to the next or previous one is on the keys, **Stage File** in the title, every command in the Command Palette. **Stage Selected Lines** stands right under the submenu, above git's **Stage Selected Ranges**, which stages nothing here. Other extensions' items stay below it: an extension cannot remove them, and an editor of its own (a webview), which could, is no text editor, so Claude Code would no longer see the lines you select there.

For a file in git, **Stage Selected Lines** (**+** in the gutter strip, the title, or the context menu) puts your text of that change (or every change the cursor or selection touches) into the git index, and **Stage file** (the title) puts your whole text; the file stays as it is and the proposal is never staged. Neither shows outside git.

When your file is in a git repository, lines that both sides hold alike but the git index does not yet are light blue on the right; **Stage Agreed Lines** (in the **Duo Diff Edit** right-click submenu or Command Palette) puts just those lines into the index (the file stays as it is), so what you staged is what you and the agent agree on.

The keys are Meld's. Where one side has no lines of a block (they were deleted there), going stops at that gap: the cursor stands on the line below it, a bar marks the place and the other side's lines are framed, so a copy either way inserts or removes just those; with the cursor already on that line, the gap is the next block down and the previous one up. A block is every changed block the cursor or selection touches, by the same rule as the built-in arrow, with one difference: changed lines with as many lines on both sides (a paragraph per line, each changed on its own) are a block each, so they move one at a time, where the built-in arrow takes them together. Word by word, it is every changed word or phrase the cursor or selection touches, and going to one selects it, so the next copy takes just that. Whenever the cursor is on a changed word (gone to, clicked or right-clicked), that change is framed on both sides (a bar where it is only an insertion), so what a copy takes and what it overwrites are both in view; the other side scrolls to it, without taking the focus, until the next move, an edit or the selection leaving the change. After a copy of words the cursor goes on to the next changed word. With the mouse: right-click the word (it puts the cursor there), then **Duo Diff Edit** → **Accept Suggested Words** or **Prefer My Words**. Going moves on the side the cursor is on. Undo and Redo work as in one editor, copies included: on the side a copy went to it is one step of that side's Undo; on the side it came from, Ctrl+Z (⌘Z) undoes it once your later edits there are undone, and Ctrl+Shift+Z or Ctrl+Y (⇧⌘Z) brings it back. Nothing reaches your file behind your back: every change on the right is yours to save and commit. The buttons and keys work in any diff of two files, `code --diff a b` too; in that diff they take the place of Visual Studio Code's Move Line (Alt+↑ ↓), Expand and Shrink Selection (Shift+Alt+← →) and Add Cursor Above and Below (Shift+Alt+↑ ↓ on Linux). Ctrl+arrows stay for moving by word and scrolling.

It has two parts:

| Part                              | What it does                                                                                                                                                                                                                                                                                |
|-----------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Extension for Visual Studio Code  | Opens the proposal ↔ file diff in an auxiliary window on request (a small file in a mailbox directory) or from the Explorer context menu (**Open in Duo Diff Edit**), and adds the ← and → copy commands. The older index ↔ buffer diff stays (**Open in Duo Diff Edit (stage ↔ buffer)**). |
| Plugin for Claude Code (optional) | A skill that teaches the agent the protocol (open the diff, write the proposal, review each time you save), and a band of **📖** buttons above the prompt that opens the diff for every file the last answer mentions.                                                                       |

The skill is plain shell, so any agent that can run commands can follow it.

## Install

1. **Extension:** download `duo-diff-edit-<version>.vsix` from [Releases](https://github.com/stutek/duo-diff-edit/releases) and install it:
   ```bash
   code --install-extension duo-diff-edit-0.2.0.vsix
   ```
2. **Plugin for Claude Code:**
   ```bash
   claude plugin marketplace add stutek/duo-diff-edit
   claude plugin install duo-diff-edit@duo-diff-edit
   ```
3. Reload the Visual Studio Code window (**Developer: Reload Window**).

## Use

Ask the agent, for example: *"Let's polish notes.md together with duo diff edit."* The agent opens the diff and starts proposing. Take what you like, write your own, and save; the agent reviews what you saved and proposes the next round on top of your latest text.

Open the diff yourself with a **📖** button above the Claude Code prompt, or right-click a file in the Explorer: **Open in Duo Diff Edit**.

A **📖** click can also start a skill for the file, on the model and effort that skill sets: choose it in `/config` (*Skill a 📖 click starts*), or ask the agent to set it up. How, and a template for your own skill: [the skill's Configure section](plugin/skills/duo-diff-edit/SKILL.md#configure-what-a--click-starts-skill-model-effort).

### Request protocol

Write a file with any name into `<dir>/duo-diff-edit/`, where `<dir>` is `$XDG_RUNTIME_DIR` if set, otherwise `~/.cache` (on Windows `%USERPROFILE%\.cache`). One request per line, each ending in a newline (a file whose last line has none is still being written):

- `pair <absolute path>`: the agent's proposal ↔ the file. The proposal is `<dir>/duo-diff-edit-proposals/<absolute path>` (on Windows the drive letter, lower case, is the first folder: `…/duo-diff-edit-proposals/c/Users/…`); if it does not exist, it starts as a copy of the file.
- `git <absolute path>`: index ↔ buffer
- `saved <absolute path>`: file on disk ↔ buffer

The window whose workspace holds the path takes the request and deletes it; for `git` the repository must be open in its Source Control. If no window has the project open, the focused window takes a `pair` or `saved` request after 1.5 s; for `git` it opens the repository's folder in a new window, and that window takes it. A request older than 60 s is dropped, so reloading a window never replays old clicks. When several windows hold the path (nested workspace folders), the one that already shows the diff takes the request and the others wait 1 s for it, so a repeated request never opens the same diff in a second window (two editors of one file, then a save conflict). A request for a diff already open in the auxiliary window changes nothing you see: the focus, the cursor and the scroll position of both sides stay, the window is not raised, and a diff behind another tab only comes to the front of its window (tested on Linux, X11 on a virtual display). So a 📖 click on an open diff does not raise its window either. What the extension did is in **Output → Duo Diff Edit**.

What you do that the files do not tell is a line in `<dir>/duo-diff-edit-events/saves`, so an agent can act on it at once: `<ISO time> SAVE manual left|right <your file>` for a save with Ctrl+S (⌘S) in the diff (not those of `files.autoSave`, not a save made by another extension or by code, and not File → Save, which VS Code cannot tell from them: the line comes from the extension's own Ctrl+S key, written after the file is saved), `<ISO time> ACCEPT <first>-<last> <your file>` and `<ISO time> PREFER <first>-<last> <your file>` for Accept Suggestion and Prefer Mine, and `<ISO time> STAGE <first>-<last> <your file>` for Stage agreed lines, Stage mine and Stage file, with the lines of your file. While the agent computes it writes a file for yours under `<dir>/duo-diff-edit-busy/<absolute path>` (deleted after it writes the proposal; older than 10 minutes counts as dead): the left side is then saved if it has unsaved text, made read-only (Visual Studio Code's own read-only-in-session setting, applied to the left file), greyed, marked with two turning gears near the middle of the left side and a spinner in the status bar, and `<ISO time> BUSY-ACK <your file>` goes to the same events file; Copy Block Left is refused meanwhile.

What the mailbox trusts and refuses: [SECURITY.md](SECURITY.md).

## Platforms

| Platform                      | Status                                                                                                                                                                             |
|-------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Linux, KDE Plasma 6 (Wayland) | Index mode used daily; the two-file mode passes the end-to-end test (Visual Studio Code 1.144 on xvfb), first daily use pending. The auxiliary window goes to the largest monitor. |
| Linux, other desktops         | Should work; the auxiliary window opens where Visual Studio Code places it. The end-to-end test runs on a plain X11 display.                                                       |
| Windows                       | Written for (drive paths, Git Bash paths). Unit and plugin tests run in CI; not tested in use: reports welcome.                                                                    |
| macOS                         | Written for (case-insensitive paths; Ctrl+Alt+← and → instead of Alt). Unit and plugin tests run in CI; not tested in use: reports welcome.                                        |

## Limitations

- The **📖** band appears in Claude Code inside Visual Studio Code. Decorating the file links inside the answer itself is not possible yet: [anthropics/claude-code#107335](https://github.com/anthropics/claude-code/issues/107335).
- In the index mode the left side refreshes when the Visual Studio Code window has focus; the proposal of the two-file mode refreshes within half a second, from a poll of its own.
- Reloading the window closes the diffs it restored (except those with unsaved edits): a restored auxiliary window may no longer show, and a diff opened into it is never seen. Restarting the extension host in the same window keeps open diffs in view. Open a closed diff again with **📖** or a request; the proposal is kept on disk.
- Your file on the right is Visual Studio Code's own document, reloaded from disk by its file watcher. On Linux that watcher needs an inotify instance; with none left it logs `EMFILE` (in **Output → File Watcher**) and the file reloads only when the window gets focus. The extension then warns once. Raise the limit: `sudo sysctl -w fs.inotify.max_user_instances=1024`, and to keep it, `echo fs.inotify.max_user_instances=1024 | sudo tee /etc/sysctl.d/60-inotify.conf`.
- Visual Studio Code does not give extensions its diff, so ← and → find the block with a line diff of their own (comparing lines exactly, spaces at the ends of lines too, whatever `diffEditor.ignoreTrimWhitespace` says, so a copy leaves no difference behind). For an ordinary text it marks the same blocks; where a long run of changed lines could be split two ways, the block may differ from the one drawn. The gutter arrow → is Visual Studio Code's own.
- The gutter's ←, → and + need a proposed API that you turn on yourself (or via the extension's one-time prompt); the context menu, title buttons and keys work without it.
- Visual Studio Code's own **Stage Selected Ranges** (git's, in the title and the context menu of any diff whose right side is in git) stages nothing in a diff of two files, without a message: Visual Studio Code gives it the changes of that diff, not those against the index. Use the extension's **Stage Selected Lines** beside it; an extension cannot hide git's.
- A **📖** button shows the file name, and for a file of another project that project's folder name (`📖 notes.md (Other)`); the full path on hover is not possible yet, as Claude Code's band in Visual Studio Code has no tooltip.

## Build and test from source

Needs Node.js, Python 3 and the Claude Code CLI; no npm packages.

```bash
python3 scripts/check.py         # every check: versions, syntax, unit tests, build, plugin validate and test
python3 scripts/check.py --e2e   # also the extension in a real Visual Studio Code on a virtual display (Linux, xvfb-run);
                                 # CODE=<path to code> picks the Visual Studio Code, e.g. one unpacked from a .tar.gz
python3 scripts/build-vsix.py    # only the package: dist/duo-diff-edit-<version>.vsix and its .sha256
python3 scripts/ci-local.py      # the Linux jobs of CI on HEAD, in a Docker container like GitHub's runner
git config core.hooksPath .githooks   # once: the pre-push hook runs ci-local.py on every commit that goes out
```

The end-to-end test can pass on your desktop and fail on GitHub's runner (there the main window loses focus once an auxiliary window opens); `ci-local.py` runs it on Ubuntu 24.04 as the runner does. Tested on Linux with rootless Docker.

GitHub Actions runs the checks on Linux, macOS and Windows for every push, and the end-to-end test on Linux ([ci.yml](.github/workflows/ci.yml)). A tag `v<version>` publishes the release ([release.yml](.github/workflows/release.yml)).

## Trademarks

Visual Studio Code is a trademark of Microsoft Corporation. Claude and Claude Code are trademarks of Anthropic, PBC. Git is a trademark of the Software Freedom Conservancy. This project is not affiliated with or endorsed by any of them.

## License

[MIT](LICENSE)
