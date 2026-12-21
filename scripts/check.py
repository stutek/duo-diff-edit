#!/usr/bin/env python3
"""Every check before a commit: python3 scripts/check.py [--e2e] [--tag vX.Y.Z]

1. version: plugin/.claude-plugin/plugin.json (and the tag, when given)
2. meld syntax: python3 -m py_compile on meld/protocol.py, meld/preview.py, meld/duo_meld.py
3. meld unit tests: python3 test/meld.test.py
4. plugin: claude plugin validate . and claude plugin test plugin (CLAUDE names the claude CLI, else PATH)
5. with --e2e: scripts/e2e-meld.py, the 3-pane Meld frontend on a virtual display (Linux, xvfb-run)
"""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys

root = pathlib.Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument('--e2e', action='store_true', help='also run the end-to-end Meld test on a virtual display (Linux)')
ap.add_argument('--tag', help='a release tag that must match the version, e.g. v0.3.0')
args = ap.parse_args()


def step(name, cmd, cwd=None):
    print(f'== {name}: {" ".join(map(str, cmd))}', flush=True)
    if subprocess.run(cmd, cwd=cwd or root).returncode:
        sys.exit(f'check failed: {name}')


plugin = json.loads((root / 'plugin' / '.claude-plugin' / 'plugin.json').read_text(encoding='utf-8'))
print(f"== version: plugin {plugin['version']}{f', tag {args.tag}' if args.tag else ''}")
if args.tag and args.tag != f"v{plugin['version']}":
    sys.exit('check failed: version (tag must match plugin/.claude-plugin/plugin.json)')

step('meld syntax', [
    sys.executable, '-m', 'py_compile',
    root / 'meld' / 'protocol.py',
    root / 'meld' / 'preview.py',
    root / 'meld' / 'duo_meld.py',
])
# VS Code launcher extension: the manifest declares the command and menus, the script parses
vs = json.loads((root / 'vscode' / 'package.json').read_text(encoding='utf-8'))
if [c['command'] for c in vs['contributes']['commands']] != ['duoDiffEdit.open']:
    sys.exit('check failed: vscode/package.json must declare exactly the command duoDiffEdit.open')
for menu in ('explorer/context', 'editor/title/context'):
    if not any(m['command'] == 'duoDiffEdit.open' for m in vs['contributes']['menus'].get(menu, [])):
        sys.exit(f'check failed: vscode/package.json lacks duoDiffEdit.open in menu {menu}')
node = shutil.which('node')
if not node:
    sys.exit('check failed: no node to syntax-check vscode/extension.js')
step('vscode extension syntax', [node, '--check', root / 'vscode' / 'extension.js'])

step('meld unit tests', [sys.executable, root / 'test' / 'meld.test.py'])

claude = os.environ.get('CLAUDE') or shutil.which('claude')
if not claude:
    sys.exit('check failed: no claude CLI (set CLAUDE to its path)')
step('plugin validate', [claude, 'plugin', 'validate', '.'])
# Claude Code 2.1.346 refuses `plugin test` in an untrusted folder (a fresh CI checkout): run it from the home folder
step('plugin test', [claude, 'plugin', 'test', str(root / 'plugin')], cwd=pathlib.Path.home())

if args.e2e:
    step('end-to-end meld', [sys.executable, root / 'scripts' / 'e2e-meld.py'])
print('all checks passed')
