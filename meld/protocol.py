"""Protocol, security, git index, and word-diff helpers for the Meld frontend.

Pure Python (no GTK dependency) so unit tests run everywhere without a display.
Matches the mailbox, proposal, busy, and events protocol documented in README.md.
"""
from __future__ import annotations

import datetime
import difflib
import json
import os
import pathlib
import re
import stat
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

STALE_AFTER = 60.0       # seconds: drop requests older than this
BUSY_STALE = 600.0       # seconds: a busy signal older than 10 min is dead
MAX_REQUEST_BYTES = 64 * 1024
MAX_EVENTS_BYTES = 1_000_000
MAX_SESSION_BYTES = 16 * 1024
SAFE_JUMP_SCHEMES = frozenset({"vscode", "vscode-insiders", "claude", "antigravity", "cursor", "https"})


def runtime_base() -> pathlib.Path:
    """Return $XDG_RUNTIME_DIR if set, otherwise ~/.cache."""
    env = os.environ.get("XDG_RUNTIME_DIR")
    if env:
        return pathlib.Path(env)
    return pathlib.Path.home() / ".cache"


def mailbox_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit"


def proposals_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit-proposals"


def events_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit-events"


def events_file() -> pathlib.Path:
    return events_dir() / "saves"


def busy_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit-busy"


def git_cache_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit-git"


def sessions_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit-sessions"


def prepare_private_dir(path: pathlib.Path) -> Optional[str]:
    """Create or verify a user-private directory (0700, no symlink, owned by uid).

    Returns None when safe, or a human-readable refusal reason.
    """
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        st = os.lstat(path)
    except OSError as exc:
        return str(exc)
    if stat.S_ISLNK(st.st_mode):
        return f"{path} is a symlink"
    if not stat.S_ISDIR(st.st_mode):
        return f"{path} is not a directory"
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        return f"{path} is owned by another user"
    if (st.st_mode & 0o077) != 0:
        try:
            os.chmod(path, 0o700)
            st = os.lstat(path)
        except OSError as exc:
            return f"{path} has unsafe permissions: {exc}"
        if (st.st_mode & 0o077) != 0:
            return f"{path} is accessible by other users"
    return None


def safe_under(base: pathlib.Path, target_file: str) -> Optional[pathlib.Path]:
    """Map an absolute user file path to a private shadow path under `base`."""
    if not target_file or any(ord(c) < 32 or ord(c) == 127 for c in target_file):
        return None
    p = pathlib.Path(target_file)
    if not p.is_absolute():
        return None
    # Strip leading root slash so joining stays strictly inside `base`; reject root `/` itself.
    rel_parts = p.parts[1:]
    if not rel_parts or ".." in rel_parts:
        return None
    rel = pathlib.Path(*rel_parts)
    candidate = base / rel
    try:
        norm = pathlib.Path(os.path.normpath(str(candidate)))
        norm.relative_to(pathlib.Path(os.path.normpath(str(base))))
        if norm == pathlib.Path(os.path.normpath(str(base))):
            return None
    except ValueError:
        return None
    return candidate


def proposal_of(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    return safe_under(base or proposals_dir(), user_file)


def busy_of(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    return safe_under(base or busy_dir(), user_file)


def git_shadow_of(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    return safe_under(base or git_cache_dir(), user_file)


def session_of(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    p = safe_under(base or sessions_dir(), user_file)
    return pathlib.Path(f"{p}.json") if p is not None else None


def is_safe_jump_url(url: str) -> bool:
    """Allow only safe deep-link URI schemes; reject file://, javascript:, shell commands."""
    if not url or not isinstance(url, str) or len(url) > 2048:
        return False
    if any(c in url for c in ("\n", "\r", "\0")):
        return False
    parsed = urlparse(url)
    return parsed.scheme.lower() in SAFE_JUMP_SCHEMES


def read_session(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[Dict[str, Any]]:
    """Read the owning agent session reference JSON for `user_file`, if present and valid."""
    path = session_of(user_file, base)
    if path is None:
        return None
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size == 0 or st.st_size > MAX_SESSION_BYTES:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    out: Dict[str, Any] = {}
    for key in ("app", "label", "window_title", "resource_class", "session_id"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()[:256]
    pid = data.get("pid")
    if isinstance(pid, int) and pid > 0:
        out["pid"] = pid
    url = data.get("url")
    if isinstance(url, str) and is_safe_jump_url(url.strip()):
        out["url"] = url.strip()
    if not any(k in out for k in ("window_title", "resource_class", "pid", "url", "label", "app")):
        return None
    if "label" not in out:
        parts = [p for p in (out.get("app"), out.get("window_title") or out.get("session_id")) if p]
        out["label"] = " · ".join(parts) if parts else "Agent"
    return out


def write_session(user_file: str, data: Dict[str, Any], base: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    """Write an agent session reference JSON atomically with mode 0600."""
    path = session_of(user_file, base)
    if path is None:
        return None
    err = prepare_private_dir(base or sessions_dir())
    if err:
        return None
    atomic_write_private(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return path


def _js_literal(val: Any) -> str:
    return json.dumps(val).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def build_kwin_raise_script(session: Dict[str, Any]) -> Optional[str]:
    """Build a safe KDE Plasma 6 KWin JS snippet that raises the owning agent window."""
    title = session.get("window_title", "")
    rclass = session.get("resource_class", "")
    pid = session.get("pid", 0)
    if not (title or rclass or pid):
        return None
    return (
        f"const TITLE = {_js_literal(title)};\n"
        f"const RCLASS = {_js_literal(rclass.lower())};\n"
        f"const PID = {_js_literal(int(pid))};\n"
        "const wins = workspace.windowList();\n"
        "const match = (w) => {\n"
        "  if (PID && w.pid === PID) return true;\n"
        "  const rc = String(w.resourceClass || '').toLowerCase();\n"
        "  const cap = String(w.caption || '');\n"
        "  if (RCLASS && !rc.includes(RCLASS)) return false;\n"
        "  if (TITLE && !cap.includes(TITLE)) return false;\n"
        "  return Boolean(RCLASS || TITLE);\n"
        "};\n"
        "const target = wins.find(match);\n"
        "if (target) { target.minimized = false; workspace.activeWindow = target; }\n"
    )


def is_busy(signal_path: Optional[pathlib.Path], now: Optional[float] = None) -> bool:
    if not signal_path:
        return False
    try:
        st = os.lstat(signal_path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    t = time.time() if now is None else now
    return (t - st.st_mtime) < BUSY_STALE


def read_request_file(path: pathlib.Path, now: Optional[float] = None) -> Optional[dict]:
    """Read a mailbox request file. Returns None if still being written or unreadable."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size == 0 or st.st_size > MAX_REQUEST_BYTES:
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if not raw.endswith(b"\n"):
        return None  # writer has not finished the line yet
    t = time.time() if now is None else now
    age = max(0.0, t - st.st_mtime)
    if age > STALE_AFTER:
        return {"stale": True, "reqs": []}
    text = raw.decode("utf-8", errors="replace")
    reqs: List[Tuple[str, str]] = []
    for line in text.splitlines():
        line = line.rstrip("\r")
        if not line.strip():
            continue
        if any(ord(c) < 32 or ord(c) == 127 for c in line):
            continue
        parts = line.split(" ", 1)
        if len(parts) != 2:
            continue
        kind, file_path = parts[0], parts[1].strip()
        if kind in ("pair", "git", "saved") and os.path.isabs(file_path):
            reqs.append((kind, file_path))
    return {"stale": False, "reqs": reqs}


def event_line(what: str, user_file: str, when: Optional[datetime.datetime] = None) -> str:
    ts = (when or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    return f"{ts} {what} {user_file}\n"


def emit_event(what: str, user_file: str, ev_file: Optional[pathlib.Path] = None) -> bool:
    target = ev_file or events_file()
    try:
        err = prepare_private_dir(target.parent)
        if err:
            return False
        if target.exists() and target.stat().st_size > MAX_EVENTS_BYTES:
            target.write_text("", encoding="utf-8")
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, event_line(what, user_file).encode("utf-8"))
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def atomic_write_private(path: pathlib.Path, text: str) -> None:
    """Write `text` atomically with mode 0600 so watchers never see partial files."""
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, path)


# --- Git helpers ----------------------------------------------------------------

def _run_git(cwd: str, args: List[str], stdin_data: Optional[bytes] = None) -> Tuple[int, bytes]:
    try:
        proc = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", cwd, *args],
            input=stdin_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError):
        return -1, b""


def git_info(user_file: str) -> Optional[Tuple[str, str]]:
    """Return (repo_root, posix_relpath) when `user_file` is inside a git repo."""
    real = os.path.realpath(user_file)
    parent = os.path.dirname(real)
    if not os.path.isdir(parent):
        return None
    code, out = _run_git(parent, ["rev-parse", "--show-toplevel"])
    if code != 0:
        return None
    root = out.decode("utf-8", errors="replace").strip()
    if not root:
        return None
    try:
        rel = pathlib.Path(real).relative_to(pathlib.Path(os.path.realpath(root))).as_posix()
    except ValueError:
        return None
    return root, rel


def git_index_text(root: str, rel: str) -> Tuple[str, str]:
    """Return (content, blob_hash) of `:rel` in the git index, or ('', '') if untracked."""
    code, ls_out = _run_git(root, ["ls-files", "-s", "--", rel])
    if code != 0 or not ls_out.strip():
        return "", ""
    parts = ls_out.decode("utf-8", errors="replace").split()
    blob_hash = parts[1] if len(parts) >= 2 else ""
    code, blob = _run_git(root, ["show", f":{rel}"])
    if code != 0:
        return "", blob_hash
    return blob.decode("utf-8", errors="replace"), blob_hash


def git_stage_text(root: str, rel: str, text: str) -> Optional[str]:
    """Write `text` directly into the git index for `rel`. Returns new blob hash or None."""
    code, ls_out = _run_git(root, ["ls-files", "-s", "--", rel])
    mode = ls_out.decode("utf-8", errors="replace").split()[0] if code == 0 and ls_out.strip() else "100644"
    code, out = _run_git(root, ["hash-object", "-w", "--stdin"], text.encode("utf-8"))
    if code != 0:
        return None
    blob_hash = out.decode("utf-8", errors="replace").strip()
    if not blob_hash:
        return None
    code, _ = _run_git(root, ["update-index", "--add", "--cacheinfo", f"{mode},{blob_hash},{rel}"])
    return blob_hash if code == 0 else None


def merge_agreed_into_index(proposal_text: str, working_text: str, index_text: str) -> Tuple[str, List[Tuple[int, int]]]:
    """Apply only hunks from `working_text` onto `index_text` where `proposal_text` agrees with `working_text`.

    Returns (new_index_text, staged_1based_spans).
    """
    prop_lines = proposal_text.splitlines(keepends=True)
    work_lines = working_text.splitlines(keepends=True)
    idx_lines = index_text.splitlines(keepends=True)

    # Lines in working that differ from proposal (0-based indices)
    pair_sm = difflib.SequenceMatcher(None, prop_lines, work_lines, autojunk=False)
    diff_work_lines = set()
    diff_work_gaps = set()
    for tag, _i1, _i2, j1, j2 in pair_sm.get_opcodes():
        if tag == "equal":
            continue
        if j1 < j2:
            diff_work_lines.update(range(j1, j2))
        else:
            diff_work_gaps.add(j1)

    idx_sm = difflib.SequenceMatcher(None, idx_lines, work_lines, autojunk=False)
    out: List[str] = []
    spans: List[Tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in idx_sm.get_opcodes():
        if tag == "equal":
            out.extend(idx_lines[i1:i2])
            continue
        if tag == "replace" and (i2 - i1) == (j2 - j1):
            for offset in range(i2 - i1):
                ii, jj = i1 + offset, j1 + offset
                if jj not in diff_work_lines:
                    out.append(work_lines[jj])
                    spans.append((jj + 1, jj + 1))
                else:
                    out.append(idx_lines[ii])
            continue
        agreed = (
            all(j not in diff_work_lines for j in range(j1, j2))
            if j1 < j2
            else (j1 not in diff_work_gaps)
        )
        if agreed:
            out.extend(work_lines[j1:j2])
            first = j1 + 1
            last = max(first, j2)
            spans.append((first, last))
        else:
            out.extend(idx_lines[i1:i2])
    return "".join(out), spans


# --- Word-level diff helpers (for Shift+Alt+arrows) -----------------------------

_TOKEN_RE = re.compile(r"\w+|[^\w\s]+|[ \t]+", re.UNICODE)


def _tokenize_line(line: str) -> List[Tuple[str, int, int]]:
    return [(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(line)]


def diff_words(lines_a: List[str], lines_b: List[str]) -> List[dict]:
    """Return ordered word-level changes between `lines_a` and `lines_b`.

    Each change is:
      {
        "a": ((start_line, start_col), (end_line, end_col)),
        "b": ((start_line, start_col), (end_line, end_col)),
      }
    """
    changes: List[dict] = []
    line_sm = difflib.SequenceMatcher(None, lines_a, lines_b, autojunk=False)
    for tag, i1, i2, j1, j2 in line_sm.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace" and (i2 - i1) == (j2 - j1):
            for offset in range(i2 - i1):
                la, lb = i1 + offset, j1 + offset
                toks_a = _tokenize_line(lines_a[la])
                toks_b = _tokenize_line(lines_b[lb])
                wsm = difflib.SequenceMatcher(
                    None, [t[0] for t in toks_a], [t[0] for t in toks_b], autojunk=False
                )
                for wtag, wi1, wi2, wj1, wj2 in wsm.get_opcodes():
                    if wtag == "equal":
                        continue
                    a_start = toks_a[wi1][1] if wi1 < len(toks_a) else len(lines_a[la])
                    a_end = toks_a[wi2 - 1][2] if wi2 > wi1 else a_start
                    b_start = toks_b[wj1][1] if wj1 < len(toks_b) else len(lines_b[lb])
                    b_end = toks_b[wj2 - 1][2] if wj2 > wj1 else b_start
                    changes.append({
                        "a": ((la, a_start), (la, a_end)),
                        "b": ((lb, b_start), (lb, b_end)),
                    })
        else:
            a_end_line = max(i1, i2 - 1) if i2 > i1 else i1
            a_end_col = len(lines_a[a_end_line]) if i2 > i1 else 0
            b_end_line = max(j1, j2 - 1) if j2 > j1 else j1
            b_end_col = len(lines_b[b_end_line]) if j2 > j1 else 0
            changes.append({
                "a": ((i1, 0), (a_end_line, a_end_col)),
                "b": ((j1, 0), (b_end_line, b_end_col)),
            })
    return changes
