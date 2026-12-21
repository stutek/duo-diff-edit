'use strict';
// Minimal launcher: starts `python3 meld/duo_meld.py <file>`. A running window takes the file over D-Bus.
// No mailbox, no stage/buffer mode; the diff reads the file on disk.
const vscode = require('vscode');
const cp = require('child_process');
const fs = require('fs');
const path = require('path');

function activate(context) {
  const repo = path.dirname(fs.realpathSync(context.extensionPath));
  const script = path.join(repo, 'meld', 'duo_meld.py');

  const open = async (uri) => {
    const target = uri instanceof vscode.Uri ? uri : vscode.window.activeTextEditor?.document.uri;
    if (!target || target.scheme !== 'file') {
      vscode.window.showErrorMessage('Duo Diff Edit: no file selected.');
      return;
    }
    const file = target.fsPath;
    if (!vscode.workspace.getWorkspaceFolder(target)) {
      vscode.window.showErrorMessage('Duo Diff Edit: the file is outside the open folders.');
      return;
    }
    if (!fs.existsSync(script)) {
      vscode.window.showErrorMessage(`Duo Diff Edit: ${script} not found.`);
      return;
    }
    const doc = vscode.workspace.textDocuments.find((d) => d.uri.fsPath === file);
    if (doc && doc.isDirty) {
      vscode.window.showInformationMessage('Duo Diff Edit reads the file on disk; unsaved changes in this editor are not included.');
    }
    try {
      const child = cp.spawn('/usr/bin/python3', [script, file], { shell: false, detached: true, stdio: 'ignore' });
      child.on('error', (e) => vscode.window.showErrorMessage(`Duo Diff Edit: could not start (${e.message}).`));
      child.unref();
    } catch (e) {
      vscode.window.showErrorMessage(`Duo Diff Edit: could not start (${e.message}).`);
    }
  };

  context.subscriptions.push(vscode.commands.registerCommand('duoDiffEdit.open', open));
}

function deactivate() {}

module.exports = { activate, deactivate };
