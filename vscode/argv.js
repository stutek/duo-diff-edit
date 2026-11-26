// Read and update Visual Studio Code's ~/.vscode/argv.json (JSONC: JSON with // and /* */ comments, trailing commas)
// without external dependencies, preserving existing comments and formatting.
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');

const KEY = 'enable-proposed-api';
const argvPath = (home = os.homedir()) => path.join(home, '.vscode', 'argv.json');

// Strip // and /* */ comments and trailing commas outside string literals so JSON.parse can validate JSONC.
function stripJsonc(text) {
  let out = '';
  let inStr = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i], n = text[i + 1];
    if (inStr) {
      out += c;
      if (c === '\\' && i + 1 < text.length) out += text[++i];
      else if (c === '"') inStr = false;
      continue;
    }
    if (c === '"') { inStr = true; out += c; continue; }
    if (c === '/' && n === '/') {
      while (i < text.length && text[i] !== '\n') i++;
      if (i < text.length) out += '\n';
      continue;
    }
    if (c === '/' && n === '*') {
      i += 2;
      while (i < text.length && !(text[i] === '*' && text[i + 1] === '/')) i++;
      i++;
      continue;
    }
    out += c;
  }
  // Remove trailing commas before ] or } outside strings.
  let clean = '';
  inStr = false;
  for (let i = 0; i < out.length; i++) {
    const c = out[i];
    if (inStr) {
      clean += c;
      if (c === '\\' && i + 1 < out.length) clean += out[++i];
      else if (c === '"') inStr = false;
      continue;
    }
    if (c === '"') { inStr = true; clean += c; continue; }
    if (c === ',') {
      let j = i + 1;
      while (j < out.length && /\s/.test(out[j])) j++;
      if (out[j] === '}' || out[j] === ']') continue;
    }
    clean += c;
  }
  return clean;
}

function parseJsonc(text) {
  try {
    const v = JSON.parse(stripJsonc(text));
    return v && typeof v === 'object' && !Array.isArray(v) ? v : null;
  } catch { return null; }
}

function hasProposedApi(text, id) {
  const obj = parseJsonc(text);
  if (!obj) return false;
  const v = obj[KEY];
  return Array.isArray(v) ? v.includes(id) : v === id;
}

// Tokenize JSONC into spans (ignoring whitespace and comments) so edits land at exact character offsets.
function scanTokens(text) {
  const tokens = [];
  for (let i = 0; i < text.length; i++) {
    const c = text[i], n = text[i + 1];
    if (/\s/.test(c)) continue;
    if (c === '/' && n === '/') { while (i < text.length && text[i] !== '\n') i++; continue; }
    if (c === '/' && n === '*') {
      i += 2;
      while (i < text.length && !(text[i] === '*' && text[i + 1] === '/')) i++;
      i++;
      continue;
    }
    if (c === '"') {
      const start = i++;
      while (i < text.length) {
        if (text[i] === '\\') { i += 2; continue; }
        if (text[i] === '"') break;
        i++;
      }
      tokens.push({ type: 'string', start, end: i + 1, value: text.slice(start, i + 1) });
      continue;
    }
    if ('{}[]:,'.includes(c)) {
      tokens.push({ type: c, start: i, end: i + 1, value: c });
      continue;
    }
    const start = i;
    while (i + 1 < text.length && !/[\s{}[\]:,"/]/.test(text[i + 1])) i++;
    tokens.push({ type: 'atom', start, end: i + 1, value: text.slice(start, i + 1) });
  }
  return tokens;
}

// Return { changed, text } with id added under "enable-proposed-api", or null if text is not a valid JSONC object.
function addProposedApi(text, id) {
  const obj = parseJsonc(text);
  if (!obj) return null;
  if (hasProposedApi(text, id)) return { changed: false, text };

  const tokens = scanTokens(text);
  if (!tokens.length || tokens[0].type !== '{' || tokens[tokens.length - 1].type !== '}') return null;

  const eol = text.includes('\r\n') ? '\r\n' : '\n';
  const quoted = JSON.stringify(id);
  let next = null;

  // Locate top-level "enable-proposed-api" property if present.
  let depth = 0;
  let keyIdx = -1;
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    if (t.type === '{' || t.type === '[') { depth++; continue; }
    if (t.type === '}' || t.type === ']') { depth--; continue; }
    if (depth === 1 && t.type === 'string' && tokens[i + 1] && tokens[i + 1].type === ':') {
      try {
        if (JSON.parse(t.value) === KEY) { keyIdx = i; break; }
      } catch { /* ignore */ }
    }
  }

  if (keyIdx >= 0) {
    const valStart = keyIdx + 2;
    const valTok = tokens[valStart];
    if (!valTok) return null;
    if (valTok.type === '[') {
      // Find matching ']'.
      let d = 0, closeIdx = -1;
      for (let i = valStart; i < tokens.length; i++) {
        if (tokens[i].type === '[') d++;
        else if (tokens[i].type === ']') { d--; if (d === 0) { closeIdx = i; break; } }
      }
      if (closeIdx < 0) return null;
      const prev = tokens[closeIdx - 1];
      const closeTok = tokens[closeIdx];
      if (prev === valTok) {
        // Empty array: []
        next = text.slice(0, valTok.end) + quoted + text.slice(closeTok.start);
      } else {
        const comma = prev.type === ',' ? '' : ',';
        const multi = text.slice(valTok.start, closeTok.end).includes('\n');
        if (multi) {
          const lineStart = text.lastIndexOf('\n', prev.start) + 1;
          const indent = (text.slice(lineStart, prev.start).match(/^[ \t]*/) || ['\t\t'])[0];
          next = text.slice(0, prev.end) + comma + eol + indent + quoted + text.slice(prev.end);
        } else {
          next = text.slice(0, prev.end) + `${comma} ${quoted}` + text.slice(prev.end);
        }
      }
    } else if (valTok.type === 'string') {
      next = text.slice(0, valTok.start) + `[${valTok.value}, ${quoted}]` + text.slice(valTok.end);
    } else {
      return null;
    }
  } else {
    // Key is absent: insert at the end of the root object.
    const closeTok = tokens[tokens.length - 1];
    const prev = tokens[tokens.length - 2];
    const indentMatch = text.match(/\n([ \t]+)"/);
    const indent = indentMatch ? indentMatch[1] : '\t';
    const entry = `${indent}${JSON.stringify(KEY)}: [${quoted}]`;
    const beforeClose = text.slice(prev.end, closeTok.start);
    const sep = beforeClose.endsWith('\n') ? '' : eol;
    const comma = prev.type === '{' || prev.type === ',' ? '' : ',';
    next = text.slice(0, prev.end) + comma + beforeClose + sep + entry + eol + text.slice(closeTok.start);
  }

  return next && hasProposedApi(next, id) ? { changed: true, text: next } : null;
}

// Atomic write in the same directory so a crash cannot truncate argv.json.
function writeArgv(file, text) {
  const tmp = `${file}.duo-diff-edit-${process.pid}-${Date.now()}.tmp`;
  let mode = 0o600;
  try { mode = fs.statSync(file).mode & 0o777; } catch { /* new file */ }
  fs.writeFileSync(tmp, text, { mode });
  try {
    fs.renameSync(tmp, file);
  } catch (e) {
    try { fs.rmSync(tmp, { force: true }); } catch { /* ignore */ }
    throw e;
  }
}

module.exports = { KEY, argvPath, stripJsonc, parseJsonc, hasProposedApi, addProposedApi, writeArgv };
