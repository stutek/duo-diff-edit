"""Protocol, security, git index, and word-diff helpers for the Meld frontend.

Pure Python (no GTK dependency) so unit tests run everywhere without a display.
Matches the command-line, proposal, session, and events protocol documented in README.md.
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
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

MAX_EVENTS_BYTES = 1_000_000
MAX_SESSION_BYTES = 16 * 1024
SAFE_JUMP_SCHEMES = frozenset({"vscode", "vscode-insiders", "claude", "antigravity", "cursor", "https"})


def runtime_base() -> pathlib.Path:
    """Return $XDG_RUNTIME_DIR if set, otherwise ~/.cache."""
    env = os.environ.get("XDG_RUNTIME_DIR")
    if env:
        return pathlib.Path(env)
    return pathlib.Path.home() / ".cache"


def events_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit-events"


def events_file() -> pathlib.Path:
    return events_dir() / "saves"


def git_cache_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit-git"


def sessions_dir() -> pathlib.Path:
    return runtime_base() / "duo-diff-edit-sessions"


def recovery_dir() -> pathlib.Path:
    """On disk, not in the runtime dir: unsaved text must survive a reboot."""
    env = os.environ.get("XDG_STATE_HOME")
    state = pathlib.Path(env) if env else pathlib.Path.home() / ".local" / "state"
    return state / "duo-diff-edit-recovery"


def migrate_recovery(old: Optional[pathlib.Path] = None, new: Optional[pathlib.Path] = None) -> int:
    """Move recovery copies of earlier versions out of the runtime dir, keeping their times."""
    old = old or runtime_base() / "duo-diff-edit-recovery"
    new = new or recovery_dir()
    if old == new or not old.is_dir() or prepare_private_dir(old) or prepare_private_dir(new):
        return 0
    moved = 0
    for root, _dirs, files in os.walk(old):  # does not follow directory symlinks
        for name in files:
            source = pathlib.Path(root) / name
            target = new / source.relative_to(old)
            try:
                st = os.lstat(source)
                if not stat.S_ISREG(st.st_mode):
                    continue
                if not target.exists() or target.stat().st_mtime_ns < st.st_mtime_ns:
                    atomic_write_private(target, source.read_text(encoding="utf-8", errors="replace"))
                    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
                    moved += 1
                source.unlink()
            except OSError:
                continue
    return moved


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


PRIVATE_DIR = ".private"
DEFAULT_PROPOSAL_SUBDIR = "duo-diff-edit"


def project_root(user_file: str) -> pathlib.Path:
    """The project the file belongs to: its git work tree root, else the file's own directory."""
    info = git_info(user_file)
    if info:
        return pathlib.Path(os.path.realpath(info[0]))
    return pathlib.Path(os.path.realpath(os.path.dirname(os.path.abspath(user_file))))


def default_proposal_path(user_file: str) -> pathlib.Path:
    """`<root>/.private/duo-diff-edit/<file relative to root>`."""
    root = project_root(user_file)
    real = pathlib.Path(os.path.realpath(os.path.abspath(user_file)))
    try:
        rel = real.relative_to(root)
    except ValueError:
        rel = pathlib.Path(real.name)
    return root / PRIVATE_DIR / DEFAULT_PROPOSAL_SUBDIR / rel


def resolve_proposal_path(user_file: str, proposal: Optional[str] = None) -> Tuple[Optional[pathlib.Path], Optional[str]]:
    """Validate where the agent's proposal for `user_file` lives.

    The agent may only write inside its own work tree, so the proposal must sit in the project's
    `.private/` directory: below `<root>/.private/`, no symlink in any component below the root, a
    regular file or not yet existing, never the user's file itself, and git-ignored inside a git repo
    (so a proposal is never committed). Returns (path, None) when safe, or (None, reason).
    """
    if any(ord(c) < 32 or ord(c) == 127 for c in (proposal or "")):
        return None, "proposal path contains control characters"
    root = project_root(user_file)
    if proposal:
        p = pathlib.Path(proposal)
        if not p.is_absolute():
            p = pathlib.Path(os.getcwd()) / p
        cand = pathlib.Path(os.path.normpath(str(p)))
    else:
        cand = default_proposal_path(user_file)
    private = root / PRIVATE_DIR
    try:
        rel = cand.relative_to(private)
    except ValueError:
        return None, f"proposal {cand} is not inside {private}/"
    if not rel.parts:
        return None, f"proposal {cand} is the {PRIVATE_DIR} directory itself"
    cur = root
    for part in (PRIVATE_DIR, *rel.parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            break
        except OSError as exc:
            return None, f"cannot check {cur}: {exc}"
        if stat.S_ISLNK(st.st_mode):
            return None, f"{cur} is a symlink"
        if cur != cand and not stat.S_ISDIR(st.st_mode):
            return None, f"{cur} is not a directory"
        if cur == cand and not stat.S_ISREG(st.st_mode):
            return None, f"proposal {cand} is not a regular file"
    if os.path.realpath(str(cand)) == os.path.realpath(os.path.abspath(user_file)):
        return None, "proposal must not be the user's file"
    if git_info(user_file):
        code, _ = _run_git(str(root), ["check-ignore", "-q", "--no-index", "--", str(cand.relative_to(root))])
        if code != 0:
            return None, f"proposal {cand} is not git-ignored: add {PRIVATE_DIR}/ to .gitignore"
    return cand, None


def ensure_proposal(user_file: str, proposal_path: pathlib.Path) -> None:
    """Create the proposal as a copy of the user's file if missing (directories 0700, file 0600)."""
    if proposal_path.exists():
        return
    missing = []
    d = proposal_path.parent
    while not d.exists():
        missing.append(d)
        d = d.parent
    for d in reversed(missing):
        d.mkdir(mode=0o700)  # parents=True would ignore the mode for intermediate directories
    data = pathlib.Path(user_file).read_bytes() if os.path.exists(user_file) else b""
    tmp = proposal_path.with_name(f".{proposal_path.name}.{os.getpid()}.init")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(tmp, proposal_path)


def opcodes_from_chunks(chunks, src_len: int, dst_len: int) -> List[Tuple[str, int, int, int, int]]:
    """difflib-style opcodes from a diff's changed blocks `(tag, src0, src1, dst0, dst1)`, gaps filled as equal."""
    opcodes: List[Tuple[str, int, int, int, int]] = []
    a = b = 0
    for tag, a0, a1, b0, b1 in chunks:
        if a0 > a or b0 > b:
            opcodes.append(("equal", a, a0, b, b0))
        opcodes.append((tag, a0, a1, b0, b1))
        a, b = a1, b1
    if a < src_len or b < dst_len:
        opcodes.append(("equal", a, src_len, b, dst_len))
    return opcodes


def map_line_range(src: List[str], dst: List[str], start: int, end: int, opcodes=None) -> Tuple[int, int]:
    """The lines of `dst` that stand where lines [start, end) of `src` are.

    Inside a changed block lines pair up by their offset from its start; the end of the block in `src` is
    always its end in `dst`. A line inserted right at either end of the range belongs to it.
    `opcodes` are the blocks of the diff the user sees; without them difflib computes its own.
    """
    if opcodes is None:
        opcodes = difflib.SequenceMatcher(None, src, dst, autojunk=False).get_opcodes()

    def boundary(at: int, is_end: bool) -> int:
        for n, (tag, a0, a1, b0, b1) in enumerate(opcodes):
            if at > a1:
                continue
            if tag == "insert":
                return b1 if is_end else b0
            if at < a1:
                return min(b0 + (at - a0), b1)
            # at == a1: an insertion right here comes next in the list and decides.
            if n + 1 == len(opcodes) or opcodes[n + 1][0] != "insert":
                return b1
        return len(dst)

    low, high = boundary(start, False), boundary(end, True)
    return low, max(low, high)


def git_shadow_of(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    return safe_under(base or git_cache_dir(), user_file)


def session_of(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    p = safe_under(base or sessions_dir(), user_file)
    return pathlib.Path(f"{p}.json") if p is not None else None


def recovery_of(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    return safe_under(base or recovery_dir(), user_file)


def write_recovery(user_file: str, text: str, base: Optional[pathlib.Path] = None) -> bool:
    """Persist an unsaved Working-pane copy privately (0700 dir, 0600 atomic file)."""
    root = base or recovery_dir()
    if prepare_private_dir(root):
        return False
    target = recovery_of(user_file, base=root)
    if target is None:
        return False
    try:
        atomic_write_private(target, text)
        return True
    except OSError:
        return False


def clear_recovery(user_file: str, base: Optional[pathlib.Path] = None) -> None:
    target = recovery_of(user_file, base=base)
    if target is None:
        return
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass


def read_recovery(user_file: str, base: Optional[pathlib.Path] = None) -> Optional[str]:
    """Return unsaved recovery text if private, regular, newer than disk, and different."""
    root = base or recovery_dir()
    if not root.exists() or prepare_private_dir(root):
        return None
    target = recovery_of(user_file, base=root)
    if target is None:
        return None
    try:
        rst = os.lstat(target)
    except OSError:
        return None
    if not stat.S_ISREG(rst.st_mode):
        return None
    try:
        disk_path = pathlib.Path(user_file)
        disk_text = None
        superseded = False
        if disk_path.exists():
            superseded = rst.st_mtime_ns <= os.stat(disk_path).st_mtime_ns
            disk_text = disk_path.read_text(encoding="utf-8", errors="replace")
        rec_text = target.read_text(encoding="utf-8", errors="replace")
        if superseded and rec_text != disk_text:
            # The file moved on: do not restore over it, but do not destroy the unsaved text either.
            os.replace(target, f"{target}.superseded")
            return None
    except OSError:
        return None
    if disk_text is not None and rec_text == disk_text:
        clear_recovery(user_file, base=root)
        return None
    return rec_text


def is_safe_jump_url(url: str) -> bool:
    """Allow only safe deep-link URI schemes; reject file://, javascript:, shell commands."""
    if not url or not isinstance(url, str) or len(url) > 2048:
        return False
    if any(c in url for c in ("\n", "\r", "\0")):
        return False
    parsed = urlparse(url)
    return parsed.scheme.lower() in SAFE_JUMP_SCHEMES


def sanitize_session_data(data: Any) -> Optional[Dict[str, Any]]:
    """Validate and sanitize an agent session reference dict (shared by disk and the --session argument)."""
    if not isinstance(data, dict):
        return None
    out: Dict[str, Any] = {}
    for key in ("app", "label", "window_title", "resource_class", "session_id"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()[:256]
    pid = data.get("pid")
    if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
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
    return sanitize_session_data(data)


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
    """Build a safe KDE Plasma 6 KWin JS snippet that raises the owning agent window.

    Several windows of one app often share a pid and resource class (all VS Code
    windows run in one process), and a plain substring test of the title also hits
    windows whose caption merely contains the folder in a file path
    (`doc.md (/home/simon/Projects/x/doc.md) - x - Visual Studio Code` contains
    `Projects`). So each window is scored: the title equal to a whole caption
    segment (split on ` - ` / ` — `, the VS Code workspace-name slot) beats a
    substring hit, which beats a bare pid or class match; the best score wins.
    """
    title = session.get("window_title", "")
    rclass = session.get("resource_class", "")
    pid = session.get("pid", 0)
    if not (title or rclass or pid):
        return None
    return (
        f"const TITLE = {_js_literal(title)};\n"
        f"const RCLASS = {_js_literal(rclass.lower())};\n"
        f"const PID = {_js_literal(int(pid))};\n"
        "const score = (w) => {\n"
        "  const rc = String(w.resourceClass || '').toLowerCase();\n"
        "  const cap = String(w.caption || '');\n"
        "  const pidHit = Boolean(PID) && w.pid === PID;\n"
        "  if (RCLASS && !rc.includes(RCLASS) && !pidHit) return 0;\n"
        "  let s = pidHit ? 1 : 0;\n"
        "  if (TITLE) {\n"
        "    const segs = cap.split(/ [-\\u2014\\u2013] /).map((x) => x.trim());\n"
        "    if (segs.includes(TITLE)) s += 4;\n"
        "    else if (cap.includes(TITLE)) s += 2;\n"
        "  } else if (RCLASS && !s) {\n"
        "    s = 1;\n"
        "  }\n"
        "  return s;\n"
        "};\n"
        "let target = null, best = 0;\n"
        "for (const w of workspace.windowList()) {\n"
        "  const s = score(w);\n"
        "  if (s > best) { best = s; target = w; }\n"
        "}\n"
        "if (target) { target.minimized = false; workspace.activeWindow = target; }\n"
    )


def parse_session_json(text: str) -> Optional[Dict[str, Any]]:
    """Parse and sanitize a `--session` JSON argument (size-capped); None when invalid."""
    if not text or len(text.encode("utf-8")) > MAX_SESSION_BYTES:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return sanitize_session_data(data)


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


def git_index_entry(root: str, rel: str) -> str:
    """`<mode> <blob>` of `rel` in the git index; '' when absent or unmerged."""
    code, out = _run_git(root, ["--literal-pathspecs", "ls-files", "-s", "--", rel])
    fields = out.decode("utf-8", errors="replace").split("\t")[0].split() if code == 0 else []
    return f"{fields[0]} {fields[1]}" if len(fields) == 3 and fields[2] == "0" else ""


def git_head_entry(root: str, rel: str) -> str:
    """`<mode> <blob>` of `rel` in HEAD; '' when absent (new file, no commit yet)."""
    code, out = _run_git(root, ["--literal-pathspecs", "ls-tree", "HEAD", "--", rel])
    fields = out.decode("utf-8", errors="replace").split("\t")[0].split() if code == 0 else []
    return f"{fields[0]} {fields[2]}" if len(fields) == 3 else ""


def git_prepare_commit(root: str, rel: str) -> Tuple[str, str]:
    """Settle what a commit of `rel` takes; the git index then holds exactly that.

    Returns (kind, entry): "staged" when the user had staged a part (the index is left alone, unstaged
    changes stay out), "file" when nothing was staged and the file on disk was staged whole, "nothing"
    when there is no change. On "error" the second value is the reason.
    """
    code, _ = _run_git(root, ["rev-parse", "-q", "--verify", "MERGE_HEAD"])
    code_u, unmerged = _run_git(root, ["--literal-pathspecs", "ls-files", "-u", "--", rel])
    if code == 0 or code_u != 0 or unmerged.strip():
        return "error", "a merge is in progress"
    head, index = git_head_entry(root, rel), git_index_entry(root, rel)
    # A new file marked with `git add -N` has an empty index entry: nothing is staged yet.
    if index and index != head and (head or git_index_text(root, rel)[0]):
        return "staged", index
    code, _ = _run_git(root, ["--literal-pathspecs", "add", "--", rel])
    if code != 0:
        return "error", "git add refused the file (ignored by git, or the index is locked)"
    index = git_index_entry(root, rel)
    return ("file", index) if index != head else ("nothing", "")


def git_last_commit(root: str, rel: str) -> str:
    """`<short hash> <subject>` of the last commit that touched `rel`."""
    code, out = _run_git(root, ["--literal-pathspecs", "log", "-1", "--format=%h %s", "--", rel])
    return out.decode("utf-8", errors="replace").strip() if code == 0 else ""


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

# Keep runs of spaces as single tokens so column padding never outscores real
# words in SequenceMatcher, and normalize 2+-space runs to a sentinel during
# alignment so padding-width shifts stay separate from adjacent changed words.
_TOKEN_RE = re.compile(r"\w+|[^\w\s]+|[ \t]+", re.UNICODE)


def _tokenize_line(line: str) -> List[Tuple[str, int, int]]:
    return [(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(line)]


def _norm_tok(tok: str) -> str:
    return "  " if len(tok) >= 2 and tok.strip() == "" else tok


def _wraps_md_link(toks, p1: int, p2: int, eq1: int, eq2: int, n1: int, n2: int) -> bool:
    """True when `prev` leaves `[` unclosed, `eq` is the link label (no `]` or newline), and `nxt`
    closes it with `](` — e.g. `[+386 59 055 950](tel:+38659055950)` wrapping `+386 59 055 950`."""
    prev_txt = "".join(t[0] for t in toks[p1:p2])
    if "[" not in prev_txt or prev_txt.rfind("[") < prev_txt.rfind("]"):
        return False
    eq_txt = "".join(t[0] for t in toks[eq1:eq2])
    if "]" in eq_txt or "\n" in eq_txt:
        return False
    nxt_txt = "".join(t[0] for t in toks[n1:n2])
    return nxt_txt.startswith("](")


def _semantic_cleanup(ops, toks_a, toks_b) -> List[Tuple[str, int, int, int, int]]:
    """Fold a short equal run between two changes into one change (diff-match-patch's semantic rule:
    an equality no longer than the edits on both sides of it). Two unrelated paragraphs otherwise
    "match" on stray words like "v", "na", "je", and the colours break into scattered single words."""
    ops = [list(o) for o in ops]

    def chars(toks, i1: int, i2: int) -> int:
        return sum(len(t[0]) for t in toks[i1:i2])

    changed = True
    while changed:
        changed = False
        for k in range(1, len(ops) - 1):
            tag, i1, i2, j1, j2 = ops[k]
            prev, nxt = ops[k - 1], ops[k + 1]
            if tag != "equal" or prev[0] == "equal" or nxt[0] == "equal":
                continue
            eq = chars(toks_a, i1, i2)
            words = sum(1 for t in toks_a[i1:i2] if t[0].strip())
            before = max(chars(toks_a, prev[1], prev[2]), chars(toks_b, prev[3], prev[4]))
            after = max(chars(toks_a, nxt[1], nxt[2]), chars(toks_b, nxt[3], nxt[4]))
            # A real shared phrase (3+ words) stays plain even between two long edits such as links,
            # unless the two edits are the `[` and `](url)` wrapper of a single Markdown link around it.
            if (
                (words <= 2 and eq <= before and eq <= after)
                or _wraps_md_link(toks_a, prev[1], prev[2], i1, i2, nxt[1], nxt[2])
                or _wraps_md_link(toks_b, prev[3], prev[4], j1, j2, nxt[3], nxt[4])
            ):
                ops[k - 1:k + 2] = [["replace", prev[1], nxt[2], prev[3], nxt[4]]]
                changed = True
                break
    return [tuple(o) for o in ops]  # type: ignore[misc]


def _tokenize_lines_block(lines: List[str], base_line: int) -> List[Tuple[str, Tuple[int, int], Tuple[int, int]]]:
    """Tokenize a slice of lines into (text, (start_line, start_col), (end_line, end_col))."""
    out: List[Tuple[str, Tuple[int, int], Tuple[int, int]]] = []
    for idx, line in enumerate(lines):
        ln = base_line + idx
        for m in _TOKEN_RE.finditer(line):
            out.append((m.group(0), (ln, m.start()), (ln, m.end())))
        if idx + 1 < len(lines):
            end_col = len(line)
            out.append(("\n", (ln, end_col), (ln + 1, 0)))
    return out


def _trim_common_edges(
    lines_a: List[str],
    a0: Tuple[int, int],
    a1: Tuple[int, int],
    lines_b: List[str],
    b0: Tuple[int, int],
    b1: Tuple[int, int],
) -> Tuple[Tuple[int, int], Tuple[int, int], Tuple[int, int], Tuple[int, int]]:
    """Trim identical leading/trailing characters on single-line replacements."""
    if a0[0] != a1[0] or b0[0] != b1[0]:
        return a0, a1, b0, b1
    la, lb = a0[0], b0[0]
    if la >= len(lines_a) or lb >= len(lines_b):
        return a0, a1, b0, b1
    sa = lines_a[la][a0[1]:a1[1]]
    sb = lines_b[lb][b0[1]:b1[1]]
    if not sa or not sb:
        return a0, a1, b0, b1
    # Trim common leading/trailing whitespace only (keep whole changed words intact)
    lead = 0
    while lead < len(sa) and lead < len(sb) and sa[lead] == sb[lead] and sa[lead] in (" ", "\t"):
        lead += 1
    trail = 0
    while (
        trail < len(sa) - lead
        and trail < len(sb) - lead
        and sa[len(sa) - 1 - trail] == sb[len(sb) - 1 - trail]
        and sa[len(sa) - 1 - trail] in (" ", "\t")
    ):
        trail += 1
    return (
        (la, a0[1] + lead),
        (la, a1[1] - trail),
        (lb, b0[1] + lead),
        (lb, b1[1] - trail),
    )


def _whole_line_spans(
    lines_a: List[str], i1: int, i2: int, lines_b: List[str], j1: int, j2: int
) -> Tuple[Tuple[Tuple[int, int], Tuple[int, int]], Tuple[Tuple[int, int], Tuple[int, int]]]:
    """Spans for an insert/delete hunk of whole lines, including their line breaks.

    Normally each span runs from column 0 of its first line to column 0 of the line after it, so the
    copied text ends with a newline and the empty side is an insertion point at column 0. At the end
    of the text (no following line on the empty side) it takes the newline before the lines instead.
    """
    at_end = (i1 == i2 and i1 >= len(lines_a)) or (j1 == j2 and j1 >= len(lines_b))
    if at_end and i1 > 0 and j1 > 0:
        a0 = (i1 - 1, len(lines_a[i1 - 1]))
        b0 = (j1 - 1, len(lines_b[j1 - 1]))
        a1 = (i2 - 1, len(lines_a[i2 - 1])) if i2 > i1 else a0
        b1 = (j2 - 1, len(lines_b[j2 - 1])) if j2 > j1 else b0
        return (a0, a1), (b0, b1)
    return ((i1, 0), (i2, 0)), ((j1, 0), (j2, 0))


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
                    None,
                    [_norm_tok(t[0]) for t in toks_a],
                    [_norm_tok(t[0]) for t in toks_b],
                    autojunk=False,
                )
                for wtag, wi1, wi2, wj1, wj2 in _semantic_cleanup(wsm.get_opcodes(), toks_a, toks_b):
                    if wtag == "equal":
                        continue
                    a_start = toks_a[wi1][1] if wi1 < len(toks_a) else len(lines_a[la])
                    a_end = toks_a[wi2 - 1][2] if wi2 > wi1 else a_start
                    b_start = toks_b[wj1][1] if wj1 < len(toks_b) else len(lines_b[lb])
                    b_end = toks_b[wj2 - 1][2] if wj2 > wj1 else b_start
                    a0, a1, b0, b1 = _trim_common_edges(
                        lines_a, (la, a_start), (la, a_end),
                        lines_b, (lb, b_start), (lb, b_end),
                    )
                    if a0 == a1 and b0 == b1:
                        continue
                    changes.append({"a": (a0, a1), "b": (b0, b1)})
        elif tag == "replace" and (i2 - i1) + (j2 - j1) <= 40:
            # Uneven multi-line replace hunk: still diff word-by-word across the hunk
            toks_a = _tokenize_lines_block(lines_a[i1:i2], i1)
            toks_b = _tokenize_lines_block(lines_b[j1:j2], j1)
            end_a = (max(i1, i2 - 1), len(lines_a[i2 - 1])) if i2 > i1 else (i1, 0)
            end_b = (max(j1, j2 - 1), len(lines_b[j2 - 1])) if j2 > j1 else (j1, 0)
            wsm = difflib.SequenceMatcher(
                None,
                [_norm_tok(t[0]) for t in toks_a],
                [_norm_tok(t[0]) for t in toks_b],
                autojunk=False,
            )
            for wtag, wi1, wi2, wj1, wj2 in _semantic_cleanup(wsm.get_opcodes(), toks_a, toks_b):
                if wtag == "equal":
                    continue
                a0 = toks_a[wi1][1] if wi1 < len(toks_a) else end_a
                a1 = toks_a[wi2 - 1][2] if wi2 > wi1 else a0
                b0 = toks_b[wj1][1] if wj1 < len(toks_b) else end_b
                b1 = toks_b[wj2 - 1][2] if wj2 > wj1 else b0
                a0, a1, b0, b1 = _trim_common_edges(lines_a, a0, a1, lines_b, b0, b1)
                if a0 == a1 and b0 == b1:
                    continue
                changes.append({"a": (a0, a1), "b": (b0, b1)})
        elif tag in ("insert", "delete"):
            # Whole lines exist on one side only: the span must carry their line breaks, otherwise an
            # inserted empty line is a zero-length span on both sides and nothing gets copied.
            a_span, b_span = _whole_line_spans(lines_a, i1, i2, lines_b, j1, j2)
            changes.append({"a": a_span, "b": b_span})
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


def markdown_table_lines(text: str) -> List[int]:
    """0-based numbers of Markdown table rows (lines starting with `|`) outside fenced code.

    The editor shows these rows without soft wrap, so a table padded for plain-text reading
    stays aligned at any pane width.
    """
    out: List[int] = []
    fence = False
    for i, line in enumerate(text.split("\n")):
        s = line.lstrip()
        if s.startswith(("```", "~~~")):
            fence = not fence
        elif not fence and s.startswith("|"):
            out.append(i)
    return out


def table_padding_adjustment(
    src_line: str,
    dst_line: str,
    dst_start: int,
    dst_end: int,
    new_text: str,
) -> Optional[Tuple[int, int, str]]:
    """Keep padded Markdown table cells aligned after a single-line word copy.

    Returns ``(pad_start, pad_end, replacement_spaces)`` in ``dst_line`` (at or
    after ``dst_end``, in coordinates *before* the word edit) so applying the
    padding edit first and then the word edit preserves column width and avoids
    false 3-way whitespace conflicts. Returns ``None`` outside padded tables.
    """
    if "\n" in new_text or "|" in new_text:
        return None
    if not (src_line.lstrip().startswith("|") and dst_line.lstrip().startswith("|")):
        return None
    if "|" in dst_line[dst_start:dst_end]:
        return None
    delta = len(new_text) - (dst_end - dst_start)
    if delta == 0:
        return None

    pipe_idx = dst_line.find("|", dst_end)
    if pipe_idx == -1:
        return None
    pad_start = pipe_idx
    while pad_start > dst_end and dst_line[pad_start - 1] == " ":
        pad_start -= 1
    dst_pad = pipe_idx - pad_start
    if dst_pad == 0:
        return None

    # Only rebalance padded tables (>= 2 spaces before '|' on either side's cell)
    src_pad = 0
    cell_idx = dst_line[:dst_start].count("|")
    if cell_idx >= 1:
        parts = src_line.split("|")
        if cell_idx < len(parts) - 1:
            cell = parts[cell_idx]
            src_pad = len(cell) - len(cell.rstrip(" "))
    if dst_pad < 2 and src_pad < 2:
        return None

    new_pad = max(1, dst_pad - delta)
    if new_pad == dst_pad:
        return None
    return (pad_start, pipe_idx, " " * new_pad)


# --- Markdown sticky headings (VS Code-style outline header in Meld) -----------

_MD_FENCE_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")
_MD_HEADING_RE = re.compile(r"^[ ]{0,3}(#{1,6})(?:[ \t]+|$)(.*)$")
_MD_TRAIL_HASH_RE = re.compile(r"[ \t]+#+[ \t]*$")


def parse_markdown_headings(text: str) -> List[Tuple[int, int, str]]:
    """Return ``[(0_based_line, level_1_to_6, display_text), ...]`` for ATX Markdown headings.

    Skips leading YAML frontmatter and fenced code blocks (````` or ``~~~``).
    """
    lines = text.splitlines()
    out: List[Tuple[int, int, str]] = []
    i = 0
    n = len(lines)

    # Skip leading YAML frontmatter (`---` ... `---` / `...`)
    if n >= 2 and lines[0].strip() == "---":
        j = 1
        while j < n and lines[j].strip() not in ("---", "..."):
            j += 1
        if j < n:
            i = j + 1

    fence_char = ""
    fence_len = 0
    while i < n:
        line = lines[i]
        fm = _MD_FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not fence_char:
                fence_char, fence_len = marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and line[fm.end():].strip() == "":
                fence_char, fence_len = "", 0
            i += 1
            continue
        if not fence_char:
            hm = _MD_HEADING_RE.match(line)
            if hm:
                hashes = hm.group(1)
                title = _MD_TRAIL_HASH_RE.sub("", hm.group(2)).strip()
                if title:
                    out.append((i, len(hashes), f"{hashes} {title}"))
        i += 1
    return out


def sticky_headings_for_scroll(
    headings: List[Tuple[int, int, str]],
    line_y: Callable[[int], float],
    vscroll_y: float,
    row_height: float,
    max_rows: int = 4,
) -> List[Tuple[int, int, str]]:
    """Return active sticky Markdown headings scrolled above the viewport (VS Code style).

    Each heading enters the sticky stack once its top edge scrolls above the slot it would
    occupy (`vscroll_y + depth * row_height`). When a shallower or sibling heading approaches
    from below, deeper stale children pop before covering it.
    """
    if not headings or row_height <= 0 or max_rows <= 0:
        return []
    stack: List[Tuple[int, int, str]] = []
    for line_no, level, text in headings:
        y = line_y(line_no)
        new_depth = sum(1 for h in stack if h[1] < level)
        if new_depth >= max_rows:
            if y >= vscroll_y + len(stack) * row_height:
                break
            continue
        if y < vscroll_y + new_depth * row_height:
            stack = [h for h in stack if h[1] < level]
            stack.append((line_no, level, text))
        else:
            while len(stack) > new_depth and y < vscroll_y + len(stack) * row_height:
                stack.pop()
            break
    return stack

