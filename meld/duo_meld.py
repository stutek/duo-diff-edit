#!/usr/bin/env python3
"""Duo Diff Edit — Meld frontend (3-pane: Proposal | Working | Git index).

Wraps the system-installed Meld (Python 3 + GTK3 + GtkSourceView 4) via clean
composition controllers (`DuoDiffController`, `DuoWindowController`) without
forking Meld's source tree:
  - Separate application_id (`io.github.stutek.DuoDiffEdit`) and taskbar icon
  - 3-pane layout in git repos: Left = agent proposal, Middle = your working file,
    Right = git staged index (equals HEAD before staging); 2-pane outside git
  - Markdown (and any other) syntax highlighting applied to all panes
  - Command line as the only agent interface (`--session`, `--proposal` in the project's
    git-ignored `.private/`; a later launch hands its argv to the running window over D-Bus),
    silent left reload, events log (`SAVE manual`, `ACCEPT`, `PREFER`, `RESTORE`, `STAGE`, `COMMIT`),
    word-by-word navigation/copy (`Shift+Alt+arrows`), and one-click jump back to
    the owning agent session (`↗ <label>`, `Ctrl+Shift+A`).

License: GPL-2.0-or-later (uses GNU GPL-2.0+ Meld).
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GtkSource", "4")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, GtkSource, Pango, PangoCairo  # noqa: E402
import cairo  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import protocol  # noqa: E402
import preview as md_preview  # noqa: E402

APP_ID = "io.github.stutek.DuoDiffEdit"
APP_NAME = "Duo Diff Edit"
LINKMAP_WIDTH = 4        # Meld default is 50 px
ACTIONGUTTER_WIDTH = 13  # Meld default is 20 px; 12 px arrow icons need 13 px (11 px button + 1 px each side)
ARROW_WIDTH, ARROW_HEIGHT = 13, 12  # the pending transfer's arrow at rest; it grows to twice that
ARROW_FRAMES, ARROW_FRAME_MS = 16, 50  # one growth takes 0.8 s
COMMIT_WAIT_S = 90       # a commit request without a commit after this long is reported as not taken
LINENUM_XPAD = 1         # Meld default is 3 px on each side of the line numbers
WORD_YELLOW = "#fef08a"  # word differs Proposal <-> Working
WORD_GREEN = "#bbf7d0"   # word differs Working <-> git index
FRAME_YELLOW = "#ca8a04"  # transfer frame between Proposal and Working (accept or reject)
FRAME_GREEN = "#16a34a"   # transfer frame between Working and git index (stage or restore)


def _rgb(hex_colour: str) -> Tuple[float, float, float]:
    return tuple(int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]
# Set Wayland app_id / X11 WM_CLASS immediately before any GTK/GDK display init
GLib.set_prgname(APP_ID)
Gdk.set_program_class(APP_ID)

_BOOTSTRAPPED = False


def bootstrap_meld() -> None:
    """Register Meld's compiled GResources and GSettings, then switch to Duo's app ID."""
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return
    import gettext
    import locale
    import meld.conf
    import meld.settings

    locale_domain = meld.conf.__package__
    locale_dir = str(meld.conf.LOCALEDIR)
    gettext.bindtextdomain(locale_domain, locale_dir)
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        locale.setlocale(locale.LC_ALL, "C")
    gettext.textdomain(locale_domain)
    trans = gettext.translation(locale_domain, localedir=locale_dir, fallback=True)
    meld.conf._ = trans.gettext
    meld.conf.ngettext = trans.ngettext

    # Load Meld's GResource using its original filename before overriding APPLICATION_ID
    resource_file = os.path.join(str(meld.conf.DATADIR), "org.gnome.Meld.gresource")
    resources = Gio.resource_load(resource_file)
    Gio.resources_register(resources)

    style_path = os.path.join(str(meld.conf.DATADIR), "styles")
    GtkSource.StyleSchemeManager.get_default().append_search_path(style_path)

    meld.settings.create_settings()

    # Own identity for D-Bus single-instance and separate Wayland/X11 taskbar icon
    meld.conf.APPLICATION_ID = APP_ID
    meld.conf.APPLICATION_NAME = APP_NAME
    GLib.set_prgname(APP_ID)
    Gdk.set_program_class(APP_ID)

    icon_dir = HERE / "icons"
    if icon_dir.is_dir():
        Gtk.IconTheme.get_default().append_search_path(str(icon_dir))
    icon_file = icon_dir / f"{APP_ID}.svg"
    if icon_file.is_file():
        try:
            Gtk.Window.set_default_icon_from_file(str(icon_file))
        except GLib.Error:
            pass

    _BOOTSTRAPPED = True


_LANGUAGE_KEEPERS: Dict[str, GtkSource.Buffer] = {}


def _keep_language(language: Optional[GtkSource.Language]) -> None:
    """Hold a parsed language for the life of the process.

    GtkSourceView drops the parsed definition with its last buffer and parses it again for the next
    one. With libxml2 2.15 every parse leaves its .lang files open, until the process runs out of
    file descriptors ("Error flushing display: Too many open files").
    """
    if language is not None and language.get_id() not in _LANGUAGE_KEEPERS:
        keeper = _LANGUAGE_KEEPERS[language.get_id()] = GtkSource.Buffer()
        keeper.set_language(language)


def _recolor_after(method):
    """Recompute word colours right after a transfer, before the next frame, so no stale colour flashes.

    Typing keeps the 250 ms debounce (a recompute costs ~20 ms per pane pair on a 150-line report);
    nested transfers (Alt+Right -> replace_chunk) recompute once, at the outermost call.
    """
    import functools

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        self._transfer_depth += 1
        try:
            return method(self, *args, **kwargs)
        finally:
            self._transfer_depth -= 1
            if self._transfer_depth == 0:
                self._refresh_word_colors_now()

    return wrapper


def _buffer_text(buf: Gtk.TextBuffer) -> str:
    text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
    if hasattr(buf, "get_implicit_trailing_newline") and buf.get_implicit_trailing_newline():
        if text and not text.endswith("\n"):
            text += "\n"
    return text


def _text_for_buffer(buf: Gtk.TextBuffer, disk_text: str) -> str:
    if hasattr(buf, "get_implicit_trailing_newline") and buf.get_implicit_trailing_newline():
        if disk_text.endswith("\r\n"):
            return disk_text[:-2]
        if disk_text.endswith("\n"):
            return disk_text[:-1]
    return disk_text


def _file_sig(path: pathlib.Path) -> Optional[Tuple[int, int]]:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _ensure_proposal(user_file: str, proposal_path: pathlib.Path) -> None:
    protocol.ensure_proposal(user_file, proposal_path)


def _install_desktop() -> None:
    apps_dir = pathlib.Path.home() / ".local" / "share" / "applications"
    icons_dir = pathlib.Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    apps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    icon_src = HERE / "icons" / f"{APP_ID}.svg"
    icon_dst = icons_dir / f"{APP_ID}.svg"
    shutil.copyfile(icon_src, icon_dst)

    tpl = (HERE / f"{APP_ID}.desktop").read_text(encoding="utf-8")
    exec_cmd = f"{sys.executable} {HERE / 'duo_meld.py'}"
    desktop_dst = apps_dir / f"{APP_ID}.desktop"
    desktop_dst.write_text(
        tpl.replace("__EXEC__", exec_cmd).replace("__ICON__", str(icon_dst)),
        encoding="utf-8",
    )
    os.chmod(desktop_dst, 0o755)
    # Refresh desktop & KDE caches so Plasma picks up the icon immediately on Wayland
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(apps_dir)], check=False)
    if shutil.which("gtk-update-icon-cache"):
        subprocess.run(["gtk-update-icon-cache", "-f", "-t", str(icons_dir.parent.parent)], check=False)
    if shutil.which("kbuildsycoca6"):
        subprocess.run(["kbuildsycoca6"], check=False)
    print(f"Installed icon:    {icon_dst}")
    print(f"Installed desktop: {desktop_dst}")


def jump_to_agent_session(session: Dict[str, Any]) -> bool:
    """Raise/open the agent session that owns the current proposal.

    Supports:
      1. Safe deep-link URLs (vscode://, claude://, antigravity://, cursor://, https://)
      2. KDE Plasma 6 KWin window raise via qdbus6 (matching pid, resource_class, window_title)
      3. X11 wmctrl fallback (no shell execution; strictly argv lists).
    """
    acted = False
    url = session.get("url")
    if url and protocol.is_safe_jump_url(url):
        try:
            Gio.AppInfo.launch_default_for_uri(url, None)
            acted = True
        except GLib.Error:
            pass

    script = protocol.build_kwin_raise_script(session)
    if script and sys.platform == "linux" and os.environ.get("DBUS_SESSION_BUS_ADDRESS") and shutil.which("qdbus6"):
        sdir = protocol.sessions_dir()
        if not protocol.prepare_private_dir(sdir):
            name = f"duo-jump-{os.getpid()}-{int(time.time() * 1000)}"
            js_file = sdir / f".{name}.js"
            try:
                protocol.atomic_write_private(js_file, script)
                res = subprocess.run(
                    ["qdbus6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", str(js_file), name],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3, text=True,
                )
                sid = res.stdout.strip()
                if res.returncode == 0 and sid:
                    subprocess.run(
                        ["qdbus6", "org.kde.KWin", f"/Scripting/Script{sid}", "org.kde.kwin.Script.run"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3,
                    )
                    acted = True

                    def _unload():
                        try:
                            subprocess.run(
                                ["qdbus6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", name],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3,
                            )
                        except OSError:
                            pass
                        js_file.unlink(missing_ok=True)
                        return False

                    GLib.timeout_add(1500, _unload)
                else:
                    js_file.unlink(missing_ok=True)
            except (OSError, subprocess.SubprocessError):
                js_file.unlink(missing_ok=True)

    if not acted and sys.platform == "linux" and shutil.which("wmctrl"):
        needle = session.get("window_title") or session.get("resource_class")
        if needle:
            try:
                res = subprocess.run(["wmctrl", "-a", needle], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
                acted = res.returncode == 0
            except (OSError, subprocess.SubprocessError):
                pass
    return acted


def build_classes():
    """Import Meld UI classes after bootstrap_meld() and return (DuoApp, DuoWindowController, DuoDiffController)."""
    bootstrap_meld()

    from meld.actiongutter import ActionIcons
    from meld.const import ActionMode
    from meld.filediff import FileDiff
    from meld.matchers.diffutil import consume_blank_lines, reverse_chunk
    from meld.matchers.myers import DiffChunk
    from meld.meldapp import MeldApp
    from meld.meldwindow import MeldWindow
    from meld.sourceview import LanguageManager

    # Scale chunk arrows to 12 px so narrower 13 px action gutters fit them without clipping
    ActionIcons.pixbuf_height = 12
    ActionIcons.icon_cache.clear()

    DUO_CSS = b"""
    .meld-actionbar > revealer > box {
        padding: 3px 0px;
    }
    """

    class DuoDiffController:
        """Attaches Duo Diff Edit behaviour onto a standard Meld FileDiff instance."""

        def __init__(
            self,
            doc: FileDiff,
            user_file: str,
            proposal_path: pathlib.Path,
            *,
            git_root: Optional[str] = None,
            git_rel: Optional[str] = None,
            git_shadow: Optional[pathlib.Path] = None,
            proposal_read_only: bool = True,
            wrap_lines: bool = True,
            show_line_numbers: bool = True,
            on_session_changed: Optional[Callable[[], None]] = None,
            on_commit_status: Optional[Callable[[], None]] = None,
            on_working_changed: Optional[Callable[["DuoDiffController"], None]] = None,
            on_working_scrolled: Optional[Callable[["DuoDiffController", int], None]] = None,
        ):
            self.doc = doc
            self.user_file = os.path.abspath(user_file)
            self.proposal_path = proposal_path
            self.git_root = git_root
            self.git_rel = git_rel
            self.git_shadow = git_shadow
            self.proposal_read_only = proposal_read_only
            self._on_session_changed = on_session_changed
            self._on_commit_status = on_commit_status
            self.commit_status = ""  # short, the button's label; the tooltip carries the detail
            self.commit_detail = ""
            self._commit_after_save = False
            self._commit_wait: Optional[Tuple[str, float]] = None  # (index entry, deadline)
            self._on_working_changed = on_working_changed
            self._on_working_scrolled = on_working_scrolled
            self._suppress_preview_scroll_until = 0.0
            self._preview_change_timer: Optional[int] = None
            self._recovery_timer: Optional[int] = None
            self._recovery_checked = False
            self._loaded_panes: set = set()
            self._hint: Optional[Tuple[int, str]] = None
            self._arrows: List[Tuple[Gtk.Widget, int, Gtk.TextIter, str]] = []  # see _arrow_specs()
            self._arrow_timer: Optional[int] = None
            self._arrow_tick = 0
            self._hidden_icons: Dict[Gtk.Widget, dict] = {}
            self.recovered_on_load = False
            self.pane_proposal = 0
            self.pane_working = 1
            self.pane_git = 2 if (git_root and git_rel and git_shadow) else None

            self._session_path = protocol.session_of(self.user_file)
            self._last_session_sig = _file_sig(self._session_path) if self._session_path else None
            self.agent_session: Optional[Dict[str, Any]] = protocol.read_session(self.user_file)
            self._last_proposal_sig = _file_sig(self.proposal_path)
            self._last_git_hash = ""
            self._timers: List[int] = []
            self._mirror_tags: List[Gtk.TextTag] = []
            self._stage_tags: List[Gtk.TextTag] = []
            # Permanent word colours: pale yellow = Proposal <-> Working, pale green = Working <-> Git index
            self._perm_prop_tags: List[Gtk.TextTag] = []
            self._perm_stage_tags: List[Gtk.TextTag] = []
            self._both_tags: List[Gtk.TextTag] = []
            self._both_stage_tags: List[Gtk.TextTag] = []
            self._resync_after_diff = False
            self._both_spans: List[Tuple[Tuple[int, int], Tuple[int, int]]] = []
            self._word_cache: List[dict] = []
            self._stage_cache: List[dict] = []
            self._word_colors_timer: Optional[int] = None
            self._transfer_depth = 0
            self._last_step: Optional[Tuple[Tuple[int, int], int]] = None
            self._table_tags: List[Gtk.TextTag] = []
            self._table_timers: Dict[int, int] = {}
            self._is_markdown = self.user_file.lower().endswith((".md", ".markdown"))
            self._md_headings: Dict[int, List[Tuple[int, int, str]]] = {}
            self._sticky_rows: Dict[int, List[Tuple[int, int, str]]] = {}
            self._sticky_hover: Dict[int, Optional[int]] = {}
            self._pending_stage: Optional[Tuple[Tuple[int, int], Tuple[int, int]]] = None
            self._pending_stage_cursor: Optional[Tuple[int, Tuple[int, int]]] = None
            self._last_accept_pane: int = self.pane_working

            # Meld's own manager: a second one has its own language objects, so every refresh would switch between them
            self._source_language = LanguageManager.manager.guess_language(self.user_file, None)

            # Save original bound methods on this FileDiff instance before wrapping
            self._orig_file_loaded = doc.file_loaded
            self._orig_on_file_changed = doc.on_file_changed
            self._orig_replace_chunk = doc.replace_chunk
            self._orig_copy_chunk = doc.copy_chunk
            self._orig_delete_chunk = doc.delete_chunk
            self._orig_save_file = doc.save_file
            self._orig_file_saved_cb = doc.file_saved_cb
            self._orig_connect_buffer_handlers = doc._connect_buffer_handlers

            doc.file_loaded = self._file_loaded
            doc.on_file_changed = self._on_file_changed
            doc.replace_chunk = self.replace_chunk
            doc.copy_chunk = self.copy_chunk
            doc.delete_chunk = self.delete_chunk
            doc.save_file = self.save_file
            doc.file_saved_cb = self._file_saved_cb
            doc._connect_buffer_handlers = self._connect_buffer_handlers
            doc.duo = self
            self.mirrored: Optional[Dict[str, Any]] = None

            for i in range(doc.num_panes):
                tv = doc.textview[i]
                buf = doc.textbuffer[i]
                self._apply_language(buf)
                # Created before the active tags so those (and yellow over green) take priority
                self._perm_stage_tags.append(
                    buf.create_tag("duo-word-staged", background=WORD_GREEN, foreground="#052e16")
                )
                self._perm_prop_tags.append(
                    buf.create_tag("duo-word-proposed", background=WORD_YELLOW, foreground="#111827")
                )
                # A Middle word that differs from BOTH sides: white here, then painted half yellow (top)
                # and half green (bottom) by _draw_both_halves, so neither difference hides the other.
                self._both_tags.append(buf.create_tag("duo-word-both", background="#ffffff", foreground="#111827"))
                tag = buf.create_tag(
                    "duo-word-mirror",
                    background="#fde047",
                    foreground="#111827",
                )
                self._mirror_tags.append(tag)
                stag = buf.create_tag(
                    "duo-stage-ready",
                    background="#4ade80",
                    foreground="#052e16",
                    weight=Pango.Weight.BOLD,
                )
                self._stage_tags.append(stag)
                # Active duo-stage-ready overlapping a Proposal diff: white background with bold
                # so _draw_both_halves paints crisp active yellow (top) + active green (bottom).
                self._both_stage_tags.append(
                    buf.create_tag(
                        "duo-word-both-stage",
                        background="#ffffff",
                        foreground="#052e16",
                        weight=Pango.Weight.BOLD,
                    )
                )
                # Markdown table rows never soft-wrap (the pane scrolls sideways instead), so a table
                # padded for plain-text reading stays aligned at any pane width; prose still wraps.
                ttag = buf.create_tag("duo-table-nowrap", wrap_mode=Gtk.WrapMode.NONE)
                self._table_tags.append(ttag)
                if self._is_markdown:
                    buf.connect("changed", self._schedule_table_nowrap, i)
                tv.connect("key-press-event", self._on_duo_key_press, i)
                buf.connect("changed", self._schedule_word_colors)
                buf.connect("mark-set", self._on_mark_set)
                tv.connect_after("draw", self._draw_overlays, i)
                if self._is_markdown:
                    tv.connect_after("draw", self._draw_sticky_headings, i)
                    tv.connect("button-press-event", self._on_sticky_button_press, i)
                    tv.connect("motion-notify-event", self._on_sticky_motion, i)
                    tv.connect("leave-notify-event", self._on_sticky_leave, i)
                if i in (self.pane_proposal, self.pane_git):
                    tv.connect("paste-clipboard", self._on_guarded_clipboard, i)
                    tv.connect("cut-clipboard", self._on_guarded_clipboard, i)

            # Meld's DiffGrid.do_size_allocate skips Gtk.Grid.do_size_allocate (bgo#779883),
            # leaving GtkGrid's CSS gadget unallocated and flooding stderr with ~100/s
            # "Drawing a gadget with negative dimensions" Gtk-WARNINGs inside DiffGrid.do_draw.
            # Handling "draw" directly via Gtk.Container.do_draw renders all children and
            # resize handles identically without touching the unallocated Grid CSS gadget.
            grid = getattr(doc, "grid", None)
            if grid is not None:
                def _on_grid_draw(g, cr):
                    Gtk.Container.do_draw(g, cr)
                    if hasattr(g, "_handle1"):
                        g._handle1.draw(cr)
                    if hasattr(g, "_handle2"):
                        g._handle2.draw(cr)
                    self._draw_arrows(g, cr)  # last: the enlarged arrow overlaps the neighbouring widgets
                    return True

                grid.connect("draw", _on_grid_draw)

            # Narrow Meld's grey dividers (LinkMap 50->4 px, ActionGutter 20->13 px, line-number
            # padding 3->1 px) and use overlay scrollbars: each grey strip between editors is then
            # 30 px of dividers plus the next pane's line numbers (digits + 2 px).
            for lm_widget in getattr(doc, "linkmap", ()):
                lm_widget.set_size_request(LINKMAP_WIDTH, -1)
            for gutter in getattr(doc, "actiongutter", ()):
                gutter.set_size_request(ACTIONGUTTER_WIDTH, -1)
                # After Meld's own handlers, which set gutter.pointer_chunk to the hovered arrow's block
                for signal_name in ("motion-notify-event", "enter-notify-event", "leave-notify-event"):
                    gutter.connect_after(signal_name, self._on_gutter_hover)
            for idx in range(doc.num_panes):
                line_renderer = getattr(doc.textview[idx], "line_renderer", None)
                if line_renderer is not None:
                    line_renderer.set_padding(LINENUM_XPAD, 0)
            for sw in getattr(doc, "scrolledwindow", ())[:doc.num_panes]:
                sw.set_overlay_scrolling(True)
            if self._is_markdown:
                for idx in range(doc.num_panes):
                    adj = doc.scrolledwindow[idx].get_vadjustment()
                    if adj is not None:
                        adj.connect("value-changed", lambda _a, v=doc.textview[idx]: v.queue_draw())

            # Hook Working pane edits and scroll for the synced Markdown Preview window
            doc.textbuffer[self.pane_working].connect("changed", self._on_working_buffer_changed)
            w_adj = doc.scrolledwindow[self.pane_working].get_vadjustment()
            if w_adj is not None:
                w_adj.connect("value-changed", self._on_working_vscroll)

            # MeldSourceView.do_realize() binds wrap-mode and show-line-numbers from GSettings;
            # apply Duo defaults once mapped/idle so all panes get them while staying toggleable.
            def _apply_view_defaults(*_args):
                for idx in range(doc.num_panes):
                    if wrap_lines:
                        doc.textview[idx].set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
                    if show_line_numbers:
                        doc.textview[idx].set_show_line_numbers(True)
                return False

            doc.connect_after("map", _apply_view_defaults)
            GLib.idle_add(_apply_view_defaults)

            # Colour the Left (Proposal) pane from the 2-way Proposal <-> Working diff only, never
            # Meld's 3-way conflict union with Git (equal Proposal/Working lines inside a Working <-> Git
            # change would otherwise be painted pink on Left). Middle and Right stay untouched.
            self._left_chunks: List[Any] = []
            doc.textview[self.pane_proposal].chunk_iter = self._proposal_chunk_iter
            doc.linediffer.connect_after("diffs-changed", self._sync_proposal_chunks)

            # Meld computes the line diff in the background; when a silent reload swapped the
            # proposal, nothing redrew the panes once it finished, so the colours stayed stale
            # until the user scrolled. Redraw (and recolour words) after every finished diff.
            doc.linediffer.connect_after("diffs-changed", self._on_diffs_changed)

            # The proposal and the git index change on disk by design and are reloaded silently;
            # Meld's own file monitor would otherwise race the poll and show a "File … has changed
            # on disk / Reload" bar over the Left pane after every agent write.
            for p in (self.pane_proposal, self.pane_git):
                if p is not None:
                    doc.textbuffer[p].data.disconnect_by_func(doc.notify_file_changed)

            self._timers.append(GLib.timeout_add(400, self._poll_proposal))
            self._timers.append(GLib.timeout_add(600, self._poll_session))
            if self.pane_git is not None:
                self._timers.append(GLib.timeout_add(1000, self._poll_git_index))
                self._timers.append(GLib.timeout_add(1000, self._poll_commit))
            doc.connect("destroy", self._on_destroy)

        def _on_destroy(self, *_args) -> None:
            ctx = GLib.MainContext.default()
            if self._preview_change_timer is not None and ctx.find_source_by_id(self._preview_change_timer) is not None:
                GLib.source_remove(self._preview_change_timer)
                self._preview_change_timer = None
            if self._recovery_timer is not None and ctx.find_source_by_id(self._recovery_timer) is not None:
                GLib.source_remove(self._recovery_timer)
                self._recovery_timer = None
            for tid in list(self._table_timers.values()):
                if ctx.find_source_by_id(tid) is not None:
                    GLib.source_remove(tid)
            self._table_timers.clear()
            for tid in self._timers:
                if ctx.find_source_by_id(tid) is not None:
                    GLib.source_remove(tid)
            self._timers.clear()
            if self._arrow_timer is not None and ctx.find_source_by_id(self._arrow_timer) is not None:
                GLib.source_remove(self._arrow_timer)
            self._arrow_timer = None
            if self._word_colors_timer is not None and ctx.find_source_by_id(self._word_colors_timer) is not None:
                GLib.source_remove(self._word_colors_timer)
            self._word_colors_timer = None

        # --- Left pane 2-way Proposal <-> Working colouring ---------------------

        def _proposal_chunks(self) -> List[Any]:
            """2-way Proposal -> Working chunks for the Left pane, red where Middle shows a 3-way conflict.

            Only the lines that differ between the two are chunks, so a conflict never paints equal lines.
            """
            ld = self.doc.linediffer
            raw = ld.diffs[0] if ld.diffs else ()
            if ld.ignore_blanks and raw:
                texts = getattr(self.doc, "buffer_filtered", self.doc.buffer_texts)
                raw = [c for c in (consume_blank_lines(c, texts, 1, 0) for c in raw) if c is not None]
            chunks = [reverse_chunk(c) for c in raw]
            if self.pane_git is None:
                return chunks
            conflicts = [c for c in ld.pair_changes(self.pane_working, self.pane_proposal) if c.tag == "conflict"]

            def overlaps(a0: int, a1: int, b0: int, b1: int) -> bool:
                if a0 == a1 or b0 == b1:  # an empty side (inserted or deleted lines) counts when it touches
                    return a0 <= b1 and b0 <= a1
                return a0 < b1 and b0 < a1

            return [
                chunk._replace(tag="conflict")
                if any(overlaps(chunk.start_b, chunk.end_b, c.start_a, c.end_a) for c in conflicts) else chunk
                for chunk in chunks
            ]

        def _proposal_chunk_iter(self, bounds: Tuple[int, int]):
            lo, hi = bounds
            for chunk in self._left_chunks:
                if chunk.end_a < lo:
                    continue
                if chunk.start_a > hi + 1:
                    break
                yield chunk

        def _sync_proposal_chunks(self, *_args) -> None:
            """Keep Left pane's view, overview map, and Left -> Middle action gutter on the 2-way diff."""
            self._left_chunks = self._proposal_chunks()
            chunkmaps = getattr(self.doc, "chunkmap", ())
            if self.pane_proposal < len(chunkmaps):
                chunkmaps[self.pane_proposal].chunks = list(self._left_chunks)
            for gutter in getattr(self.doc, "actiongutter", ()) or ():
                if (
                    getattr(gutter, "source_view", None) is self.doc.textview[self.pane_proposal]
                    and getattr(gutter, "target_view", None) is self.doc.textview[self.pane_working]
                ):
                    gutter.chunks = list(self._left_chunks)

        # --- Permanent word colours ---------------------------------------------

        def _on_diffs_changed(self, *_args) -> None:
            def redraw() -> bool:
                doc = self.doc
                for i in range(doc.num_panes):
                    doc.textview[i].queue_draw()
                for lm in getattr(doc, "linkmap", ())[: max(0, doc.num_panes - 1)]:
                    lm.queue_draw()
                for gutter in getattr(doc, "actiongutter", ()) or ():
                    gutter.queue_draw()
                # set_text() of a silent reload scrolled that pane to the top, and Meld can only tie the
                # panes once the new diff exists: realign everything to Middle now.
                if self._resync_after_diff and not doc._sync_vscroll_lock:
                    self._resync_after_diff = False
                    doc._sync_vscroll(doc.scrolledwindow[self.pane_working].get_vadjustment(), self.pane_working)
                return False

            GLib.idle_add(redraw)
            self._schedule_word_colors()

        def _schedule_word_colors(self, *_args) -> None:
            if self._word_colors_timer is None:
                self._word_colors_timer = GLib.timeout_add(250, self._refresh_word_colors)

        def _refresh_word_colors_now(self) -> None:
            if self._word_colors_timer is not None:
                ctx = GLib.MainContext.default()
                if ctx.find_source_by_id(self._word_colors_timer) is not None:
                    GLib.source_remove(self._word_colors_timer)
            self._refresh_word_colors()

        def _refresh_word_colors(self) -> bool:
            """Colour every word change: pale yellow Proposal <-> Working, pale green Working <-> Git index."""
            self._word_colors_timer = None
            doc = self.doc
            for i in range(doc.num_panes):
                buf = doc.textbuffer[i]
                s, e = buf.get_bounds()
                buf.remove_tag(self._perm_prop_tags[i], s, e)
                buf.remove_tag(self._perm_stage_tags[i], s, e)
                buf.remove_tag(self._both_tags[i], s, e)
            self._word_cache = self._word_changes()
            for ch in self._word_cache:
                self._apply_span_tag(self.pane_proposal, self._perm_prop_tags, ch["a"])
                self._apply_span_tag(self.pane_working, self._perm_prop_tags, ch["b"])
            self._stage_cache = self._stage_word_changes()
            for ch in self._stage_cache:
                self._apply_span_tag(self.pane_working, self._perm_stage_tags, ch["a"])
                self._apply_span_tag(self.pane_git, self._perm_stage_tags, ch["b"])
            # Middle text that differs from the proposal AND from the git index
            self._both_spans = []
            for pc in self._word_cache:
                for sc in self._stage_cache:
                    s0, s1 = max(pc["b"][0], sc["a"][0]), min(pc["b"][1], sc["a"][1])
                    if s0 < s1:
                        self._both_spans.append((s0, s1))
                        self._apply_span_tag(self.pane_working, self._both_tags, (s0, s1))
            self._sync_both_stage_tag()
            self._refresh_transfer_hint()
            for i in range(doc.num_panes):
                doc.textview[i].queue_draw()
            return False

        def _apply_span_tag(self, pane: Optional[int], tags: List[Gtk.TextTag], span) -> None:
            if pane is None or span[0] == span[1]:
                return
            buf = self.doc.textbuffer[pane]
            buf.apply_tag(tags[pane], self._iter_at(buf, span[0]), self._iter_at(buf, span[1]))

        def _on_mark_set(self, buf, _it, mark) -> None:
            if mark is buf.get_insert():
                self._refresh_transfer_hint()

        def _tag_ranges(self, buf, tag) -> List[Tuple[Gtk.TextIter, Gtk.TextIter]]:
            ranges = []
            it = buf.get_start_iter()
            if not it.has_tag(tag) and not it.forward_to_tag_toggle(tag):
                return ranges
            while True:
                start = it.copy()
                if not it.forward_to_tag_toggle(tag):
                    it = buf.get_end_iter()
                ranges.append((start, it.copy()))
                if not it.forward_to_tag_toggle(tag):
                    return ranges

        # --- Transfer hint: frames around what would be transferred ---------------
        # Only two things draw them: held Alt keys (instead of the cursor) and the mouse over a gutter arrow.

        def _lines_span(self, pane: int, first: int, last: int) -> Tuple[Gtk.TextIter, Gtk.TextIter]:
            """Lines [first, last) of a pane; an empty span marks an insertion point."""
            buf = self.doc.textbuffer[pane]
            start = buf.get_iter_at_line(min(first, buf.get_line_count() - 1))
            end = start.copy()
            if last > first:
                end = buf.get_iter_at_line(last - 1)
                if not end.ends_line():
                    end.forward_to_line_end()
            return start, end

        def hover_hint(self) -> Tuple[Dict[int, Tuple[Gtk.TextIter, Gtk.TextIter]], Optional[int], Optional[str]]:
            """Spans per pane for the arrow under the mouse, the pane it copies onto (the sink), and the colour."""
            views = list(self.doc.textview[: self.doc.num_panes])
            for gutter in getattr(self.doc, "actiongutter", ()) or ():
                chunk = gutter.pointer_chunk
                if chunk is None or chunk not in gutter.chunks:
                    continue
                src, dst = views.index(gutter.source_view), views.index(gutter.target_view)
                spans = self._block_spans(src, dst, chunk)
                colour = self._frame_colour(src, dst)
                if gutter._classify_change_actions(chunk) == ActionMode.Delete:
                    return {src: spans[src]}, None, colour
                return spans, dst, colour
            return {}, None, None

        def _frame_colour(self, src: int, dst: int) -> str:
            return FRAME_GREEN if self.pane_git in (src, dst) else FRAME_YELLOW

        def _block_spans(self, src: int, dst: int, chunk) -> Dict[int, Tuple[Gtk.TextIter, Gtk.TextIter]]:
            return {
                src: self._lines_span(src, chunk.start_a, chunk.end_a),
                dst: self._lines_span(dst, chunk.start_b, chunk.end_b),
            }

        def _on_gutter_hover(self, *_args) -> bool:
            for i in range(self.doc.num_panes):
                self.doc.textview[i].queue_draw()
            self._sync_arrows()
            return False

        # --- The arrow of the pending transfer: enlarged, in the frame's colour, the other arrows hidden ---

        def _arrow_specs(self) -> List[Tuple[Gtk.Widget, int, Gtk.TextIter, str]]:
            """(gutter, source pane, first source line, colour) of each direction the held keys or hover allow."""
            doc = self.doc
            views = list(doc.textview[: doc.num_panes])
            gutters = {
                (views.index(g.source_view), views.index(g.target_view)): g
                for g in getattr(doc, "actiongutter", ()) or ()
                if g.source_view in views and g.target_view in views
            }
            spans, _sink, colour, pair = self._keyed_hint()
            if spans:
                pane, mode = self._hint
                src, dst = pair
                if mode == "stage-word":
                    directions = [(dst, src)] if pane == self.pane_git else [(src, dst), (dst, src)]
                elif mode != "stage" and src == self.pane_proposal:
                    directions = [(src, dst), (dst, src)]  # Alt works both ways there
                else:
                    directions = [(src, dst)]
                return [(gutters[d], d[0], spans[d[0]][0], colour) for d in directions if d in gutters and d[0] in spans]
            for (src, dst), gutter in gutters.items():
                chunk = gutter.pointer_chunk
                # Delete (X) and copy above/below have no transfer direction: Meld's own icon stays
                if chunk is None or chunk not in gutter.chunks:
                    continue
                if gutter._classify_change_actions(chunk) == ActionMode.Replace:
                    start = self._block_spans(src, dst, chunk)[src][0]
                    return [(gutter, src, start, self._frame_colour(src, dst))]
            return []

        def _sync_arrows(self) -> None:
            self._arrows = self._arrow_specs()
            gutters = getattr(self.doc, "actiongutter", ()) or ()
            for gutter in gutters:
                if self._arrows and gutter not in self._hidden_icons:
                    # Blank icons, not hidden buttons: the mouse can still move to another arrow
                    blank = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 1, 1)
                    blank.fill(0)
                    self._hidden_icons[gutter] = gutter.action_map
                    gutter.action_map = {action: blank for action in gutter.action_map}
                elif not self._arrows and gutter in self._hidden_icons:
                    gutter.action_map = self._hidden_icons.pop(gutter)
                gutter.queue_draw()
            if self._arrows and self._arrow_timer is None:
                self._arrow_tick = 0
                self._arrow_timer = GLib.timeout_add(ARROW_FRAME_MS, self._on_arrow_tick)
            elif not self._arrows and self._arrow_timer is not None:
                GLib.source_remove(self._arrow_timer)
                self._arrow_timer = None
            grid = getattr(self.doc, "grid", None)
            if grid is not None:
                grid.queue_draw()

        def _on_arrow_tick(self) -> bool:
            self._arrow_tick += 1
            if self._arrow_tick % 6 == 0:  # the text or the block under the mouse may be gone meanwhile
                self._sync_arrows()
            grid = getattr(self.doc, "grid", None)
            if grid is not None:
                grid.queue_draw()
            return self._arrow_timer is not None

        def arrow_shapes(self) -> List[Tuple[float, float, int, str]]:
            """(tail x, centre y, +1 rightwards or -1 leftwards, colour) in grid coordinates; off-screen ones left out."""
            grid = getattr(self.doc, "grid", None)
            shapes = []
            centres = []  # the gutters' centres, to find the middle of a divider used both ways
            for gutter, _src, _start, _colour in self._arrows:
                gx = None if grid is None else gutter.translate_coordinates(grid, 0, 0)
                centres.append(None if gx is None else gx[0] + gutter.get_allocated_width() / 2)
            both_ways = len(self._arrows) == 2 and None not in centres
            for (gutter, src, start, colour), centre in zip(self._arrows, centres):
                tv = self.doc.textview[src]
                y, height = tv.get_line_yrange(start)
                _x, wy = tv.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, 0, y)
                middle = wy + min(height, 2 * ARROW_HEIGHT) / 2
                if centre is None or not 0 <= middle <= tv.get_allocated_height():
                    continue
                gy = tv.translate_coordinates(grid, 0, int(middle))
                if gy is None:
                    continue
                direction = 1 if gutter.target_view.translate_coordinates(tv, 0, 0)[0] > 0 else -1
                # Both ways: the two grow apart from the divider's middle, so they never cover each other
                tail = sum(centres) / 2 if both_ways else centre - direction * ARROW_WIDTH / 2
                shapes.append((tail, gy[1], direction, colour))
            return shapes

        def _draw_arrows(self, _grid, cr) -> None:
            if not self._arrows:
                return
            # Grows from its tail towards the sink, then starts again
            phase = (self._arrow_tick % ARROW_FRAMES) / (ARROW_FRAMES - 1)
            scale = 1.0 + phase
            for tail, y, direction, colour in self.arrow_shapes():
                length, half = ARROW_WIDTH * scale, ARROW_HEIGHT * scale / 2
                neck, tip = tail + direction * length * 0.5, tail + direction * length
                cr.save()
                cr.move_to(tail, y - half * 0.45)
                for px, py in (
                    (neck, y - half * 0.45), (neck, y - half), (tip, y),
                    (neck, y + half), (neck, y + half * 0.45), (tail, y + half * 0.45),
                ):
                    cr.line_to(px, py)
                cr.close_path()
                cr.set_source_rgb(*_rgb(colour))
                cr.fill_preserve()
                cr.set_source_rgb(1.0, 1.0, 1.0)
                cr.set_line_width(1.5)
                cr.stroke()
                cr.restore()

        def set_transfer_hint(self, mode: Optional[str]) -> None:
            """`mode`: "block" (Alt), "stage" (Ctrl+Alt), "word" (Shift+Alt), "stage-word" or None."""
            pane = self._focus_pane_index() if mode else None
            hint = None if pane is None else (pane, mode)
            old, self._hint = self._hint, hint
            if old is not None and (hint is None or hint[0] != old[0]):
                self.doc.textview[old[0]].set_cursor_visible(True)
            if old is not None or hint is not None:
                for i in range(self.doc.num_panes):
                    self.doc.textview[i].queue_draw()
            self._refresh_transfer_hint()
            if hint is None:
                self._sync_arrows()

        def _refresh_transfer_hint(self) -> None:
            if self._hint is None:
                return
            # Nothing to transfer here: keep the cursor, so no frame means the key will do nothing.
            self.doc.textview[self._hint[0]].set_cursor_visible(self._hint[0] not in self.transfer_hint()[0])
            for i in range(self.doc.num_panes):
                self.doc.textview[i].queue_draw()
            self._sync_arrows()

        def transfer_hint(self) -> Tuple[Dict[int, Tuple[Gtk.TextIter, Gtk.TextIter]], Optional[int], Optional[str]]:
            """Spans per pane for the held keys, the sink pane when the keys allow only one direction, and the colour.

            Alt and Shift+Alt work both ways (Right and Left), so both ends are framed alike;
            Ctrl+Alt stages Working -> Git index; Ctrl+Shift+Alt stages or restores, and from the git pane
            only restores. An empty span marks an insertion point.
            """
            return self._keyed_hint()[:3]

        def _keyed_hint(self):
            """transfer_hint() plus the (left, right) pane pair it is about."""
            if self._hint is None:
                return {}, None, None, None
            pane, mode = self._hint
            if pane == self.pane_git and mode != "stage-word":
                return {}, None, None, None  # of these keys only Ctrl+Shift+Alt+Left transfers from the git pane
            pairs = [] if mode.startswith("stage") else [(self.pane_proposal, self.pane_working)]
            if self.pane_git is not None:
                pairs.append((self.pane_working, self.pane_git))
            for src, dst in pairs:
                sink = dst if mode == "stage" else None
                if mode == "stage-word" and pane == self.pane_git:
                    sink = src  # restoring: Git index -> Working
                pending = None
                if pane != self.pane_git and (
                    mode == "stage-word"
                    or (mode == "word" and src == self.pane_working and self._pending_untouched())
                ):
                    pending = self._pending_stage_target(pane)
                if pending is not None:
                    spans = self._pending_hint_spans(*pending)
                elif mode.endswith("word"):
                    spans = self._word_hint_spans(pane, src, dst)
                else:
                    if self.doc.textbuffer[pane].get_has_selection():
                        chunk = self._selection_block(pane, src, dst)
                    else:
                        chunk = self._chunk_at_cursor(pane, src, dst)
                    spans = {} if chunk is None else self._block_spans(src, dst, chunk)
                if spans:
                    return spans, sink, self._frame_colour(src, dst), (src, dst)
            return {}, None, None, None

        def _pending_hint_spans(self, ws, we) -> Dict[int, Tuple[Gtk.TextIter, Gtk.TextIter]]:
            """Frames for the pending stage: the accepted fragment and the Git index text it replaces."""
            hits = [
                ch for ch in self._stage_word_changes()
                if (ch["a"][0] < we and ch["a"][1] > ws) or (ch["a"][0] == ch["a"][1] and ws <= ch["a"][0] <= we)
            ]
            if not hits:
                return {}
            wbuf, gbuf = self.doc.textbuffer[self.pane_working], self.doc.textbuffer[self.pane_git]
            return {
                self.pane_working: (self._iter_at(wbuf, ws), self._iter_at(wbuf, we)),
                self.pane_git: (
                    self._iter_at(gbuf, min(ch["b"][0] for ch in hits)),
                    self._iter_at(gbuf, max(ch["b"][1] for ch in hits)),
                ),
            }

        def _word_hint_spans(self, pane: int, src: int, dst: int) -> Dict[int, Tuple[Gtk.TextIter, Gtk.TextIter]]:
            if pane not in (src, dst):
                return {}
            changes = self._word_changes() if src == self.pane_proposal else self._stage_word_changes()
            side, other_side, other = ("a", "b", dst) if pane == src else ("b", "a", src)
            buf = self.doc.textbuffer[pane]
            start, end = self._selection_range(pane)
            if start == end:
                hits = [ch for ch in changes if ch[side][0] <= start <= ch[side][1]][:1]
            else:
                hits = [ch for ch in changes if ch[side][0] < end and ch[side][1] > start]
            if not hits:
                return {}
            if start == end:
                start, end = hits[0][side]
            o_buf = self.doc.textbuffer[other]
            o_start = min(ch[other_side][0] for ch in hits)
            o_end = max(ch[other_side][1] for ch in hits)
            return {
                pane: (self._iter_at(buf, start), self._iter_at(buf, end)),
                other: (self._iter_at(o_buf, o_start), self._iter_at(o_buf, o_end)),
            }

        def _frame_outlines(self, tv, s: Gtk.TextIter, e: Gtk.TextIter) -> List[List[Tuple[int, int]]]:
            """Polygons to outline for [s, e), without lines between display rows.

            Whole lines make a rectangle. A fragment that wraps is shaped like a selection: it starts
            at its first character, ends at its last one and fills the rows between. Two rows that do
            not overlap horizontally stay apart, so that no other text is taken in.
            """
            rects = self._span_rects(tv, s, e)
            if not rects:
                return []
            left = min(x for x, _y, _w, _h in rects)
            right = max(x + w for x, _y, w, _h in rects)
            whole = s.starts_line() and (e.ends_line() or e.starts_line())
            rows = []  # [x0, x1, top, bottom]
            for i, (x, y, w, h) in enumerate(rects):
                x0 = left if i or whole else x
                x1 = right if i < len(rects) - 1 or whole else x + w
                rows.append([x0 - 1, x1 + 1, y, y + h])  # 1 px wider than the text
            groups = [rows[:1]]
            for above, row in zip(rows, rows[1:]):
                if row[1] <= above[0] or row[0] >= above[1]:
                    groups.append([row])
                else:
                    above[3] = row[2]
                    groups[-1].append(row)
            outlines = []
            for group in groups:
                group[0][2] += 1  # the outer top and bottom edges stay inside their rows
                group[-1][3] -= 1
                points = []
                for _x0, x1, top, bottom in group:
                    points += [(x1, top), (x1, bottom)]
                for x0, _x1, top, bottom in reversed(group):
                    points += [(x0, bottom), (x0, top)]
                # Drop the points in the middle of a straight side
                points = [
                    p for i, p in enumerate(points)
                    if not (points[i - 1][0] == p[0] == points[(i + 1) % len(points)][0])
                ]
                outlines.append(points)
            return outlines

        def _draw_frame(self, tv, cr, span: Tuple[Gtk.TextIter, Gtk.TextIter], sink: bool, colour: str) -> None:
            """Solid frame: source (or either end); dashed: the sink of a one-way transfer."""
            cr.save()
            cr.set_source_rgb(*_rgb(colour))
            cr.set_line_width(2.0)
            if sink:
                cr.set_dash([6.0, 4.0])
            for points in self._frame_outlines(tv, *span):
                cr.new_sub_path()
                for x, y in points:
                    cr.line_to(x, y)
                cr.close_path()
            cr.stroke()
            cr.restore()

        def _focus_pane_index(self) -> Optional[int]:
            doc = self.doc
            return next((i for i in range(doc.num_panes) if doc.focus_pane is doc.textview[i]), None)

        def _sync_both_stage_tag(self) -> None:
            """Keep white-backed bold tag on Working spans that have both duo-stage-ready and a Proposal diff."""
            pane = self.pane_working
            buf = self.doc.textbuffer[pane]
            s_all, e_all = buf.get_bounds()
            buf.remove_tag(self._both_stage_tags[pane], s_all, e_all)
            if not self._both_spans:
                return
            stag = self._stage_tags[pane]
            mtag = self._mirror_tags[pane]
            for s0, s1 in self._both_spans:
                s, e = self._iter_at(buf, s0), self._iter_at(buf, s1)
                if s.has_tag(stag) and not s.has_tag(mtag):
                    buf.apply_tag(self._both_stage_tags[pane], s, e)

        def _draw_both_halves(self, tv, cr) -> None:
            """Paint each 'differs from both sides' span yellow on top and green below. MULTIPLY over the
            white tag background gives the pure colours and keeps the dark glyphs dark."""
            if not self._both_spans:
                return
            buf = self.doc.textbuffer[self.pane_working]
            mtag = self._mirror_tags[self.pane_working]
            stag = self._stage_tags[self.pane_working]
            cr.save()
            cr.set_operator(cairo.OPERATOR_MULTIPLY)
            for s0, s1 in self._both_spans:
                s, e = self._iter_at(buf, s0), self._iter_at(buf, s1)
                if s.has_tag(mtag):
                    continue  # the active yellow highlight of a proposal transfer wins
                active_stage = s.has_tag(stag)
                top_rgb = _rgb("#fde047" if active_stage else WORD_YELLOW)
                bot_rgb = _rgb("#4ade80" if active_stage else WORD_GREEN)
                for x, y, w, h in self._span_rects(tv, s, e):
                    top = h // 2
                    cr.set_source_rgb(*top_rgb)
                    cr.rectangle(x, y, w, top)
                    cr.fill()
                    cr.set_source_rgb(*bot_rgb)
                    cr.rectangle(x, y + top, w, h - top)
                    cr.fill()
            cr.restore()

        def _draw_overlays(self, tv, cr, pane: int) -> bool:
            if pane == self.pane_working:
                self._draw_both_halves(tv, cr)
            for spans, sink, colour in (self.transfer_hint(), self.hover_hint()):
                if pane in spans:
                    self._draw_frame(tv, cr, spans[pane], pane == sink, colour)
            return False

        def _span_rects(self, tv, s: Gtk.TextIter, e: Gtk.TextIter) -> List[Tuple[int, int, int, int]]:
            """Widget-space rectangles of [s, e), one per display line; a zero-width span is a thin bar."""
            win = Gtk.TextWindowType.WIDGET
            if s.equal(e):
                r = tv.get_iter_location(s)
                x, y = tv.buffer_to_window_coords(win, r.x, r.y)
                return [(x, y, 2, r.height)]
            rects = []
            it = s.copy()
            for _ in range(10000):
                if it.compare(e) >= 0:
                    break
                seg = it.copy()
                if not tv.forward_display_line_end(seg) or seg.compare(e) > 0:
                    seg = e.copy()
                r1 = tv.get_iter_location(it)
                r2 = tv.get_iter_location(seg)
                if not seg.equal(it):
                    x1, y1 = tv.buffer_to_window_coords(win, r1.x, r1.y)
                    x2, _y2 = tv.buffer_to_window_coords(win, r2.x, r2.y)
                    # A row broken inside a word ends before its last character, such as a URL's "-"
                    if seg.compare(e) < 0 and not seg.ends_line() and not seg.get_char().isspace():
                        x2 += r2.width
                    rects.append((x1, y1, max(2, x2 - x1), r1.height))
                nxt = seg.copy()
                if not tv.forward_display_line(nxt) or nxt.compare(it) <= 0:
                    break
                it = nxt
            return rects

        def _schedule_table_nowrap(self, _buf, pane: int) -> None:
            if not self._is_markdown:
                return
            ctx = GLib.MainContext.default()
            prev = self._table_timers.pop(pane, None)
            if prev is not None and ctx.find_source_by_id(prev) is not None:
                GLib.source_remove(prev)

            def _run():
                self._table_timers.pop(pane, None)
                self._refresh_table_nowrap(pane)
                return False

            self._table_timers[pane] = GLib.timeout_add(120, _run)

        def _refresh_table_nowrap(self, pane: int) -> None:
            """Re-tag Markdown table rows as no-wrap and re-parse headings for the sticky header."""
            if not self._is_markdown or pane >= len(self._table_tags):
                return
            buf = self.doc.textbuffer[pane]
            ttag = self._table_tags[pane]
            buf.remove_tag(ttag, buf.get_start_iter(), buf.get_end_iter())
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
            self._md_headings[pane] = protocol.parse_markdown_headings(text)
            for line_no in protocol.markdown_table_lines(text):
                s_it = buf.get_iter_at_line(line_no)
                e_it = s_it.copy()
                e_it.forward_line()  # wrap-mode is a paragraph attribute: cover the whole line
                buf.apply_tag(ttag, s_it, e_it)
            self.doc.textview[pane].queue_draw()

        # --- Markdown sticky heading hierarchy (VS Code-style) -----------------

        def _sticky_row_height(self, tv) -> int:
            return max(18, int(getattr(tv, "line_height", 16)) + 4)

        def _compute_sticky_rows(self, pane: int) -> List[Tuple[int, int, str]]:
            if not self._is_markdown:
                return []
            tv = self.doc.textview[pane]
            buf = self.doc.textbuffer[pane]
            headings = self._md_headings.get(pane)
            if headings is None:
                text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
                headings = protocol.parse_markdown_headings(text)
                self._md_headings[pane] = headings
            if not headings:
                self._sticky_rows[pane] = []
                return []
            row_h = self._sticky_row_height(tv)
            alloc_h = tv.get_allocation().height
            max_rows = 4 if alloc_h <= 0 else min(4, max(0, alloc_h // row_h - 2))
            vscroll_y = tv.get_visible_rect().y
            line_count = buf.get_line_count()

            def _line_y(ln: int) -> float:
                if ln < 0 or ln >= line_count:
                    return 0.0
                return float(tv.get_line_yrange(buf.get_iter_at_line(ln))[0])

            rows = protocol.sticky_headings_for_scroll(
                headings, _line_y, float(vscroll_y), float(row_h), max_rows=max_rows
            )
            self._sticky_rows[pane] = rows
            return rows

        def _event_widget_y(self, tv, event) -> Optional[float]:
            win = getattr(event, "window", None)
            if win is None:
                return float(event.y)
            if win == tv.get_window(Gtk.TextWindowType.WIDGET):
                return float(event.y)
            if win in (tv.get_window(Gtk.TextWindowType.TEXT), tv.get_window(Gtk.TextWindowType.LEFT)):
                top_win = tv.get_window(Gtk.TextWindowType.TOP)
                top_h = top_win.get_height() if top_win is not None else 0
                return float(event.y) + top_h
            return None

        def _sticky_slot_at_y(self, pane: int, wy: Optional[float]) -> Optional[int]:
            if wy is None or wy < 0:
                return None
            rows = self._sticky_rows.get(pane)
            if not rows:
                return None
            tv = self.doc.textview[pane]
            top_win = tv.get_window(Gtk.TextWindowType.TOP)
            top_h = top_win.get_height() if top_win is not None else 0
            row_h = self._sticky_row_height(tv)
            rel_y = wy - top_h
            if rel_y < 0:
                return None
            slot = int(rel_y // row_h)
            return slot if 0 <= slot < len(rows) else None

        def _set_sticky_cursor(self, tv, pointer: bool) -> None:
            for wtype in (Gtk.TextWindowType.TEXT, Gtk.TextWindowType.LEFT):
                w = tv.get_window(wtype)
                if w is None:
                    continue
                if pointer:
                    w.set_cursor(Gdk.Cursor.new_from_name(tv.get_display(), "pointer"))
                else:
                    w.set_cursor(None)

        def jump_to_sticky_heading(self, pane: int, slot: int) -> bool:
            rows = self._sticky_rows.get(pane) or self._compute_sticky_rows(pane)
            if slot < 0 or slot >= len(rows):
                return False
            line_no = rows[slot][0]
            tv = self.doc.textview[pane]
            buf = self.doc.textbuffer[pane]
            clamped = max(0, min(line_no, max(0, buf.get_line_count() - 1)))
            it = buf.get_iter_at_line(clamped)
            y_line, _h = tv.get_line_yrange(it)
            row_h = self._sticky_row_height(tv)
            target_y = max(0.0, float(y_line - slot * row_h))
            adj = self.doc.scrolledwindow[pane].get_vadjustment()
            if adj is not None:
                max_val = max(adj.get_lower(), adj.get_upper() - adj.get_page_size())
                adj.set_value(max(adj.get_lower(), min(target_y, max_val)))
            buf.place_cursor(it)
            tv.grab_focus()
            self._sticky_hover[pane] = None
            self._set_sticky_cursor(tv, False)
            tv.queue_draw()
            return True

        def _on_sticky_button_press(self, tv, event, pane: int) -> bool:
            if event.button != 1:
                return False
            self._compute_sticky_rows(pane)
            slot = self._sticky_slot_at_y(pane, self._event_widget_y(tv, event))
            if slot is None:
                return False
            return self.jump_to_sticky_heading(pane, slot)

        def _on_sticky_motion(self, tv, event, pane: int) -> bool:
            slot = self._sticky_slot_at_y(pane, self._event_widget_y(tv, event))
            prev = self._sticky_hover.get(pane)
            if slot != prev:
                self._sticky_hover[pane] = slot
                self._set_sticky_cursor(tv, slot is not None)
                tv.queue_draw()
            return False

        def _on_sticky_leave(self, tv, _event, pane: int) -> bool:
            if self._sticky_hover.get(pane) is not None:
                self._sticky_hover[pane] = None
                self._set_sticky_cursor(tv, False)
                tv.queue_draw()
            return False

        def _draw_sticky_headings(self, tv, cr, pane: int) -> bool:
            rows = self._compute_sticky_rows(pane)
            if not rows:
                return False
            alloc = tv.get_allocation()
            if alloc.width <= 0 or alloc.height <= 0:
                return False
            left_win = tv.get_window(Gtk.TextWindowType.LEFT)
            left_w = left_win.get_width() if left_win is not None else 0
            top_win = tv.get_window(Gtk.TextWindowType.TOP)
            top_h = top_win.get_height() if top_win is not None else 0
            row_h = self._sticky_row_height(tv)
            hover = self._sticky_hover.get(pane)

            pango_ctx = tv.get_pango_context()
            base_font = pango_ctx.get_font_description()
            font_desc = base_font.copy() if base_font is not None else Pango.FontDescription("monospace 10")
            bold_font = font_desc.copy()
            bold_font.set_weight(Pango.Weight.SEMIBOLD)

            cr.save()
            cr.set_line_width(1.0)
            total_h = len(rows) * row_h

            # Subtle drop shadow below the sticky stack
            shadow_y = top_h + total_h
            grad = cairo.LinearGradient(0, shadow_y, 0, shadow_y + 4)
            grad.add_color_stop_rgba(0.0, 0.06, 0.09, 0.16, 0.14)
            grad.add_color_stop_rgba(1.0, 0.06, 0.09, 0.16, 0.0)
            cr.set_source(grad)
            cr.rectangle(0, shadow_y, alloc.width, 4)
            cr.fill()

            text_x = left_w + tv.get_left_margin() + 2
            text_w = max(10, alloc.width - text_x - 8)

            for slot, (line_no, _level, heading_text) in enumerate(rows):
                y = top_h + slot * row_h
                is_hover = hover == slot

                # Row background across full width
                if is_hover:
                    cr.set_source_rgb(0.89, 0.91, 0.94)
                else:
                    cr.set_source_rgb(0.97, 0.98, 0.99)
                cr.rectangle(0, y, alloc.width, row_h)
                cr.fill()

                # Line-number gutter column
                if left_w > 0:
                    if is_hover:
                        cr.set_source_rgb(0.85, 0.88, 0.92)
                    else:
                        cr.set_source_rgb(0.94, 0.95, 0.97)
                    cr.rectangle(0, y, left_w, row_h)
                    cr.fill()

                    num_layout = PangoCairo.create_layout(cr)
                    num_layout.set_font_description(font_desc)
                    num_layout.set_text(str(line_no + 1), -1)
                    nw, nh = num_layout.get_pixel_size()
                    cr.set_source_rgb(0.39, 0.45, 0.55)
                    cr.move_to(max(1, left_w - nw - 3), y + (row_h - nh) / 2.0)
                    PangoCairo.show_layout(cr, num_layout)

                    cr.set_source_rgb(0.82, 0.85, 0.89)
                    cr.move_to(left_w - 0.5, y)
                    cr.line_to(left_w - 0.5, y + row_h)
                    cr.stroke()

                # Heading text (ellipsized cleanly to fit pane width)
                layout = PangoCairo.create_layout(cr)
                layout.set_font_description(bold_font)
                layout.set_width(text_w * Pango.SCALE)
                layout.set_ellipsize(Pango.EllipsizeMode.END)
                layout.set_text(heading_text, -1)
                _tw, th = layout.get_pixel_size()
                cr.set_source_rgb(0.06, 0.09, 0.16)
                cr.move_to(text_x, y + (row_h - th) / 2.0)
                PangoCairo.show_layout(cr, layout)

                # Bottom separator line (stronger on the last sticky row)
                if slot == len(rows) - 1:
                    cr.set_source_rgb(0.58, 0.64, 0.72)
                else:
                    cr.set_source_rgb(0.80, 0.84, 0.88)
                cr.move_to(0, y + row_h - 0.5)
                cr.line_to(alloc.width, y + row_h - 0.5)
                cr.stroke()

            cr.restore()
            return False

        def flush_recovery(self) -> bool:
            """Persist unsaved Working edits to a private recovery copy (or clear if clean)."""
            buf = self.doc.textbuffer[self.pane_working]
            if buf.get_modified():
                return protocol.write_recovery(self.user_file, _buffer_text(buf))
            # A clean buffer says nothing about a copy that has not been restored yet: keep that one.
            if self._recovery_checked:
                protocol.clear_recovery(self.user_file)
            return False

        def _restore_recovery_if_any(self) -> bool:
            if self._recovery_checked:
                return False
            self._recovery_checked = True
            rec = protocol.read_recovery(self.user_file)
            if rec is None:
                return False
            wbuf = self.doc.textbuffer[self.pane_working]
            if _buffer_text(wbuf) == rec:
                return False
            self.doc._disconnect_buffer_handlers()
            try:
                wbuf.set_text(_text_for_buffer(wbuf, rec))
                wbuf.set_modified(True)
            finally:
                self._connect_buffer_handlers()
            self.recovered_on_load = True
            self.doc.refresh_comparison()
            if self._is_markdown:
                self._refresh_table_nowrap(self.pane_working)
            if self._on_working_changed is not None:
                self._on_working_changed(self)
            return False

        def _on_working_buffer_changed(self, *_args) -> None:
            if self.commit_status and self._commit_wait is None:
                self._set_commit_status("")  # the outcome of the last request; it says nothing about new text
            ctx = GLib.MainContext.default()
            # Debounced crash/restart recovery backup while Working buffer is modified
            if self.doc.textbuffer[self.pane_working].get_modified():
                if self._recovery_timer is not None and ctx.find_source_by_id(self._recovery_timer) is not None:
                    GLib.source_remove(self._recovery_timer)

                def _save_rec():
                    self._recovery_timer = None
                    self.flush_recovery()
                    return False

                self._recovery_timer = GLib.timeout_add(800, _save_rec)

            if self._on_working_changed is None:
                return
            if self._preview_change_timer is not None and ctx.find_source_by_id(self._preview_change_timer) is not None:
                GLib.source_remove(self._preview_change_timer)

            def _fire():
                self._preview_change_timer = None
                if self._on_working_changed is not None:
                    self._on_working_changed(self)
                return False

            self._preview_change_timer = GLib.timeout_add(180, _fire)

        def working_top_line(self) -> int:
            adj = self.doc.scrolledwindow[self.pane_working].get_vadjustment()
            y = int(adj.get_value()) if adj is not None else 0
            it, _ = self.doc.textview[self.pane_working].get_line_at_y(max(0, y))
            return it.get_line()

        def scroll_working_to_line(self, line: int) -> None:
            buf = self.doc.textbuffer[self.pane_working]
            clamped = max(0, min(int(line), max(0, buf.get_line_count() - 1)))
            it = buf.get_iter_at_line(clamped)
            y, _h = self.doc.textview[self.pane_working].get_line_yrange(it)
            adj = self.doc.scrolledwindow[self.pane_working].get_vadjustment()
            if adj is not None:
                self._suppress_preview_scroll_until = time.monotonic() + 0.25
                max_val = max(adj.get_lower(), adj.get_upper() - adj.get_page_size())
                adj.set_value(max(adj.get_lower(), min(float(y), max_val)))

        def _on_working_vscroll(self, _adj) -> None:
            if self._on_working_scrolled is None:
                return
            if time.monotonic() < self._suppress_preview_scroll_until:
                return
            self._on_working_scrolled(self, self.working_top_line())

        def _apply_language(self, buf: GtkSource.Buffer) -> None:
            _keep_language(buf.get_language())  # Meld may have picked another one for the same file
            if self._source_language is not None:
                _keep_language(self._source_language)
                buf.set_language(self._source_language)
                buf.set_highlight_syntax(True)

        def _apply_all_languages(self) -> bool:
            for i in range(self.doc.num_panes):
                self._apply_language(self.doc.textbuffer[i])
                if self._is_markdown:
                    self._refresh_table_nowrap(i)
            return False

        def _connect_buffer_handlers(self) -> None:
            # Always disconnect first so overlapping refreshes can never attach duplicate handlers
            self.doc._disconnect_buffer_handlers()
            self._orig_connect_buffer_handlers()
            GLib.idle_add(self._apply_all_languages)

        def _apply_pane_labels(self) -> None:
            base = os.path.basename(self.user_file)
            labels = [f"Proposal (agent) — {base}", f"{base} (working)"]
            if self.pane_git is not None:
                labels.append(f"Git index (staged) — {base}")
            self.doc.set_labels(labels)

        def load_duo_files(self) -> None:
            _ensure_proposal(self.user_file, self.proposal_path)
            self._last_proposal_sig = _file_sig(self.proposal_path)
            gfiles = [
                Gio.File.new_for_path(str(self.proposal_path)),
                Gio.File.new_for_path(self.user_file),
            ]
            if self.pane_git is not None and self.git_shadow is not None:
                idx_text, idx_hash = protocol.git_index_text(self.git_root, self.git_rel)
                self._last_git_hash = idx_hash
                protocol.atomic_write_private(self.git_shadow, idx_text)
                gfiles.append(Gio.File.new_for_path(str(self.git_shadow)))
            self.doc.set_files(gfiles)
            self._apply_pane_labels()

        def _file_loaded(self, loader, result, user_data):
            self._orig_file_loaded(loader, result, user_data)
            pane = user_data[0]
            if 0 <= pane < self.doc.num_panes:
                self._apply_language(self.doc.textbuffer[pane])
                if pane == self.pane_proposal:
                    self._last_proposal_sig = _file_sig(self.proposal_path)
                self._apply_pane_labels()
                # Restore unsaved text once every pane has its file (Meld does not reconnect its
                # buffer handlers after the first load, so that is no place to hook this).
                self._loaded_panes.add(pane)
                if len(self._loaded_panes) == self.doc.num_panes:
                    GLib.idle_add(self._restore_recovery_if_any)

        def _on_file_changed(self, data):
            for pane in (self.pane_proposal, self.pane_git):
                if pane is not None and self.doc.textbuffer[pane].data is data:
                    return
            self._orig_on_file_changed(data)

        def _is_pane_typing_blocked(self, pane: int) -> bool:
            if pane == self.pane_git:
                return True
            if pane == self.pane_proposal and self.proposal_read_only:
                return True
            return False

        def _on_guarded_clipboard(self, widget, pane: int):
            if self._is_pane_typing_blocked(pane):
                return True
            return False

        def _on_duo_key_press(self, widget, event, pane: int) -> bool:
            state = event.state & Gtk.accelerator_get_default_mod_mask()
            key = event.keyval

            if (state & Gdk.ModifierType.SHIFT_MASK) and (state & Gdk.ModifierType.MOD1_MASK):
                if (state & Gdk.ModifierType.CONTROL_MASK) and key in (Gdk.KEY_Right, Gdk.KEY_KP_Right):
                    self.doc.keymask = 0
                    self.stage_word(pane)
                    return True
                # Ctrl+Shift+Alt+Left mirrors it: the staged word/fragment Right -> Middle. It must never
                # fall through to Shift+Alt+Left, which writes Middle's word into the agent's proposal.
                if (state & Gdk.ModifierType.CONTROL_MASK) and key in (Gdk.KEY_Left, Gdk.KEY_KP_Left):
                    self.doc.keymask = 0
                    if pane in (self.pane_working, self.pane_git):
                        self.restore_word(pane)
                    return True
                if pane in (self.pane_proposal, self.pane_working, self.pane_git):
                    if key in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
                        self.doc.keymask = 0
                        self.step_word(pane, 1)
                        return True
                    if key in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
                        self.doc.keymask = 0
                        self.step_word(pane, -1)
                        return True
                    if key in (Gdk.KEY_Right, Gdk.KEY_KP_Right):
                        self.doc.keymask = 0
                        self.copy_word(self.pane_proposal, self.pane_working, active_pane=pane)
                        return True
                    if key in (Gdk.KEY_Left, Gdk.KEY_KP_Left) and pane in (self.pane_proposal, self.pane_working):
                        self.doc.keymask = 0
                        self.copy_word(self.pane_working, self.pane_proposal, active_pane=pane)
                        return True

            # Whole-block transfers: Alt+Right accepts Left->Middle from Left OR Middle (and stages
            # Middle->Right when Left==Middle); Ctrl+Alt+Right always stages Middle->Right;
            # Alt+Left prefers Middle->Left from Left OR Middle.
            if (state & Gdk.ModifierType.MOD1_MASK) and not (state & Gdk.ModifierType.SHIFT_MASK):
                if key in (Gdk.KEY_Right, Gdk.KEY_KP_Right):
                    self.doc.keymask = 0
                    self.push_block_right(pane, stage_only=bool(state & Gdk.ModifierType.CONTROL_MASK))
                    return True
                if key in (Gdk.KEY_Left, Gdk.KEY_KP_Left) and not (state & Gdk.ModifierType.CONTROL_MASK):
                    if pane in (self.pane_proposal, self.pane_working):
                        self.doc.keymask = 0
                        self.push_block_left(pane)
                        return True

            if not self._is_pane_typing_blocked(pane):
                return False

            nav_keys = {
                Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Left, Gdk.KEY_Right,
                Gdk.KEY_Home, Gdk.KEY_End, Gdk.KEY_Page_Up, Gdk.KEY_Page_Down,
                Gdk.KEY_Escape, Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab,
                Gdk.KEY_Shift_L, Gdk.KEY_Shift_R, Gdk.KEY_Control_L, Gdk.KEY_Control_R,
                Gdk.KEY_Alt_L, Gdk.KEY_Alt_R, Gdk.KEY_Super_L, Gdk.KEY_Super_R,
            }
            if key in nav_keys or (Gdk.KEY_F1 <= key <= Gdk.KEY_F12):
                return False
            if state & Gdk.ModifierType.MOD1_MASK:
                return False
            if state & Gdk.ModifierType.CONTROL_MASK:
                if key in (
                    Gdk.KEY_c, Gdk.KEY_C, Gdk.KEY_a, Gdk.KEY_A,
                    Gdk.KEY_f, Gdk.KEY_F, Gdk.KEY_g, Gdk.KEY_G,
                    Gdk.KEY_s, Gdk.KEY_S, Gdk.KEY_z, Gdk.KEY_Z,
                    Gdk.KEY_y, Gdk.KEY_Y, Gdk.KEY_w, Gdk.KEY_W,
                    Gdk.KEY_q, Gdk.KEY_Q, Gdk.KEY_l, Gdk.KEY_L,
                ):
                    return False
                return True
            return True

        # --- Silent reload of proposal (0) and git index (2) --------------------

        def _silent_replace_buffer(self, pane: int, new_text: str) -> None:
            buf = self.doc.textbuffer[pane]
            if _buffer_text(buf) == new_text:
                return
            w_adj = self.doc.scrolledwindow[self.pane_working].get_vadjustment()
            saved_scroll = w_adj.get_value() if w_adj else 0.0
            w_buf = self.doc.textbuffer[self.pane_working]
            w_it = w_buf.get_iter_at_mark(w_buf.get_insert())
            saved_pos = (w_it.get_line(), w_it.get_line_offset())

            self._resync_after_diff = True
            self.doc._sync_vscroll_lock = True
            # Disconnect Meld's buffer handlers before replacing external text so UndoSequence
            # is never polluted and no stale incremental diff edit runs.
            self.doc._disconnect_buffer_handlers()
            buf.set_text(_text_for_buffer(buf, new_text))
            buf.set_modified(False)
            self._apply_language(buf)
            if buf.data:
                buf.data.update_mtime()
            # Re-run Meld's full diff so minimal line-level chunks are computed and handlers reconnect cleanly
            self.doc.refresh_comparison()

            def restore():
                self.doc._sync_vscroll_lock = False
                if w_adj:
                    w_adj.set_value(saved_scroll)
                # Put the cursor back only if Meld reset it to the start meanwhile; a cursor someone moved
                # after this replace was queued (a click, a later open) must not be pulled back to the old spot.
                cur = w_buf.get_iter_at_mark(w_buf.get_insert())
                if cur.get_offset() == 0 and saved_pos != (0, 0):
                    line = min(saved_pos[0], max(0, w_buf.get_line_count() - 1))
                    it = w_buf.get_iter_at_line(line)
                    line_len = it.get_chars_in_line()
                    it.set_line_offset(min(saved_pos[1], max(0, line_len - (0 if it.ends_line() else 1))))
                    w_buf.place_cursor(it)
                # If the diff already finished while the lock was held, tie the panes now as well.
                self.doc._sync_vscroll(w_adj, self.pane_working)
                return False

            GLib.idle_add(restore)

        def undo(self) -> bool:
            if not self.doc.undosequence.can_undo():
                return False
            self.doc.action_undo()
            return True

        def redo(self) -> bool:
            if not self.doc.undosequence.can_redo():
                return False
            self.doc.action_redo()
            return True

        def _poll_proposal(self) -> bool:
            sig = _file_sig(self.proposal_path)
            if sig is None or sig == self._last_proposal_sig:
                return True
            if not self.proposal_read_only and self.doc.textbuffer[self.pane_proposal].get_modified():
                return True
            try:
                text = self.proposal_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return True
            self._last_proposal_sig = sig
            self._silent_replace_buffer(self.pane_proposal, text)
            return True

        def rebind_proposal(self, proposal_path: pathlib.Path) -> None:
            """Point an open tab at another proposal file (a later launch passed a different --proposal)."""
            buf = self.doc.textbuffer[self.pane_proposal]
            if not self.proposal_read_only and buf.get_modified():
                self._persist_proposal()  # keep the user's edits to the old proposal
            self.proposal_path = proposal_path
            _ensure_proposal(self.user_file, proposal_path)
            if buf.data:
                buf.data.reset(Gio.File.new_for_path(str(proposal_path)))
            self._last_proposal_sig = None
            self._poll_proposal()
            self._apply_pane_labels()

        def _poll_git_index(self) -> bool:
            if self.pane_git is None or not self.git_root or not self.git_rel:
                return False
            idx_text, idx_hash = protocol.git_index_text(self.git_root, self.git_rel)
            if idx_hash == self._last_git_hash:
                return True
            self._last_git_hash = idx_hash
            if self.git_shadow is not None:
                protocol.atomic_write_private(self.git_shadow, idx_text)
            self._silent_replace_buffer(self.pane_git, idx_text)
            return True

        def _poll_session(self) -> bool:
            sig = _file_sig(self._session_path) if self._session_path else None
            if sig == self._last_session_sig:
                return True
            self._last_session_sig = sig
            self.agent_session = protocol.read_session(self.user_file)
            if self._on_session_changed is not None:
                self._on_session_changed()
            return True

        def jump_to_agent(self) -> bool:
            self.agent_session = protocol.read_session(self.user_file)
            if not self.agent_session:
                return False
            return jump_to_agent_session(self.agent_session)

        # --- Persist proposal / stage to git index ------------------------------

        def _persist_proposal(self) -> None:
            buf = self.doc.textbuffer[self.pane_proposal]
            text = _buffer_text(buf)
            protocol.atomic_write_private(self.proposal_path, text)
            self._last_proposal_sig = _file_sig(self.proposal_path)
            buf.set_modified(False)
            if buf.data:
                buf.data.update_mtime()

        def _persist_git_index(self) -> bool:
            if self.pane_git is None or not self.git_root or not self.git_rel:
                return False
            buf = self.doc.textbuffer[self.pane_git]
            text = _buffer_text(buf)
            new_hash = protocol.git_stage_text(self.git_root, self.git_rel, text)
            if not new_hash:
                return False
            self._last_git_hash = new_hash
            if self.git_shadow is not None:
                protocol.atomic_write_private(self.git_shadow, text)
            buf.set_modified(False)
            if buf.data:
                buf.data.update_mtime()
            return True

        def stage_agreed(self) -> bool:
            """Stage only lines where Proposal == Working != Git index."""
            if self.pane_git is None or not self.git_root or not self.git_rel:
                return False
            prop_txt = _buffer_text(self.doc.textbuffer[self.pane_proposal])
            work_txt = _buffer_text(self.doc.textbuffer[self.pane_working])
            idx_txt, _ = protocol.git_index_text(self.git_root, self.git_rel)
            merged, spans = protocol.merge_agreed_into_index(prop_txt, work_txt, idx_txt)
            if not spans:
                return False
            new_hash = protocol.git_stage_text(self.git_root, self.git_rel, merged)
            if not new_hash:
                return False
            self._last_git_hash = new_hash
            if self.git_shadow is not None:
                protocol.atomic_write_private(self.git_shadow, merged)
            self._silent_replace_buffer(self.pane_git, merged)
            first = min(s[0] for s in spans)
            last = max(s[1] for s in spans)
            protocol.emit_event(f"STAGE {first}-{last}", self.user_file)
            return True

        def stage_file(self) -> bool:
            """Stage the entire Working buffer into the git index."""
            if self.pane_git is None or not self.git_root or not self.git_rel:
                return False
            work_txt = _buffer_text(self.doc.textbuffer[self.pane_working])
            new_hash = protocol.git_stage_text(self.git_root, self.git_rel, work_txt)
            if not new_hash:
                return False
            self._last_git_hash = new_hash
            if self.git_shadow is not None:
                protocol.atomic_write_private(self.git_shadow, work_txt)
            self._silent_replace_buffer(self.pane_git, work_txt)
            lines = max(1, self.doc.textbuffer[self.pane_working].get_line_count())
            protocol.emit_event(f"STAGE 1-{lines}", self.user_file)
            return True

        # --- Commit request: the agent writes the message and commits ------------

        def _set_commit_status(self, text: str, detail: str = "") -> None:
            self.commit_status, self.commit_detail = text, detail
            if self._on_commit_status is not None:
                self._on_commit_status()

        def request_commit(self) -> bool:
            """Save, then ask the agent to commit what the git index holds for this file (`COMMIT` event)."""
            if self.pane_git is None or self._commit_after_save:
                return False
            if not self.doc.textbuffer[self.pane_working].get_modified():
                return self._send_commit_request()
            self._commit_after_save = True  # goes on in _file_saved_cb
            if self.doc.save_file(self.pane_working):
                return True
            self._commit_after_save = False
            self._set_commit_status("⚠ Commit: not saved", "Commit not requested: save the file first.")
            return False

        def _send_commit_request(self) -> bool:
            kind, entry = protocol.git_prepare_commit(self.git_root, self.git_rel)
            self._poll_git_index()  # Right shows at once what the commit will take
            if kind == "error":
                self._set_commit_status("⚠ Commit: not possible", f"Commit not requested: {entry}.")
                return False
            if kind == "nothing":
                self._commit_wait = None
                self._set_commit_status("Commit: nothing new", "Nothing to commit: the file equals the last commit.")
                return False
            if self._commit_wait is not None and self._commit_wait[0] == entry and time.monotonic() < self._commit_wait[1]:
                return False  # the same request is already waiting
            if not protocol.emit_event(f"COMMIT {entry.split()[1]}", self.user_file):
                self._set_commit_status("⚠ Commit: not sent", "Commit not requested: cannot write the events file.")
                return False
            self._commit_wait = (entry, time.monotonic() + COMMIT_WAIT_S)
            what = "staged only" if kind == "staged" else "whole file"
            self._set_commit_status(f"⏳ Commit: {what}", f"Commit requested ({what}); waiting for the agent.")
            return True

        def _poll_commit(self) -> bool:
            """The commit itself is the agent's answer: HEAD holds the requested entry."""
            if self._commit_wait is None:
                return True
            entry, deadline = self._commit_wait
            if protocol.git_head_entry(self.git_root, self.git_rel) == entry:
                self._commit_wait = None
                last = protocol.git_last_commit(self.git_root, self.git_rel)
                self._set_commit_status(f"✓ Commit {last.split(' ')[0]}", f"Committed: {last}")
            elif time.monotonic() >= deadline and not self.commit_status.startswith("⚠"):
                self._set_commit_status(
                    "⚠ Commit: no agent",
                    f"No commit after {COMMIT_WAIT_S} s: no agent took the request, or it is still busy. "
                    "See its session (Ctrl+Shift+A) or click Commit again.",
                )
            return True

        def _working_line_span(self, src: int, dst: int, chunk) -> Tuple[int, int]:
            if dst == self.pane_working:
                first = chunk.start_b + 1
                last = max(first, chunk.end_b)
            else:
                first = chunk.start_a + 1
                last = max(first, chunk.end_a)
            return first, last

        def _after_chunk_op(self, src: int, dst: int, chunk) -> None:
            # A word step's mirror/stage-ready highlight marks text of the old diff; after a block
            # transfer it no longer matches any change (it stayed yellow over identical text).
            self._clear_word_mirror()
            first, last = self._working_line_span(src, dst, chunk)
            if dst == self.pane_proposal:
                self._persist_proposal()
                protocol.emit_event(f"PREFER {first}-{last}", self.user_file)
            elif src == self.pane_proposal and dst == self.pane_working:
                protocol.emit_event(f"ACCEPT {first}-{last}", self.user_file)
            elif src == self.pane_git and dst == self.pane_working:
                protocol.emit_event(f"RESTORE {first}-{last}", self.user_file)
            elif dst == self.pane_git:
                if self._persist_git_index():
                    protocol.emit_event(f"STAGE {first}-{last}", self.user_file)

        @_recolor_after
        def replace_chunk(self, src, dst, chunk):
            if chunk is None:
                return
            self._orig_replace_chunk(src, dst, chunk)
            self._after_chunk_op(src, dst, chunk)

        @_recolor_after
        def copy_chunk(self, src, dst, chunk, copy_up):
            if chunk is None:
                return
            self._orig_copy_chunk(src, dst, chunk, copy_up)
            self._after_chunk_op(src, dst, chunk)

        @_recolor_after
        def delete_chunk(self, src, chunk):
            if chunk is None:
                return
            self._orig_delete_chunk(src, chunk)
            first = chunk.start_a + 1
            last = max(first, chunk.end_a)
            if src == self.pane_proposal:
                self._persist_proposal()
                protocol.emit_event(f"PREFER {first}-{last}", self.user_file)
            elif src == self.pane_git:
                if self._persist_git_index():
                    protocol.emit_event(f"STAGE {first}-{last}", self.user_file)

        def _chunk_at_cursor(self, pane: int, src: int, dst: int):
            line = self._cursor_pos(pane)[0]
            chunk_idx, _prev_idx, next_idx = self.doc.linediffer.locate_chunk(pane, line)
            if chunk_idx is not None:
                return self.doc.linediffer.get_chunk(chunk_idx, src, dst)
            # An insertion (e.g. one empty line) has zero lines in this pane, so no line "contains" it;
            # its gutter arrow sits at the end of the line above. Accept it from that line too.
            if next_idx is None:
                return None
            chunk = self.doc.linediffer.get_chunk(next_idx, src, dst)
            if chunk is None or pane not in (src, dst):
                return None
            start, end = (chunk.start_a, chunk.end_a) if pane == src else (chunk.start_b, chunk.end_b)
            return chunk if start == end == line + 1 else None

        def _selection_block(self, pane: int, src: int, dst: int) -> Optional[DiffChunk]:
            """The lines selected in `pane` as one src -> dst block, or None when both sides already agree."""
            lines = []
            for i in range(self.doc.num_panes):
                buf = self.doc.textbuffer[i]
                pane_lines = _buffer_text(buf).splitlines()
                # An empty last line is a line in the buffer, which splitlines() drops.
                pane_lines += [""] * (buf.get_line_count() - len(pane_lines))
                lines.append(pane_lines)
            (start, _), (last, end_col) = self._selection_range(pane)
            end = last if end_col == 0 and last > start else last + 1

            def mapped(a: int, b: int, first: int, stop: int) -> Tuple[int, int]:
                # Pair lines by the blocks on screen (Meld's own diff), never by a second matcher.
                opcodes = protocol.opcodes_from_chunks(
                    self.doc.linediffer.pair_changes(a, b), len(lines[a]), len(lines[b])
                )
                return protocol.map_line_range(lines[a], lines[b], first, stop, opcodes)

            if pane == dst:
                d0, d1 = start, end
                s0, s1 = mapped(dst, src, start, end)
            else:
                # Staging from the Proposal: find the selected lines in Working first.
                if pane != src:
                    start, end = mapped(pane, src, start, end)
                s0, s1 = start, end
                d0, d1 = mapped(src, dst, start, end)
            if lines[src][s0:s1] == lines[dst][d0:d1]:
                return None
            # Removing the last lines must also remove the line break before them.
            if s0 == s1 and d1 >= len(lines[dst]) and d0 > 0 and s0 > 0:
                s0, d0 = s0 - 1, d0 - 1
            return DiffChunk("replace", s0, s1, d0, d1)

        def _transfer_block(self, pane: int, src: int, dst: int) -> bool:
            """Copy src -> dst: the selection as one block, else the changed block at the cursor."""
            if self.doc.textbuffer[pane].get_has_selection():
                chunk = self._selection_block(pane, src, dst)
            else:
                chunk = self._chunk_at_cursor(pane, src, dst)
            if chunk is None:
                return False
            self.replace_chunk(src, dst, chunk)
            return True

        def push_block_right(self, pane: int, *, stage_only: bool = False) -> bool:
            if not stage_only and pane in (self.pane_proposal, self.pane_working):
                if self._transfer_block(pane, self.pane_proposal, self.pane_working):
                    return True
            if self.pane_git is not None:
                return self._transfer_block(pane, self.pane_working, self.pane_git)
            return False

        def push_block_left(self, pane: int) -> bool:
            if pane in (self.pane_proposal, self.pane_working):
                return self._transfer_block(pane, self.pane_working, self.pane_proposal)
            return False

        # --- Save hooks ---------------------------------------------------------

        def save_file(self, pane, saveas=False, force_overwrite=False):
            if pane == self.pane_git:
                if self._persist_git_index():
                    lines = max(1, self.doc.textbuffer[self.pane_working].get_line_count())
                    protocol.emit_event(f"STAGE 1-{lines}", self.user_file)
                return True
            if pane == self.pane_proposal:
                self._persist_proposal()
                protocol.emit_event("SAVE manual left", self.user_file)
                return True
            return self._orig_save_file(pane, saveas=saveas, force_overwrite=force_overwrite)

        def _file_saved_cb(self, saver, result, user_data):
            self._orig_file_saved_cb(saver, result, user_data)
            pane = user_data[0]
            if pane != self.pane_working:
                return
            saved = not self.doc.textbuffer[pane].get_modified()
            commit, self._commit_after_save = self._commit_after_save, False
            if saved:
                protocol.clear_recovery(self.user_file)
            if commit and not saved:
                self._set_commit_status("⚠ Commit: not saved", "Commit not requested: save the file first.")
            # A sent COMMIT covers its own save: a SAVE line before it would wake the agent for a review first.
            if saved and not (commit and self._send_commit_request()):
                protocol.emit_event("SAVE manual right", self.user_file)

        # --- Word-by-word navigation & copy (Shift+Alt+arrows) ------------------

        def _clear_stage_tags(self) -> None:
            for i in range(self.doc.num_panes):
                buf = self.doc.textbuffer[i]
                buf.remove_tag(self._stage_tags[i], buf.get_start_iter(), buf.get_end_iter())
                buf.remove_tag(self._both_stage_tags[i], buf.get_start_iter(), buf.get_end_iter())
                self.doc.textview[i].queue_draw()

        def _clear_word_mirror(self) -> None:
            for i in range(self.doc.num_panes):
                buf = self.doc.textbuffer[i]
                buf.remove_tag(self._mirror_tags[i], buf.get_start_iter(), buf.get_end_iter())
                buf.remove_tag(self._stage_tags[i], buf.get_start_iter(), buf.get_end_iter())
                buf.remove_tag(self._both_stage_tags[i], buf.get_start_iter(), buf.get_end_iter())
                self.doc.textview[i].queue_draw()
            self.mirrored = None

        def _clear_pending_stage(self) -> None:
            self._pending_stage = None
            self._pending_stage_cursor = None

        def _iter_at(self, buf: Gtk.TextBuffer, pos: Tuple[int, int]) -> Gtk.TextIter:
            line = max(0, min(pos[0], max(0, buf.get_line_count() - 1)))
            it = buf.get_iter_at_line(line)
            if pos[1] > 0:
                end = it.copy()
                if not end.ends_line():
                    end.forward_to_line_end()
                it.set_line_offset(min(pos[1], end.get_line_offset()))
            return it

        def _word_changes(self) -> List[dict]:
            lines_a = _buffer_text(self.doc.textbuffer[self.pane_proposal]).splitlines()
            lines_b = _buffer_text(self.doc.textbuffer[self.pane_working]).splitlines()
            return protocol.diff_words(lines_a, lines_b)

        def _stage_word_changes(self) -> List[dict]:
            if self.pane_git is None:
                return []
            lines_w = _buffer_text(self.doc.textbuffer[self.pane_working]).splitlines()
            lines_g = _buffer_text(self.doc.textbuffer[self.pane_git]).splitlines()
            return protocol.diff_words(lines_w, lines_g)

        def _cursor_pos(self, pane: int) -> Tuple[int, int]:
            buf = self.doc.textbuffer[pane]
            it = buf.get_iter_at_mark(buf.get_insert())
            return (it.get_line(), it.get_line_offset())

        def _selection_range(self, pane: int) -> Tuple[Tuple[int, int], Tuple[int, int]]:
            buf = self.doc.textbuffer[pane]
            bounds = buf.get_selection_bounds()
            if bounds:
                s, e = bounds
                return ((s.get_line(), s.get_line_offset()), (e.get_line(), e.get_line_offset()))
            cur = self._cursor_pos(pane)
            return (cur, cur)

        def _line_text(self, buf: Gtk.TextBuffer, line_idx: int) -> str:
            if line_idx < 0 or line_idx >= buf.get_line_count():
                return ""
            ls = buf.get_iter_at_line(line_idx)
            le = ls.copy()
            if not le.ends_line():
                le.forward_to_line_end()
            return buf.get_text(ls, le, True)

        def _apply_word_edit(
            self,
            sbuf: Gtk.TextBuffer,
            dbuf: Gtk.TextBuffer,
            src_pos0: Tuple[int, int],
            dst_pos0: Tuple[int, int],
            dst_pos1: Tuple[int, int],
            new_text: str,
        ) -> Tuple[Tuple[int, int], Tuple[int, int]]:
            if dst_pos0[0] == dst_pos1[0]:
                s_line = self._line_text(sbuf, src_pos0[0])
                d_line = self._line_text(dbuf, dst_pos0[0])
                pad_adj = protocol.table_padding_adjustment(
                    s_line, d_line, dst_pos0[1], dst_pos1[1], new_text
                )
                if pad_adj is not None:
                    p0, p1, spaces = pad_adj
                    ps = self._iter_at(dbuf, (dst_pos0[0], p0))
                    pe = self._iter_at(dbuf, (dst_pos0[0], p1))
                    dbuf.delete(ps, pe)
                    dbuf.insert(self._iter_at(dbuf, (dst_pos0[0], p0)), spaces)
            if dst_pos0 != dst_pos1:
                ds = self._iter_at(dbuf, dst_pos0)
                de = self._iter_at(dbuf, dst_pos1)
                dbuf.delete(ds, de)
            if new_text:
                dbuf.insert(self._iter_at(dbuf, dst_pos0), new_text)
                if "\n" in new_text:
                    parts = new_text.split("\n")
                    end_pos = (dst_pos0[0] + len(parts) - 1, len(parts[-1]))
                else:
                    end_pos = (dst_pos0[0], dst_pos0[1] + len(new_text))
                return (dst_pos0, end_pos)
            return (dst_pos0, dst_pos0)

        def _apply_stage_tag_span(self, pane: int, start_pos: Tuple[int, int], end_pos: Tuple[int, int]) -> None:
            buf = self.doc.textbuffer[pane]
            s_it = self._iter_at(buf, start_pos)
            e_it = self._iter_at(buf, end_pos)
            if s_it.equal(e_it):
                # Mark a 1-char anchor for zero-width insertion/deletion points so highlight stays visible
                if not e_it.ends_line():
                    e_it.forward_char()
                elif not s_it.starts_line():
                    s_it.backward_char()
            if not s_it.equal(e_it):
                buf.apply_tag(self._stage_tags[pane], s_it, e_it)
                if pane == self.pane_working:
                    self._sync_both_stage_tag()

        def _highlight_stage_ready(
            self,
            work_start: Tuple[int, int],
            work_end: Tuple[int, int],
            *,
            move_cursor: bool = False,
        ) -> bool:
            if self.pane_git is None:
                return False
            self._clear_stage_tags()
            self._clear_pending_stage()
            stage_changes = self._stage_word_changes()
            if not stage_changes:
                return False

            if work_start != work_end:
                hits = [
                    ch for ch in stage_changes
                    if (ch["a"][0] < work_end and ch["a"][1] > work_start)
                    or (ch["a"][0] == ch["a"][1] and work_start <= ch["a"][0] <= work_end)
                ]
            else:
                hits = [ch for ch in stage_changes if ch["a"][0] <= work_start <= ch["a"][1]]
            if not hits:
                return False

            if move_cursor:
                wbuf = self.doc.textbuffer[self.pane_working]
                w_s = self._iter_at(wbuf, work_start)
                wbuf.place_cursor(w_s)
                self.doc.textview[self.pane_working].scroll_to_iter(w_s, 0.15, False, 0.0, 0.5)

            # High-contrast emerald green highlight on Working (1) + matching span on Git index (2)
            self._apply_stage_tag_span(self.pane_working, work_start, work_end)
            for h in hits:
                self._apply_stage_tag_span(self.pane_git, h["b"][0], h["b"][1])
            g_it = self._iter_at(self.doc.textbuffer[self.pane_git], hits[0]["b"][0])
            self.doc.textview[self.pane_git].scroll_to_iter(g_it, 0.15, False, 0.0, 0.5)

            self._pending_stage = (work_start, work_end)
            self._pending_stage_cursor = (self.pane_working, self._cursor_pos(self.pane_working))
            return True

        def step_word(self, pane: int, direction: int, *, only: Optional[str] = None) -> Optional[dict]:
            """Shift+Alt+Up/Down: step to the next/previous word change of the cursor's pane; focus never moves.

            Middle (Working) stops at yellow (Proposal <-> Working) AND green (Working <-> Git index)
            changes, in text order; Left stops only at yellow, Right only at green. The auto-advance after
            a transfer passes `only` (the kind just transferred, so the next Shift+Alt+Right does the same).
            """
            self._clear_word_mirror()
            self._clear_pending_stage()
            kinds = {
                self.pane_proposal: ("proposal",),
                self.pane_working: ("proposal", "stage"),
                self.pane_git: ("stage",),
            }.get(pane, ())
            if only is not None:
                kinds = tuple(k for k in kinds if k == only)
            entries = []
            if "proposal" in kinds:
                side = "a" if pane == self.pane_proposal else "b"
                entries += [(ch[side][0], 0, "proposal", ch) for ch in self._word_changes()]
            if "stage" in kinds and self.pane_git is not None:
                side = "b" if pane == self.pane_git else "a"
                entries += [(ch[side][0], 1, "stage", ch) for ch in self._stage_word_changes()]
            if not entries:
                return None
            entries.sort(key=lambda e: (e[0], e[1]))

            ref = self._cursor_pos(pane)
            last = self._last_step
            idx: Optional[int] = None
            if last is not None and last[0] == pane and last[1] == ref:
                # Cursor still where the last step left it: move by index, so changes sharing a start are not skipped
                cur_idx = next((i for i, e in enumerate(entries) if (pane, e[0], e[1]) == last), None)
                if cur_idx is not None:
                    idx = (cur_idx + (1 if direction > 0 else -1)) % len(entries)
            if idx is None:
                if direction > 0:
                    idx = next((i for i, e in enumerate(entries) if e[0] > ref), 0)
                else:
                    idx = next((i for i in range(len(entries) - 1, -1, -1) if entries[i][0] < ref), len(entries) - 1)

            start, order, kind, chosen = entries[idx]
            self._last_step = (pane, start, order)
            if kind == "proposal":
                side = "a" if pane == self.pane_proposal else "b"
                other_pane = self.pane_working if pane == self.pane_proposal else self.pane_proposal
                other_side = "b" if side == "a" else "a"
                buf = self.doc.textbuffer[pane]
                s_it = self._iter_at(buf, chosen[side][0])
                e_it = self._iter_at(buf, chosen[side][1])
                buf.select_range(s_it, e_it)
                self.doc.textview[pane].scroll_to_iter(s_it, 0.15, False, 0.0, 0.5)

                obuf = self.doc.textbuffer[other_pane]
                obuf.apply_tag(
                    self._mirror_tags[other_pane],
                    self._iter_at(obuf, chosen[other_side][0]),
                    self._iter_at(obuf, chosen[other_side][1]),
                )
                self.mirrored = {
                    "pane": other_pane,
                    "mode": "proposal",
                    "range": [chosen[other_side][0][0], chosen[other_side][0][1], chosen[other_side][1][0], chosen[other_side][1][1]],
                    "mine": [chosen[side][0][0], chosen[side][0][1], chosen[side][1][0], chosen[side][1][1]],
                }
                return chosen

            self._highlight_stage_ready(chosen["a"][0], chosen["a"][1], move_cursor=(pane == self.pane_working))
            if pane == self.pane_git:
                gbuf = self.doc.textbuffer[self.pane_git]
                gbuf.place_cursor(self._iter_at(gbuf, chosen["b"][0]))
                self.doc.textview[self.pane_git].scroll_to_iter(self._iter_at(gbuf, chosen["b"][0]), 0.15, False, 0.0, 0.5)
            self.mirrored = {
                "pane": self.pane_git,
                "mode": "stage",
                "range": [chosen["b"][0][0], chosen["b"][0][1], chosen["b"][1][0], chosen["b"][1][1]],
                "mine": [chosen["a"][0][0], chosen["a"][0][1], chosen["a"][1][0], chosen["a"][1][1]],
            }
            return chosen

        def _pending_untouched(self) -> bool:
            """A fragment waits to be staged and Middle's cursor is still where the accept left it."""
            return (
                self._pending_stage is not None
                and self._pending_stage_cursor == (self.pane_working, self._cursor_pos(self.pane_working))
            )

        def _pending_stage_target(self, active_pane: int) -> Optional[Tuple[Tuple[int, int], Tuple[int, int]]]:
            """The just-accepted (green) fragment, if Ctrl+Shift+Alt+Right from this pane would stage it."""
            if self._pending_stage is None:
                return None
            ws, we = self._pending_stage
            if active_pane == self.pane_proposal:
                return ws, we
            # A fresh explicit selection in Working/Git wins over the pending fragment. The auto-advance after
            # an accept selects the next yellow word in Middle; while the cursor is still where it left it,
            # that selection is not the user's and must not override.
            qs, qe = self._selection_range(active_pane)
            if qs == qe or (qs, qe) == (ws, we) or self._pending_stage_cursor == (active_pane, qs):
                return ws, we
            return None

        @_recolor_after
        def stage_word(
            self,
            active_pane: Optional[int] = None,
            explicit_working_span: Optional[Tuple[Tuple[int, int], Tuple[int, int]]] = None,
        ) -> bool:
            """Stage the changed word/fragment at cursor/selection (or just-accepted green fragment) into Git index."""
            if self.pane_git is None:
                return False
            changes = self._stage_word_changes()
            if not changes:
                self._clear_pending_stage()
                self._clear_stage_tags()
                return False
            if active_pane is None:
                active_pane = self.pane_working

            if explicit_working_span is None:
                explicit_working_span = self._pending_stage_target(active_pane)

            sbuf = self.doc.textbuffer[self.pane_working]
            dbuf = self.doc.textbuffer[self.pane_git]

            if explicit_working_span is not None:
                ws, we = explicit_working_span
                has_sel = ws != we
                if has_sel:
                    hits = [
                        ch for ch in changes
                        if (ch["a"][0] < we and ch["a"][1] > ws)
                        or (ch["a"][0] == ch["a"][1] and ws <= ch["a"][0] <= we)
                    ]
                else:
                    hits = [ch for ch in changes if ch["a"][0] <= ws <= ch["a"][1]]
                if not hits:
                    self._clear_pending_stage()
                    self._clear_word_mirror()
                    return False

                dbuf.begin_user_action()
                if has_sel and len(hits) == 1 and (
                    hits[0]["a"][0] <= ws and we <= hits[0]["a"][1]
                ) and (ws > hits[0]["a"][0] or we < hits[0]["a"][1]):
                    s_text = sbuf.get_text(self._iter_at(sbuf, ws), self._iter_at(sbuf, we), True)
                    self._apply_word_edit(sbuf, dbuf, ws, hits[0]["b"][0], hits[0]["b"][1], s_text)
                else:
                    for h in reversed(hits):
                        s_text = sbuf.get_text(self._iter_at(sbuf, h["a"][0]), self._iter_at(sbuf, h["a"][1]), True)
                        self._apply_word_edit(sbuf, dbuf, h["a"][0], h["b"][0], h["b"][1], s_text)
                dbuf.end_user_action()
            else:
                side = "b" if active_pane == self.pane_git else "a"
                query_pane = self.pane_git if active_pane == self.pane_git else self.pane_working
                sel_start, sel_end = self._selection_range(query_pane)
                has_sel = sel_start != sel_end
                if has_sel:
                    hits = [
                        ch for ch in changes
                        if (ch[side][0] < sel_end and ch[side][1] > sel_start)
                        or (ch[side][0] == ch[side][1] and sel_start <= ch[side][0] <= sel_end)
                    ]
                else:
                    hits = [ch for ch in changes if ch[side][0] <= sel_start <= ch[side][1]]
                if not hits:
                    return False

                dbuf.begin_user_action()
                if has_sel and query_pane == self.pane_working and len(hits) == 1 and (
                    hits[0]["a"][0] <= sel_start and sel_end <= hits[0]["a"][1]
                ) and (sel_start > hits[0]["a"][0] or sel_end < hits[0]["a"][1]):
                    s_text = sbuf.get_text(self._iter_at(sbuf, sel_start), self._iter_at(sbuf, sel_end), True)
                    self._apply_word_edit(sbuf, dbuf, sel_start, hits[0]["b"][0], hits[0]["b"][1], s_text)
                else:
                    for h in reversed(hits):
                        s_text = sbuf.get_text(self._iter_at(sbuf, h["a"][0]), self._iter_at(sbuf, h["a"][1]), True)
                        self._apply_word_edit(sbuf, dbuf, h["a"][0], h["b"][0], h["b"][1], s_text)
                dbuf.end_user_action()

            if self._persist_git_index():
                first_line = min(h["a"][0][0] for h in hits) + 1
                last_line = max(h["a"][1][0] for h in hits) + 1
                protocol.emit_event(f"STAGE {first_line}-{last_line}", self.user_file)
            self._clear_pending_stage()
            self._clear_stage_tags()
            # Only advance when we were walking Working <-> Git (no active Proposal <-> Working selection)
            if not self._word_changes():
                self.step_word(active_pane, 1, only="stage")
            return True

        @_recolor_after
        def restore_word(self, active_pane: Optional[int] = None) -> bool:
            """Copy the staged word/fragment at cursor/selection from the git index (Right) into Working."""
            if self.pane_git is None:
                return False
            changes = self._stage_word_changes()  # side "a" = Working, side "b" = git index
            if not changes:
                return False
            if active_pane not in (self.pane_working, self.pane_git):
                active_pane = self.pane_working
            side = "a" if active_pane == self.pane_working else "b"
            sel_start, sel_end = self._selection_range(active_pane)
            has_sel = sel_start != sel_end
            if has_sel:
                hits = [
                    ch for ch in changes
                    if (ch[side][0] < sel_end and ch[side][1] > sel_start)
                    or (ch[side][0] == ch[side][1] and sel_start <= ch[side][0] <= sel_end)
                ]
            else:
                hits = [ch for ch in changes if ch[side][0] <= sel_start <= ch[side][1]]
            if not hits:
                return False
            sbuf = self.doc.textbuffer[self.pane_git]
            dbuf = self.doc.textbuffer[self.pane_working]
            first_line = self._iter_at(dbuf, hits[0]["a"][0]).get_line() + 1
            last_line = max(first_line, self._iter_at(dbuf, hits[-1]["a"][1]).get_line() + 1)
            dbuf.begin_user_action()
            h = hits[0]
            if has_sel and active_pane == self.pane_git and len(hits) == 1 and (
                h["b"][0] <= sel_start and sel_end <= h["b"][1]
            ) and (sel_start > h["b"][0] or sel_end < h["b"][1]):
                # A strictly smaller fragment highlighted in Right: copy only that.
                s_text = sbuf.get_text(self._iter_at(sbuf, sel_start), self._iter_at(sbuf, sel_end), True)
                self._apply_word_edit(sbuf, dbuf, sel_start, h["a"][0], h["a"][1], s_text)
            else:
                for h in reversed(hits):
                    s_text = sbuf.get_text(self._iter_at(sbuf, h["b"][0]), self._iter_at(sbuf, h["b"][1]), True)
                    self._apply_word_edit(sbuf, dbuf, h["b"][0], h["a"][0], h["a"][1], s_text)
            dbuf.end_user_action()
            self._clear_pending_stage()
            self._clear_stage_tags()
            protocol.emit_event(f"RESTORE {first_line}-{last_line}", self.user_file)
            return True

        @_recolor_after
        def copy_word(self, src_pane: int, dst_pane: int, active_pane: Optional[int] = None) -> bool:
            if active_pane is None:
                if self.doc.focus_pane is self.doc.textview[self.pane_proposal]:
                    active_pane = self.pane_proposal
                elif self.pane_git is not None and self.doc.focus_pane is self.doc.textview[self.pane_git]:
                    active_pane = self.pane_git
                else:
                    active_pane = self.pane_working

            # When cursor is in Git pane, Shift+Alt+Right stages Working -> Git directly
            if src_pane == self.pane_proposal and dst_pane == self.pane_working and self.pane_git is not None:
                if active_pane == self.pane_git:
                    return self.stage_word(active_pane)

            # Right after an accept the cursor rests on the accepted word, so a second Shift+Alt+Right stages
            # it: the pending fragment is kept until this press turns out to transfer something else.
            if self._pending_stage is not None and not self._pending_untouched():
                self._clear_pending_stage()
                self._clear_stage_tags()
            changes = self._word_changes()
            if not changes:
                if src_pane == self.pane_proposal and dst_pane == self.pane_working and self.pane_git is not None:
                    return self.stage_word(active_pane)
                return False

            side = "a" if active_pane == self.pane_proposal else "b"
            sel_start, sel_end = self._selection_range(active_pane)
            has_sel = sel_start != sel_end

            # Match changes overlapping the selection (or containing the cursor when empty)
            if has_sel:
                hits = [
                    ch for ch in changes
                    if (ch[side][0] < sel_end and ch[side][1] > sel_start)
                    or (ch[side][0] == ch[side][1] and sel_start <= ch[side][0] <= sel_end)
                ]
            else:
                hits = [ch for ch in changes if ch[side][0] <= sel_start <= ch[side][1]]
            if not hits:
                # No Proposal <-> Working diff at cursor: if pressing Shift+Alt+Right in Working, stage Working -> Git
                if (
                    src_pane == self.pane_proposal
                    and dst_pane == self.pane_working
                    and (active_pane == self.pane_working or self._pending_stage is not None)
                    and self.pane_git is not None
                ):
                    return self.stage_word(active_pane)
                return False
            self._clear_pending_stage()
            self._clear_stage_tags()

            src_side = "a" if src_pane == self.pane_proposal else "b"
            dst_side = "b" if src_side == "a" else "a"
            sbuf, dbuf = self.doc.textbuffer[src_pane], self.doc.textbuffer[dst_pane]

            # If the user manually selected a strictly smaller fragment on the source pane
            # inside a single insertion/change, copy ONLY that highlighted fragment.
            if has_sel and active_pane == src_pane and len(hits) == 1:
                h = hits[0]
                if (h[src_side][0] <= sel_start and sel_end <= h[src_side][1]) and (
                    sel_start > h[src_side][0] or sel_end < h[src_side][1]
                ):
                    s_text = sbuf.get_text(self._iter_at(sbuf, sel_start), self._iter_at(sbuf, sel_end), True)
                    dbuf.begin_user_action()
                    new_span = self._apply_word_edit(sbuf, dbuf, sel_start, h[dst_side][0], h[dst_side][1], s_text)
                    dbuf.end_user_action()
                    line_no = h["b"][0][0] + 1
                    if dst_pane == self.pane_proposal:
                        self._persist_proposal()
                        protocol.emit_event(f"PREFER {line_no}-{line_no}", self.user_file)
                        self._clear_word_mirror()
                    else:
                        protocol.emit_event(f"ACCEPT {line_no}-{line_no}", self.user_file)
                        self._last_accept_pane = active_pane
                        self._clear_word_mirror()
                        self._highlight_stage_ready(new_span[0], new_span[1], move_cursor=False)
                    return True

            # Apply matched word changes in reverse order so earlier offsets stay valid
            dbuf.begin_user_action()
            applied_spans: List[Tuple[Tuple[int, int], Tuple[int, int]]] = []
            for h in reversed(hits):
                s_text = sbuf.get_text(
                    self._iter_at(sbuf, h[src_side][0]),
                    self._iter_at(sbuf, h[src_side][1]),
                    True,
                )
                applied_spans.append(
                    self._apply_word_edit(sbuf, dbuf, h[src_side][0], h[dst_side][0], h[dst_side][1], s_text)
                )
            dbuf.end_user_action()

            first_line = min(h["b"][0][0] for h in hits) + 1
            last_line = max(h["b"][1][0] for h in hits) + 1
            if dst_pane == self.pane_proposal:
                self._persist_proposal()
                protocol.emit_event(f"PREFER {first_line}-{last_line}", self.user_file)
                self._clear_word_mirror()
                self.step_word(active_pane, 1, only="proposal")
            else:
                protocol.emit_event(f"ACCEPT {first_line}-{last_line}", self.user_file)
                self._last_accept_pane = active_pane
                ws = min(sp[0] for sp in applied_spans)
                we = max(sp[1] for sp in applied_spans)
                self._clear_word_mirror()
                # The cursor stays on the just-accepted fragment, marked bright green: the arrow now points at
                # the git index and the next Shift+Alt+Right stages it. Shift+Alt+Down goes to the next word.
                self._highlight_stage_ready(ws, we, move_cursor=active_pane == self.pane_working)
            return True

    class DuoWindowController:
        """Wraps a standard MeldWindow with Duo tabs, Preview window, and Agent Session jump."""

        def __init__(
            self,
            app: MeldApp,
            window: MeldWindow,
            *,
            proposal_read_only: bool = True,
            two_pane: bool = False,
            auto_preview: bool = True,
        ):
            self.app = app
            self.window = window
            self.proposal_read_only = proposal_read_only
            self.two_pane = two_pane
            self.auto_preview = auto_preview
            self._preview_auto_opened = False
            self.duo_tabs: Dict[str, DuoDiffController] = {}
            self.preview_win = None
            window.set_title(APP_NAME)
            window.set_icon_name(APP_ID)
            icon_file = HERE / "icons" / f"{APP_ID}.svg"
            if icon_file.is_file():
                try:
                    window.set_icon_from_file(str(icon_file))
                except GLib.Error:
                    pass

            self.stage_button = Gtk.Button(label="✓ Stage")
            self.stage_button.set_no_show_all(True)
            self.stage_button.set_tooltip_text("Stage all agreed lines into git index (Ctrl+Shift+G)")
            self.stage_button.connect("clicked", self._on_stage_clicked)

            self.commit_button = Gtk.Button()
            self.commit_button.set_no_show_all(True)
            self.commit_button.connect("clicked", self._on_commit_clicked)

            self.preview_button = Gtk.ToggleButton(label="👁 Preview")
            self.preview_button.set_tooltip_text("Toggle synced Markdown preview window (Ctrl+Shift+V)")
            self.preview_button.connect("toggled", self._on_preview_toggled)

            self.agent_jump_button = Gtk.Button(label="↗ Agent")
            self.agent_jump_button.set_no_show_all(True)
            self.agent_jump_button.set_tooltip_text("Jump to the agent session owning this proposal (Ctrl+Shift+A)")
            self.agent_jump_button.connect("clicked", self._on_agent_jump_clicked)
            header = window.get_titlebar() or window.gear_menu_button.get_parent()
            if isinstance(header, Gtk.HeaderBar):
                header.pack_end(self.agent_jump_button)
                header.pack_end(self.preview_button)
                header.pack_end(self.commit_button)
                header.pack_end(self.stage_button)
                self.preview_button.show()
            window.notebook.connect("switch-page", self._on_switch_page)
            window.connect("key-press-event", self._on_window_key_press)
            window.connect("key-press-event", self._on_modifier_key, True)
            window.connect("key-release-event", self._on_modifier_key, False)
            window.connect("focus-out-event", self._on_window_focus_out)
            window.connect("destroy", self._on_main_destroy)
            window.duo = self

        def _on_window_focus_out(self, *_args) -> bool:
            # Clear Shift/Ctrl ActionGutter keymask on focus loss so Delete (X) icons never stick
            for ctrl in self.duo_tabs.values():
                if hasattr(ctrl.doc, "keymask"):
                    ctrl.doc.keymask = 0
                ctrl.set_transfer_hint(None)  # the release of Alt (Alt+Tab) goes to another window
            return False

        def _on_modifier_key(self, _widget, event, pressed: bool) -> bool:
            # event.state is the state before this key, so the key itself is added or removed by hand.
            # (With Shift held, the Alt key reports Meta.)
            keys = {
                Gdk.KEY_Alt_L: "alt", Gdk.KEY_Alt_R: "alt", Gdk.KEY_Meta_L: "alt", Gdk.KEY_Meta_R: "alt",
                Gdk.KEY_Shift_L: "shift", Gdk.KEY_Shift_R: "shift",
                Gdk.KEY_Control_L: "ctrl", Gdk.KEY_Control_R: "ctrl",
            }
            key = keys.get(event.keyval)
            ctrl = self._active_duo_tab()
            if key is None or ctrl is None:
                return False
            held = {
                "alt": bool(event.state & Gdk.ModifierType.MOD1_MASK),
                "shift": bool(event.state & Gdk.ModifierType.SHIFT_MASK),
                "ctrl": bool(event.state & Gdk.ModifierType.CONTROL_MASK),
            }
            held[key] = pressed
            if not held["alt"]:
                mode = None
            elif held["shift"]:
                mode = "stage-word" if held["ctrl"] else "word"
            else:
                mode = "stage" if held["ctrl"] else "block"
            ctrl.set_transfer_hint(mode)
            return False

        def _on_main_destroy(self, *_args) -> None:
            if self.preview_win is not None:
                self.preview_win.destroy()
                self.preview_win = None

        def _on_switch_page(self, *_args) -> None:
            GLib.idle_add(self.refresh_agent_button)
            GLib.idle_add(self.refresh_preview)

        def _on_window_key_press(self, _widget, event) -> bool:
            state = event.state & Gtk.accelerator_get_default_mod_mask()
            if (state & Gdk.ModifierType.CONTROL_MASK) and (state & Gdk.ModifierType.SHIFT_MASK):
                if event.keyval in (Gdk.KEY_A, Gdk.KEY_a):
                    self._on_agent_jump_clicked()
                    return True
                if event.keyval in (Gdk.KEY_V, Gdk.KEY_v):
                    self.preview_button.set_active(not self.preview_button.get_active())
                    return True
                if event.keyval in (Gdk.KEY_G, Gdk.KEY_g):
                    self._on_stage_clicked()
                    return True
            return False

        def _on_stage_clicked(self, *_args) -> bool:
            ctrl = self._active_duo_tab()
            return ctrl.stage_agreed() if ctrl is not None else False

        def _on_commit_clicked(self, *_args) -> bool:
            ctrl = self._active_duo_tab()
            return ctrl.request_commit() if ctrl is not None else False

        def refresh_commit_status(self) -> None:
            """The button itself carries the state: a separate header label shrinks to nothing in a narrow window."""
            ctrl = self._active_duo_tab()
            status, detail = (ctrl.commit_status, ctrl.commit_detail) if ctrl is not None else ("", "")
            self.commit_button.set_label(status or "⎇ Commit")
            self.commit_button.set_tooltip_text(
                detail
                or "Save and ask the agent to commit this file; the agent writes the message.\n"
                "With staged blocks only those are committed, otherwise the whole file."
            )

        def _ensure_preview(self):
            if self.preview_win is not None:
                return self.preview_win
            if not md_preview.webkit_available():
                return None
            icon_file = HERE / "icons" / f"{APP_ID}.svg"

            def _on_preview_scroll(line: int) -> None:
                ctrl = self._active_duo_tab()
                if ctrl is not None:
                    ctrl.scroll_working_to_line(line)

            def _on_vis(visible: bool) -> None:
                if self.preview_button.get_active() != visible:
                    self.preview_button.set_active(visible)

            self.preview_win = md_preview.create_preview_window(
                self.app,
                APP_ID,
                icon_file if icon_file.is_file() else None,
                _on_preview_scroll,
                _on_vis,
            )
            return self.preview_win

        def _on_preview_toggled(self, btn) -> None:
            if btn.get_active():
                pw = self._ensure_preview()
                if pw is None:
                    btn.set_active(False)
                    return
                self.refresh_preview()
                pw.show()
                ctrl = self._active_duo_tab()
                if ctrl is not None:
                    pw.scroll_to_line(ctrl.working_top_line())
            elif self.preview_win is not None and self.preview_win.is_visible():
                self.preview_win.hide()

        def refresh_preview(self, ctrl: Optional[DuoDiffController] = None) -> bool:
            if self.preview_win is None or not self.preview_button.get_active():
                return False
            active = self._active_duo_tab()
            if active is None:
                return False
            if ctrl is not None and ctrl is not active:
                return False
            text = _buffer_text(active.doc.textbuffer[active.pane_working])
            self.preview_win.update(active.user_file, text)
            return False

        def _on_tab_scrolled(self, ctrl: DuoDiffController, line: int) -> None:
            if self.preview_win is None or not self.preview_win.is_visible():
                return
            if ctrl is not self._active_duo_tab():
                return
            self.preview_win.scroll_to_line(line)

        def _active_duo_tab(self) -> Optional[DuoDiffController]:
            idx = self.window.notebook.get_current_page()
            if idx < 0:
                return None
            page = self.window.notebook.get_nth_page(idx)
            return getattr(page, "duo", None)

        def refresh_agent_button(self) -> bool:
            ctrl = self._active_duo_tab()
            if ctrl is not None and ctrl.pane_git is not None:
                self.stage_button.show()
                self.commit_button.show()
            else:
                self.stage_button.hide()
                self.commit_button.hide()
            self.refresh_commit_status()
            sess = ctrl.agent_session if ctrl is not None else None
            if sess:
                self.agent_jump_button.set_label(f"↗ {sess['label']}")
                tip_parts = [f"Jump to agent session: {sess['label']} (Ctrl+Shift+A)"]
                for k in ("app", "window_title", "session_id", "url"):
                    if sess.get(k):
                        tip_parts.append(f"{k}: {sess[k]}")
                self.agent_jump_button.set_tooltip_text("\n".join(tip_parts))
                self.agent_jump_button.show()
            else:
                self.agent_jump_button.hide()
            return False

        def _on_agent_jump_clicked(self, *_args) -> bool:
            ctrl = self._active_duo_tab()
            return ctrl.jump_to_agent() if ctrl is not None else False

        def open_duo_pair(self, user_file: str, proposal_path: Optional[pathlib.Path] = None) -> DuoDiffController:
            abs_file = os.path.abspath(user_file)
            if proposal_path is None:
                proposal_path, err = protocol.resolve_proposal_path(abs_file)
                if err:
                    raise ValueError(err)
            prop = proposal_path
            existing = self.duo_tabs.get(abs_file)
            if existing is not None:
                page_num = self.window.notebook.page_num(existing.doc)
                if page_num >= 0:
                    if os.path.abspath(str(existing.proposal_path)) != os.path.abspath(str(prop)):
                        existing.rebind_proposal(prop)
                    self.window.notebook.set_current_page(page_num)
                    self.refresh_agent_button()
                    return existing
                self.duo_tabs.pop(abs_file, None)

            git_root = git_rel = None
            git_shadow = None
            if not self.two_pane:
                info = protocol.git_info(abs_file)
                if info:
                    git_root, git_rel = info
                    git_shadow = protocol.git_shadow_of(abs_file)

            num_panes = 3 if (git_root and git_rel and git_shadow) else 2
            doc = FileDiff(num_panes)
            ctrl = DuoDiffController(
                doc,
                abs_file,
                prop,
                git_root=git_root,
                git_rel=git_rel,
                git_shadow=git_shadow,
                proposal_read_only=self.proposal_read_only,
                on_session_changed=self.refresh_agent_button,
                on_commit_status=self.refresh_commit_status,
                on_working_changed=self.refresh_preview,
                on_working_scrolled=self._on_tab_scrolled,
            )
            self.window._append_page(doc)
            ctrl.load_duo_files()
            self.duo_tabs[abs_file] = ctrl
            doc.connect("destroy", lambda *_a: (self.duo_tabs.pop(abs_file, None), self.refresh_agent_button()))
            page_num = self.window.notebook.page_num(doc)
            if page_num >= 0:
                self.window.notebook.set_current_page(page_num)
            self.refresh_agent_button()
            if (
                self.auto_preview
                and not self._preview_auto_opened
                and abs_file.lower().endswith((".md", ".markdown"))
                and md_preview.webkit_available()
            ):
                self._preview_auto_opened = True

                def _open_preview_idle():
                    if not self.preview_button.get_active():
                        self.preview_button.set_active(True)
                    return False

                GLib.idle_add(_open_preview_idle)
            return ctrl

    class DuoApp(MeldApp):
        def __init__(
            self,
            *,
            proposal_read_only: bool = True,
            two_pane: bool = False,
            auto_preview: bool = True,
        ):
            super().__init__()
            self.proposal_read_only = proposal_read_only
            self.two_pane = two_pane
            self.auto_preview = auto_preview
            self.duo_ctrl: Optional[DuoWindowController] = None

            provider = Gtk.CssProvider()
            provider.load_from_data(DUO_CSS)
            screen = Gdk.Screen.get_default()
            if screen is not None:
                Gtk.StyleContext.add_provider_for_screen(
                    screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )

        def new_window(self):
            window = MeldWindow()
            self.add_window(window)
            self.duo_ctrl = DuoWindowController(
                self,
                window,
                proposal_read_only=self.proposal_read_only,
                two_pane=self.two_pane,
                auto_preview=self.auto_preview,
            )
            return window

        def do_startup(self):
            MeldApp.do_startup(self)
            # Free Alt+Left/Right and Shift+Alt+Left/Right so Duo handles 3-pane block & word transfers from any pane
            self.set_accels_for_action("view.file-push-left", [])
            self.set_accels_for_action("view.file-push-right", [])
            self.set_accels_for_action("view.file-pull-left", [])
            self.set_accels_for_action("view.file-pull-right", [])
            for d in (
                protocol.events_dir(),
                protocol.git_cache_dir(),
                protocol.sessions_dir(),
                protocol.recovery_dir(),
            ):
                protocol.prepare_private_dir(d)
            protocol.migrate_recovery()

        def flush_all_recoveries(self) -> int:
            if self.duo_ctrl is None:
                return 0
            count = 0
            for ctrl in list(self.duo_ctrl.duo_tabs.values()):
                if ctrl.flush_recovery():
                    count += 1
            return count

        def do_command_line(self, command_line):
            # Runs in the primary instance, also for a later launch whose argv came over D-Bus.
            printerr = lambda msg: command_line.printerr(f"duo_meld.py: {msg}\n")
            try:
                opts = parse_cli(command_line.get_arguments()[1:], cwd=command_line.get_cwd())
            except CliError as exc:
                printerr(str(exc))
                return 2
            if self.duo_ctrl is None:
                self.new_window()
            code = self.open_from_cli(opts.files, opts.proposal, opts.session_data, printerr)
            self.activate()
            return code

        def open_from_cli(
            self,
            files: List[str],
            proposal: Optional[str] = None,
            session_data: Optional[Dict[str, Any]] = None,
            printerr: Optional[Callable[[str], None]] = None,
        ) -> int:
            """Open each FILE; --proposal and --session apply to the single FILE they came with."""
            report = printerr or (lambda msg: print(f"duo_meld.py: {msg}", file=sys.stderr))
            code = 0
            for f in files:
                if not os.path.isfile(f):
                    report(f"{f} is not a regular file")
                    code = 2
                    continue
                prop, err = protocol.resolve_proposal_path(f, proposal)
                if err:
                    report(err)
                    code = 2
                    continue
                if session_data is not None:
                    if protocol.write_session(f, session_data) is None:
                        report(f"could not store the agent session for {f}")
                        code = 2
                ctrl = self.duo_ctrl.open_duo_pair(f, proposal_path=prop)
                ctrl._poll_session()
            return code

    return DuoApp, DuoWindowController, DuoDiffController


class CliError(ValueError):
    """A command-line error: reported on the launcher's stderr, never by exiting the running window."""


class _CliParser(argparse.ArgumentParser):
    def error(self, message):  # argparse would sys.exit(), which must not happen inside the running app
        raise CliError(message)


def build_arg_parser() -> argparse.ArgumentParser:
    ap = _CliParser(
        prog="duo_meld.py",
        description="Duo Diff Edit (Meld 3-pane frontend). A second launch hands its arguments to the running window.",
    )
    ap.add_argument("files", nargs="*", help="Files to open in pair mode (proposal | working file | git index)")
    ap.add_argument(
        "--session", metavar="JSON",
        help="Owning agent window reference (app, label, window_title, resource_class, pid, url); "
             "Duo Diff Edit validates it and stores it itself. Needs exactly one FILE.",
    )
    ap.add_argument(
        "--proposal", metavar="PATH",
        help="The agent's proposal file, inside the project's git-ignored .private/ "
             "(default: <project>/.private/duo-diff-edit/<FILE relative to the project>). Needs exactly one FILE.",
    )
    ap.add_argument("--writable-proposal", action="store_true", help="Allow direct typing on the left proposal pane")
    ap.add_argument("--two-pane", action="store_true", help="Disable the 3rd git-index pane")
    ap.add_argument("--no-preview", action="store_true", help="Do not auto-open the Markdown preview window")
    ap.add_argument("--install-desktop", action="store_true", help="Install desktop entry and separate taskbar icon")
    return ap


def parse_cli(argv: List[str], cwd: Optional[str] = None) -> argparse.Namespace:
    """Parse and validate arguments (shared by main() and the running app's do_command_line).

    Relative FILE and --proposal paths resolve against `cwd` (the launching process's directory).
    Adds `session_data` (sanitized dict or None). Raises CliError.
    """
    opts = build_arg_parser().parse_args(argv)
    base = cwd or os.getcwd()
    opts.files = [os.path.normpath(os.path.join(base, f)) for f in opts.files]
    if opts.proposal:
        opts.proposal = os.path.normpath(os.path.join(base, opts.proposal))
    if (opts.session is not None or opts.proposal) and len(opts.files) != 1:
        raise CliError("--session and --proposal need exactly one FILE")
    opts.session_data = None
    if opts.session is not None:
        opts.session_data = protocol.parse_session_json(opts.session)
        if opts.session_data is None:
            raise CliError("--session is not a valid session JSON object (see README, agent session jump)")
    return opts


def main(argv: Optional[List[str]] = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    try:
        opts = parse_cli(raw)
    except CliError as exc:
        print(f"duo_meld.py: {exc}", file=sys.stderr)
        return 2

    if opts.install_desktop:
        _install_desktop()
        return 0

    # Fail early on the launcher's stderr; the running window checks again.
    for f in opts.files:
        _path, err = protocol.resolve_proposal_path(f, opts.proposal)
        if err:
            print(f"duo_meld.py: {err}", file=sys.stderr)
            return 2

    DuoApp, _, _ = build_classes()
    app = DuoApp(
        proposal_read_only=not opts.writable_proposal,
        two_pane=opts.two_pane,
        auto_preview=not opts.no_preview,
    )
    def _graceful_exit(*_args):
        app.flush_all_recoveries()
        app.quit()
        return False

    try:
        from gi.repository import GLibUnix
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, _graceful_exit)
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, _graceful_exit)
    except (ImportError, AttributeError):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, _graceful_exit)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, _graceful_exit)
    # Absolute paths, so the running instance (maybe another cwd) reads them right after a D-Bus hand-over.
    fwd = [*opts.files]
    if opts.proposal:
        fwd += ["--proposal", opts.proposal]
    if opts.session is not None:
        fwd += ["--session", opts.session]
    return app.run([sys.argv[0], *fwd])


if __name__ == "__main__":
    sys.exit(main())
