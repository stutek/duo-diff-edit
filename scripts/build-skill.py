#!/usr/bin/env python3
"""Build the stand-alone skill (SKILL.md with the Meld app inside): python3 scripts/build-skill.py [--out DIR]

Writes DIR/duo-diff-edit-skill-<version>.zip (default DIR: dist/). The archive holds one folder, duo-diff-edit/, for an
agent's skills folder: SKILL.md, meld/ (the app, GPL-2.0-or-later, its text in meld/LICENSE) and LICENSE (MIT, SKILL.md).
"""
import argparse
import json
import pathlib
import zipfile

root = pathlib.Path(__file__).resolve().parent.parent
NAME = 'duo-diff-edit'
APP_FILES = [
    'LICENSE',
    'README.md',
    'duo_meld.py',
    'icons/io.github.stutek.DuoDiffEdit.svg',
    'io.github.stutek.DuoDiffEdit.desktop',
    'preview.py',
    'protocol.py',
    'duo_win32.py',
]


def build(out: pathlib.Path) -> pathlib.Path:
    version = json.loads((root / 'plugin' / '.claude-plugin' / 'plugin.json').read_text(encoding='utf-8'))['version']
    files = {'SKILL.md': root / 'plugin' / 'skills' / NAME / 'SKILL.md', 'LICENSE': root / 'LICENSE'}
    files.update({f'meld/{f}': root / 'meld' / f for f in APP_FILES})
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f'{NAME}-skill-{version}.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, src in files.items():
            z.write(src, f'{NAME}/{name}')
    return archive


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', type=pathlib.Path, default=root / 'dist')
    print(build(ap.parse_args().out))
