// Unit tests of vscode/blocks.js: node --test test/
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { blocks, touched, replacement, insertion, apply, MAX_CELLS } = require('../vscode/blocks');

const split = (t, eol = '\n') => t.split(eol);
// Copy blocks from one side to the other, as the extension does: every edit computed on the texts before any applies.
const copy = (from, to, list, targetSide, eol = '\n') =>
  apply(to, list.map((k) => replacement(split(to, eol), split(from, eol), k, targetSide, eol)), eol);

test('blocks: equal texts have none; a changed, an added and a removed line each make one', () => {
  assert.deepEqual(blocks(['a', 'b'], ['a', 'b']), []);
  assert.deepEqual(blocks(['a', 'b', 'c'], ['a', 'B', 'c']), [{ a: [1, 2], b: [1, 2] }]);
  assert.deepEqual(blocks(['a', 'c'], ['a', 'b', 'c']), [{ a: [1, 1], b: [1, 2] }]);
  assert.deepEqual(blocks(['a', 'b', 'c'], ['a', 'c']), [{ a: [1, 2], b: [1, 1] }]);
  assert.deepEqual(blocks(['x', 'a', 'y'], ['X', 'a', 'Y']), [{ a: [0, 1], b: [0, 1] }, { a: [2, 3], b: [2, 3] }]);
});

test('blocks: leading and trailing whitespace counts only when diffEditor.ignoreTrimWhitespace is off', () => {
  assert.deepEqual(blocks(['a', '  b'], ['a', 'b']), []);
  assert.deepEqual(blocks(['a', '  b'], ['a', 'b'], false), [{ a: [1, 2], b: [1, 2] }]);
});

test('blocks: a middle too large for the table gives null, not a wrong answer', () => {
  const n = Math.ceil(Math.sqrt(MAX_CELLS)) + 1;
  assert.equal(blocks(Array.from({ length: n }, (_, i) => `a${i}`), Array.from({ length: n }, (_, i) => `b${i}`)), null);
});

test('touched: the rule of Revert Block, a block [s, e) is picked by a cursor on lines s to e', () => {
  const list = [{ a: [2, 4], b: [2, 3] }, { a: [6, 6], b: [5, 7] }];
  assert.deepEqual(touched(list, 'a', 1, 1), []);
  assert.deepEqual(touched(list, 'a', 2, 2), [list[0]]);
  assert.deepEqual(touched(list, 'a', 4, 4), [list[0]]);   // the line right below the block
  assert.deepEqual(touched(list, 'a', 6, 6), [list[1]]);   // where the lines of side a were removed
  assert.deepEqual(touched(list, 'b', 3, 5), list);        // a selection over both
});

test('blocks: as many changed lines on both sides move line by line; a cursor picks its own line', () => {
  const list = blocks(['x', 'one', 'two', 'y'], ['x', 'ONE', 'TWO', 'y']);
  assert.deepEqual(list, [{ a: [1, 2], b: [1, 2] }, { a: [2, 3], b: [2, 3] }]);
  assert.deepEqual(touched(list, 'b', 2, 2), [list[1]]);   // not also the block right above
  assert.deepEqual(touched(list, 'b', 1, 1), [list[0]]);
  assert.deepEqual(touched(list, 'b', 3, 3), [list[1]]);   // right below the last: as before
  assert.deepEqual(touched(list, 'b', 1, 2), list);
  assert.deepEqual(blocks(['x', 'one', 'two'], ['x', 'ONE', 'TWO', 'three']), [{ a: [1, 3], b: [1, 4] }]);   // uneven: one block
});

test('replacement: copying every block makes the target equal to the source, either way, with or without a final line break', () => {
  let seed = 7;
  const rnd = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
  const words = ['one', 'two', 'three', '', '  two', 'four'];
  const text = () => {
    const lines = Array.from({ length: rnd(7) }, () => words[rnd(words.length)]);
    return lines.join('\n') + (rnd(2) ? '\n' : '');
  };
  for (let i = 0; i < 3000; i++) {
    const a = text(), b = text();
    for (const eol of ['\n', '\r\n']) {
      const A = a.replace(/\n/g, eol), B = b.replace(/\n/g, eol);
      const list = blocks(split(A, eol), split(B, eol), false);
      assert.equal(copy(B, A, list, 'a', eol), B, `b → a: ${JSON.stringify([A, B])}`);
      assert.equal(copy(A, B, list, 'b', eol), A, `a → b: ${JSON.stringify([A, B])}`);
    }
  }
});

test('replacement: copying one block leaves the other blocks as they were', () => {
  const a = 'x\nold one\nsame\nold two\n', b = 'x\nnew one\nsame\nnew two\n';
  const list = blocks(split(a), split(b));
  assert.equal(copy(b, a, [list[0]], 'a'), 'x\nnew one\nsame\nold two\n');
  assert.equal(copy(a, b, [list[1]], 'b'), 'x\nnew one\nsame\nold two\n');
});

const { words, touchedWords, wordReplacement } = require('../vscode/blocks');
const copyWords = (from, to, list, targetSide, eol = '\n') =>
  apply(to, list.map((w) => wordReplacement(split(to, eol), split(from, eol), w, targetSide, eol)), eol);

test('words: a space at the end of a line is a change when whitespace counts, none when it is ignored', () => {
  const A = ['x y', 'odgovori. '], B = ['x y', 'odgovori.'];
  assert.deepEqual(words(A, B, blocks(A, B, true), true), []);
  const w = words(A, B, blocks(A, B, false), false);
  assert.equal(w.length, 1);
  assert.deepEqual([w[0].a, w[0].b], [[[1, 9], [1, 10]], [[1, 9], [1, 9]]]);
});

test('words: one changed word in a line is a change of its own, a changed phrase is one', () => {
  const a = ['alpha beta gamma delta'], b = ['alpha BETA gamma DELTA'];
  const list = words(a, b, blocks(a, b));
  assert.deepEqual(list.map((w) => [w.a, w.b]), [[[[0, 6], [0, 10]], [[0, 6], [0, 10]]], [[[0, 17], [0, 22]], [[0, 17], [0, 22]]]]);
  assert.equal(words(['one two three'], ['one TWO THREE'], blocks(['one two three'], ['one TWO THREE'])).length, 1);
  assert.equal(copyWords(b.join('\n'), a.join('\n'), [list[1]], 'a'), 'alpha beta gamma DELTA');
});

test('insertion: the source block goes above or below the place on the target, nothing there is replaced', () => {
  const a = ['x', 'one', 'y'], b = ['x', 'ONE', 'TWO', 'y'];
  const [k] = blocks(a, b);
  const at = (target, source, side, where) => apply(target.join('\n'), [insertion(target, source, k, side, where)]);
  assert.equal(at(a, b, 'a', 'above'), 'x\nONE\nTWO\none\ny');
  assert.equal(at(a, b, 'a', 'below'), 'x\none\nONE\nTWO\ny');
  assert.equal(at(b, a, 'b', 'above'), 'x\none\nONE\nTWO\ny');
  assert.equal(at(b, a, 'b', 'below'), 'x\nONE\nTWO\none\ny');
});

test('insertion: below a block at the end of the file, and above one that has no lines on the target', () => {
  const a = ['x', 'one'], b = ['x', 'ONE'];
  const [k] = blocks(a, b);
  assert.equal(apply(a.join('\n'), [insertion(a, b, k, 'a', 'below')]), 'x\none\nONE');
  const c = ['x', 'y'], d = ['x', 'new', 'y'];
  const [j] = blocks(c, d);
  assert.equal(apply(c.join('\n'), [insertion(c, d, j, 'a', 'above')]), 'x\nnew\ny');
});

test('words: the range on the other side (what Next Changed Words shows there) is the word, or the empty place of an insertion', () => {
  const a = ['one two three'], b = ['one three'];
  const [w] = words(a, b, blocks(a, b));
  assert.deepEqual(w.a, [[0, 4], [0, 8]]);   // selected on the left: "two "
  assert.deepEqual(w.b, [[0, 4], [0, 4]]);   // the right: empty, at the place it would go
  const [v] = words(['a b c'], ['a B c'], blocks(['a b c'], ['a B c']));
  assert.deepEqual([v.a, v.b], [[[0, 2], [0, 3]], [[0, 2], [0, 3]]]);
});

test('words: added or removed lines are one whole change; a cursor at either end of a change touches it', () => {
  const a = ['x', 'z'], b = ['x', 'y', 'z'];
  const [w] = words(a, b, blocks(a, b));
  assert.equal(w.whole, true);
  assert.equal(copyWords(b.join('\n'), a.join('\n'), [w], 'a'), 'x\ny\nz');
  const [v] = words(['a b c'], ['a B c'], blocks(['a b c'], ['a B c']));
  assert.equal(touchedWords([v], 'a', [0, 2], [0, 2]).length, 1);
  assert.equal(touchedWords([v], 'a', [0, 3], [0, 3]).length, 1);
  assert.equal(touchedWords([v], 'a', [0, 4], [0, 4]).length, 0);
});

test('wordReplacement: copying every change makes the target equal to the source, either way', () => {
  let seed = 11;
  const rnd = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
  const vocab = ['one', 'two', 'Tri', 'čšž', '', ' ', '  ', ',', '.', 'a-b', '😀'];
  const line = () => Array.from({ length: rnd(5) }, () => vocab[rnd(vocab.length)]).join(rnd(3) ? ' ' : '');
  const text = () => Array.from({ length: rnd(5) }, line).join('\n') + (rnd(2) ? '\n' : '');
  for (let i = 0; i < 3000; i++) {
    const a = text(), b = text();
    for (const eol of ['\n', '\r\n']) {
      const A = a.replace(/\n/g, eol), B = b.replace(/\n/g, eol);
      const list = words(split(A, eol), split(B, eol), blocks(split(A, eol), split(B, eol), false), false);
      assert.equal(copyWords(B, A, list, 'a', eol), B, `b → a: ${JSON.stringify([A, B])}`);
      assert.equal(copyWords(A, B, list, 'b', eol), A, `a → b: ${JSON.stringify([A, B])}`);
    }
  }
});
