#!/usr/bin/env python3
"""End-to-end GUI test of the Meld frontend under a virtual X display (xvfb-run).

Ports the full scenario matrix of test/e2e-ui/run.js to the 3-pane Meld frontend:
  1. Own application_id (`io.github.stutek.DuoDiffEdit`) and taskbar icon name
  2. Command line `FILE` opens a 3-pane tab (Proposal | Working | Git index); the default
     proposal is a private (mode 0600) copy in the project's git-ignored .private/;
     `--session` registers the agent window, `--proposal` outside .private/ is refused,
     inside it rebinds the open tab
  3. Markdown syntax highlighting active on ALL 3 panes
  4. Silent reload of Left pane on agent write (no reload banner, Working cursor preserved)
  5. Read-only Left & Right typing guard (blocks typing, allows navigation & arrows)
  6. Writable Left: unsaved edits survive external agent write
  8. Accept Suggestion (Left -> Middle) + ACCEPT event; Prefer Mine (Middle -> Left) + PREFER event
  9. Insert Above & Insert Below (`copy_chunk(..., copy_up=True/False)`) without replacing text
 10. Word-by-word navigation & copy (`alpha beta gamma delta` vs `alpha BETA gamma DELTA`):
     mirror highlight, single-word copy both ways, automatic advance to next changed word
 11. Multiple consecutive Undo / Redo across copies, typing, AND an intervening agent reload
 12. Git staging: single chunk (Middle -> Right), Stage Agreed Lines, Stage File,
     and external git commit refreshing the Right pane
 13. Manual Save persists Working file and emits `SAVE manual right` (and Left -> `SAVE manual left`)
 14. Agent session jump button: hidden without session, shown on register, updated live on takeover
 15. Second launch for the same 200-line file preserves cursor & single tab; brings behind-tab forward
 20. Commit button: unsaved text, partly staged index, nothing to commit, no agent, file outside git;
     the skill's own watch and commit commands play the agent
 16. 2-pane fallback for a Markdown file outside any git repository
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _reexec_under_xvfb() -> None:
    if os.environ.get("DUO_E2E_IN_XVFB") == "1":
        return
    if not shutil.which("xvfb-run"):
        sys.exit("e2e-meld: requires xvfb-run")
    env = dict(os.environ)
    env["DUO_E2E_IN_XVFB"] = "1"
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    env["GDK_BACKEND"] = "x11"
    rc = subprocess.call(["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24", sys.executable, __file__], env=env)
    sys.exit(rc)


def git(cwd: pathlib.Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=e2e", "-c", "user.email=e2e@example.invalid", *args],
        cwd=cwd,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ).stdout


def run_tests() -> int:
    tmp_base = ROOT / ".private" / "tmp"
    tmp_base.mkdir(parents=True, exist_ok=True)
    tmp_root = pathlib.Path(tempfile.mkdtemp(prefix="e2e-meld-", dir=tmp_base))
    plain_dir = pathlib.Path(tempfile.mkdtemp(prefix="duo-meld-nongit-"))
    failures = []
    passed = 0

    def check(ok: bool, msg: str) -> None:
        nonlocal passed
        print(("ok    " if ok else "FAIL  ") + msg, flush=True)
        if ok:
            passed += 1
        else:
            failures.append(msg)

    try:
        xdg_run = tmp_root / "run"
        xdg_data = tmp_root / "data"
        xdg_cfg = tmp_root / "cfg"
        for d in (xdg_run, xdg_data, xdg_cfg):
            d.mkdir(mode=0o700, exist_ok=True)
        os.environ["XDG_RUNTIME_DIR"] = str(xdg_run)
        os.environ["XDG_DATA_HOME"] = str(xdg_data)
        os.environ["XDG_CONFIG_HOME"] = str(xdg_cfg)
        os.environ["XDG_STATE_HOME"] = str(tmp_root / "state")  # never the user's recovery copies

        repo = tmp_root / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        doc_path = repo / "report.md"
        start_text = "# Report\n\nFirst paragraph original.\n\nSecond paragraph stays.\n\nThird paragraph original.\n"
        doc_path.write_text(start_text, encoding="utf-8")
        (repo / ".gitignore").write_text(".private/\n", encoding="utf-8")
        git(repo, "add", "report.md", ".gitignore")
        git(repo, "commit", "-qm", "initial")

        # Also a file completely outside any git repo
        plain_doc = plain_dir / "notes.md"
        plain_doc.write_text("# Notes\n\nPlain text.\n", encoding="utf-8")

        sys.path.insert(0, str(ROOT / "meld"))
        import duo_meld  # noqa: E402
        import protocol  # noqa: E402
        from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

        def pump(seconds: float = 0.2) -> None:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
                time.sleep(0.01)

        def wait_until(pred, timeout: float = 5.0) -> bool:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
                if pred():
                    return True
                time.sleep(0.02)
            return False

        def make_key_event(keyval: int, state: int = 0):
            ev = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            ev.keyval = keyval
            ev.state = Gdk.ModifierType(state)
            return ev

        # Record every message bar Meld raises during the whole run (every bar goes through
        # new_from_text_and_icon), so a bar that appears anywhere, even briefly, fails the run.
        from meld.ui.msgarea import MsgAreaController
        shown_bars: list = []
        _orig_new_bar = MsgAreaController.new_from_text_and_icon

        def _recording_new_bar(self, icon_name, primary, secondary=None, buttons=None):
            shown_bars.append(primary)
            return _orig_new_bar(self, icon_name, primary, secondary, buttons)

        MsgAreaController.new_from_text_and_icon = _recording_new_bar

        DuoApp, _, _ = duo_meld.build_classes()
        app = DuoApp()
        app.set_flags(app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)

        def _drive():
            try:
                wctrl = app.duo_ctrl
                win = wctrl.window
                check(app.get_application_id() == duo_meld.APP_ID, f"own application_id ({app.get_application_id()})")
                check(win.get_icon_name() == duo_meld.APP_ID, f"own taskbar icon name ({win.get_icon_name()})")
                check(GLib.get_prgname() == duo_meld.APP_ID, f"Wayland prgname matches desktop id ({GLib.get_prgname()})")
                check(Gdk.get_program_class() == duo_meld.APP_ID, f"GDK program_class matches desktop id ({Gdk.get_program_class()})")
                check(app.get_accels_for_action("view.file-pull-left") == [], "Shift+Alt+Right freed for word copy")
                check(app.get_accels_for_action("view.file-pull-right") == [], "Shift+Alt+Left freed for word copy")

                # 1. Command line opens a 3-pane diff; the default proposal is a private copy in .private/
                check(not list(xdg_run.glob("duo-diff-edit")), "cli: no mailbox directory is created")
                opts = duo_meld.parse_cli([str(doc_path)])
                check(app.open_from_cli(opts.files, opts.proposal, opts.session_data) == 0, "cli: open FILE returns 0")
                check(wait_until(lambda: str(doc_path) in wctrl.duo_tabs), "cli: FILE opened a tab")
                ctrl = wctrl.duo_tabs[str(doc_path)]
                tab = ctrl.doc
                prop_path = repo / ".private" / "duo-diff-edit" / "report.md"
                check(ctrl.proposal_path == prop_path, f"cli: default proposal in the project's .private ({ctrl.proposal_path})")
                check((stat.S_IMODE(os.stat(prop_path.parent).st_mode)) == 0o700, "cli: proposal directory is private (0700)")
                check(tab.num_panes == 3, f"pair: 3-pane layout active (got {tab.num_panes})")
                check(prop_path.exists() and prop_path.read_text(encoding="utf-8") == start_text, "pair: new proposal starts as copy of file")
                check((stat.S_IMODE(os.stat(prop_path).st_mode)) == 0o600, "pair: proposal file is private (mode 0600)")

                check(
                    wait_until(lambda: all(duo_meld._buffer_text(tab.textbuffer[i]).startswith("# Report") for i in range(3))),
                    "pair: all 3 panes loaded initial Markdown content",
                )
                pump(0.25)

                # 2. Markdown syntax highlighting + word wrap ON + synced scrolling ON on ALL 3 panes
                langs = [
                    (tab.textbuffer[i].get_language().get_id() if tab.textbuffer[i].get_language() else None)
                    for i in range(3)
                ]
                check(langs == ["markdown", "markdown", "markdown"], f"syntax: Markdown on all 3 panes ({langs})")
                wraps = [tab.textview[i].get_wrap_mode() == Gtk.WrapMode.WORD_CHAR and bool(tab.textview[i].props.wrap_mode_bool) for i in range(3)]
                check(all(wraps), f"word wrap: ON by default after realize on all 3 panes ({wraps})")
                lnums = [tab.textview[i].get_show_line_numbers() for i in range(3)]
                check(all(lnums), f"line numbers: ON by default on all 3 panes ({lnums})")
                lm_widths = [w.get_allocation().width for w in tab.linkmap[:tab.num_panes - 1]]
                ag_widths = [w.get_allocation().width for w in tab.actiongutter[:(tab.num_panes - 1) * 2]]
                check(all(w == duo_meld.LINKMAP_WIDTH for w in lm_widths), f"narrow dividers: allocated LinkMap width={lm_widths}")
                check(all(w == duo_meld.ACTIONGUTTER_WIDTH for w in ag_widths), f"narrow dividers: allocated ActionGutter width={ag_widths}")
                ln_pads = [tab.textview[i].line_renderer.get_padding()[0] for i in range(3)]
                check(all(p == duo_meld.LINENUM_XPAD for p in ln_pads), f"narrow dividers: line-number padding={ln_pads}")
                check(tab.props.lock_scrolling is False, "scroll sync: panes synchronized by default (Meld lock_scrolling=False)")

                # 3. Silent reload of Left pane preserves Working cursor and shows no reload banner
                w_buf = tab.textbuffer[1]
                w_buf.place_cursor(w_buf.get_iter_at_line(4))
                proposed = "# Report\n\nFirst paragraph proposed.\n\nSecond paragraph stays.\n\nThird paragraph proposed.\n"
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, proposed)
                check(wait_until(lambda: "First paragraph proposed." in duo_meld._buffer_text(tab.textbuffer[0])), "left: silently reloads agent proposal")
                check(tab.msgarea_mgr[0].get_msg_id() is None, "left: no reload banner shown")
                pump(0.15)
                tab.msgarea_mgr[0].clear()
                tab.textbuffer[0].data.file_changed_signal.emit()  # Meld's file monitor firing after the poll
                pump(0.05)
                check(not tab.msgarea_mgr[0].has_message(), "left: file monitor raises no 'changed on disk' bar")
                check(w_buf.get_iter_at_mark(w_buf.get_insert()).get_line() == 4, "left reload: Working pane cursor preserved")

                # 4. Read-only typing guard on Left (proposal) & Right (git index), navigation still allowed
                check(ctrl._on_duo_key_press(tab.textview[0], make_key_event(Gdk.KEY_x), 0) is True, "readonly: typing blocked on Left pane")
                check(ctrl._on_duo_key_press(tab.textview[0], make_key_event(Gdk.KEY_Down), 0) is False, "readonly: arrow navigation allowed on Left pane")
                check(ctrl._on_duo_key_press(tab.textview[0], make_key_event(Gdk.KEY_Down, Gdk.ModifierType.MOD1_MASK), 0) is False, "readonly: Alt+Down navigation allowed on Left pane")
                check(ctrl._on_duo_key_press(tab.textview[2], make_key_event(Gdk.KEY_x), 2) is True, "readonly: typing blocked on Right (git index) pane")

                # 5. Writable Left: unsaved edits survive an external agent write
                ctrl.proposal_read_only = False
                tab.textbuffer[0].insert(tab.textbuffer[0].get_start_iter(), "unsaved ")
                check(tab.textbuffer[0].get_modified(), "writable left: buffer marked modified")
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, "external overwrite\n")
                pump(0.55)
                check(duo_meld._buffer_text(tab.textbuffer[0]).startswith("unsaved "), "writable left: unsaved edits survive external agent write")
                ctrl.proposal_read_only = True
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, proposed)
                check(wait_until(lambda: duo_meld._buffer_text(tab.textbuffer[0]) == proposed), "left: restored clean proposal")

                # 7. Accept (Left -> Middle) & Prefer Mine (Middle -> Left)
                check(wait_until(lambda: len(list(tab.linediffer.pair_changes(0, 1))) >= 2), "diff: computed chunks between Proposal and Working")
                chunks_01 = list(tab.linediffer.pair_changes(0, 1))
                tab.replace_chunk(0, 1, chunks_01[0])
                pump(0.2)
                check("First paragraph proposed." in duo_meld._buffer_text(tab.textbuffer[1]), "Accept: Left -> Middle copied block")
                check(" ACCEPT " in protocol.events_file().read_text(encoding="utf-8"), "events: ACCEPT emitted")

                chunks_10 = list(tab.linediffer.pair_changes(1, 0))
                tab.replace_chunk(1, 0, chunks_10[0])
                pump(0.2)
                check("Third paragraph original." in prop_path.read_text(encoding="utf-8"), "Prefer Mine: Middle -> Left persisted proposal")
                check(" PREFER " in protocol.events_file().read_text(encoding="utf-8"), "events: PREFER emitted")

                # 8. Insert Below (copy_chunk without replacing target lines)
                # Keep git index (pane 2) aligned with the working base so 3-way diff stays minimal
                protocol.git_stage_text(str(repo), "report.md", "a\nB\nc\n")
                ctrl._poll_git_index()
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, "a\nb\nc\n")
                tab.textbuffer[1].set_text("a\nB\nc")
                wait_until(lambda: duo_meld._buffer_text(tab.textbuffer[0]) == "a\nb\nc\n")
                tab.refresh_comparison()
                wait_until(lambda: not tab.scheduler.tasks_pending())
                c_ins = list(tab.linediffer.pair_changes(0, 1))
                check(len(c_ins) == 1 and c_ins[0].start_a == 1 and c_ins[0].end_a == 2, f"insert: minimal chunk found ({c_ins})")
                tab.copy_chunk(0, 1, c_ins[0], copy_up=False)
                pump(0.15)
                check(duo_meld._buffer_text(tab.textbuffer[1]) == "a\nB\nb\nc\n", f"insert below: kept B and inserted b below ({duo_meld._buffer_text(tab.textbuffer[1])!r})")

                # 9. Word-by-word: two changed words in one line, mirror highlight, copy both ways + auto-advance
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, "alpha beta gamma delta\nsame\n")
                tab.textbuffer[1].set_text("alpha BETA gamma DELTA\nsame")
                wait_until(lambda: duo_meld._buffer_text(tab.textbuffer[0]).startswith("alpha beta"))
                pump(0.2)
                w_buf.place_cursor(w_buf.get_start_iter())
                tab.focus_pane = tab.textview[1]
                ch1 = ctrl.step_word(1, 1)
                check(ch1 is not None and ch1["b"] == ((0, 6), (0, 10)), f"words: selects first word BETA ({ch1})")
                check(ctrl.mirrored is not None and ctrl.mirrored["range"] == [0, 6, 0, 10], f"words: mirrored on Left ({ctrl.mirrored})")
                check(ctrl.copy_word(1, 0), "words: copy Middle -> Left succeeded")
                check(duo_meld._buffer_text(tab.textbuffer[0]).startswith("alpha BETA gamma delta"), "words: only BETA copied to Left")
                check(ctrl.mirrored is not None and ctrl.mirrored["mine"] == [0, 17, 0, 22], f"words: auto-advanced to DELTA ({ctrl.mirrored})")
                check(ctrl.copy_word(0, 1), "words: copy Left -> Middle succeeded")
                check(duo_meld._buffer_text(tab.textbuffer[1]).startswith("alpha BETA gamma delta"), "words: only delta copied to Middle")

                # 9b. Real Alt+Shift+Right key dispatch + manual sub-selection + padded table row
                padded_prop = "| ponudba v hrvaščini, odobrila Albina" + " " * 50 + "|\nsecond line prop\n"
                padded_work = "| ponudba v hrvaščini" + " " * 67 + "|\nsecond line orig"
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, padded_prop)
                tab.textbuffer[1].set_text(padded_work)
                wait_until(lambda: "odobrila Albina" in duo_meld._buffer_text(tab.textbuffer[0]))
                pump(0.2)
                # Select ONLY "odobrila" on Left pane (pane 0) and dispatch real Alt+Shift+Right
                buf0 = tab.textbuffer[0]
                s_off = padded_prop.index("odobrila")
                buf0.select_range(buf0.get_iter_at_line_offset(0, s_off), buf0.get_iter_at_line_offset(0, s_off + len("odobrila")))
                tab.textview[0].grab_focus()
                tab.focus_pane = tab.textview[0]
                ev_r = Gdk.EventKey()
                ev_r.type = Gdk.EventType.KEY_PRESS
                ev_r.window = tab.textview[0].get_window(Gtk.TextWindowType.TEXT)
                ev_r.keyval = Gdk.KEY_Right
                ev_r.state = Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SHIFT_MASK
                ev_r.hardware_keycode = 114
                check(not win.activate_key(ev_r), "Alt+Shift+Right: not hijacked by Meld window accelerator")
                tab.textview[0].event(ev_r)
                pump(0.15)
                work_after = duo_meld._buffer_text(tab.textbuffer[1])
                check(
                    "odobrila" in work_after and "Albina" not in work_after and "second line orig" in work_after,
                    f"Alt+Shift+Right: copied ONLY highlighted 'odobrila', not 'Albina' or line 2 ({work_after!r})",
                )

                # 10. Multi-step Undo/Redo across copies, typing, AND an intervening agent reload
                protocol.git_stage_text(str(repo), "report.md", "u1\nu2\nu3\n")
                ctrl._poll_git_index()
                tab.textbuffer[1].set_text("u1\nu2\nu3")
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, "U1\nu2\nU3\n")
                wait_until(lambda: duo_meld._buffer_text(tab.textbuffer[0]) == "U1\nu2\nU3\n")
                tab.refresh_comparison()
                wait_until(lambda: not tab.scheduler.tasks_pending())
                tab.undosequence.clear()
                uc = list(tab.linediffer.pair_changes(0, 1))
                check(len(uc) == 2, f"undo setup: 2 chunks ({len(uc)})")
                tab.replace_chunk(0, 1, uc[0])  # accept U1
                pump(0.15)
                # Agent reloads Left in between (must NOT break Working undo stack!)
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, "U1\nu2\nU3-v2\n")
                wait_until(lambda: "U3-v2" in duo_meld._buffer_text(tab.textbuffer[0]))
                wait_until(lambda: not tab.scheduler.tasks_pending())
                uc2 = list(tab.linediffer.pair_changes(0, 1))
                tab.replace_chunk(0, 1, uc2[0])  # accept U3-v2
                pump(0.15)
                check(duo_meld._buffer_text(tab.textbuffer[1]) == "U1\nu2\nU3-v2\n", "undo: both accepts applied")
                check(ctrl.undo() and duo_meld._buffer_text(tab.textbuffer[1]) == "U1\nu2\nu3\n", f"undo #1: undid 2nd accept ({duo_meld._buffer_text(tab.textbuffer[1])!r})")
                check(ctrl.undo() and duo_meld._buffer_text(tab.textbuffer[1]) == "u1\nu2\nu3\n", f"undo #2: undid 1st accept across agent reload ({duo_meld._buffer_text(tab.textbuffer[1])!r})")
                check(ctrl.redo() and duo_meld._buffer_text(tab.textbuffer[1]) == "U1\nu2\nu3\n", "redo #1: restored 1st accept")

                # 11. Git staging full suite: chunk Stage, Stage Agreed, Stage File, external git refresh
                tab.textbuffer[1].set_text("one\ntwo\nthree")
                tab.save_file(1)
                wait_until(lambda: doc_path.read_text(encoding="utf-8") == "one\ntwo\nthree\n")
                git(repo, "add", "report.md")
                git(repo, "commit", "-qm", "base-3")
                check(wait_until(lambda: duo_meld._buffer_text(tab.textbuffer[2]) == "one\ntwo\nthree\n"), "git: external commit refreshed Right pane")
                tab.textbuffer[1].set_text("one\nTWO\nTHREE")
                time.sleep(0.02)
                protocol.atomic_write_private(prop_path, "one\nTWO\nthree\n")
                wait_until(lambda: duo_meld._buffer_text(tab.textbuffer[0]) == "one\nTWO\nthree\n")
                wait_until(lambda: not tab.scheduler.tasks_pending())
                check(ctrl.stage_agreed(), "git: stage_agreed succeeded")
                idx_after_agreed, _ = protocol.git_index_text(str(repo), "report.md")
                check(idx_after_agreed == "one\nTWO\nthree\n", f"git: Stage Agreed staged only agreed line TWO ({idx_after_agreed!r})")
                check(doc_path.read_text(encoding="utf-8") == "one\ntwo\nthree\n", "git: Stage Agreed left file on disk untouched")

                # Stage remaining chunk via Middle -> Right push
                wait_until(lambda: not tab.scheduler.tasks_pending())
                chunks_12 = list(tab.linediffer.pair_changes(1, 2))
                check(len(chunks_12) >= 1, "git: unstaged diff THREE vs three present on Middle <-> Right")
                tab.replace_chunk(1, 2, chunks_12[0])
                pump(0.2)
                idx_after_push, _ = protocol.git_index_text(str(repo), "report.md")
                check(idx_after_push == "one\nTWO\nTHREE\n", f"git: push Middle -> Right staged THREE ({idx_after_push!r})")

                # Stage File stages whole Working text
                tab.textbuffer[1].set_text("ONE\nTWO\nTHREE\nFOUR")
                check(ctrl.stage_file(), "git: stage_file succeeded")
                idx_after_all, _ = protocol.git_index_text(str(repo), "report.md")
                check(idx_after_all == "ONE\nTWO\nTHREE\nFOUR\n", "git: Stage File staged entire Working buffer")

                # 12. Manual Save (Working -> SAVE manual right, Proposal -> SAVE manual left)
                def right_saves() -> int:
                    return protocol.events_file().read_text(encoding="utf-8").count(" SAVE manual right ")

                saves_before = right_saves()  # an earlier step saved too; its event must not end the wait
                tab.save_file(1)
                check(wait_until(lambda: right_saves() == saves_before + 1), "save: manual Save on Working emitted SAVE manual right")
                on_disk = doc_path.read_text(encoding="utf-8")
                check(on_disk == "ONE\nTWO\nTHREE\nFOUR\n", f"save: Working file written to disk ({on_disk!r})")
                tab.save_file(0)
                check(" SAVE manual left " in protocol.events_file().read_text(encoding="utf-8"), "save: manual Save on Proposal emitted SAVE manual left")

                # 13. Agent session jump button (hidden -> shown -> live takeover update)
                check(not wctrl.agent_jump_button.get_visible(), "session: jump button hidden when unregistered")
                protocol.write_session(str(doc_path), {
                    "app": "claude-code",
                    "label": "Claude (RAMS)",
                    "window_title": "RAMS",
                    "resource_class": "code",
                })
                check(
                    wait_until(lambda: wctrl.agent_jump_button.get_visible() and "Claude (RAMS)" in wctrl.agent_jump_button.get_label()),
                    f"session: jump button shown ({wctrl.agent_jump_button.get_label()})",
                )
                time.sleep(0.02)
                protocol.write_session(str(doc_path), {
                    "app": "codex",
                    "label": "Codex (turbo)",
                    "window_title": "Konsole",
                    "resource_class": "konsole",
                })
                check(
                    wait_until(lambda: "Codex (turbo)" in wctrl.agent_jump_button.get_label()),
                    f"session: jump button updated on takeover ({wctrl.agent_jump_button.get_label()})",
                )
                # `--session` on the command line: Duo Diff Edit validates and stores the reference itself
                sess_json = '{"app":"antigravity","label":"Antigravity (VS Code)","window_title":"Projects","resource_class":"code"}'
                opts = duo_meld.parse_cli([str(doc_path), "--session", sess_json])
                check(app.open_from_cli(opts.files, opts.proposal, opts.session_data) == 0, "cli: --session accepted")
                check(
                    wait_until(lambda: "Antigravity (VS Code)" in wctrl.agent_jump_button.get_label()),
                    f"session: --session registered jump button ({wctrl.agent_jump_button.get_label()})",
                )

                # `--proposal` outside .private/ is refused; another path inside it rebinds the open tab
                errors: list = []
                opts = duo_meld.parse_cli([str(doc_path), "--proposal", str(repo / "elsewhere.md")])
                check(
                    app.open_from_cli(opts.files, opts.proposal, opts.session_data, errors.append) == 2
                    and ctrl.proposal_path == prop_path and ".private" in "".join(errors),
                    f"cli: --proposal outside .private refused ({errors})",
                )
                alt_prop = repo / ".private" / "agent-x" / "report.proposal.md"
                alt_prop.parent.mkdir(parents=True, mode=0o700)
                alt_prop.write_text("# Report\n\nAlternative proposal.\n", encoding="utf-8")
                opts = duo_meld.parse_cli([str(doc_path), "--proposal", str(alt_prop)])
                check(app.open_from_cli(opts.files, opts.proposal, opts.session_data) == 0, "cli: --proposal inside .private accepted")
                check(
                    ctrl.proposal_path == alt_prop
                    and wait_until(lambda: "Alternative proposal." in duo_meld._buffer_text(tab.textbuffer[0])),
                    "cli: --proposal rebinds the open tab and reloads the Left pane",
                )
                opts = duo_meld.parse_cli([str(doc_path), "--proposal", str(prop_path)])
                app.open_from_cli(opts.files, opts.proposal, opts.session_data)
                check(ctrl.proposal_path == prop_path, "cli: --proposal switches back to the default proposal")

                # 14. Second launch on 200-line file preserves cursor & single tab; brings behind-tab forward
                long_txt = "\n".join(f"line {i}" for i in range(1, 201)) + "\n"
                tab.textbuffer[1].set_text(long_txt)
                tab.textbuffer[1].place_cursor(tab.textbuffer[1].get_iter_at_line(150))
                app.open_from_cli([str(doc_path)])
                pump(0.3)
                check(win.notebook.get_n_pages() == 1, "second pair: still 1 tab")
                check(tab.textbuffer[1].get_iter_at_mark(tab.textbuffer[1].get_insert()).get_line() == 150, "second pair: cursor stays on line 151")

                # 15. 2-pane mode outside git + behind-tab brought forward on a repeat launch
                app.open_from_cli([str(plain_doc)])
                check(wait_until(lambda: str(plain_doc) in wctrl.duo_tabs), "non-git: opened 2nd tab")
                plain_ctrl = wctrl.duo_tabs[str(plain_doc)]
                check(plain_ctrl.doc.num_panes == 2, f"non-git: 2-pane fallback active (got {plain_ctrl.doc.num_panes})")
                check(
                    wait_until(lambda: all(plain_ctrl.doc.textbuffer[i].get_language() and plain_ctrl.doc.textbuffer[i].get_language().get_id() == "markdown" for i in range(2))),
                    "non-git: Markdown syntax on both panes",
                )
                check(win.notebook.get_current_page() == win.notebook.page_num(plain_ctrl.doc), "behind-tab: plain tab is now active")
                app.open_from_cli([str(doc_path)])
                check(
                    wait_until(lambda: win.notebook.get_current_page() == win.notebook.page_num(tab)),
                    "behind-tab: repeat launch brought original diff tab to front",
                )
                check(tab.textbuffer[1].get_iter_at_mark(tab.textbuffer[1].get_insert()).get_line() == 150, "behind-tab: cursor still on line 151")

                # 16. Auto-opened Preview window (WebKit2 in same DuoApp) + bidirectional scroll sync
                import preview as md_preview
                if md_preview.webkit_available():
                    check(wait_until(lambda: wctrl.preview_win is not None and wctrl.preview_win.is_visible()), "preview: 2nd Gtk.Window auto-opened for .md file")
                    check(wctrl.preview_button.get_active(), "preview: header button active after auto-open")
                    check(len(app.get_windows()) == 2, f"preview: 2 windows in same DuoApp ({len(app.get_windows())})")
                    # Preview -> Meld scroll sync: jumping preview to line 80 moves Working pane
                    ctrl.scroll_working_to_line(0)
                    pump(0.1)
                    top_before = ctrl.working_top_line()
                    wctrl.preview_win.on_scroll_line(80)
                    pump(0.2)
                    top_after = ctrl.working_top_line()
                    check(top_after > top_before, f"preview -> meld scroll sync moved Working pane ({top_before} -> {top_after})")
                    # Preview zoom via Ctrl++ / Ctrl+- / Ctrl+0
                    check(wctrl.preview_win._on_key_press(None, make_key_event(Gdk.KEY_plus, Gdk.ModifierType.CONTROL_MASK)) is True, "preview: Ctrl++ handled")
                    check(abs(wctrl.preview_win.webview.get_zoom_level() - 1.1) < 0.02, f"preview: zoom increased to 1.1 ({wctrl.preview_win.webview.get_zoom_level():.2f})")
                    check(wctrl.preview_win._on_key_press(None, make_key_event(Gdk.KEY_0, Gdk.ModifierType.CONTROL_MASK)) is True, "preview: Ctrl+0 handled")
                    check(abs(wctrl.preview_win.webview.get_zoom_level() - 1.0) < 0.02, "preview: zoom reset to 1.0")
                    # Links: tooltip shows the address, an in-page link scrolls, an outside link opens outside
                    pw = wctrl.preview_win
                    link_md = "[ext](https://example.com/x) [int](#cilj)\n\n" + "".join(f"vrstica {i}\n\n" for i in range(200)) + '<p id="cilj">cilj</p>\n'
                    pw.update(str(doc_path), link_md)
                    pump(0.6)
                    opened = []
                    real_show = Gtk.show_uri_on_window
                    Gtk.show_uri_on_window = lambda win, uri, ts: opened.append(uri)
                    try:
                        pw._run_js("window.scrollTo(0,0); document.querySelector('a[href=\"#cilj\"]').click(); document.title = 'y' + Math.round(window.scrollY);")
                        check(wait_until(lambda: (pw.webview.get_title() or "").startswith("y") and pw.webview.get_title() != "y0"), f"preview: in-page link scrolls ({pw.webview.get_title()})")
                        pw._run_js("document.querySelector('a[href^=\"https\"]').click();")
                        check(wait_until(lambda: opened == ["https://example.com/x"]), f"preview: outside link opens outside ({opened})")
                    finally:
                        Gtk.show_uri_on_window = real_show

                    class _Hit:
                        def __init__(self, uri): self.uri = uri
                        def context_is_link(self): return self.uri is not None
                        def get_link_uri(self): return self.uri
                    pw._on_mouse_target(pw.webview, _Hit("https://example.com/x"), 0)
                    check(pw.webview.get_tooltip_text() == "https://example.com/x", "preview: hovering a link shows its address")
                    pw._on_mouse_target(pw.webview, _Hit(None), 0)
                    check(pw.webview.get_tooltip_text() is None, "preview: leaving the link hides the tooltip")
                    # Ctrl+F search in Preview (case-insensitive match count + Esc closes)
                    check(not pw.search_bar.get_search_mode(), "preview find: search bar closed initially")
                    check(pw._on_key_press(None, make_key_event(Gdk.KEY_f, Gdk.ModifierType.CONTROL_MASK)) is True, "preview find: Ctrl+F handled")
                    check(pw.search_bar.get_search_mode(), "preview find: Ctrl+F opens search bar")
                    pw.search_entry.set_text("VRSTICA 19")
                    pw._run_find()
                    check(
                        wait_until(lambda: pw.search_count_label.get_text() == "11"),
                        f"preview find: counted 11 matches for 'VRSTICA 19' (got {pw.search_count_label.get_text()!r})",
                    )
                    check(pw._on_key_press(None, make_key_event(Gdk.KEY_Escape)) is True, "preview find: Esc handled")
                    check(not pw.search_bar.get_search_mode() and pw.search_count_label.get_text() == "", "preview find: Esc closes search bar and clears count")
                    pw.update(str(doc_path), doc_path.read_text(encoding="utf-8"))
                    pump(0.3)

                    # Closing/hiding preview keeps main app alive and toggles button off
                    wctrl.preview_win.hide()
                    pump(0.1)
                    check(not wctrl.preview_button.get_active(), "preview: hiding preview unchecked header button")

                # 17. Table padding rebalance + Ctrl+Shift+Alt+Right word staging + table rows never wrap + keymask reset
                pad_left = "| Preizkus ustreznosti, odobrila Albina" + (" " * 42) + "| Primerjava stroška in kakovosti na enem opravilu" + (" " * 84) + "| Objava pomočnika |\n"
                pad_mid = "| Preizkus ustreznosti" + (" " * 59) + "| Primerjava stroška in kakovosti na enem opravilu" + (" " * 84) + "| Objava pomočnika |\n"
                tab.textbuffer[0].set_text(pad_left.rstrip("\n"))
                tab.textbuffer[1].set_text(pad_mid.rstrip("\n"))
                tab.textbuffer[2].set_text(pad_mid.rstrip("\n"))
                ctrl._persist_git_index()
                tab.textbuffer[1].set_modified(False)
                ctrl._refresh_table_nowrap(0)
                ctrl._refresh_table_nowrap(1)
                ctrl._refresh_table_nowrap(2)
                tab.refresh_comparison()
                pump(0.2)
                # The table row (200+ chars, wider than the pane) stays one visual line with its padding
                raw_mid = tab.textbuffer[1].get_text(tab.textbuffer[1].get_start_iter(), tab.textbuffer[1].get_end_iter(), False)
                check(raw_mid == pad_mid.rstrip("\n"), "table-wrap: table row text unchanged")
                row_start = tab.textbuffer[1].get_start_iter()
                check(row_start.has_tag(ctrl._table_tags[1]), "table-wrap: table row tagged duo-table-nowrap")
                row_end = tab.textbuffer[1].get_end_iter()
                y_start = tab.textview[1].get_iter_location(row_start).y
                y_end = tab.textview[1].get_iter_location(row_end).y
                check(y_start == y_end, f"table-wrap: table row wider than the pane does not soft-wrap (y {y_start} vs {y_end})")
                # Step 1: Shift+Alt+Right accepts ', odobrila Albina' Left -> Middle and marks green for Ctrl+Shift+Alt+Right
                check(ctrl.step_word(0, 1), "table-pad: step_word found ', odobrila Albina'")
                check(ctrl.copy_word(0, 1, active_pane=0), "table-pad: copy_word succeeded")
                pump(0.1)
                check(
                    duo_meld._buffer_text(tab.textbuffer[1]) == pad_left,
                    "table-pad: Working matches Proposal byte-for-byte after word copy (no phantom whitespace conflict)",
                )
                check(tab.textbuffer[1].get_modified(), "unsaved-guard: Working buffer marked modified after word accept")
                check(ctrl._pending_stage is not None, "word-stage: just-accepted fragment highlighted green ready for Ctrl+Shift+Alt+Right")
                pend = tuple(ctrl._iter_at(tab.textbuffer[1], p) for p in ctrl._pending_stage)
                pending_text = tab.textbuffer[1].get_text(*pend, True)
                for focus in (0, 1):
                    tab.focus_pane = tab.textview[focus]
                    ctrl.set_transfer_hint("stage-word")
                    span = ctrl.transfer_hint()[0].get(1)
                    framed = None if span is None else tab.textbuffer[1].get_text(span[0], span[1], True)
                    check(
                        framed == pending_text,
                        f"word-stage: from pane {focus} the frame shows what the key would stage ({framed!r})",
                    )
                    ctrl.set_transfer_hint(None)
                tags = [t for t in pend[0].get_tags() if t.props.underline_set]
                check(not tags, "word-stage: the ready fragment is not underlined, the frame marks the target")
                idx_before_stage, _ = protocol.git_index_text(str(repo), "report.md")
                check(idx_before_stage == pad_mid, "word-stage: git index unchanged until Ctrl+Shift+Alt+Right")
                # Step 2: Ctrl+Shift+Alt+Right stages that exact green fragment Middle -> Right into git index
                check(ctrl.stage_word(0), "word-stage: Ctrl+Shift+Alt+Right staged accepted fragment")
                pump(0.1)
                idx_after_word_stage, _ = protocol.git_index_text(str(repo), "report.md")
                check(idx_after_word_stage == pad_left, "word-stage: git index matches Working & Proposal byte-for-byte after fragment stage")
                check(ctrl._pending_stage is None, "word-stage: pending green highlight cleared after staging")
                # Header Stage button visibility (shown on 3-pane git tab, hidden on 2-pane non-git tab)
                check(wctrl.stage_button.get_visible(), "header: ✓ Stage button visible in 3-pane git tab")
                # Simulating stuck Shift keymask is cleared on window focus-out
                tab.keymask = 1
                wctrl._on_window_focus_out()
                check(tab.keymask == 0, "keymask: focus-out clears stuck Shift Delete (X) mode")

                # 18. Whole-block Alt+Right from Middle pane (Accept Left->Middle, then Stage Middle->Right)
                blk_left = "alpha proposal\nbeta same\n"
                blk_mid = "alpha working\nbeta same\n"
                tab.textbuffer[0].set_text(blk_left.rstrip("\n"))
                tab.textbuffer[1].set_text(blk_mid.rstrip("\n"))
                tab.textbuffer[2].set_text(blk_mid.rstrip("\n"))
                ctrl._persist_git_index()
                tab.refresh_comparison()
                pump(0.2)
                tab.textbuffer[1].place_cursor(tab.textbuffer[1].get_iter_at_line(0))
                # A word step first: it mirrors the change on the Left in yellow (duo-word-mirror)
                check(
                    ctrl.step_word(1, 1) is not None
                    and ctrl._tag_ranges(tab.textbuffer[0], ctrl._mirror_tags[0]),
                    "block: word step mirrors the change on the Left",
                )
                check(ctrl.push_block_right(1, stage_only=False), "block: Alt+Right from Middle accepted Left -> Middle")
                pump(0.1)
                check(duo_meld._buffer_text(tab.textbuffer[1]) == blk_left, "block: Working now matches Proposal")
                check(
                    not any(ctrl._tag_ranges(tab.textbuffer[i], ctrl._mirror_tags[i]) for i in range(3)),
                    "block: accepting the block clears the stale yellow mirror highlight on the Left",
                )
                check(ctrl.push_block_right(1, stage_only=True), "block: Ctrl+Alt+Right staged Middle -> Right")
                pump(0.1)
                idx_blk, _ = protocol.git_index_text(str(repo), "report.md")
                check(idx_blk == blk_left, "block: git index matches Working after Ctrl+Alt+Right")

                # 18b. An inserted empty line: Alt+Right from the line above it (where its gutter arrow sits)
                # and Shift+Alt+Right at the insertion point both copy the line break
                ins_left = "para one\n\nnext line\n"
                ins_mid = "para one\nnext line\n"
                for mode in ("block", "word"):
                    tab.textbuffer[0].set_text(ins_left)
                    tab.textbuffer[1].set_text(ins_mid)
                    tab.refresh_comparison()
                    pump(0.2)
                    tab.textbuffer[1].place_cursor(tab.textbuffer[1].get_iter_at_line(0 if mode == "block" else 1))
                    if mode == "block":
                        done = ctrl.push_block_right(1, stage_only=False)
                    else:
                        done = ctrl.copy_word(0, 1, active_pane=1)
                    pump(0.1)
                    check(
                        done and duo_meld._buffer_text(tab.textbuffer[1]) == ins_left,
                        f"empty line ({mode}): inserted empty line copied Left -> Middle",
                    )

                # 18b1. A selection is mapped by the blocks on screen. Here Meld shows Proposal line 4 as
                # unchanged (= Working line 4), while difflib would put it past the end of Working.
                tab.textbuffer[0].set_text("b\na\nc\nc")
                tab.textbuffer[1].set_text("a\ne\na\nc")
                tab.textbuffer[2].set_text("a\ne\na\nc")  # a differing third pane would merge the blocks
                tab.refresh_comparison()
                pump(0.6)
                buf_l = tab.textbuffer[0]
                buf_l.select_range(buf_l.get_iter_at_line(3), buf_l.get_end_iter())
                check(
                    ctrl._selection_block(0, 0, 1) is None,
                    "selection: a line shown as unchanged is nothing to transfer",
                )
                buf_l.place_cursor(buf_l.get_iter_at_line(0))

                # 18b2. A selection is copied as one block: exactly its lines, however many changes they span
                sel_left = "one L\ntwo L\nsame\nfour L\nfive L"
                sel_mid = "one M\ntwo M\nsame\nfour M\nfive M"
                for name, pane_sel, first, last, key, target, expected in (
                    ("Alt+Right, all", 0, 0, 4, "right", 1, sel_left),
                    ("Alt+Right, part", 0, 1, 3, "right", 1, "one M\ntwo L\nsame\nfour L\nfive M"),
                    ("Alt+Right from Middle", 1, 3, 4, "right", 1, "one M\ntwo M\nsame\nfour L\nfive L"),
                    ("Alt+Left", 1, 0, 0, "left", 0, "one M\ntwo L\nsame\nfour L\nfive L"),
                ):
                    tab.textbuffer[0].set_text(sel_left)
                    tab.textbuffer[1].set_text(sel_mid)
                    tab.refresh_comparison()
                    pump(0.2)
                    buf_sel = tab.textbuffer[pane_sel]
                    sel_end = buf_sel.get_iter_at_line(last)
                    sel_end.forward_to_line_end()
                    buf_sel.select_range(buf_sel.get_iter_at_line(first), sel_end)
                    done = ctrl.push_block_right(pane_sel) if key == "right" else ctrl.push_block_left(pane_sel)
                    pump(0.1)
                    got = duo_meld._buffer_text(tab.textbuffer[target])
                    check(done and got.rstrip("\n") == expected, f"selection ({name}): copied as one block ({got!r})")

                # 18b3. Held Alt / Shift+Alt: a frame around what the arrows would move replaces the cursor
                tab.textbuffer[0].set_text("same\nalpha NEW gamma\nsecond NEW line\nsame")
                tab.textbuffer[1].set_text("same\nalpha OLD gamma\nsecond OLD line\nsame")
                tab.textbuffer[2].set_text("same\nalpha OLD gamma\nsecond OLD line\nsame")
                ctrl._persist_git_index()
                tab.refresh_comparison()
                pump(0.6)
                tv1, b1h = tab.textview[1], tab.textbuffer[1]
                tab.focus_pane = tv1
                tv1.grab_focus()

                def key(keyval, state, pressed):
                    ev = Gdk.Event.new(Gdk.EventType.KEY_PRESS if pressed else Gdk.EventType.KEY_RELEASE)
                    ev.key.keyval, ev.key.state = keyval, state
                    wctrl._on_modifier_key(None, ev.key, pressed)
                    pump(0.1)

                def hint_text(pane=1):
                    span = ctrl.transfer_hint()[0].get(pane)
                    return None if span is None else tab.textbuffer[pane].get_text(span[0], span[1], True)

                alt, shift = Gdk.ModifierType.MOD1_MASK, Gdk.ModifierType.SHIFT_MASK
                none = Gdk.ModifierType(0)
                b1h.place_cursor(b1h.get_iter_at_line_offset(1, 7))
                key(Gdk.KEY_Alt_L, none, True)
                check(
                    hint_text() == "alpha OLD gamma\nsecond OLD line" and not tv1.get_cursor_visible(),
                    f"hint: Alt frames the changed block instead of the cursor ({hint_text()!r})",
                )
                check(
                    hint_text(0) == "alpha NEW gamma\nsecond NEW line" and ctrl.transfer_hint()[1] is None,
                    f"hint: Alt frames the other end too, either way ({hint_text(0)!r})",
                )
                key(Gdk.KEY_Shift_L, alt, True)
                check(
                    (hint_text(), hint_text(0)) == ("OLD", "NEW"),
                    f"hint: Shift+Alt frames the changed word at both ends ({hint_text()!r}, {hint_text(0)!r})",
                )
                key(Gdk.KEY_Shift_L, alt | shift, False)
                key(Gdk.KEY_Alt_L, alt, False)
                check(
                    not ctrl.transfer_hint()[0] and tv1.get_cursor_visible()
                    and ctrl._cursor_pos(1) == (1, 7),
                    "hint: releasing the keys brings the cursor back where it was",
                )
                b1h.place_cursor(b1h.get_iter_at_line(0))
                key(Gdk.KEY_Alt_L, none, True)
                check(hint_text() is None and tv1.get_cursor_visible(), "hint: nothing to transfer, the cursor stays")
                key(Gdk.KEY_Alt_L, alt, False)

                # 18b4. The mouse over a gutter arrow frames the block on both sides of it
                b1h.place_cursor(b1h.get_iter_at_line(0))
                gutter = next(
                    g for g in tab.actiongutter
                    if g.source_view is tab.textview[0] and g.target_view is tab.textview[1]
                )
                gutter.queue_draw()
                pump(0.4)
                x0, y0, x1, y1, _chunk = gutter.buttons[0]
                motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
                motion.motion.x, motion.motion.y = (x0 + x1) / 2, (y0 + y1) / 2
                motion.motion.window = gutter.get_window()
                check(not ctrl.hover_hint()[0], "hint: no frame before the mouse is on an arrow")
                gutter.emit("motion-notify-event", motion)
                pump(0.3)
                framed = {
                    pane: tab.textbuffer[pane].get_text(s, e, True) for pane, (s, e) in ctrl.hover_hint()[0].items()
                }
                check(
                    framed == {0: "alpha NEW gamma\nsecond NEW line", 1: "alpha OLD gamma\nsecond OLD line"}
                    and ctrl.hover_hint()[1] == 1,
                    f"hint: hovering an arrow frames source and sink, Middle is the sink ({framed})",
                )
                check(ctrl.hover_hint()[2] == duo_meld.FRAME_YELLOW, "hint: a proposal transfer is framed yellow")
                shapes = ctrl.arrow_shapes()
                check(
                    [(d, c) for _x, _y, d, c in shapes] == [(1, duo_meld.FRAME_YELLOW)],
                    f"arrow: hovering draws one yellow arrow pointing to Middle ({shapes})",
                )
                check(
                    all(max(p.get_pixels()) == 0 for g in tab.actiongutter for p in g.action_map.values())
                    and gutter.buttons,
                    "arrow: the other arrows are blank meanwhile, still clickable",
                )
                tick = ctrl._arrow_tick
                pump(0.4)
                check(ctrl._arrow_tick > tick, "arrow: it is animated")
                gutter.pointer_chunk = None
                ctrl._on_gutter_hover()
                pump(0.1)
                check(
                    not ctrl.arrow_shapes() and ctrl._arrow_timer is None
                    and all(max(p.get_pixels()) > 0 for g in tab.actiongutter for p in g.action_map.values()),
                    "arrow: leaving restores Meld's arrows and stops the animation",
                )
                key(Gdk.KEY_Alt_L, none, True)
                b1h.place_cursor(b1h.get_iter_at_line_offset(1, 7))
                ctrl._refresh_transfer_hint()
                pump(0.6)
                check(
                    sorted(d for _x, _y, d, _c in ctrl.arrow_shapes()) == [-1, 1],
                    f"arrow: Alt in Middle allows both directions, so both arrows ({ctrl.arrow_shapes()})",
                )
                key(Gdk.KEY_Alt_L, alt, False)
                check(not ctrl.arrow_shapes(), "arrow: releasing Alt removes it")

                # A frame is one polygon without lines between display rows; whole lines make a rectangle
                before = duo_meld._buffer_text(tab.textbuffer[1])
                tab.textbuffer[1].set_text("word " * 80)
                pump(0.4)
                wbuf, tv = tab.textbuffer[1], tab.textview[1]
                wrap = wbuf.get_start_iter()
                tv.forward_display_line(wrap)
                s, e = wrap.copy(), wrap.copy()
                s.backward_chars(10)
                e.forward_chars(10)
                def widths(outlines):
                    return [max(x for x, _y in o) - min(x for x, _y in o) for o in outlines]

                short = ctrl._frame_outlines(tv, s, e)
                check(
                    len(short) == 2 and all(w < 100 for w in widths(short)),
                    f"hint: two pieces that do not overlap stay two short boxes ({short})",
                )
                e3 = s.copy()
                tv.forward_display_line(e3)
                tv.forward_display_line(e3)
                e3.forward_chars(10)
                shaped = ctrl._frame_outlines(tv, s, e3)
                check(
                    len(shaped) == 1 and len(shaped[0]) == 8,
                    f"hint: a fragment over three rows is one eight-cornered polygon ({shaped})",
                )
                for name, end in (("buffer end", wbuf.get_end_iter()), ("newline", None)):
                    if end is None:
                        tab.textbuffer[1].set_text("word " * 80 + "\nnext\n")
                        pump(0.4)
                        end = wbuf.get_iter_at_line(1)
                    whole = ctrl._frame_outlines(tv, wbuf.get_start_iter(), end)
                    check(
                        len(whole) == 1 and len(whole[0]) == 4,
                        f"hint: a wrapped line up to the {name} is one rectangle ({whole})",
                    )
                tab.textbuffer[1].set_text("x" * 300)
                pump(0.4)
                broken = ctrl._span_rects(tv, *wbuf.get_bounds())
                row2 = wbuf.get_start_iter()
                tv.forward_display_line(row2)
                row2.backward_char()
                last = tv.get_iter_location(row2)
                end_x = tv.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, last.x + last.width, last.y)[0]
                check(
                    broken[0][0] + broken[0][2] == end_x,
                    f"hint: a row broken inside a word includes its last character ({broken[0]}, {end_x})",
                )
                tab.textbuffer[1].set_text(before)
                pump(0.3)

                # 18b5. Only the git index differs: the same Alt now frames in green; the git pane frames nothing
                middle = duo_meld._buffer_text(tab.textbuffer[1])
                tab.textbuffer[0].set_text(middle)
                tab.textbuffer[2].set_text(middle.replace("OLD", "STAGED"))
                tab.refresh_comparison()
                pump(0.6)
                b1h.place_cursor(b1h.get_iter_at_line_offset(1, 7))
                key(Gdk.KEY_Alt_L, none, True)
                check(
                    ctrl.transfer_hint()[2] == duo_meld.FRAME_GREEN and set(ctrl.transfer_hint()[0]) == {1, 2},
                    "hint: a transfer to the git index is framed green",
                )
                key(Gdk.KEY_Alt_L, alt, False)
                tv2 = tab.textview[2]
                tab.focus_pane = tv2
                tv2.grab_focus()
                tab.textbuffer[2].place_cursor(tab.textbuffer[2].get_iter_at_line_offset(1, 7))
                key(Gdk.KEY_Alt_L, none, True)
                check(not ctrl.transfer_hint()[0], "hint: Alt in the git pane transfers nothing, so frames nothing")
                key(Gdk.KEY_Alt_L, alt, False)
                ctrl.set_transfer_hint("stage-word")
                pump(0.2)
                check(
                    ctrl.transfer_hint()[1] == 1 and [d for _x, _y, d, _c in ctrl.arrow_shapes()] == [-1],
                    f"arrow: in the git pane Ctrl+Shift+Alt restores towards Middle ({ctrl.arrow_shapes()})",
                )
                ctrl.set_transfer_hint(None)
                tab.focus_pane = tv1
                tv1.grab_focus()

                # 18b6. After Shift+Alt+Right accepts a word the cursor stays on it: the arrow points at the
                # git index, and the same keys again stage it, from Middle and from the Proposal
                base = "same\nalpha OLD gamma\nsame\nsecond OLD line\nsame\n"
                for focus in (0, 1):
                    tab.textbuffer[0].set_text(base.replace("OLD", "NEW"))
                    tab.textbuffer[1].set_text(base)
                    tab.textbuffer[2].set_text(base)
                    ctrl._persist_git_index()
                    tab.refresh_comparison()
                    ctrl._clear_word_mirror()
                    ctrl._clear_pending_stage()
                    ctrl._clear_stage_tags()
                    pump(0.6)
                    tab.focus_pane = tab.textview[focus]
                    tab.textview[focus].grab_focus()
                    tab.textbuffer[focus].place_cursor(tab.textbuffer[focus].get_iter_at_line_offset(1, 7))
                    ctrl.set_transfer_hint("word")
                    ctrl.copy_word(0, 1, active_pane=focus)
                    pump(0.6)
                    shapes = [(d, c) for _x, _y, d, c in ctrl.arrow_shapes()]
                    check(
                        shapes == [(1, duo_meld.FRAME_GREEN)] and ctrl._cursor_pos(focus)[0] == 1,
                        f"accept: from pane {focus} the arrow turns to the git index on the same line ({shapes})",
                    )
                    check(ctrl.copy_word(0, 1, active_pane=focus), f"accept: from pane {focus} the same keys stage it")
                    pump(0.3)
                    staged, _ = protocol.git_index_text(str(repo), "report.md")
                    check(
                        "alpha NEW gamma" in staged and "second OLD line" in staged,
                        f"accept: from pane {focus} only the accepted word is in the git index ({staged!r})",
                    )
                    ctrl.set_transfer_hint(None)
                tab.focus_pane = tv1
                tv1.grab_focus()

                # 18c. Permanent word colours (pale yellow Proposal <-> Working)
                tab.textbuffer[0].set_text("alpha beta gamma\n")
                tab.textbuffer[1].set_text("alpha BETA gamma\n")
                tab.refresh_comparison()
                ctrl._clear_word_mirror()
                pump(0.5)
                b0, b1 = tab.textbuffer[0], tab.textbuffer[1]
                check(
                    b0.get_iter_at_line_offset(0, 7).has_tag(ctrl._perm_prop_tags[0])
                    and b1.get_iter_at_line_offset(0, 7).has_tag(ctrl._perm_prop_tags[1])
                    and not b1.get_iter_at_line_offset(0, 1).has_tag(ctrl._perm_prop_tags[1]),
                    "word colours: changed word pale yellow on Left and Middle, unchanged word plain",
                )
                tab.textview[1].grab_focus()
                tab.focus_pane = tab.textview[1]  # Xvfb has no window manager: focus-in may never arrive
                pump(0.1)
                b1.place_cursor(b1.get_iter_at_line_offset(0, 8))
                pump(0.1)
                check(
                    not ctrl.transfer_hint()[0] and not ctrl.hover_hint()[0],
                    "word colours: a plain cursor on a change draws no frame",
                )

                # 18d. After a transfer the colours are recomputed at once (same main-loop turn, no stale flash)
                tab.textbuffer[2].set_text("alpha BETA gamma\n")
                ctrl._persist_git_index()
                tab.refresh_comparison()
                pump(0.5)
                b1.place_cursor(b1.get_iter_at_line_offset(0, 8))
                check(ctrl.copy_word(0, 1, active_pane=1), "word colours: Shift+Alt+Right accepted 'beta'")
                b2 = tab.textbuffer[2]
                # No pump(): the check runs before GTK could draw a frame
                check(
                    not b0.get_iter_at_line_offset(0, 7).has_tag(ctrl._perm_prop_tags[0])
                    and not b1.get_iter_at_line_offset(0, 7).has_tag(ctrl._perm_prop_tags[1])
                    and b1.get_iter_at_line_offset(0, 7).has_tag(ctrl._perm_stage_tags[1])
                    and b2.get_iter_at_line_offset(0, 7).has_tag(ctrl._perm_stage_tags[2])
                    and ctrl._word_colors_timer is None,
                    "word colours: right after the transfer yellow is gone and the word is pale green on Middle and Right",
                )
                check(ctrl.stage_word(1), "word colours: Ctrl+Shift+Alt+Right staged 'beta'")
                check(
                    not b1.get_iter_at_line_offset(0, 7).has_tag(ctrl._perm_stage_tags[1])
                    and not b2.get_iter_at_line_offset(0, 7).has_tag(ctrl._perm_stage_tags[2]),
                    "word colours: right after staging the green is gone",
                )

                # 18d. Ctrl+Shift+Alt+Left: staged word Right -> Middle when Middle differs from both sides;
                # the agent's proposal on the Left stays untouched (no PREFER)
                csa = int(Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.MOD1_MASK)
                tab.textbuffer[0].set_text("one PROP two\n")
                tab.textbuffer[1].set_text("one work two\n")
                tab.textbuffer[2].set_text("one GIT two\n")
                ctrl._persist_git_index()
                pump(0.3)
                tab.focus_pane = tab.textview[1]
                b1.place_cursor(b1.get_iter_at_line_offset(0, 5))
                handled = ctrl._on_duo_key_press(tab.textview[1], make_key_event(Gdk.KEY_Left, csa), 1)
                check(
                    handled and duo_meld._buffer_text(b1) == "one GIT two\n"
                    and duo_meld._buffer_text(b0) == "one PROP two\n",
                    f"restore-word: Ctrl+Shift+Alt+Left copies the staged word Right -> Middle, Left unchanged "
                    f"({duo_meld._buffer_text(b0)!r}, {duo_meld._buffer_text(b1)!r})",
                )
                check(
                    protocol.events_file().read_text(encoding="utf-8").rstrip("\n").split("\n")[-1].split(" ")[1:3]
                    == ["RESTORE", "1-1"],
                    "restore-word: RESTORE 1-1 event emitted so the agent reviews the rejection",
                )
                tab.textbuffer[1].set_text("one work two\n")
                check(wait_until(lambda: len(list(tab.linediffer.pair_changes(2, 1))) >= 1), "restore-block: diff Right vs Middle computed")
                tab.replace_chunk(2, 1, list(tab.linediffer.pair_changes(2, 1))[0])
                pump(0.2)
                check(
                    duo_meld._buffer_text(b1) == "one GIT two\n"
                    and protocol.events_file().read_text(encoding="utf-8").rstrip("\n").split("\n")[-1].split(" ")[1:3]
                    == ["RESTORE", "1-1"],
                    "restore-block: Right -> Middle block copy emits RESTORE 1-1",
                )
                tab.textbuffer[1].set_text("one work two\n")
                tab.focus_pane = tab.textview[0]
                b0.place_cursor(b0.get_iter_at_line_offset(0, 5))
                handled = ctrl._on_duo_key_press(tab.textview[0], make_key_event(Gdk.KEY_Left, csa), 0)
                check(
                    handled and duo_meld._buffer_text(b0) == "one PROP two\n"
                    and duo_meld._buffer_text(b1) == "one work two\n",
                    "restore-word: Ctrl+Shift+Alt+Left from Left changes nothing (never a PREFER)",
                )

                # 18d2. A Middle word that differs from both sides is drawn half yellow (top), half green (bottom)
                import cairo
                ctrl._refresh_word_colors_now()
                pump(0.3)
                check(
                    b1.get_iter_at_line_offset(0, 5).has_tag(ctrl._both_tags[1])
                    and not b1.get_iter_at_line_offset(0, 1).has_tag(ctrl._both_tags[1]),
                    "both colours: word differing from Left and Right is marked, unchanged word is not",
                )
                tv1 = tab.textview[1]
                alloc = tv1.get_allocation()
                surf = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, alloc.width), max(1, alloc.height))
                scr = cairo.Context(surf)
                scr.set_source_rgb(1, 1, 1)
                scr.paint()
                tv1.draw(scr)
                surf.flush()
                (rx, ry, rw, rh), = ctrl._span_rects(
                    tv1, b1.get_iter_at_line_offset(0, 4), b1.get_iter_at_line_offset(0, 8)
                )
                data, stride = surf.get_data(), surf.get_stride()

                def px(x: int, y: int):
                    o = y * stride + x * 4  # RGB24 is BGRX in memory on little-endian
                    return (data[o + 2], data[o + 1], data[o])

                top, bottom = px(rx + 1, ry + 1), px(rx + 1, ry + rh - 2)
                check(
                    top == (0xfe, 0xf0, 0x8a) and bottom == (0xbb, 0xf7, 0xd0),
                    f"both colours: drawn yellow on top {top} and green below {bottom}",
                )
                darkest = min(sum(px(x, y)) for x in range(rx, rx + rw) for y in range(ry, ry + rh))
                check(darkest < 3 * 80, f"both colours: glyphs stay dark over both halves (darkest RGB sum {darkest})")

                # 18d3. Markdown link wrapping a multi-word phone number in an inserted Working line paints
                # both halves over the entire phone number — both normally AND when duo-stage-ready is active
                tab.textbuffer[0].set_text("| 3 | ALTUS+ | [+386 59 055 950](tel:+38659055950) |\n")
                tab.textbuffer[1].set_text("| 3 | ALTUS+ | +386 59 055 950 |\n")
                tab.textbuffer[2].set_text("")
                ctrl._persist_git_index()
                tab.refresh_comparison()
                ctrl._clear_word_mirror()
                ctrl._refresh_word_colors_now()
                pump(0.3)
                phone_s = b1.get_iter_at_line_offset(0, len("| 3 | ALTUS+ | "))
                phone_e = b1.get_iter_at_line_offset(0, len("| 3 | ALTUS+ | +386 59 055 950"))
                check(
                    phone_s.has_tag(ctrl._both_tags[1])
                    and b1.get_iter_at_line_offset(0, len("| 3 | ALTUS+ | +386 59 ")).has_tag(ctrl._both_tags[1]),
                    "phone link wrapper: entire '+386 59 055 950' in Working is marked duo-word-both",
                )
                ctrl._highlight_stage_ready((0, 0), (0, len("| 3 | ALTUS+ | +386 59 055 950 |")))
                pump(0.2)
                surf2 = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, alloc.width), max(1, alloc.height))
                scr2 = cairo.Context(surf2)
                scr2.set_source_rgb(1, 1, 1)
                scr2.paint()
                tv1.draw(scr2)
                surf2.flush()
                (prx, pry, prw, prh), = ctrl._span_rects(tv1, phone_s, phone_e)
                data2, stride2 = surf2.get_data(), surf2.get_stride()

                def px2(x: int, y: int):
                    o = y * stride2 + x * 4
                    return (data2[o + 2], data2[o + 1], data2[o])

                ptop, pbot = px2(prx + 1, pry + 1), px2(prx + 1, pry + prh // 2 + 2)
                check(
                    ptop == (0xfd, 0xe0, 0x47) and pbot == (0x4a, 0xde, 0x80),
                    f"phone link wrapper over duo-stage-ready: active yellow top {ptop} and active green bottom {pbot}",
                )
                pdark = min(sum(px2(x, y)) for x in range(prx, prx + prw) for y in range(pry, pry + prh))
                check(pdark < 3 * 80, f"phone link wrapper: glyphs stay dark over active two-half fill (darkest {pdark})")

                # 18e. Shift+Alt+Down: Middle stops at yellow AND green changes, Left only at yellow, Right only at
                # green; Alt+Down (Meld) from Middle visits every block; focus never leaves the pane
                def focus(i: int) -> None:
                    tab.textview[i].grab_focus()
                    tab.focus_pane = tab.textview[i]
                    pump(0.05)

                tab.textbuffer[0].set_text("one PROP\n\ntwo same\n\nthree PROP\n")
                tab.textbuffer[1].set_text("one work\n\ntwo same\n\nthree work\n")
                tab.textbuffer[2].set_text("one work\n\ntwo GIT\n\nthree work\n")
                ctrl._persist_git_index()
                tab.refresh_comparison()
                ctrl._clear_word_mirror()
                pump(0.5)
                down = make_key_event(Gdk.KEY_Down, Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SHIFT_MASK)
                for pane_nav, expected in ((1, ["proposal", "stage", "proposal"]), (0, ["proposal", "proposal", "proposal"]), (2, ["stage", "stage", "stage"])):
                    buf_nav = tab.textbuffer[pane_nav]
                    buf_nav.place_cursor(buf_nav.get_start_iter())
                    ctrl._last_step = None
                    focus(pane_nav)
                    seen = []
                    lines_nav = []
                    for _ in range(3):
                        ctrl._on_duo_key_press(tab.textview[pane_nav], down, pane_nav)
                        seen.append((ctrl.mirrored or {}).get("mode"))
                        lines_nav.append(ctrl._cursor_pos(pane_nav)[0])
                    check(
                        seen == expected and tab.focus_pane is tab.textview[pane_nav],
                        f"navigation: Shift+Alt+Down in pane {pane_nav} stops at {expected} on lines {lines_nav} ({seen}), focus stays",
                    )
                focus(1)
                b1.place_cursor(b1.get_start_iter())
                pump(0.1)
                blk_lines = []
                for _ in range(2):
                    tab.next_diff(Gdk.ScrollDirection.DOWN)
                    pump(0.1)
                    blk_lines.append(ctrl._cursor_pos(1)[0])
                check(blk_lines == [2, 4], f"navigation: Alt+Down in Middle visits the green block, then the yellow one ({blk_lines})")

                # 18f. After a transfer the keyboard focus stays in the pane it was in
                for pane_from, action in ((1, "word"), (0, "word"), (1, "block"), (0, "block"), (1, "stage")):
                    tab.textbuffer[0].set_text("alpha beta gamma\nsecond PROP line\n")
                    tab.textbuffer[1].set_text("alpha BETA gamma\nsecond work line\n")
                    tab.textbuffer[2].set_text("alpha BETA gamma\nsecond work line\n")
                    ctrl._persist_git_index()
                    tab.refresh_comparison()
                    ctrl._clear_word_mirror()
                    pump(0.3)
                    focus(pane_from)
                    buf_from = tab.textbuffer[pane_from]
                    buf_from.place_cursor(buf_from.get_iter_at_line_offset(0, 7))
                    pump(0.1)
                    if action == "word":
                        done = ctrl.copy_word(0, 1, active_pane=pane_from)
                    elif action == "block":
                        done = ctrl.push_block_right(pane_from)
                    else:
                        ctrl.copy_word(0, 1, active_pane=pane_from)
                        done = ctrl.stage_word(pane_from)
                    pump(0.2)
                    check(
                        done and tab.focus_pane is tab.textview[pane_from] and tab.textview[pane_from].is_focus(),
                        f"focus: after {action} transfer from pane {pane_from} focus stays in pane {pane_from}"
                        f" (done={done}, focus_pane={[i for i in range(3) if tab.focus_pane is tab.textview[i]]},"
                        f" is_focus={[tab.textview[i].is_focus() for i in range(3)]})",
                    )

                # 18g. Left pane (Proposal) colours only 2-way Proposal <-> Working differences,
                # never Meld's 3-way conflict union with Git; Middle and Right stay unchanged
                left_2way_prop = "header\nnew equal line A\nnew equal line B\nproposal differing line\nnew equal line C\nfooter\n"
                left_2way_work = "header\nnew equal line A\nnew equal line B\nworking differing line\nnew equal line C\nfooter\n"
                left_2way_git = "header\nold git line\nfooter\n"
                tab.textbuffer[0].set_text(left_2way_prop)
                tab.textbuffer[1].set_text(left_2way_work)
                tab.textbuffer[2].set_text(left_2way_git)
                ctrl._persist_git_index()
                tab.refresh_comparison()
                ctrl._clear_word_mirror()
                wait_until(lambda: not tab.scheduler.tasks_pending())
                pump(0.4)
                # Confirm Meld's 3-way Differ actually merged this into one conflict covering equal lines 1..5
                meld_3way_left = list(tab.linediffer.single_changes(0))
                check(
                    len(meld_3way_left) == 1 and meld_3way_left[0].tag == "conflict"
                    and meld_3way_left[0].start_a == 1 and meld_3way_left[0].end_a == 5,
                    f"left 2-way setup: Meld 3-way diff merged lines 1..5 into one conflict ({meld_3way_left})",
                )
                left_drawn = list(tab.textview[0].chunk_iter((0, tab.textbuffer[0].get_line_count() - 1)))
                mid_drawn = list(tab.textview[1].chunk_iter((0, tab.textbuffer[1].get_line_count() - 1)))
                right_drawn = list(tab.textview[2].chunk_iter((0, tab.textbuffer[2].get_line_count() - 1)))
                check(
                    len(left_drawn) == 1 and left_drawn[0].tag == "conflict"
                    and (left_drawn[0].start_a, left_drawn[0].end_a) == (3, 4),
                    f"left 2-way: textview[0] has only differing line 3, red like Middle ({left_drawn})",
                )
                check(
                    tab.chunkmap[0].chunks == left_drawn and tab.actiongutter[0].chunks == left_drawn,
                    f"left 2-way: chunkmap[0] and actiongutter[0] match 2-way chunks ({tab.chunkmap[0].chunks})",
                )
                check(
                    len(mid_drawn) == 1 and mid_drawn[0].tag == "conflict"
                    and (mid_drawn[0].start_a, mid_drawn[0].end_a) == (1, 5)
                    and len(right_drawn) == 1 and right_drawn[0].tag == "conflict"
                    and (right_drawn[0].start_a, right_drawn[0].end_a) == (1, 2),
                    f"left 2-way: Middle and Right panes keep Meld's 3-way conflict ({mid_drawn}, {right_drawn})",
                )
                # Pixel check: equal line 1 on Left has plain background matching line 0; line 3 is coloured;
                # Middle line 1 remains coloured.
                for idx in range(3):
                    tab.textbuffer[idx].place_cursor(tab.textbuffer[idx].get_end_iter())
                pump(0.1)

                def _line_bg_rgb(tv, line_no: int):
                    alloc_v = tv.get_allocation()
                    surf_v = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, alloc_v.width), max(1, alloc_v.height))
                    cr_v = cairo.Context(surf_v)
                    cr_v.set_source_rgb(1, 1, 1)
                    cr_v.paint()
                    tv.draw(cr_v)
                    surf_v.flush()
                    buf_v = tv.get_buffer()
                    it_v = buf_v.get_iter_at_line(line_no)
                    y_buf, h_buf = tv.get_line_yrange(it_v)
                    _wx, wy = tv.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, 0, y_buf + h_buf // 2)
                    sx = max(1, alloc_v.width - 10)
                    sy = max(0, min(alloc_v.height - 1, wy))
                    buf_bytes, st_v = surf_v.get_data(), surf_v.get_stride()
                    off = sy * st_v + sx * 4
                    return (buf_bytes[off + 2], buf_bytes[off + 1], buf_bytes[off])

                l_bg0 = _line_bg_rgb(tab.textview[0], 0)
                l_bg1 = _line_bg_rgb(tab.textview[0], 1)
                l_bg2 = _line_bg_rgb(tab.textview[0], 2)
                l_bg3 = _line_bg_rgb(tab.textview[0], 3)
                l_bg4 = _line_bg_rgb(tab.textview[0], 4)
                m_bg0 = _line_bg_rgb(tab.textview[1], 0)
                m_bg1 = _line_bg_rgb(tab.textview[1], 1)
                r_bg0 = _line_bg_rgb(tab.textview[2], 0)
                r_bg1 = _line_bg_rgb(tab.textview[2], 1)
                check(
                    l_bg1 == l_bg0 and l_bg2 == l_bg0 and l_bg4 == l_bg0 and l_bg3 != l_bg0,
                    f"left 2-way pixels: equal lines 1,2,4 uncoloured ({l_bg1},{l_bg2},{l_bg4} == {l_bg0}), line 3 coloured ({l_bg3})",
                )
                check(
                    m_bg1 != m_bg0 and r_bg1 != r_bg0,
                    f"left 2-way pixels: Middle and Right line 1 stay coloured ({m_bg1} != {m_bg0}, {r_bg1} != {r_bg0})",
                )
                tab.textbuffer[2].set_text(left_2way_work)
                tab.refresh_comparison()
                wait_until(lambda: not tab.scheduler.tasks_pending())
                pump(0.4)
                staged = list(tab.textview[0].chunk_iter((0, tab.textbuffer[0].get_line_count() - 1)))
                check(
                    [c.tag for c in staged] == ["replace"],
                    f"left 2-way: with the git index equal to Middle the block is blue again ({staged})",
                )

                # 18h. Markdown sticky headings (#..#### at top of scrolled pane, click jumps back)
                filler = "\n".join(f"body line {k}" for k in range(40))
                filler_tail = "\n".join(f"tail line {k}" for k in range(100))
                sticky_md = (
                    "# Naslov 1\n"
                    "```bash\n# komentar v kodi\n```\n"
                    f"{filler}\n"
                    "## Sekcija 2\n"
                    f"{filler}\n"
                    "### Podsekcija 3\n"
                    f"{filler}\n"
                    "#### Detajl 4\n"
                    f"{filler_tail}\n"
                )
                tab.textbuffer[0].set_text(sticky_md)
                tab.textbuffer[1].set_text(sticky_md)
                tab.textbuffer[2].set_text(sticky_md)
                ctrl._persist_git_index()
                ctrl._refresh_table_nowrap(0)
                ctrl._refresh_table_nowrap(1)
                ctrl._refresh_table_nowrap(2)
                tab.refresh_comparison()
                wait_until(lambda: not tab.scheduler.tasks_pending())
                pump(0.2)
                ctrl.scroll_working_to_line(0)
                pump(0.15)
                check(ctrl._compute_sticky_rows(1) == [], f"sticky headings: none at top of file ({ctrl._compute_sticky_rows(1)})")
                # Scroll past # Naslov 1 only (line 10)
                ctrl.scroll_working_to_line(10)
                pump(0.15)
                s1 = [h[2] for h in ctrl._compute_sticky_rows(1)]
                check(s1 == ["# Naslov 1"], f"sticky headings: 1 sticky row after scrolling past H1 ({s1})")
                # Scroll deep past #### Detajl 4 (line 145) -> all 4 # ## ### #### sticky, code comment ignored
                ctrl.scroll_working_to_line(145)
                pump(0.15)
                s4 = ctrl._compute_sticky_rows(1)
                check(
                    [h[2] for h in s4] == ["# Naslov 1", "## Sekcija 2", "### Podsekcija 3", "#### Detajl 4"],
                    f"sticky headings: 4 sticky rows #..#### when all 4 scrolled above viewport ({s4})",
                )
                # Render textview[1] to verify sticky overlay draws its surface background & divider line
                tv_s = tab.textview[1]
                alloc_s = tv_s.get_allocation()
                surf_s = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, alloc_s.width), max(1, alloc_s.height))
                cr_s = cairo.Context(surf_s)
                cr_s.set_source_rgb(1, 1, 1)
                cr_s.paint()
                tv_s.draw(cr_s)
                surf_s.flush()
                rh_s = ctrl._sticky_row_height(tv_s)
                sb, st_s = surf_s.get_data(), surf_s.get_stride()
                sx_s = max(1, alloc_s.width - 12)
                off_row = (rh_s // 2) * st_s + sx_s * 4
                off_line = (rh_s * 4 - 1) * st_s + sx_s * 4
                rgb_row = (sb[off_row + 2], sb[off_row + 1], sb[off_row])
                rgb_div = (sb[off_line + 2], sb[off_line + 1], sb[off_line])
                check(
                    rgb_row != (255, 255, 255) and rgb_div != rgb_row,
                    f"sticky headings pixels: overlay painted (row={rgb_row}, divider={rgb_div})",
                )
                # Click sticky row 1 (## Sekcija 2) -> jumps to Sekcija 2 with only H1 left sticky above it
                sec2_line = s4[1][0]
                ev_click = Gdk.EventButton()
                ev_click.type = Gdk.EventType.BUTTON_PRESS
                ev_click.button = 1
                ev_click.window = tv_s.get_window(Gtk.TextWindowType.TEXT)
                ev_click.x = 40.0
                ev_click.y = float(rh_s * 1 + rh_s // 2)
                clicked = ctrl._on_sticky_button_press(tv_s, ev_click, 1)
                pump(0.15)
                cur_after_click = ctrl._cursor_pos(1)[0]
                s_after_click = [h[2] for h in ctrl._compute_sticky_rows(1)]
                check(
                    clicked and cur_after_click == sec2_line and s_after_click == ["# Naslov 1"],
                    f"sticky headings click: jumped to Sekcija 2 line {sec2_line} (cursor={cur_after_click}, sticky={s_after_click})",
                )
                # Click sticky row 0 (# Naslov 1) -> jumps back to line 0 with 0 sticky rows
                ev_click0 = Gdk.EventButton()
                ev_click0.type = Gdk.EventType.BUTTON_PRESS
                ev_click0.button = 1
                ev_click0.window = tv_s.get_window(Gtk.TextWindowType.TEXT)
                ev_click0.x = 40.0
                ev_click0.y = float(rh_s // 2)
                clicked0 = ctrl._on_sticky_button_press(tv_s, ev_click0, 1)
                pump(0.15)
                check(
                    clicked0 and ctrl._cursor_pos(1)[0] == 0 and ctrl._compute_sticky_rows(1) == [],
                    f"sticky headings click: jumped to H1 line 0 (cursor={ctrl._cursor_pos(1)[0]}, sticky={ctrl._compute_sticky_rows(1)})",
                )

                # 19. Unsaved Working-pane recovery across SIGTERM/restart
                rec_doc = repo / "recover.md"
                rec_doc.write_text("# Disk baseline\n", encoding="utf-8")
                time.sleep(0.02)
                unsaved_txt = "# Disk baseline\nUnsaved work preserved across restart\n"
                check(protocol.write_recovery(str(rec_doc), unsaved_txt), "recovery: wrote private recovery file")
                rec_ctrl = wctrl.open_duo_pair(str(rec_doc))
                rec_ctrl.flush_recovery()  # a flush while the file is still loading must not delete the copy
                check(protocol.recovery_of(str(rec_doc)).exists(), "recovery: an unrestored copy survives a flush")
                check(
                    wait_until(lambda: duo_meld._buffer_text(rec_ctrl.doc.textbuffer[1]) == unsaved_txt),
                    "recovery: reopening file restored unsaved Working text",
                )
                check(rec_ctrl.doc.textbuffer[1].get_modified(), "recovery: restored Working buffer marked modified")
                rec_ctrl.doc.save_file(1)
                rec_path = protocol.recovery_of(str(rec_doc))
                check(
                    wait_until(lambda: rec_path is not None and not rec_path.exists()),
                    "recovery: manual save wrote disk and removed recovery file",
                )
                check(rec_doc.read_text(encoding="utf-8") == unsaved_txt, "recovery: saved text matches recovered edits")

                # Every parse of a language leaves its .lang files open (GtkSourceView with libxml2 2.15)
                def open_lang_files() -> int:
                    links = []
                    for fd in os.listdir("/proc/self/fd"):
                        try:
                            links.append(os.readlink(f"/proc/self/fd/{fd}"))
                        except OSError:
                            pass  # the descriptor of the listing itself
                    return sum("/language-specs/" in link for link in links)

                lang_before = open_lang_files()
                for _ in range(5):
                    rec_ctrl.doc.refresh_comparison()
                    pump(0.2)
                check(open_lang_files() == lang_before, f"languages: refreshes leave no files open ({lang_before} -> {open_lang_files()})")

                # 20. Commit button. The agent is played by the two shell blocks of SKILL.md, run as written there.
                skill = (ROOT / "plugin" / "skills" / "duo-diff-edit" / "SKILL.md").read_text(encoding="utf-8")
                blocks = re.findall(r"```bash\n(.*?)```", skill, re.S)
                watch_sh = next(b for b in blocks if "tail -n" in b)
                commit_sh = next(b for b in blocks if "GIT_INDEX_FILE" in b)
                com_doc = repo / "commit me.md"
                com_doc.write_text("one\ntwo\nthree\n", encoding="utf-8")
                foreign = repo / "foreign.md"
                foreign.write_text("foreign\n", encoding="utf-8")
                git(repo, "add", ".")
                git(repo, "commit", "-qm", "commit base")
                foreign.write_text("foreign staged\n", encoding="utf-8")
                git(repo, "add", "foreign.md")
                app.open_from_cli([str(com_doc)])
                com = wctrl.duo_tabs[str(com_doc)]
                cbuf = com.doc.textbuffer[1]
                wait_until(lambda: len(com._loaded_panes) == 3 and duo_meld._buffer_text(cbuf).startswith("one"))
                pump(0.3)
                env = {**os.environ, "F": str(com_doc), "R": str(repo), "E": str(protocol.events_file()),
                       "GIT_AUTHOR_NAME": "e2e", "GIT_AUTHOR_EMAIL": "e2e@example.invalid",
                       "GIT_COMMITTER_NAME": "e2e", "GIT_COMMITTER_EMAIL": "e2e@example.invalid"}

                def events() -> list:
                    log = protocol.events_file()
                    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
                    return [ln for ln in lines if ln.endswith(f" {com_doc}")]

                def agent_commits(line: str, message: str) -> None:
                    script = commit_sh.replace("<blob>", line.split()[2]).replace("<message>", message)
                    res = subprocess.run(["bash", "-c", script], env=env, cwd=repo, capture_output=True, text=True)
                    check(res.returncode == 0, f"commit: the skill's commit command succeeds ({res.stderr.strip()})")

                check(wctrl.commit_button.get_visible(), "commit: button shown for a file in git")
                wctrl.commit_button.clicked()
                check(wctrl.commit_button.get_label() == "Commit: nothing new" and not events(), "commit: nothing to commit, no event")

                # Unsaved text, nothing staged: saved first, whole file, one COMMIT line and no SAVE before it
                since = protocol.event_line("", "").split()[0]
                watcher = subprocess.Popen(["bash", "-c", watch_sh.replace("<time>", since)], env=env, stdout=subprocess.PIPE, text=True)
                cbuf.set_text("ONE\ntwo\nthree")
                wctrl.commit_button.clicked()
                check(wait_until(lambda: len(events()) == 1), "commit: the click on unsaved text sent one event")
                line = events()[0]
                check(" COMMIT " in line, f"commit: the event is COMMIT, not SAVE ({line})")
                check(com_doc.read_text(encoding="utf-8") == "ONE\ntwo\nthree\n", "commit: unsaved text was saved first")
                check("whole file" in wctrl.commit_button.get_label(), f"commit: request shown ({wctrl.commit_button.get_label()})")
                check(watcher.wait(timeout=10) == 0 and watcher.stdout.read().strip() == line, "commit: the skill's watcher woke on it")
                wctrl.commit_button.clicked()
                check(len(events()) == 1, "commit: a second click while waiting sends nothing")
                cbuf.set_text("ONE\ntwo\nthree\nwritten after the click")
                agent_commits(line, "Agent message")
                check(wait_until(lambda: wctrl.commit_button.get_label().startswith("✓ Commit ")), "commit: done is shown")
                check(wctrl.commit_button.get_tooltip_text().endswith(" Agent message"), f"commit: hash and message shown ({wctrl.commit_button.get_tooltip_text()})")
                check(git(repo, "show", "HEAD:commit me.md") == "ONE\ntwo\nthree\n", "commit: text written after the click stayed out")
                check(git(repo, "show", "--name-only", "--format=", "HEAD").split("\n")[0] == "commit me.md"
                      and git(repo, "diff", "--cached", "--name-only").split() == ["foreign.md"],
                      "commit: another file's staged change stayed staged and out of the commit")

                # Partly staged: only the staged text, the rest stays in Working
                cbuf.set_text("ONE\nTWO\nTHREE")
                check(wctrl.commit_button.get_label() == "⎇ Commit", "commit: the old outcome disappears when the text changes")
                protocol.git_stage_text(str(repo), "commit me.md", "ONE\nTWO\nthree\n")
                wctrl.commit_button.clicked()
                check(wait_until(lambda: len(events()) == 2), "commit: partly staged, request sent")
                check("staged only" in wctrl.commit_button.get_label(), f"commit: says only staged blocks go ({wctrl.commit_button.get_label()})")

                # No agent took it: say so, and let another click ask again
                com._commit_wait = (com._commit_wait[0], time.monotonic())
                check(wait_until(lambda: "no agent" in wctrl.commit_button.get_label()), "commit: no agent is reported")
                wctrl.commit_button.clicked()
                check(wait_until(lambda: len(events()) == 3), "commit: a click after that asks again")
                # The agent was busy meanwhile: a watcher started late still finds the request
                late = subprocess.run(["bash", "-c", watch_sh.replace("<time>", line.split()[0])], env=env, capture_output=True, text=True, timeout=10)
                check(late.stdout.strip() == events()[1], f"commit: a watcher armed late finds the missed request ({late.stdout.strip()})")
                agent_commits(events()[2], "Only the staged part")
                check(wait_until(lambda: "Only the staged part" in wctrl.commit_button.get_tooltip_text()), "commit: partial commit shown")
                check(git(repo, "show", "HEAD:commit me.md") == "ONE\nTWO\nthree\n", "commit: only the staged text was committed")
                check(com_doc.read_text(encoding="utf-8") == "ONE\nTWO\nTHREE\n", "commit: the unstaged change stayed in the file")

                # The file changed on disk under unsaved text: Meld asks, no commit is requested
                bars = len(shown_bars)
                com_doc.write_text("changed elsewhere\n", encoding="utf-8")
                # Meld learns of it from its file monitor; a save before that opens a modal error, which hangs the run
                check(wait_until(lambda: not cbuf.data.current_on_disk()), "commit: Meld noticed the change on disk")
                cbuf.set_text("mine")
                wctrl.commit_button.clicked()
                pump(0.3)
                check("not saved" in wctrl.commit_button.get_label() and len(events()) == 3, f"commit: failed save sends nothing ({wctrl.commit_button.get_label()})")
                del shown_bars[bars:]  # Meld's own question about the changed file belongs here

                app.open_from_cli([str(plain_doc)])
                pump(0.3)
                check(not wctrl.commit_button.get_visible(), "commit: no button outside git")
            except Exception as exc:
                import traceback
                traceback.print_exc()
                failures.append(f"exception: {exc}")
            finally:
                for c in list(app.duo_ctrl.duo_tabs.values()):
                    for b in c.doc.textbuffer[:c.doc.num_panes]:
                        b.set_modified(False)
                app.quit()
            return False

        def _on_activate(*_args):
            if not getattr(app, "_e2e_started", False):
                app._e2e_started = True
                GLib.timeout_add(300, _drive)

        app.connect("activate", _on_activate)
        app.run(["duo-diff-edit-e2e"])
        # Only Meld's own "identical" notice may appear; any warning ("changed on disk", read
        # errors, save conflicts, ...) over a Duo pane is a regression.
        allowed_bars = {"Files are identical"}
        unexpected = sorted({b for b in shown_bars if b not in allowed_bars})
        check(not unexpected, f"no unexpected Meld message bar during the whole run {unexpected}")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
        shutil.rmtree(plain_dir, ignore_errors=True)

    if failures or passed < 45:
        print(f"\nFAILED (passed={passed}, failures={len(failures)}): {failures}", file=sys.stderr)
        return 1
    print(f"\nALL {passed} E2E MELD CHECKS PASSED")
    return 0


if __name__ == "__main__":
    _reexec_under_xvfb()
    sys.exit(run_tests())
