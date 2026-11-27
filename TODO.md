---
type: todo
title: Duo Diff Edit open points
description: Open bugs and open points of Duo Diff Edit, each with its source, the check made in the code and the proposed fix.
tags: [todo, bugs]
---

# Open points

## Done in 0.2.12 (2026-11-27 12:13:02.658; committed, not pushed): two turning gears instead of the hourglass

The owner: »zamrznitev leve strani nima simbola delam - lahko dodaš v sredino ekrana vrteča se zobnika«. Cause: the hourglass was a 24 px gutter icon on line 1 of the left side only, easy to miss (and gone when line 1 is scrolled out). Now a 96×64 px SVG with two gears turning in opposite directions (SMIL) sits on the middle visible line of the left side, moved when the side scrolls (`placeGears`). No API puts a widget over the middle of an editor: the icon is a `before` decoration with `position: absolute` and a viewport-unit margin through the `textDecoration` hack (`left` has no effect, an inline icon of that height pushes the line's text). So it is about, not exactly, the centre of the left half; it depends on the window width. Tested: `scripts/e2e-vscode.py` (log shows the freeze with gears), screenshot `.private/tmp/gears/k.png` (Linux X11, xvfb). Left: the owner's check in his real window after a complete VS Code restart (Installed is not running).

## Done in 0.2.11 (2026-11-27 00:27:52.069; committed, not pushed): freezing no longer opens a tab or moves focus

The owner: »okna se čudno obnašajo, kar odprl je okno v navadnem načinu in prenesel fokus«. In 0.2.10 the freeze opened the left document as a tab of its own, ran the read-only command and closed it again. Now the provider of the left side (`Proposals` in `vscode/extension.js`) answers `stat()` with `permissions: vscode.FilePermission.Readonly` while the file is frozen and fires `onDidChangeFile` (Changed) on freeze and thaw; VS Code reads the stat again and switches the editor. `FilePermission` is stable API (since 1.80, the `engines` minimum). No tab, no command, no focus change. Tested in `test/e2e-ui/run.js` (block `busy`): tab count and active editor equal before, during and after; typing on the left is refused; edits work after the thaw. Passed: `scripts/check.py`, e2e phase `ui` on Linux X11 (VS Code from `.private/cache/vscode`). Left: the owner's test on Wayland after a complete VS Code restart (Installed is not running); `0.2.10` below is otherwise unchanged (save, grey, hourglass, BUSY-ACK, guard in `copy()`).

## Done in 0.2.10 (2026-11-26; committed, not pushed): the left side freezes while the agent computes

The owner lost a proposal when he saved the left side with unsaved text over the agent's write (VS Code's overwrite warning). Now the agent creates `$XDG_RUNTIME_DIR/duo-diff-edit-busy/<absolute path>` before it computes and deletes it after writing the proposal (skill, step Propose). The extension saves an unsaved left side, makes it read-only (the read-only-in-session command acts on the active editor's resource, which in a diff is the right side, so the left document is opened as a tab of its own for the moment), greys it, shows a turning hourglass in the gutter (SMIL animation runs) and a status bar spinner, and writes `BUSY-ACK <file>` to the events file; Copy Block Left is refused meanwhile. A signal older than 10 minutes is dead. Tested in `test/e2e-ui/run.js` (block `busy`) and `test/mailbox.test.js`; screenshots in `.private/screens/`. Not done: the hourglass sits in the left editor's gutter, not across the strip between the sides (no API for it). Left: the owner's test on Wayland.

**End-to-end test environment:** `scripts/e2e-vscode.py` runs only in a clean environment; started from a terminal or session of the Visual Studio Code snap it dies silently at start (variables SNAP*, VSCODE_*, GTK_*, XDG_DATA_DIRS of the snap). Run: `env -i HOME=$HOME PATH=$PATH LANG=C.UTF-8 python3 scripts/e2e-vscode.py --code <unpacked Visual Studio Code>/bin/code --phase ui`.

## Bug: the diff does not fill its window, empty space with the Visual Studio Code logo on the right (cause not found, no change made)

Recorded 2026-11-20 07:13:44.044757968 +0100. The owner, verbatim: »duo diff edit ne resizea pravilno, desno je prostor«. Screenshot: the diff (both sides) fills about 3/4 of the window, the title toolbar ends there, to the right is an empty area with the grey Visual Studio Code logo; the right side wraps its lines, the left does not.

Checked, with sources:
- The extension never splits and never opens a group in the main or auxiliary window: no `splitEditor`, no `ViewColumn.Beside`, no editor layout command (grep of `vscode/*.js`). The only group it creates is the auxiliary window (`newWindow`, `workbench.action.newEmptyEditorWindow`, `vscode/extension.js` line 433), and `vscode.diff` is opened into that group's `viewColumn` (lines 444-445). Groups cannot pile up: `group()` (line 77) reuses `auxGroup`.
- The extension sets no `wordWrap` or `wrappingColumn`. The owner's `~/.config/Code/User/settings.json` has no `diffEditor.*`, `workbench.editor.*` or `editor.wordWrap`.
- The window is placed by the KWin script (lines 18-33): `sendClientToScreen`, then `setMaximize(true, true)`, as soon as the window is added. A window maximized right after it appears is the one step that changes the window size while the workbench is already laid out; the toolbar stopping at 3/4 of the width fits a workbench that did not take the new size. Not measured: the e2e runs on X11 without KWin, so this path is untested.
- Wrapping: Visual Studio Code wraps Markdown by default; the left side is a document of our own scheme whose language is set after opening (`sameLanguage`, line 641), so it may have been laid out as plain text. Not measured.

Next step: the owner tells whether the empty area is a second editor group (right-click it, or Ctrl+Shift+P `View: Close Editor Group`) or an unpainted window (it fills after a window resize). If an unpainted window: delay or drop `setMaximize` in the KWin script and measure on the owner's Wayland session.

## Bug: context menu (right click) in the diff keeps closing; preview shortcut does not work

**Fix made 2026-11-20 00:29 (local commit, not pushed; cause of the menu NOT proven, fix removes every redraw the extension does without a change):** `refreshAgreed` (after each autoSave, git state event, tab change) set the Agreed decorations and the `duoDiffEdit.inGit` context on every run; now only when the runs or the value changed. `frameAtCursor` (150 ms after a right-click moves the cursor) redrew both editors and scrolled the other side; `mirror` now sets nothing that is already so and `frameAtCursor` does not scroll. The left side gets the right file's `languageId` (`setTextDocumentLanguage`, only when it differs) so `editorLangId` keys work. Left open: the owner confirms whether the menu still closes (if so, test hypothesis 1: extension disabled). The language of the left side was probably already markdown by its path; if Ctrl+Shift+V still fails, the cause is markdown-preview-enhanced not accepting a `duo-diff-edit-proposal:` document (it previews `file:` only), not the language.

Recorded 2026-11-20 00:21:49.632692352 +0100. Cause NOT found; no fix made. The owner, verbatim: »bug duo-diff-edit desni klik se zapira ves čas, preview bližnjica ne deluje« ("right click keeps closing all the time, the preview shortcut does not work"). Seen about 2026-11-20 00:20 in a pair diff (proposal left, own Markdown file right) while the agent rewrote the proposal several times (`cp` + `mv`, new inode) and the owner accepted blocks. The proposal had not changed for the last minute and the menu still closed.

**Checked (no cause found):**
* `vscode/extension.js` has no timer that runs on its own: the only polls are `fs.watchFile` on the proposal (500 ms, fires only when mtime or size changes, line 110), on the right file (1000 ms, only on change, line 179) and on the mailbox (line 721); `frameAtCursor` (150 ms) and `refreshAgreed` (300 ms) run after a selection or document change, not periodically. A poll does not explain a closing menu with a still proposal.
* The log `Duo Diff Edit.log` (window2, session of 2026-11-18 07:22) has no periodic entries after 00:17:24.
* `vscode/package.json` defines no `ctrl+shift+v` or `ctrl+k v` key; it only binds alt+arrows, ctrl+z/y, ctrl+shift+z.
* The owner's `~/.config/Code/User/settings.json` has `files.autoSave: afterDelay`, `files.autoSaveDelay: 1000`: every edit (also each accepted block) is saved a second later, which changes the file, fires the git state event and `refreshAgreed` (decorations on the visible editors) and reloads the proposal side.
* Installed `shd101wyy.markdown-preview-enhanced` 0.8.40 binds `ctrl+shift+v` and `ctrl+k v` (`when: editorLangId =~ /^(markdown|...)$/`) to its own preview, overriding the built-in Markdown preview; it is the likelier owner of the preview shortcut. Not tested whether the left side (scheme `duo-diff-edit-proposal`) has language markdown.

**Hypotheses, to test:** (1) with the extension disabled (`code --disable-extension stutek.duo-diff-edit`) or with `files.autoSave` off, does the menu still close? (2) with markdown-preview-enhanced disabled, does Ctrl+Shift+V open the built-in preview on the right side? (3) a right click on a changed word starts `frameAtCursor` and, 150 ms later, `setDecorations` on both editors plus `revealRange` on the other side; does that close the menu (a `go: shows` log line at the time of a closed menu would show it)? (4) another extension (Claude Code, cSpell) refreshing decorations.

**Blocks:** nothing; annoyance in use.

## Proposal: a pre-write hook that refuses writes to a file that has an open proposal

Recorded 2026-11-20 00:05:59.430761799 +0100. A proposal only, nothing implemented. Blocks: nothing, improvement.

**Background:** on 2026-11-19 at 23:51 the owner clicked 📖 to open an analysis in AndrazovAsistent, and Claude wrote into the owner's own file, because the click did not start the skill (the configured skill `turbo-pregled` did not exist; it now does, in `~/.claude/skills/turbo-pregled`). The rule "write only into the proposal" lived only in the skill, so with the skill not running nothing stopped the write.

**Proposal:** a Claude Code hook before the write tools (Edit, Write) that refuses a write to a user's file when a proposal exists for it at `$XDG_RUNTIME_DIR/duo-diff-edit-proposals/<absolute path>`, with the instruction: "write into the proposal; if the diff is not open, the proposal is stale: delete it (rm) and repeat".

**Open questions:** (1) stale proposals left by earlier sessions: the hook cannot tell them from live ones, so the refusal message carries the `rm` instruction; is that enough, or should the hook check that a diff is open? (2) should it also cover the shell (`sed -i`, redirects), not only Edit and Write?

## Bug: word-wise copy (Alt+Shift+↑/↓) ignores trailing spaces

Recorded 2026-11-18 19:09:51.725787633. The owner, verbatim: »diff edit bug: presledkov na koncu vrstice ne upošteva ob alt+shift dol/gor« ("diff edit bug: it does not take trailing spaces into account with Alt+Shift down/up"). Seen in pair mode on a Markdown mail draft whose lines end in a space (e.g. `odgovori le z da ali ne (in pripombo). `) on one side and not on the other.

**Cause (checked, 2026-11-18):** our own diff honoured `diffEditor.ignoreTrimWhitespace` (default true): `atCursor`, the hover and the gutter code in `vscode/extension.js` passed it to `blocks()`, which compares trimmed lines (`vscode/blocks.js:14`), and `words()` skips space-only runs (`vscode/blocks.js:119`). A line pair differing only in trailing spaces was no block and no word change, so Alt+Shift (and block copy) had nothing to step to while the files still differed. Reproduced with `node`: `blocks(['x','a '],['x','a'], true)` gives `[]`, with `false` one block and one word change (the space).

**Fixed in 0.2.6:** `const EXACT = false` in `vscode/extension.js`; every `blocks()`/`words()` call uses it, whatever the setting, so a copy carries every difference. Test: `words: a space at the end of a line is a change …` in `test/blocks.test.js`; unit tests pass (22). Not run: `scripts/check.py --e2e` (not needed for a constant; the `claude` CLI step of `check.py` fails here, no CLI on PATH). Side effect, by design: Alt+Shift and block copy now also stop at whitespace-only differences that VS Code's own diff hides (no coloured block there). Left: the owner's test in use; remove this item after it.

**Reported again 2026-11-24 10:04:16.741:** »bug: trailing space popravkov alt+desno ne prenese« (block copy Alt+→). Cause: VS Code still ran 0.2.5 (`code --list-extensions --show-versions`), although `dist/duo-diff-edit-0.2.6.vsix` was built; 0.2.6 installed now (checksum OK), owner's test after Reload Window pending. Gap: nothing tells the owner or the agent that a built version is not installed. Proposal: the skill (step 1, before opening the diff) compares `code --list-extensions --show-versions` with `vscode/package.json` and says so when they differ.

## Bug: Restart Extension Host closes the diff windows that are in view

Recorded 2026-11-18 12:00:32.456820096. The owner, verbatim: »restart extension host skrije sekundarna okna VS code?« ("does restart extension host hide VS Code's secondary windows?"). Measured in the log: `2026-11-18 11:59:54.338 closed 2 diff(s) restored from before the reload`. `closeRestored` (`vscode/extension.js`) closes every diff of ours without unsaved edits on activation, meant for a window reload, where a restored auxiliary window may not show; on Restart Extension Host the windows are alive and in view, and closing their tabs closes them.

**Measured and fixed in 0.2.8 (2026-11-24 22:17:28.871098191 +0100; committed, not pushed):** measured `vscode.env.sessionId` in Visual Studio Code 1.146.0 on Linux/xvfb across both transitions: `workbench.action.restartExtensionHost` keeps the exact same `sessionId` (`same: true` against `workspaceState`), whereas `workbench.action.reloadWindow` assigns a new `sessionId` (`same: false`). `activate` now saves `vscode.env.sessionId` in `ctx.workspaceState` and calls `closeRestored()` only when `box.shouldCloseRestored(prevSessionId, sessionId)` is true (first start or Reload Window), logging and keeping open diffs on Restart Extension Host. Unit-tested in `test/mailbox.test.js`. Left: owner's manual test after installing 0.2.8. Blocks: nothing.

## Bug: a right-click Stage leaves the blue (agreed, unstaged) lines

Recorded 2026-11-18 11:54:29.813316952. The owner, verbatim: »desni klik in stage še ne odpravi modrega ozadja?« ("right-click and stage still does not remove the blue background?"), then »zakaj ni stage gumba ob mouse hover?« ("why is there no Stage button on mouse hover?"). Pair mode, the JobHunt2026 CV of OTP banka, installed 0.2.4.

**Checked:** no Duo Diff Edit log of any window of the session (`~/.config/Code/logs/20261118T072254/window*/exthost/stutek.duo-diff-edit/`) has a `staged` line, the events file has no `STAGE`, and `git status` shows the file ` M` (nothing in the index). So none of our Stage commands staged anything. The hover buttons are in commit 7857667, not in the installed 0.2.4 (it has no hover provider, only CodeLens rows, shown only with `diffEditor.codeLens`).

**Cause (the owner's screenshot):** git's own "Stage Selected Ranges", at the top level of the menu, while ours was only in the submenu.

**Fixed in 0.2.5:** Stage Selected Lines also at the top of the context menu (`navigation@1`), above git's; every "nothing to stage" outcome is logged. Left: the owner's test in use; remove this item after it.

## Bug: an inserted blank line merges separate line changes into one block

Recorded 2026-11-17 13:11:39.202949218. Open; nothing in the code is changed yet. Blocks: taking one paragraph of the proposal without the next (the user takes a block and gets two paragraphs, or cannot take one alone).

**Report** (the owner's words, 2026-11-17, verbatim): »zakaj pa šteje v8 in v10 kot en blok?« ("why does it count line 8 and line 10 as one block?").

**Cause, checked in the code:** `blocks()` in `vscode/blocks.js` with the user's file (lines 8, 10, 11 changed, line 9 blank) against a proposal that changes the same lines and also inserts a blank line before line 11. The right side's blank line 9 can pair with the left side's blank line 9 or the inserted one; the tie-break `L[i + 1][j] >= L[i][j + 1]` (removed lines first) pairs it with the inserted one, so left 8–10 against right 8–8 become one block, and left 12 against right 10–11 another. Without the inserted blank line the same texts give three one-line blocks (8, 10, 11). Reproduced with `node -e` on `blocks()`.

**Proposed fix:** among equal-length LCS alignments, prefer pairing identical lines at the nearest position (or prefer the alignment with more, smaller blocks), and add the case to `test/blocks.test.js`. Until then the agent proposes an inserted blank line in a round of its own.

## Bug: the user's view moves when the agent edits the left side

Recorded 2026-11-16 10:44:42.629834988. Open; nothing in the code is changed yet. Blocks: reading and editing the right side while the agent proposes (the user loses their place and misses what the agent asked meanwhile).

**Report** (the owner's words, 2026-11-16, verbatim): »bug report, ko agent ureja levo stran, se meni okno ne sme prestavljati« ("bug report: when the agent edits the left side, my window must not move"). Earlier in the same session, about the same effect: »predvidevaj, da nisem videl vprašanja, ker se tekst premika« ("assume I did not see the question, because the text moves").

**Expected:** when the agent changes the left side, the user's scroll position, cursor and focus stay as they are.

**Actual:** after the agent's write the view in the diff window moved, and the user lost the place they were reading.

**Steps to reproduce** (observed on Linux, KDE Plasma; not yet repeated in a test):

1. Two-file mode (`pair`): the agent's proposal on the left, the user's file on the right. The file is a long Markdown document, 95 lines, each paragraph one long line, word wrap on.
2. The user reads and edits the right side, scrolled away from the top.
3. The agent, in one step: writes the proposal as the skill says (`cp "$F" "$P.new"`, edit, `mv "$P.new" "$P"`), and right after it writes a second request `pair <absolute path>` into the mailbox "to refresh the diff", although the diff is already open.
4. The view moves.

### What the code does (checked in `vscode/extension.js`, not yet measured in a running editor)

**Guess (a): a second `pair` for a diff that is already open reveals the editor again and resets focus or view. Confirmed for focus; the scroll position is not settled by the code.**

- `handle` (line 428) passes every `pair` request to `openPair` (lines 137-149), which always ends in `showInAux` (line 148). Nothing checks whether a tab with this diff is already open.
- `showInAux` (lines 338-347) runs `vscode.diff` with `preserveFocus: false` (lines 342-343) and then `kwin(storage, title)` (line 346), which on KDE raises the auxiliary window (KWin script, lines 29-33 and 41-57). Its own comment says so: "every diff gets focus (window and tab)". So a repeated `pair` always takes keyboard focus into the diff editor, makes that tab the active one and raises its window, whatever the user was doing, in another window too.
- Whether `vscode.diff` on an input that is already open also resets the scroll position or the cursor is Visual Studio Code's behaviour, not this extension's; it needs a measurement (see the test below).
- A side effect of the same path: after a window reload `group()` (line 77) no longer knows the auxiliary window, so a repeated `pair` opens a second window (`newWindow`, line 340).

**Guess (b): replacing the proposal with `mv` (a new inode) reloads the left side and that moves the view. The inode plays no part; the reload is real, and nothing in the extension holds the view through it.**

- The left side is polled by path with `fs.watchFile(f, { interval: 500 }, …)` (line 110); a change of `mtimeMs` or `size` fires one `FileChangeType.Changed` (line 108). A new inode makes no difference to a poll by path, and `cp` to `$P.new` touches nothing that is watched. Visual Studio Code then reloads the left document (unless it has unsaved edits).
- The extension never reads or restores a scroll position: the only `revealRange` is in `go` (line 327, Alt+↑/↓), and `visibleRanges` is used nowhere. Through a reload the view is left to the diff editor. Both sides scroll together and the diff editor aligns them with filler space, so when wrapped lines above the visible part change height on the left, or blocks appear or disappear there, the right side's text can shift on screen although its own content has not changed. This is the likely cause of the movement when no second `pair` is sent; it is not yet measured.

**Found in addition (c): the CodeLens rows change on every write of the proposal.** `onDidChangeTextDocument` for the left side calls `refreshAgreed` (line 518), which after 300 ms fires `lensChanged` (line 422), and the lenses are computed anew (`lenses`, lines 229-236; `cursorLenses`, lines 237-253). A "Stage agreed lines" lens stands over each run of agreed lines on the right, and "Accept suggestion" / "Prefer mine" over the block at the cursor. A new proposal changes which lines agree and whether the cursor is on a block, so lens rows appear and disappear above and inside the visible part; each is a row of height. Whether Visual Studio Code keeps the view steady when lens rows change is not checked.

**(c) again, and fixed in the code (2026-11-18 10:58:43.523299838; committed, not yet pushed or installed).** Report through jobhunt2026-3f, the owner's words verbatim: »bug report: namig o accept ali reject bloka mi ni všeč, da prestavlja vrstice med mojim delom« ("I do not like that the accept or reject hint of a block moves lines while I work"), 2026-11-18 around 10:50, pair mode, a Markdown file with one line per paragraph, the agent rewriting the proposal while the owner used ACCEPT and PREFER (events from 09:30Z). Fix: no CodeLens at all. Accept suggestion, Prefer mine, Stage mine and Stage agreed lines are links in a hover over the line (`hover` in `vscode/extension.js`), and each takes the hovered line, not the cursor's; `diffEditor.codeLens` is no longer turned on, so other extensions' lens rows do not move the text either. Lost: the buttons are no longer visible without the mouse; the keys, the gutter's ← → and the context menu stay. Checked: `scripts/check.py --e2e` passes on Linux (no lens of ours, hover links on a changed line and none on an alike one, accept from the hover with the cursor elsewhere, both Stage buttons). Not yet: which hint the owner meant (all of them are gone, so the answer changes nothing), and the owner's test in use. Open: the version bump to 0.2.5 in `plugin/.claude-plugin/plugin.json` (auto mode refused to judge the edit), and parts 1-3 of the fix below.

**New evidence for guess (a), 2026-11-27 16:01:32.064103904 (pair mode, Markdown contract, Linux KDE):** the owner typed »in začete« into line 81 on the left; the text landed in line 1 instead (»`---in začete in začetein  `«, breaking the YAML front matter). Owner, verbatim: »vrstica 1 je posledica preskakovanja fokusa med urejanju na levi strani … bodi pozoren, da ujameš bug in ga popraviš«. Timeline from the events file: 14:57:09Z BUSY-ACK (agent's proposal write), then the agent sent a second `pair` for the already open diff at the owner's request »ponovno odpri diff« while the owner was typing on the left, 14:59:04Z ACCEPT 81-81. Likely cause (not measured): the repeated `pair` re-runs `vscode.diff` with `preserveFocus: false`, which moves the caret to line 1 of the left editor; the next keystrokes go there. Expected: a `pair` for a diff that is already open changes nothing (no reveal, no focus, no caret move); at most it brings the tab forward without touching the selection.

### The skill's part

`plugin/skills/duo-diff-edit/SKILL.md` does not tell the agent to send `pair` again: line 8 says "the left side updates at once", step 1 (line 23) is named "Open the diff", and step 2 (lines 27-32) only writes the proposal. It does not forbid it either, and nothing says that a second `pair` takes the user's focus; the agent sent it "to refresh". A second `pair` after a write is never needed: the poll (line 110 of the extension) reloads the side within half a second.

### Proposed fix

1. **Skill** (`SKILL.md`, steps 1 and 2): say that `pair` is sent once per file, and never after writing a proposal, because the left side reloads on its own within half a second and a request takes the user's focus. Send it again only when the user has closed the diff.
2. **Extension, repeated request** (`openPair` / `showInAux`): when a tab with this pair is already open, do not run `vscode.diff` again and do not raise the window; log it and return. If raising on a repeated 📖 click is wanted, tell the two apart (the click may raise; an agent's request may not), or reveal with `preserveFocus: true`.
3. **Extension, reload of the left side:** first measure what moves (a test in `test/e2e-ui/run.js`: a long file with wrapped paragraphs, the right editor scrolled to the middle with the cursor there; change the proposal on disk above and below the visible part, once with and once without a second `pair`; compare the right editor's `visibleRanges`, selection and the active editor before and after). Then hold the right side's first visible line and cursor through the reload and through the lens refresh, or keep lens rows from changing height above the visible part.
4. Per the rules: a change in behaviour needs `python3 scripts/check.py --e2e` and its test; the README states the platform it was tested on.

## Design: an own context menu in the diff instead of git's and the other extensions'

Recorded 2026-11-17 10:46:39.747151832. Decided 2026-11-17 11:19:58.497582444: the owner asked for an own menu with only the actions that make sense and, verbatim, »naj ne ustavi ampak izvede, da ne bo izgub« ("do not stop, carry it out, so that nothing is lost"); without losses only (c) is possible, built in 0.2.2 as the submenu **Duo Diff Edit**, first in the context menu. Measured besides: an own URI scheme removes 6 items only (those that ask for `resourceScheme == file`: git's two, ChatGPT, npm, Open in Browser's two); Copilot, GitLens, Markdown PDF and the others stay. Remove this item once 0.2.2 is released.

**Request** (the owner's words, 2026-11-17, verbatim): »lahko v najinem editorju odregistrirava GIT in mnoge druge in imava svoj rclick meni?« ("can we unregister git and many others in our editor and have our own right-click menu?")

**Checked:**

- An extension cannot remove or replace another extension's menu items: in `vscode.d.ts` (microsoft/vscode main, 21 506 lines) menus appear only as the declarative `menus` extension point of `package.json`, with no call to change them. Registering git's command again throws `command 'git.stageSelectedRanges' already exists` (measured in Visual Studio Code 1.144).
- The user can hide one title-bar action (Visual Studio Code's `menuService`, `hide.label`: right-click the icon → Hide '…'); it is hidden in that menu everywhere, git's own diff too.

**Options:**

- **(a) The right side through an own URI scheme (FileSystemProvider).** Goes: the items whose `when` asks for `resourceScheme == file`, git's among them. Costs: the file becomes a second document beside its `file:` one (two buffers, unsaved edits in either); whatever works on `file:` only stops on the right side (not each checked: language servers, spell check, Markdown PDF, the Source Control gutter, Timeline, local history); Claude Code gets a `duo:` URI for the selection (how it resolves it is not checked); every save passes through the provider (SECURITY.md). Visual Studio Code's own items (Cut, Copy, Go to …) stay, so it is no own menu either.
- **(b) An own editor (a webview with Monaco).** Goes: every menu but the own. Costs: a rewrite; Monaco is a dependency (the rules: none); loses Visual Studio Code's diff, Undo, search and extensions.
- **(c) Keep Visual Studio Code's menu, put the extension's items first.** Goes: nothing. Costs: the extension's items move to the top group (`navigation`) of the context menu or into a submenu "Duo Diff Edit"; git's items stay below them; the user hides git's title button if wanted.

**Recommendation:** (c). (a) and (b) cost more than one git item that does nothing, and neither gives an own menu. Next step: the owner chooses; for (c) the group in `vscode/package.json` changes, with an e2e check of the menu order.

## Meld's strengths in Duo Diff Edit

Recorded 2026-11-17 12:08:47.405856711. The owner, verbatim: »vedno bolj se nagibam k kustumizaciji Meld orodja, saj ima najlepšo vizualizacijo ujemanja blokov in prenose, omogoča celo 3 way merge« ("I lean more and more towards customising Meld: it shows best which blocks match, and the copies, and even does a 3-way merge"), then »ali pa če ti preneseš funkcionalnost sem« ("or you bring that here"). The measure is no loss: nothing that works in the diff now may stop working. Moving to Meld (3.22.3 is installed, GPL-2+) would lose Claude Code's selected lines, Markdown PDF, cSpell and the SAVE events, and needs a program of its own in Python and GTK; not pursued while the features come here.

- **Done in 0.2.3: ← and → in the gutter beside each block**, on hover, as in Meld (menu `diffEditor/gutter/hunk`, proposed API `contribDiffEditorGutterToolBarMenus`). Measured: with `--enable-proposed-api stutek.duo-diff-edit` the gutter shows Prefer Mine and Accept Suggestion (Visual Studio Code's Revert Block goes under More Actions); without it only Revert Block, the extension runs as before and Visual Studio Code logs two errors about the proposal. The owner turns it on in `~/.vscode/argv.json`. Risk: a proposed API may change with any release; the button over the block, the submenu and the keys stay.
- **Done in 0.2.3: words.** The cursor on a changed word (key, click, right-click) frames the change on both sides, what a copy takes and what it overwrites; after a copy of words the cursor goes on to the next changed word; Accept Suggested Words and Prefer My Words head the submenu. Measured: a right-click on a changed word moves the cursor there (56 ms) and the frame follows while the menu is open (209 ms). A hover with command links was not built: the right-click does it in one place with what exists.
- **Not built: curves between the sides (funnels). Open, owner decision; see "Funnels between the sides" below.** No API draws in a diff editor (`vscode.d.ts` has only `TabInputTextDiff`). Visual Studio Code's diff already sets each pair of blocks on the same rows, with filler where a side has none, which is what Meld's curves show. A number or colour per pair on both sides is possible (decorations per editor); not built, as the rows already pair the blocks and more marks crowd the text. Next step: only if the owner misses which block pairs with which.
- **Idea without need: a 3-way merge.** The owner: »sedaj 3-way merge-a ne pogrešam« ("I do not miss a 3-way merge now"). Measured that it is possible: `_open.mergeEditor` (an internal command, as git uses it) opens Visual Studio Code's merge editor with the extension's own base, proposal and the user's text, the result in the user's file as a text editor (`file:`, Markdown, selection events fire, so Claude Code sees the lines). An internal command may change without notice.

## Buttons in the strip between the sides, on hover; funnels; insert above and below

Recorded 2026-11-23 10:18:03. The owner, verbatim: »bug report stage gumb naj bo v območju med levim in desnim edit panelom (tako kot je originalni diff view v vs code), enako gumba s puščicami. in naj bodo vidni za trenutno vrstico (ali blok, če imaš to funkcionalnost), samo kadar je miška nad to vrstico. meld ima tudi lepo lastnost, da prikazuje lijake, kaj bo zamenjalo kaj. V določenih primerih je smiselno tudi prenesi levo/desno pod/nad trenutno vrstico na drugi strani.«

**Checked (2026-11-23, code and `microsoft/vscode` `main`):** the extension opens Visual Studio Code's built-in diff editor (`vscode.diff`, `vscode/extension.js`), so the strip between the sides is the built-in gutter. Its only extension point is the menu `diffEditor/gutter/hunk` (and `.../selection`) of the proposed API `contribDiffEditorGutterToolBarMenus` (`src/vscode-dts/vscode.proposed.contribDiffEditorGutterToolBarMenus.d.ts` is an empty placeholder; the menu is a `package.json` contribution). The gutter shows a menu's buttons only for the block under the mouse. `vscode.d.ts` of `main` has no drawing API for a diff editor (only `TabInputTextDiff` and `QuickDiffProvider`).

1. **Done in 0.2.8 (2026-11-24 22:17:28.871098191 +0100; committed, not pushed): ← → and Stage in the strip, floating hover popup removed, opt-in `argv.json` prompt.** `diffEditor/gutter/hunk` holds Prefer Mine (←), Accept Suggestion (→) and Stage (+, only for a file in git) as primary buttons. Per the owner's request (»popravi bug s puščicami (nočem plavajočega okna, ki zakriva tekst«), the floating hover popup (`registerHoverProvider` / `hover` / `hoverLine`) is removed; actions stay in the middle strip (`diffEditor/gutter/hunk`), right-click context menu, title bar and keys. On activation, when `~/.vscode/argv.json` exists without `enable-proposed-api` for `stutek.duo-diff-edit`, the extension offers a one-time opt-in prompt to add it (`vscode/argv.js`, unit-tested in `test/argv.test.js`; never silent). Left: owner's test once 0.2.8 is installed and VS Code restarted.
2. **Closed / Decided (2026-11-24 22:17:28.871098191 +0100): funnels — option (d) Nothing (no funnels).** Owner chose option (d) (»d brez lijakov«): keep Visual Studio Code's built-in diff alignment without funnels.
3. **Done in 0.2.9 (committed, not pushed): insert above or below the other side's block.** Four commands (Insert Suggestion Above or Below the Block on the Right, Insert Mine Above or Below the Block on the Left): the block's lines go next to the other side's block, nothing there is replaced (`insertion` in `vscode/blocks.js`, unit-tested; gutter commands tested in e2e). They now sit directly in the gutter's `primary` group (`←`, `→`, `↗`, `↘`, `↖`, `↙`, `+`) with custom 16×16 ±45° diagonal arrow SVGs (`vscode/icons/arrow-*-{light,dark}.svg`) instead of `secondary` (`…`), and remain in the right-click submenu Duo Diff Edit. "Above or below the current line" is read as the block's place, not a single line inside a block: the model copies blocks, as Meld does. Open question: should insertion also work on a selection of lines within a block? That changes the block model; not done.

## Bug: clicking a relative link on the left side fails (`duo-diff-edit-proposal:` resolves nonexistent file)

Recorded 2026-11-24 22:59. Screenshot from the owner: clicking `slike/nevronska-mreza-hex.svg` on the left side (`duo-diff-edit-proposal:/home/simon/Projects/AITecaj/AI-hitri-tecaj-mikro-podjetja.md`) fails with `Unable to resolve nonexistent file 'duo-diff-edit-proposal:/home/simon/Projects/AITecaj/slike/nevronska-mreza-hex.svg'`.

**Cause:** VS Code resolves relative Markdown links under the active document's URI scheme (`duo-diff-edit-proposal:`), and `ProposalFS` (`stat`/`readFile` in `vscode/extension.js`) only checks `$D/duo-diff-edit-proposals/<path>`, without falling back to the real file on disk (`<path>`) for read-only sibling assets.

**Proposed fix:** in `ProposalFS.stat` / `ProposalFS.readFile`, if the proposal copy does not exist and `<path>` exists on disk inside a trusted workspace, serve it read-only (never allow `writeFile` to fall back to disk; keep `SECURITY.md` intact), or register a `DocumentLinkProvider` for `duo-diff-edit-proposal:` that rewrites relative links to `file:`. Blocks: previewing/opening linked images or docs directly from the left side.
