#!/usr/bin/env python3
"""Unit tests for meld/protocol.py (command line, proposal paths, security, git index, word diff, agent sessions)."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "meld"))
import protocol  # noqa: E402
import preview as md_preview  # noqa: E402


def git(cwd: pathlib.Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
        cwd=cwd,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ).stdout


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_private_dir_and_symlink_refused(self):
        d = self.base / "box"
        self.assertIsNone(protocol.prepare_private_dir(d))
        self.assertEqual(os.lstat(d).st_mode & 0o777, 0o700)

        link = self.base / "link"
        link.symlink_to(d)
        reason = protocol.prepare_private_dir(link)
        self.assertIsNotNone(reason)
        self.assertIn("symlink", reason)

    def test_safe_under_rejects_relative_and_traversal(self):
        b = self.base / "prop"
        self.assertIsNone(protocol.safe_under(b, "relative/path.md"))
        self.assertIsNone(protocol.safe_under(b, "/"))
        self.assertIsNone(protocol.safe_under(b, "/tmp/../etc/passwd"))
        self.assertIsNone(protocol.safe_under(b, "/tmp/bad\nline"))
        self.assertIsNone(protocol.safe_under(b, "/tmp/bad\x07bell.md"))
        ok = protocol.safe_under(b, "/home/user/notes a.md")
        self.assertEqual(ok, b / "home/user/notes a.md")

    def test_proposal_path_inside_git_ignored_private(self):
        repo = self.base / "proj"
        (repo / "docs").mkdir(parents=True)
        git(repo, "init", "-q")
        f = repo / "docs" / "a.md"
        f.write_text("x\n", encoding="utf-8")
        real = pathlib.Path(os.path.realpath(repo))

        # Not git-ignored yet: refused, so a proposal can never be committed
        path, err = protocol.resolve_proposal_path(str(f))
        self.assertIsNone(path)
        self.assertIn("not git-ignored", err)

        (repo / ".gitignore").write_text(".private/\n", encoding="utf-8")
        path, err = protocol.resolve_proposal_path(str(f))
        self.assertIsNone(err)
        self.assertEqual(path, real / ".private" / "duo-diff-edit" / "docs" / "a.md")

        ok, err = protocol.resolve_proposal_path(str(f), str(repo / ".private" / "me" / "a.md"))
        self.assertIsNone(err)
        self.assertEqual(ok, real / ".private" / "me" / "a.md")

        for bad in (str(repo / "a.proposal.md"), str(repo / ".private"), str(repo / ".private" / ".." / "x.md"),
                    "/tmp/elsewhere.md", str(repo / ".private" / "bad\nname.md")):
            p, err = protocol.resolve_proposal_path(str(f), bad)
            self.assertIsNone(p, bad)
            self.assertTrue(err, bad)

        # A symlink anywhere below the project root is refused (it could point outside the work tree)
        outside = self.base / "outside"
        outside.mkdir()
        (repo / ".private" / "link").parent.mkdir(parents=True, exist_ok=True)
        (repo / ".private" / "link").symlink_to(outside)
        p, err = protocol.resolve_proposal_path(str(f), str(repo / ".private" / "link" / "a.md"))
        self.assertIsNone(p)
        self.assertIn("symlink", err)

        # The proposal is created as a private copy (directories 0700, file 0600)
        protocol.ensure_proposal(str(f), path)
        self.assertEqual(path.read_text(encoding="utf-8"), "x\n")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(path.parent).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(path.parent.parent).st_mode & 0o777, 0o700)

    def test_proposal_path_outside_git(self):
        d = self.base / "plain"
        d.mkdir()
        f = d / "n.md"
        f.write_text("y\n", encoding="utf-8")
        path, err = protocol.resolve_proposal_path(str(f))
        self.assertIsNone(err)
        self.assertEqual(path, pathlib.Path(os.path.realpath(d)) / ".private" / "duo-diff-edit" / "n.md")

    def test_session_json_argument(self):
        s = protocol.parse_session_json('{"app":"claude","label":"Claude","pid":12,"url":"file:///etc/passwd"}')
        self.assertEqual(s["label"], "Claude")
        self.assertEqual(s["pid"], 12)
        self.assertNotIn("url", s)
        self.assertIsNone(protocol.parse_session_json("{not json"))
        self.assertIsNone(protocol.parse_session_json('"just a string"'))
        self.assertIsNone(protocol.parse_session_json("{}" + " " * protocol.MAX_SESSION_BYTES))

    def test_emit_event(self):
        ev = self.base / "events" / "saves"
        self.assertTrue(protocol.emit_event("SAVE manual right", "/home/simon/doc.md", ev))
        self.assertTrue(protocol.emit_event("PREFER 3-5", "/home/simon/doc.md", ev))
        lines = ev.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith(" SAVE manual right /home/simon/doc.md"))
        self.assertTrue(lines[1].endswith(" PREFER 3-5 /home/simon/doc.md"))

    def test_git_index_read_and_stage(self):
        repo = self.base / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        f = repo / "doc.md"
        f.write_text("# Title\n\nOriginal line.\n", encoding="utf-8")
        git(repo, "add", "doc.md")
        git(repo, "commit", "-qm", "init")

        info = protocol.git_info(str(f))
        self.assertIsNotNone(info)
        root, rel = info
        self.assertEqual(rel, "doc.md")

        txt, h1 = protocol.git_index_text(root, rel)
        self.assertEqual(txt, "# Title\n\nOriginal line.\n")
        self.assertTrue(len(h1) >= 7)

        # Stage new text into git index without changing working file on disk
        h2 = protocol.git_stage_text(root, rel, "# Title\n\nStaged line.\n")
        self.assertIsNotNone(h2)
        self.assertNotEqual(h1, h2)
        txt2, h2_check = protocol.git_index_text(root, rel)
        self.assertEqual(txt2, "# Title\n\nStaged line.\n")
        self.assertEqual(h2_check, h2)
        self.assertEqual(f.read_text(encoding="utf-8"), "# Title\n\nOriginal line.\n")

    def test_prepare_commit(self):
        repo = self.base / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        f, other = repo / "a[1].md", repo / "a1.md"  # the name is also a glob that matches the other file
        f.write_text("one\ntwo\n", encoding="utf-8")
        other.write_text("other\n", encoding="utf-8")
        root, rel = protocol.git_info(str(f))

        # No commit yet, untracked file: staged whole, and nothing else with it
        kind, entry = protocol.git_prepare_commit(root, rel)
        self.assertEqual((kind, entry), ("file", protocol.git_index_entry(root, rel)))
        self.assertEqual(git(repo, "ls-files").split(), ["a[1].md"])
        self.assertEqual(protocol.git_head_entry(root, rel), "")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "init")
        self.assertEqual(protocol.git_head_entry(root, rel), entry)
        self.assertTrue(protocol.git_last_commit(root, rel).endswith(" init"))

        self.assertEqual(protocol.git_prepare_commit(root, rel), ("nothing", ""))

        # Changed on disk, nothing staged: the whole file; another file's change stays out of the index
        f.write_text("ONE\nTWO\n", encoding="utf-8")
        other.write_text("changed\n", encoding="utf-8")
        self.assertEqual(protocol.git_prepare_commit(root, rel)[0], "file")
        self.assertEqual(protocol.git_index_text(root, rel)[0], "ONE\nTWO\n")
        self.assertEqual(git(repo, "diff", "--cached", "--name-only").split(), ["a[1].md"])

        # Partly staged: the index stays as the user left it
        protocol.git_stage_text(root, rel, "ONE\ntwo\n")
        self.assertEqual(protocol.git_prepare_commit(root, rel)[0], "staged")
        self.assertEqual(protocol.git_index_text(root, rel)[0], "ONE\ntwo\n")

        # `git add -N` stages no content, so the file goes whole
        new = repo / "new.md"
        new.write_text("new\n", encoding="utf-8")
        git(repo, "add", "-N", "new.md")
        self.assertEqual(protocol.git_prepare_commit(root, "new.md")[0], "file")

        # A file git ignores, and a merge in progress, are refused with a reason
        (repo / ".gitignore").write_text("secret.md\n", encoding="utf-8")
        (repo / "secret.md").write_text("x\n", encoding="utf-8")
        self.assertEqual(protocol.git_prepare_commit(root, "secret.md")[0], "error")
        (repo / ".git" / "MERGE_HEAD").write_text(git(repo, "rev-parse", "HEAD"), encoding="utf-8")
        self.assertEqual(protocol.git_prepare_commit(root, rel), ("error", "a merge is in progress"))

    def test_diff_words(self):
        a = ["alpha beta gamma delta", "Same line"]
        b = ["alpha BETA gamma DELTA", "Same line"]
        changes = protocol.diff_words(a, b)
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[0]["a"], ((0, 6), (0, 10)))
        self.assertEqual(changes[0]["b"], ((0, 6), (0, 10)))
        self.assertEqual(changes[1]["a"], ((0, 17), (0, 22)))
        self.assertEqual(changes[1]["b"], ((0, 17), (0, 22)))

        # A rewritten paragraph against unrelated lines is ONE change, not words scattered around
        # stray matches ("v", "na", "je"); a shared phrase of 3+ words between two links stays plain.
        sc = protocol.diff_words(
            ["Uvod: saj vas cenovne spremembe in nehotna poraba lahko zelo neprijetno presenetijo."],
            ["Uvod: zneski v evrih po tečaju ECB,", "", "* stane 200 USD na mesec in je v virih projekta ni."],
        )
        self.assertEqual(len(sc), 1)
        lk = protocol.diff_words(
            ["omogoča mejo ([vir](https://x.example/aaaaaaaaaaaaaaaa)), a to pomeni, da agent ne bo deloval ([vir](https://x.example/bbbbbbbbbbbbbbbb))."],
            ["omogoča mejo, a to pomeni, da agent ne bo deloval."],
        )
        self.assertEqual(len(lk), 2)

        # Trailing whitespace at end of line counts as a change
        tw = protocol.diff_words(["x y", "odgovori. "], ["x y", "odgovori."])
        self.assertEqual(len(tw), 1)
        self.assertEqual(tw[0]["a"], ((1, 9), (1, 10)))
        self.assertEqual(tw[0]["b"], ((1, 9), (1, 9)))

        # Insertion produces empty range on the other side
        ins = protocol.diff_words(["one two three"], ["one three"])
        self.assertEqual(len(ins), 1)
        self.assertEqual(ins[0]["b"][0], ins[0]["b"][1])

        # Whole inserted lines carry their line break, so an inserted empty line is not a zero-length span
        el = protocol.diff_words(["para", "", "next"], ["para", "next"])
        self.assertEqual(el, [{"a": ((1, 0), (2, 0)), "b": ((1, 0), (1, 0))}])
        # ... and at the end of the text the span takes the line break before the lines
        ee = protocol.diff_words(["a", "b", ""], ["a", "b"])
        self.assertEqual(ee, [{"a": ((1, 1), (2, 0)), "b": ((1, 1), (1, 1))}])

        # Aligned Markdown table padding spaces must NOT glue onto adjacent changed words
        t_a = ["| ponudba v hrvaščini" + " " * 90 + "|"]
        t_b = ["| ponudba v hrvaščini ali italijanščini" + " " * 72 + "|"]
        tc = protocol.diff_words(t_a, t_b)
        self.assertEqual(len(tc), 1)
        b0, b1 = tc[0]["b"]
        self.assertEqual(t_b[0][b0[1]:b1[1]], " ali italijanščini")

        # Uneven multi-line replace hunk still splits into word-level changes (not whole block)
        u_a = ["first OLD line", "extra line"]
        u_b = ["first NEW line"]
        uc = protocol.diff_words(u_a, u_b)
        self.assertTrue(any(u_a[c["a"][0][0]][c["a"][0][1]:c["a"][1][1]] == "OLD" for c in uc))

    def test_merge_agreed_into_index(self):
        merged, spans = protocol.merge_agreed_into_index(
            proposal_text="one\nTWO\nthree\n",
            working_text="one\nTWO\nTHREE\n",
            index_text="one\ntwo\nthree\n",
        )
        self.assertEqual(merged, "one\nTWO\nthree\n")
        self.assertEqual(spans, [(2, 2)])

    def test_session_reference_and_url_security(self):
        sdir = self.base / "sessions"
        f = "/home/simon/Projects/doc.md"
        protocol.write_session(f, {
            "app": "claude-code",
            "label": "Claude (RAMS)",
            "window_title": "2026-12-02-Delavnica-RAMS",
            "resource_class": "code",
            "pid": 4321,
            "url": "vscode://file/home/simon/Projects/doc.md",
        }, base=sdir)
        s = protocol.read_session(f, base=sdir)
        self.assertIsNotNone(s)
        self.assertEqual(s["label"], "Claude (RAMS)")
        self.assertEqual(s["url"], "vscode://file/home/simon/Projects/doc.md")
        js = protocol.build_kwin_raise_script(s)
        self.assertIn("2026-12-02-Delavnica-RAMS", js)
        self.assertIn("4321", js)

        # Unsafe URI schemes must be dropped silently
        self.assertFalse(protocol.is_safe_jump_url("file:///etc/passwd"))
        self.assertFalse(protocol.is_safe_jump_url("javascript:alert(1)"))
        self.assertFalse(protocol.is_safe_jump_url("vscode://ok\nrm -rf /"))
        protocol.write_session(f, {"label": "Bad", "url": "file:///bin/sh"}, base=sdir)
        s2 = protocol.read_session(f, base=sdir)
        self.assertNotIn("url", s2)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_kwin_raise_picks_workspace_segment_not_path_substring(self):
        """Several VS Code windows share one pid; a folder name inside another window's file path must not win."""
        wins = [
            {"resourceClass": "code_code", "pid": 77,
             "caption": "izvoz.md (/home/simon/Projects/Menopower/izvoz.md) - Menopower - Visual Studio Code"},
            {"resourceClass": "code_code", "pid": 77, "caption": "CV.md - JobHunt2026 - Visual Studio Code"},
            {"resourceClass": "code_code", "pid": 77, "caption": "Prijava - Projects - Visual Studio Code"},
            {"resourceClass": "konsole", "pid": 5, "caption": "Projects — Konsole"},
        ]

        def raised(session):
            js = protocol.build_kwin_raise_script(session)
            prog = (
                f"const workspace = {{ activeWindow: null, windowList: () => {json.dumps(wins)} }};\n"
                + js + "\nconsole.log(workspace.activeWindow ? workspace.activeWindow.caption : '');\n"
            )
            res = subprocess.run(["node", "-e", prog], stdout=subprocess.PIPE, text=True, check=True)
            return res.stdout.strip()

        self.assertEqual(raised({"window_title": "Projects", "resource_class": "code"}),
                         "Prijava - Projects - Visual Studio Code")
        self.assertEqual(raised({"window_title": "Projects", "resource_class": "code", "pid": 77}),
                         "Prijava - Projects - Visual Studio Code")
        self.assertEqual(raised({"window_title": "JobHunt2026", "resource_class": "code"}),
                         "CV.md - JobHunt2026 - Visual Studio Code")
        self.assertEqual(raised({"window_title": "Projects", "resource_class": "konsole"}), "Projects — Konsole")
        # Substring fallback still works when no caption segment matches exactly
        self.assertEqual(raised({"window_title": "Job", "resource_class": "code"}),
                         "CV.md - JobHunt2026 - Visual Studio Code")

    def test_preview_markdown_line_mapping(self):
        md = (
            "---\n"
            "title: Test\n"
            "---\n"
            "\n"
            "# Heading\n"
            "\n"
            "| Col A | Col B |\n"
            "| ----- | ----- |\n"
            "| val 1 | val 2 |\n"
        )
        body, offset = md_preview.strip_frontmatter(md)
        self.assertEqual(offset, 3)
        self.assertTrue(body.startswith("\n# Heading"))
        html = md_preview.render_markdown_body(md)
        self.assertIn('<h1 data-line="4">Heading</h1>', html)
        self.assertIn('<table data-line="6">', html)
        self.assertIn('<tr data-line="8">', html)
        full = md_preview.build_preview_html(html, "Test")
        self.assertIn("__duoScrollToLine", full)
        self.assertIn("__duoUpdateBody", full)
        self.assertIn("margin: 0 auto;", full)
        self.assertIn("table-layout: fixed;", full)
        self.assertIn("<colgroup>", html)

        # Balanced column calculation: compact numeric col + sqrt-weighted prose, ignoring hidden URLs
        tbl_md = (
            "| # | Short | Long column with hidden link |\n"
            "| --: | --- | --- |\n"
            "| 1 | Brief | Detailed explanation with a [vir](https://example.com/very/long/url/that/must/not/skew/column/widths/at/all) |\n"
            "| 2 | Brief | Another detailed row describing trade-offs and risks |\n"
        )
        # An empty anchor that opens a list paragraph moves onto the paragraph (WebKit list number)
        anchor_html = md_preview.render_markdown_body('1. <a id="p1"></a>**Item.** Text\n\n   * sub\n')
        self.assertIn('<p data-line="0" id="p1"><strong>Item.</strong>', anchor_html)
        self.assertNotIn('<a id="p1"></a>', anchor_html)

        tbl_html = md_preview.render_markdown_body(tbl_md)
        self.assertIn("<colgroup>", tbl_html)
        widths = md_preview.compute_table_col_widths([
            ["#", "Short", "Long column"],
            ["1", "Brief", "Detailed explanation with a (vir)"],
            ["2", "Brief", "Another detailed row describing trade-offs and risks"],
        ])
        self.assertEqual(len(widths), 3)
        self.assertAlmostEqual(sum(widths), 100.0, places=1)
        self.assertLessEqual(widths[0], 6.0)      # '#' stays compact
        self.assertGreater(widths[2], widths[1])  # prose column wider than short column

    def test_markdown_table_lines(self):
        text = "\n".join([
            "| Datum        | Opis |",   # 0 table
            "| ------------ | ---: |",   # 1 table
            "prose with a | pipe",      # 2 not a row
            "```",                      # 3 fence
            "| inside code |",          # 4 code, not a table
            "```",                      # 5
            "  | indented row |",       # 6 table
        ])
        self.assertEqual(protocol.markdown_table_lines(text), [0, 1, 6])

    def test_map_line_range_follows_given_blocks(self):
        old, new = ["b", "a", "c", "c"], ["a", "e", "a", "c"]
        # The blocks of a diff that keeps old[1] = new[0] and old[3] = new[3].
        blocks = [("delete", 0, 1, 0, 0), ("replace", 2, 3, 1, 3)]
        ops = protocol.opcodes_from_chunks(blocks, len(old), len(new))
        self.assertEqual(ops[-1], ("equal", 3, 4, 3, 4))
        self.assertEqual(protocol.map_line_range(old, new, 3, 4, ops), (3, 4))

    def test_map_line_range(self):
        old = ["same", "a1", "a2", "a3", "a4", "tail"]
        new = ["same", "b1", "b2", "tail"]
        m = protocol.map_line_range
        self.assertEqual(m(old, new, 0, 6), (0, 4))  # everything selected
        self.assertEqual(m(old, new, 1, 3), (1, 3))  # head of a changed block: pairs by offset
        self.assertEqual(m(old, new, 3, 5), (3, 3))  # its tail beyond the shorter side: nothing there
        self.assertEqual(m(old, new, 2, 5), (2, 3))  # up to the block's end takes the rest
        self.assertEqual(m(new, old, 2, 3), (2, 5))
        self.assertEqual(m(["x", "y"], ["x", "added", "y"], 0, 1), (0, 2))  # insertion at the end of the range
        self.assertEqual(m(["x", "y"], ["x", "added", "y"], 1, 2), (1, 3))  # insertion at its start
        self.assertEqual(m(["x"], ["x", "added"], 0, 1), (0, 2))  # insertion at end of file

    def test_table_padding_adjustment(self):
        # Exact regression from line 24: inserting ", odobrila Albina" (+17 chars) shrinks
        # trailing cell padding 59 -> 42 so Left and Middle become byte-for-byte identical.
        left = "| Preizkus ustreznosti, odobrila Albina" + (" " * 42) + "| Primerjava |"
        mid = "| Preizkus ustreznosti" + (" " * 59) + "| Primerjava |"
        ins_col = len("| Preizkus ustreznosti")
        adj = protocol.table_padding_adjustment(left, mid, ins_col, ins_col, ", odobrila Albina")
        self.assertIsNotNone(adj)
        p0, p1, spaces = adj
        patched = mid[:p0] + spaces + mid[p1:]
        patched = patched[:ins_col] + ", odobrila Albina" + patched[ins_col:]
        self.assertEqual(patched, left)

        # Reverse copy (deleting ", odobrila Albina", -17 chars) grows padding 42 -> 59
        del_start = len("| Preizkus ustreznosti")
        del_end = del_start + len(", odobrila Albina")
        adj_rev = protocol.table_padding_adjustment(mid, left, del_start, del_end, "")
        self.assertIsNotNone(adj_rev)
        p0, p1, spaces = adj_rev
        patched_rev = left[:p0] + spaces + left[p1:]
        patched_rev = patched_rev[:del_start] + patched_rev[del_end:]
        self.assertEqual(patched_rev, mid)

        # Mid-cell word replacement keeps trailing cell padding aligned
        a = "| Nov opis projekta            | B |"
        b = "| Star opis projekta           | B |"
        adj_mid = protocol.table_padding_adjustment(a, b, 2, 6, "Nov")
        self.assertIsNotNone(adj_mid)
        p0, p1, spaces = adj_mid
        patched_mid = b[:p0] + spaces + b[p1:]
        patched_mid = patched_mid[:2] + "Nov" + patched_mid[6:]
        self.assertEqual(patched_mid, a)

        # Compact (unpadded) table or plain prose must NOT be altered
        self.assertIsNone(protocol.table_padding_adjustment("| a | b |", "| ab | b |", 2, 4, "a"))
        self.assertIsNone(protocol.table_padding_adjustment("hello world", "hello earth", 6, 11, "world"))

    def test_recovery_write_read_staleness_and_clear(self):
        rdir = self.base / "recovery"
        doc = self.base / "notes.md"
        doc.write_text("original on disk\n", encoding="utf-8")
        # Write newer unsaved recovery
        time.sleep(0.02)
        self.assertTrue(protocol.write_recovery(str(doc), "unsaved edits\n", base=rdir))
        rec_path = protocol.recovery_of(str(doc), base=rdir)
        self.assertIsNotNone(rec_path)
        self.assertEqual(os.stat(rec_path).st_mode & 0o777, 0o600)
        self.assertEqual(protocol.read_recovery(str(doc), base=rdir), "unsaved edits\n")

        # If disk file is updated externally AFTER recovery, it is not restored but the text is kept
        time.sleep(0.02)
        doc.write_text("externally updated\n", encoding="utf-8")
        self.assertIsNone(protocol.read_recovery(str(doc), base=rdir))
        self.assertFalse(rec_path.exists())
        kept = pathlib.Path(f"{rec_path}.superseded")
        self.assertEqual(kept.read_text(encoding="utf-8"), "unsaved edits\n")

        # A copy left in the old place moves over with its time, so staleness still works
        old = self.base / "old-recovery"
        self.assertTrue(protocol.write_recovery(str(doc), "from before the move\n", base=old))
        old_time = protocol.recovery_of(str(doc), base=old).stat().st_mtime_ns
        self.assertEqual(protocol.migrate_recovery(old=old, new=rdir), 1)
        self.assertEqual(rec_path.stat().st_mtime_ns, old_time)
        self.assertFalse(protocol.recovery_of(str(doc), base=old).exists())
        self.assertEqual(protocol.read_recovery(str(doc), base=rdir), "from before the move\n")
        with unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.base / "state")}):
            self.assertEqual(protocol.recovery_dir(), self.base / "state" / "duo-diff-edit-recovery")

        # Clear removes recovery file cleanly
        time.sleep(0.02)
        self.assertTrue(protocol.write_recovery(str(doc), "more edits\n", base=rdir))
        protocol.clear_recovery(str(doc), base=rdir)
        self.assertFalse(rec_path.exists())

    def test_markdown_sticky_headings(self):
        md = (
            "---\n"
            "# frontmatter comment ignored\n"
            "title: Test\n"
            "---\n"
            "# Naslov 1\n"
            "uvod\n"
            "```bash\n"
            "# komentar v kodi ni naslov\n"
            "```\n"
            "## Sekcija 2 ##\n"
            "tekst\n"
            "### Podsekcija 3\n"
            "tekst\n"
            "#### Detajl 4\n"
            "tekst\n"
            "##### Globoko 5\n"
            "tekst\n"
            "## Sekcija 2b\n"
            "konec\n"
        )
        headings = protocol.parse_markdown_headings(md)
        self.assertEqual(
            headings,
            [
                (4, 1, "# Naslov 1"),
                (9, 2, "## Sekcija 2"),
                (11, 3, "### Podsekcija 3"),
                (13, 4, "#### Detajl 4"),
                (15, 5, "##### Globoko 5"),
                (17, 2, "## Sekcija 2b"),
            ],
        )

        # Simulate 20px per line, row_height = 20px
        line_y = lambda ln: float(ln * 20)
        # At line 4 (Naslov 1 at top edge y=80): nothing sticky yet
        self.assertEqual(protocol.sticky_headings_for_scroll(headings, line_y, 80, 20), [])
        # Scrolled 1px past Naslov 1: only Naslov 1 is sticky
        self.assertEqual(
            [h[2] for h in protocol.sticky_headings_for_scroll(headings, line_y, 81, 20)],
            ["# Naslov 1"],
        )
        # Scrolled deep inside Detajl 4 / Globoko 5 (y=280..310): all 4 levels #..#### sticky, ##### capped
        self.assertEqual(
            [h[2] for h in protocol.sticky_headings_for_scroll(headings, line_y, 260, 20)],
            ["# Naslov 1", "## Sekcija 2", "### Podsekcija 3", "#### Detajl 4"],
        )
        # As Sekcija 2b (line 17, y=340) approaches from below at vscroll=270 (widget y=70 < 4*20=80),
        # deeper stale child Detajl 4 pops so Sekcija 2b is never obscured
        self.assertEqual(
            [h[2] for h in protocol.sticky_headings_for_scroll(headings, line_y, 270, 20)],
            ["# Naslov 1", "## Sekcija 2", "### Podsekcija 3"],
        )
        # Once Sekcija 2b crosses slot 1 (y=340 < 321 + 20 = 341), it replaces Sekcija 2
        self.assertEqual(
            [h[2] for h in protocol.sticky_headings_for_scroll(headings, line_y, 321, 20)],
            ["# Naslov 1", "## Sekcija 2b"],
        )

    def test_diff_words_folds_markdown_link_wrapper(self):
        # Regression (line 115): Markdown link wrapping a 4-word phone number must be ONE change
        a = ["| 3 | ALTUS+ | [+386 59 055 950](tel:+38659055950) |"]
        b = ["| 3 | ALTUS+ | +386 59 055 950 |"]
        ch = protocol.diff_words(a, b)
        self.assertEqual(len(ch), 1)
        self.assertEqual(a[0][ch[0]["a"][0][1]:ch[0]["a"][1][1]], "[+386 59 055 950](tel:+38659055950)")
        self.assertEqual(b[0][ch[0]["b"][0][1]:ch[0]["b"][1][1]], "+386 59 055 950")

        # Symmetric reverse (Working wraps plain text into a link)
        ch_rev = protocol.diff_words(b, a)
        self.assertEqual(len(ch_rev), 1)
        self.assertEqual(b[0][ch_rev[0]["a"][0][1]:ch_rev[0]["a"][1][1]], "+386 59 055 950")
        self.assertEqual(a[0][ch_rev[0]["b"][0][1]:ch_rev[0]["b"][1][1]], "[+386 59 055 950](tel:+38659055950)")

        # Email link wrapper
        ea = ["Contact [info@foo.si](mailto:info@foo.si) now"]
        eb = ["Contact info@foo.si now"]
        ech = protocol.diff_words(ea, eb)
        self.assertEqual(len(ech), 1)
        self.assertEqual(eb[0][ech[0]["b"][0][1]:ech[0]["b"][1][1]], "info@foo.si")

        # Shared multi-word phrase between two separate links must NOT be folded
        sa = ["[one link](u1) alpha beta gamma delta [two link](u2)"]
        sb = ["one link alpha beta gamma delta two link"]
        sch = protocol.diff_words(sa, sb)
        self.assertEqual(len(sch), 2)
        self.assertEqual(sb[0][sch[0]["b"][0][1]:sch[0]["b"][1][1]], "one link")
        self.assertEqual(sb[0][sch[1]["b"][0][1]:sch[1]["b"][1][1]], "two link")


if __name__ == "__main__":
    unittest.main()
