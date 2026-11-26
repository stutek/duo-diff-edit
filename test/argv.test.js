// Unit tests of vscode/argv.js: node --test test/
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const argv = require('../vscode/argv');

const ID = 'stutek.duo-diff-edit';

test('argvPath: points to ~/.vscode/argv.json', () => {
  assert.equal(argv.argvPath('/home/me'), path.join('/home/me', '.vscode', 'argv.json'));
});

test('hasProposedApi: detects enabled and missing entries in JSONC', () => {
  assert.equal(argv.hasProposedApi(`{\n\t// comment\n\t"enable-proposed-api": ["${ID}"],\n}`, ID), true);
  assert.equal(argv.hasProposedApi(`{"enable-proposed-api": ["other.ext", "${ID}"]}`, ID), true);
  assert.equal(argv.hasProposedApi('{"enable-proposed-api": ["other.ext"]}', ID), false);
  assert.equal(argv.hasProposedApi('{"crash-reporter-id": "abc"}', ID), false);
  assert.equal(argv.hasProposedApi('not json at all', ID), false);
});

test('addProposedApi: no-op when already enabled', () => {
  const src = `// header\n{\n\t"enable-proposed-api": ["other.ext", "${ID}"]\n}\n`;
  const res = argv.addProposedApi(src, ID);
  assert.deepEqual(res, { changed: false, text: src });
});

test('addProposedApi: adds key to argv.json with comments and preserves them', () => {
  const src = [
    '// This configuration file allows you to pass permanent command line arguments to VS Code.',
    '{',
    '\t// Use software rendering instead of hardware accelerated rendering.',
    '\t// "disable-hardware-acceleration": true,',
    '\t"enable-crash-reporter": true, // inline comment',
    '\t"crash-reporter-id": "1111-2222"',
    '}',
    '',
  ].join('\n');
  const res = argv.addProposedApi(src, ID);
  assert.ok(res && res.changed);
  assert.ok(res.text.includes('// This configuration file'));
  assert.ok(res.text.includes('// "disable-hardware-acceleration": true,'));
  assert.ok(res.text.includes('// inline comment'));
  assert.equal(argv.hasProposedApi(res.text, ID), true);
  assert.deepEqual(argv.parseJsonc(res.text), {
    'enable-crash-reporter': true,
    'crash-reporter-id': '1111-2222',
    'enable-proposed-api': [ID],
  });
});

test('addProposedApi: handles empty object and trailing comma before closing brace', () => {
  const empty = argv.addProposedApi('{\n\t// empty\n}\n', ID);
  assert.ok(empty && empty.changed && argv.hasProposedApi(empty.text, ID));
  assert.ok(empty.text.includes('// empty'));

  const trailing = argv.addProposedApi('{\n  "a": 1,\n}\n', ID);
  assert.ok(trailing && trailing.changed && argv.hasProposedApi(trailing.text, ID));
  assert.deepEqual(argv.parseJsonc(trailing.text), { a: 1, 'enable-proposed-api': [ID] });
});

test('addProposedApi: appends to existing enable-proposed-api array (single-line, multi-line, empty)', () => {
  const single = argv.addProposedApi('{\n\t// keep\n\t"enable-proposed-api": ["other.ext"]\n}\n', ID);
  assert.ok(single && single.changed && single.text.includes('// keep'));
  assert.deepEqual(argv.parseJsonc(single.text)['enable-proposed-api'], ['other.ext', ID]);

  const multi = argv.addProposedApi('{\n\t"enable-proposed-api": [\n\t\t"other.ext", // kept\n\t]\n}\n', ID);
  assert.ok(multi && multi.changed && multi.text.includes('// kept'));
  assert.deepEqual(argv.parseJsonc(multi.text)['enable-proposed-api'], ['other.ext', ID]);

  const emptyArr = argv.addProposedApi('{\n\t"enable-proposed-api": []\n}\n', ID);
  assert.ok(emptyArr && emptyArr.changed);
  assert.deepEqual(argv.parseJsonc(emptyArr.text)['enable-proposed-api'], [ID]);
});

test('addProposedApi: handles strings with comment-like text and refuses invalid JSONC', () => {
  const withUrl = argv.addProposedApi('{\n\t"url": "https://example.com/*not-comment*/}"\n}\n', ID);
  assert.ok(withUrl && withUrl.changed && argv.hasProposedApi(withUrl.text, ID));
  assert.equal(argv.parseJsonc(withUrl.text).url, 'https://example.com/*not-comment*/}');

  assert.equal(argv.addProposedApi('{ broken', ID), null);
  assert.equal(argv.addProposedApi('[]', ID), null);
});

test('writeArgv: writes atomically and leaves no temp file behind', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'duo-diff-edit-argv-'));
  const file = path.join(dir, 'argv.json');
  try {
    fs.writeFileSync(file, '{\n}\n', { mode: 0o600 });
    const res = argv.addProposedApi(fs.readFileSync(file, 'utf8'), ID);
    argv.writeArgv(file, res.text);
    assert.equal(argv.hasProposedApi(fs.readFileSync(file, 'utf8'), ID), true);
    assert.deepEqual(fs.readdirSync(dir), ['argv.json']);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
