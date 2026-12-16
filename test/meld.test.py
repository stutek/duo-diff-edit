#!/usr/bin/env python3
"""Unit tests for meld/protocol.py (mailbox, security, git index, word diff, agent sessions)."""
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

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

    def test_request_parsing_and_staleness(self):
        req = self.base / "req1"
        req.write_text("pair /tmp/a.md", encoding="utf-8")  # missing trailing newline
        self.assertIsNone(protocol.read_request_file(req))

        req.write_text("pair /tmp/a b.md\r\nrm -rf /\npair /tmp/bad\x07.md\ngit /tmp/b.md\n", encoding="utf-8")
        parsed = protocol.read_request_file(req)
        self.assertEqual(parsed, {"stale": False, "reqs": [("pair", "/tmp/a b.md"), ("git", "/tmp/b.md")]})

        big = self.base / "big"
        big.write_bytes(b"x" * (protocol.MAX_REQUEST_BYTES + 1))
        self.assertIsNone(protocol.read_request_file(big))

        link = self.base / "req-link"
        link.symlink_to(req)
        self.assertIsNone(protocol.read_request_file(link))

        old = time.time() - protocol.STALE_AFTER - 5
        os.utime(req, (old, old))
        self.assertEqual(protocol.read_request_file(req), {"stale": True, "reqs": []})

    def test_busy_staleness(self):
        sig = self.base / "busy"
        sig.write_text("", encoding="utf-8")
        self.assertTrue(protocol.is_busy(sig))
        old = time.time() - protocol.BUSY_STALE - 10
        os.utime(sig, (old, old))
        self.assertFalse(protocol.is_busy(sig))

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

    def test_diff_words(self):
        a = ["alpha beta gamma delta", "Same line"]
        b = ["alpha BETA gamma DELTA", "Same line"]
        changes = protocol.diff_words(a, b)
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[0]["a"], ((0, 6), (0, 10)))
        self.assertEqual(changes[0]["b"], ((0, 6), (0, 10)))
        self.assertEqual(changes[1]["a"], ((0, 17), (0, 22)))
        self.assertEqual(changes[1]["b"], ((0, 17), (0, 22)))

        # Trailing whitespace at end of line counts as a change
        tw = protocol.diff_words(["x y", "odgovori. "], ["x y", "odgovori."])
        self.assertEqual(len(tw), 1)
        self.assertEqual(tw[0]["a"], ((1, 9), (1, 10)))
        self.assertEqual(tw[0]["b"], ((1, 9), (1, 9)))

        # Insertion produces empty range on the other side
        ins = protocol.diff_words(["one two three"], ["one three"])
        self.assertEqual(len(ins), 1)
        self.assertEqual(ins[0]["b"][0], ins[0]["b"][1])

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


if __name__ == "__main__":
    unittest.main()
