#!/usr/bin/env python3
"""The Linux CI jobs locally in a container matching GitHub's ubuntu-latest runner: python3 scripts/ci-local.py [REV]

Checks commit REV (default HEAD) via git archive in a fresh container built from scripts/ci.Dockerfile
(Ubuntu 24.04, Node.js, Claude Code CLI, Meld, WebKit2GTK 4.1, python3-markdown-it, Xvfb).
"""
import pathlib
import re
import shutil
import subprocess
import sys

root = pathlib.Path(__file__).resolve().parent.parent
rev = sys.argv[1] if len(sys.argv) > 1 else 'HEAD'
ci = (root / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')


def pinned(pattern, what):
    m = re.search(pattern, ci)
    return m.group(1) if m else sys.exit(f'ci-local: {what} not found in .github/workflows/ci.yml')


node = pinned(r'node-version:\s*(\d+)', 'node-version')
claude = pinned(r'@anthropic-ai/claude-code@([\w.-]+)', 'the Claude Code version')
if not shutil.which('docker'):
    sys.exit('ci-local: needs Docker; skip once with git push --no-verify')
sha = subprocess.run(['git', 'rev-parse', '--short', f'{rev}^{{commit}}'], cwd=root, capture_output=True, text=True)
if sha.returncode:
    sys.exit(f'ci-local: {rev} is no commit')

image = f'duo-diff-edit-meld-ci:node{node}-claude{claude}'
print(f'== ci-local: {rev} ({sha.stdout.strip()}) in {image} (first build takes a few minutes)', flush=True)
with open(root / 'scripts' / 'ci.Dockerfile', 'rb') as dockerfile:
    if subprocess.run(['docker', 'build', '--pull', '-q', '-t', image, '--build-arg', f'NODE={node}',
                       '--build-arg', f'CLAUDE_CODE={claude}', '-'], stdin=dockerfile, stdout=subprocess.DEVNULL).returncode:
        sys.exit('ci-local: docker build failed')

jobs = '''set -e
mkdir src && tar -x -C src && cd src
echo "== job check"
/usr/bin/python3 scripts/check.py
echo "== job e2e"
/usr/bin/python3 scripts/e2e-meld.py
'''
archive = subprocess.Popen(['git', 'archive', rev], cwd=root, stdout=subprocess.PIPE)
run = subprocess.run(['docker', 'run', '--rm', '-i', '--shm-size=2g', '-e', 'CI=true', image, 'sh', '-c', jobs],
                     stdin=archive.stdout)
archive.stdout.close()
if archive.wait() or run.returncode:
    sys.exit(f'ci-local: failed on {rev}; fix it before the push (skip once with git push --no-verify)')
print(f'== ci-local: the Linux jobs of CI passed on {rev}')
