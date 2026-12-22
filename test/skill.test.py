#!/usr/bin/env python3
"""Tests for the skill: a header strict YAML parsers accept, and a stand-alone archive that holds the whole app."""
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugin" / "skills" / "duo-diff-edit" / "SKILL.md"


class SkillTest(unittest.TestCase):
    def test_header_is_plain_yaml(self):
        header = SKILL.read_text(encoding="utf-8").split("---\n")[1]
        fields = dict(line.split(": ", 1) for line in header.splitlines())
        self.assertEqual(fields["name"], "duo-diff-edit")
        self.assertLessEqual(len(fields["description"]), 1024)
        for key, value in fields.items():   # an unquoted ": " or " #" breaks a strict YAML parser
            self.assertNotRegex(value, r": |:$| #|^[\"'\[{&*!|>%@`]", key)

    def test_archive_holds_every_app_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, ROOT / "scripts" / "build-skill.py", "--out", tmp], check=True,
                           stdout=subprocess.PIPE)
            (archive,) = pathlib.Path(tmp).glob("*.zip")
            with zipfile.ZipFile(archive) as z:
                names = set(z.namelist())
        tracked = subprocess.run(["git", "ls-files", "meld"], cwd=ROOT, check=True, stdout=subprocess.PIPE,
                                 text=True).stdout.split()
        self.assertEqual(names, {f"duo-diff-edit/{n}" for n in ["SKILL.md", "LICENSE", "meld/LICENSE", *tracked]})

    def test_skill_starts_the_bundled_app(self):
        self.assertTrue(re.search(r'^APP="<this skill\'s folder>/meld/duo_meld\.py"', SKILL.read_text(encoding="utf-8"), re.M))


if __name__ == "__main__":
    unittest.main()
