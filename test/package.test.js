// Unit test of vscode/package.json: node --test test/
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const pkg = require('../vscode/package.json');

// The left side (custom file system, language set after opening) would not wrap under "inherit"; "on" is applied to
// both sides of a side-by-side diff (VS Code: wordWrapOverride1 = diffEditor.wordWrap on each side).
test('both sides of the diff wrap long lines', () => {
  assert.equal(pkg.contributes.configurationDefaults['diffEditor.wordWrap'], 'on');
});
