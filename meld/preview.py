"""In-process Markdown preview window (WebKit2GTK 4.1) with bidirectional lock scrolling.

Runs as a second Gtk.Window inside the same DuoApp process — zero HTTP server,
zero ports, instant DOM updates, and source-line-accurate scroll synchronization
using markdown-it-py's token line maps (`data-line="N"`).
"""
from __future__ import annotations

import html as html_lib
import json
import math
import os
import pathlib
import re
import sys
from typing import Callable, List, Optional, Tuple

_FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---(?:\r?\n|\Z)", re.DOTALL)

_BLOCK_MAP_TYPES = frozenset({
    "heading_open",
    "paragraph_open",
    "table_open",
    "tr_open",
    "blockquote_open",
    "bullet_list_open",
    "ordered_list_open",
    "list_item_open",
    "fence",
    "code_block",
    "hr",
})


def strip_frontmatter(md_text: str) -> Tuple[str, int]:
    """Strip leading YAML frontmatter and return (body_markdown, 0-based line_offset)."""
    m = _FRONTMATTER_RE.match(md_text)
    if not m:
        return md_text, 0
    prefix = m.group(0)
    offset = prefix.count("\n")
    return md_text[m.end():], offset


def compute_table_col_widths(rows: List[List[str]]) -> List[float]:
    """Compute balanced percentage widths for a Markdown table from visible cell texts.

    Short/numeric columns (e.g. '#', '1'..'6') stay compact; prose columns share the
    remaining width via square-root weighting of (0.6*avg + 0.4*max) visible length so
    neither a single outlier row nor hidden Markdown URLs distort column proportions.
    """
    if not rows:
        return []
    ncols = max((len(r) for r in rows), default=0)
    if ncols <= 0:
        return []
    if ncols == 1:
        return [100.0]

    padded = [r + [""] * (ncols - len(r)) for r in rows]
    compact: dict[int, float] = {}
    scores: dict[int, float] = {}

    for c in range(ncols):
        cells = [r[c].strip() for r in padded]
        body = cells[1:] if len(cells) > 1 else cells
        lengths = [len(x) for x in cells]
        body_lens = [len(x) for x in body if x] or lengths
        max_len = max(lengths) if lengths else 0
        avg_len = sum(body_lens) / max(1, len(body_lens))
        longest_word = 0
        for x in cells:
            for part in re.split(r"\s+", x):
                if part:
                    longest_word = max(longest_word, len(part))
        longest_word = min(longest_word, 22)

        if ncols >= 3 and max_len <= 6:
            compact[c] = round(max(4.0, min(9.0, (max_len + 2.5) * 1.15)), 1)
        else:
            eff = 0.6 * avg_len + 0.4 * max_len
            scores[c] = max(math.sqrt(max(eff, 4.0)), longest_word * 0.42)

    if not scores:
        # All columns are compact: distribute proportionally to compact estimates
        total_c = sum(compact.values()) or float(ncols)
        widths = [round(100.0 * compact[c] / total_c, 1) for c in range(ncols)]
    else:
        compact_total = sum(compact.values())
        if compact_total > 45.0:
            scale = 45.0 / compact_total
            compact = {c: round(v * scale, 1) for c, v in compact.items()}
            compact_total = sum(compact.values())
        remaining = max(10.0, 100.0 - compact_total)
        score_sum = sum(scores.values()) or 1.0
        raw = {c: remaining * (scores[c] / score_sum) for c in scores}

        # Prevent any prose column from collapsing below a readable floor
        floor = min(10.0, remaining / len(scores))
        clamped = {c: max(floor, v) for c, v in raw.items()}
        clamped_sum = sum(clamped.values()) or 1.0
        prose = {c: remaining * (v / clamped_sum) for c, v in clamped.items()}
        widths = [round(compact[c] if c in compact else prose[c], 1) for c in range(ncols)]

    # Adjust widest column so total sums to exactly 100.0%
    diff = round(100.0 - sum(widths), 1)
    if diff != 0.0:
        widest = max(range(ncols), key=lambda i: widths[i])
        widths[widest] = round(widths[widest] + diff, 1)
    return widths


def _visible_inline_text(tok) -> str:
    children = getattr(tok, "children", None)
    if not children:
        return tok.content or ""
    parts: List[str] = []
    for ch in children:
        if ch.type in ("text", "code_inline"):
            parts.append(ch.content or "")
        elif ch.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif ch.type == "html_inline" and re.match(r"<\s*br\b", ch.content or "", re.IGNORECASE):
            parts.append(" ")
    return "".join(parts)


def _inject_balanced_colgroups(tokens) -> list:
    from markdown_it.token import Token

    out = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.type != "table_open":
            out.append(tok)
            i += 1
            continue

        # Collect entire table slice [i .. end]
        depth = 0
        j = i
        rows: List[List[str]] = []
        cur_row: Optional[List[str]] = None
        in_cell = False
        cell_buf: List[str] = []
        while j < n:
            t = tokens[j]
            if t.type == "table_open":
                depth += 1
            elif t.type == "table_close":
                depth -= 1
                if depth == 0:
                    break
            elif depth == 1:
                if t.type == "tr_open":
                    cur_row = []
                elif t.type == "tr_close" and cur_row is not None:
                    rows.append(cur_row)
                    cur_row = None
                elif t.type in ("th_open", "td_open"):
                    in_cell = True
                    cell_buf = []
                elif t.type in ("th_close", "td_close") and in_cell:
                    in_cell = False
                    if cur_row is not None:
                        cur_row.append("".join(cell_buf))
                elif in_cell and t.type == "inline":
                    cell_buf.append(_visible_inline_text(t))
            j += 1

        out.append(tok)
        widths = compute_table_col_widths(rows)
        if widths:
            cg = Token("html_block", "", 0)
            cols = "".join(f'<col style="width:{w:.1f}%">' for w in widths)
            cg.content = f"<colgroup>{cols}</colgroup>\n"
            out.append(cg)
        out.extend(tokens[i + 1 : j + 1])
        i = j + 1
    return out


_LEADING_ANCHOR = re.compile(r'<p((?: data-line="\d+")?)><a id="([^"<>]*)"></a>')


def _hoist_leading_anchors(html: str) -> str:
    """Move an empty anchor that opens a paragraph (`1. <a id="x"></a>Text`) onto the paragraph.

    WebKitGTK draws the list number beside the next line with content, not beside a
    paragraph that starts with an empty inline element; the id on the paragraph keeps
    `#x` links working.
    """
    return _LEADING_ANCHOR.sub(r'<p\1 id="\2">', html)


def render_markdown_body(md_text: str) -> str:
    """Render Markdown to HTML fragment with `data-line="<0-based source line>"` on blocks."""
    body_md, offset = strip_frontmatter(md_text)
    try:
        from markdown_it import MarkdownIt

        md = MarkdownIt("commonmark", {"html": True}).enable("table").enable("strikethrough")
        tokens = md.parse(body_md)
        for tok in tokens:
            if tok.map and tok.type in _BLOCK_MAP_TYPES:
                tok.attrSet("data-line", str(tok.map[0] + offset))
        tokens = _inject_balanced_colgroups(tokens)
        return _hoist_leading_anchors(md.renderer.render(tokens, md.options, {}))
    except ImportError:
        try:
            import markdown as py_markdown
            return py_markdown.markdown(body_md, extensions=["tables", "fenced_code"])
        except ImportError:
            return f"<pre>{html_lib.escape(body_md)}</pre>"


_PREVIEW_CSS = """
:root { color-scheme: light; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans", sans-serif;
  font-size: 15px;
  line-height: 1.6;
  color: #1f2937;
  background: #ffffff;
  margin: 0;
  padding: 0;
}
main#duo-root {
  box-sizing: border-box;
  max-width: 1120px;
  margin: 0 auto;
  padding: 28px 36px 60vh 36px;
}
h1, h2, h3, h4 {
  color: #111827;
  margin-top: 1.4em;
  margin-bottom: 0.5em;
  line-height: 1.25;
}
h1 { font-size: 1.85em; border-bottom: 1px solid #e5e7eb; padding-bottom: 0.25em; }
h2 { font-size: 1.4em; border-bottom: 1px solid #f3f4f6; padding-bottom: 0.2em; }
a { color: #2563eb; text-decoration: none; }
a:hover { text-decoration: underline; }
code {
  font-family: "JetBrains Mono", "Fira Code", ui-monospace, SFMono-Regular, monospace;
  font-size: 0.9em;
  background: #f3f4f6;
  padding: 0.15em 0.35em;
  border-radius: 4px;
}
pre {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 12px 14px;
  overflow-x: auto;
}
pre code { background: transparent; padding: 0; }
blockquote {
  margin: 1em 0;
  padding: 0.25em 1em;
  border-left: 4px solid #cbd5e1;
  color: #475569;
  background: #f8fafc;
}
table {
  border-collapse: collapse;
  table-layout: fixed;
  width: 100%;
  margin: 1.2em auto;
  font-size: 0.92em;
}
th, td {
  border: 1px solid #d1d5db;
  padding: 7px 10px;
  text-align: left;
  vertical-align: top;
  overflow-wrap: break-word;
  word-wrap: break-word;
}
th { background: #f3f4f6; font-weight: 600; }
td a, td code { overflow-wrap: anywhere; }
tr:nth-child(even) td { background: #fafafa; }
img { max-width: 100%; height: auto; }
hr { border: 0; border-top: 1px solid #e5e7eb; margin: 1.5em 0; }
"""

_PREVIEW_JS = """
(function() {
  let suppressUntil = 0;
  let scrollTimer = null;

  function markers() {
    const nodes = document.querySelectorAll('#duo-root [data-line]');
    const out = [];
    for (const el of nodes) {
      const line = parseInt(el.getAttribute('data-line'), 10);
      if (Number.isNaN(line)) continue;
      const top = el.getBoundingClientRect().top + window.scrollY;
      out.push({ line, top });
    }
    out.sort((a, b) => a.line - b.line || a.top - b.top);
    return out;
  }

  window.__duoUpdateBody = function(html) {
    const root = document.getElementById('duo-root');
    if (root) root.innerHTML = html;
  };

  // A link inside the page (#id) scrolls the preview; every other link goes to Python,
  // which opens it outside (decide-policy). The id may sit on an anchor or on a block.
  document.addEventListener('click', function(ev) {
    const a = ev.target.closest && ev.target.closest('a[href]');
    if (!a) return;
    const href = a.getAttribute('href') || '';
    if (!href.startsWith('#')) return;
    ev.preventDefault();
    let id = href.slice(1);
    try { id = decodeURIComponent(id); } catch (e) {}
    const el = document.getElementById(id) || document.getElementsByName(id)[0];
    if (el) el.scrollIntoView({ block: 'start' });
  }, true);

  window.__duoScrollToLine = function(targetLine) {
    const list = markers();
    if (!list.length) return;
    let prev = null, next = null;
    for (const m of list) {
      if (m.line <= targetLine) prev = m;
      if (m.line >= targetLine && !next) next = m;
    }
    let y = 0;
    if (prev && next && next.line > prev.line) {
      const frac = (targetLine - prev.line) / (next.line - prev.line);
      y = prev.top + frac * (next.top - prev.top);
    } else if (prev) {
      y = prev.top;
    } else if (next) {
      y = next.top;
    }
    suppressUntil = Date.now() + 200;
    window.scrollTo({ top: Math.max(0, y - 16), behavior: 'auto' });
  };

  window.__duoTopLine = function() {
    const list = markers();
    if (!list.length) return 0;
    const y = window.scrollY + 20;
    let best = list[0];
    for (const m of list) {
      if (m.top <= y) best = m;
      else break;
    }
    return best.line;
  };

  window.addEventListener('scroll', function() {
    if (Date.now() < suppressUntil) return;
    if (scrollTimer) return;
    scrollTimer = setTimeout(function() {
      scrollTimer = null;
      if (Date.now() < suppressUntil) return;
      const line = window.__duoTopLine();
      if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.duoScroll) {
        window.webkit.messageHandlers.duoScroll.postMessage(line);
      }
    }, 50);
  }, { passive: true });
})();
"""


def build_preview_html(body_html: str, title: str = "Preview") -> str:
    return (
        "<!DOCTYPE html>\n<html>\n<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>{html_lib.escape(title)}</title>\n"
        f"<style>{_PREVIEW_CSS}</style>\n"
        "</head>\n<body>\n"
        f'<main id="duo-root">{body_html}</main>\n'
        f"<script>{_PREVIEW_JS}</script>\n"
        "</body>\n</html>\n"
    )


def webkit_available() -> bool:
    try:
        import gi
        gi.require_version("WebKit2", "4.1")
        from gi.repository import WebKit2  # noqa: F401
        return True
    except (ImportError, ValueError):
        return False


def create_preview_window(
    app,
    app_id: str,
    icon_file: Optional[pathlib.Path],
    on_scroll_line: Callable[[int], None],
    on_visibility_changed: Optional[Callable[[bool], None]] = None,
):
    """Create the second Gtk.Window hosting WebKit2.WebView for synced Markdown preview."""
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2

    class DuoPreviewWindow:
        def __init__(self):
            self.on_scroll_line = on_scroll_line
            self.on_visibility_changed = on_visibility_changed
            self.sync_enabled = True
            self._loaded = False
            self._base_uri: Optional[str] = None
            self._pending_html: Optional[str] = None
            self._pending_line: Optional[int] = None
            self._current_file: Optional[str] = None

            self.window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            self.window.set_application(app)
            self.window.set_default_size(1040, 960)
            self.window.set_icon_name(app_id)
            if icon_file and icon_file.is_file():
                try:
                    self.window.set_icon_from_file(str(icon_file))
                except GLib.Error:
                    pass

            header = Gtk.HeaderBar()
            header.set_show_close_button(True)
            header.set_title("Preview")
            self.header = header

            self.sync_toggle = Gtk.ToggleButton(label="⇄ Sync scroll")
            self.sync_toggle.set_active(True)
            self.sync_toggle.set_tooltip_text("Synchronize scrolling between Meld and Preview")
            self.sync_toggle.connect("toggled", self._on_sync_toggled)
            header.pack_end(self.sync_toggle)
            self.window.set_titlebar(header)

            ucm = WebKit2.UserContentManager()
            ucm.register_script_message_handler("duoScroll")
            ucm.connect("script-message-received::duoScroll", self._on_js_scroll)

            settings = WebKit2.Settings()
            settings.set_enable_javascript(True)
            settings.set_allow_file_access_from_file_urls(True)

            self.webview = WebKit2.WebView.new_with_user_content_manager(ucm)
            self.webview.set_settings(settings)
            self.webview.connect("load-changed", self._on_load_changed)
            self.webview.connect("decide-policy", self._on_decide_policy)
            self.webview.connect("mouse-target-changed", self._on_mouse_target)
            self.webview.connect("scroll-event", self._on_scroll_event)

            self._find_options = (
                WebKit2.FindOptions.CASE_INSENSITIVE | WebKit2.FindOptions.WRAP_AROUND
            )
            self._find_max = 1000
            self.find_controller = self.webview.get_find_controller()
            self.find_controller.connect("counted-matches", self._on_counted_matches)
            self.find_controller.connect("failed-to-find-text", self._on_find_failed)

            self.search_entry = Gtk.SearchEntry()
            self.search_entry.set_width_chars(28)
            self.search_entry.set_placeholder_text("Find in preview…")
            self.search_entry.connect("search-changed", self._on_search_changed)
            self.search_entry.connect("activate", lambda _e: self.find_next())
            self.search_entry.connect("stop-search", lambda _e: self.close_find())
            self.search_entry.connect("key-press-event", self._on_search_entry_key)

            self.search_prev_btn = Gtk.Button(label="▲")
            self.search_prev_btn.set_tooltip_text("Previous match (Shift+Enter / Shift+F3)")
            self.search_prev_btn.connect("clicked", lambda _b: self.find_prev())

            self.search_next_btn = Gtk.Button(label="▼")
            self.search_next_btn.set_tooltip_text("Next match (Enter / F3)")
            self.search_next_btn.connect("clicked", lambda _b: self.find_next())

            self.search_count_label = Gtk.Label(label="")
            self.search_count_label.set_width_chars(6)
            self.search_count_label.set_xalign(0.0)

            search_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            search_box.pack_start(self.search_entry, False, False, 0)
            search_box.pack_start(self.search_prev_btn, False, False, 0)
            search_box.pack_start(self.search_next_btn, False, False, 0)
            search_box.pack_start(self.search_count_label, False, False, 4)

            self.search_bar = Gtk.SearchBar()
            self.search_bar.set_show_close_button(True)
            self.search_bar.connect_entry(self.search_entry)
            self.search_bar.add(search_box)
            self.search_bar.connect("notify::search-mode-enabled", self._on_search_mode_toggled)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            vbox.pack_start(self.search_bar, False, False, 0)
            vbox.pack_start(self.webview, True, True, 0)

            self.window.add(vbox)
            self.window.connect("key-press-event", self._on_key_press)
            self.window.connect("delete-event", self._on_delete_event)

        def open_find(self) -> None:
            self.search_bar.set_search_mode(True)
            self.search_entry.grab_focus()
            self.search_entry.select_region(0, -1)
            if self.search_entry.get_text():
                self._run_find()

        def close_find(self) -> None:
            if self.search_bar.get_search_mode():
                self.search_bar.set_search_mode(False)
            self.find_controller.search_finish()
            self.search_count_label.set_text("")
            self.webview.grab_focus()

        def _on_search_mode_toggled(self, bar, _pspec) -> None:
            if not bar.get_search_mode():
                self.find_controller.search_finish()
                self.search_count_label.set_text("")
                self.webview.grab_focus()

        def _run_find(self) -> None:
            query = self.search_entry.get_text()
            if not query:
                self.find_controller.search_finish()
                self.search_count_label.set_text("")
                return
            self.find_controller.search(query, self._find_options, self._find_max)
            self.find_controller.count_matches(query, self._find_options, self._find_max)

        def _on_search_changed(self, _entry) -> None:
            self._run_find()

        def _on_search_entry_key(self, _entry, event) -> bool:
            state = event.state & Gtk.accelerator_get_default_mod_mask()
            if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and (state & Gdk.ModifierType.SHIFT_MASK):
                self.find_prev()
                return True
            return False

        def find_next(self) -> None:
            if not self.search_entry.get_text():
                return
            if self.find_controller.get_search_text() != self.search_entry.get_text():
                self._run_find()
            else:
                self.find_controller.search_next()

        def find_prev(self) -> None:
            if not self.search_entry.get_text():
                return
            if self.find_controller.get_search_text() != self.search_entry.get_text():
                self._run_find()
            else:
                self.find_controller.search_previous()

        def _on_counted_matches(self, _ctrl, count: int) -> None:
            if not self.search_entry.get_text():
                self.search_count_label.set_text("")
            elif count > self._find_max:
                self.search_count_label.set_text(f"{self._find_max}+")
            else:
                self.search_count_label.set_text(str(count))

        def _on_find_failed(self, _ctrl) -> None:
            if self.search_entry.get_text():
                self.search_count_label.set_text("0")

        def adjust_zoom(self, delta: float) -> float:
            cur = float(self.webview.get_zoom_level())
            nxt = round(max(0.5, min(3.0, cur + delta)), 2)
            self.webview.set_zoom_level(nxt)
            return nxt

        def reset_zoom(self) -> float:
            self.webview.set_zoom_level(1.0)
            return 1.0

        def _on_key_press(self, _win, event) -> bool:
            state = event.state & Gtk.accelerator_get_default_mod_mask()
            if state & Gdk.ModifierType.CONTROL_MASK:
                if event.keyval in (Gdk.KEY_f, Gdk.KEY_F):
                    self.open_find()
                    return True
                if event.keyval in (Gdk.KEY_g, Gdk.KEY_G) and self.search_bar.get_search_mode():
                    if state & Gdk.ModifierType.SHIFT_MASK:
                        self.find_prev()
                    else:
                        self.find_next()
                    return True
                if event.keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
                    self.adjust_zoom(0.1)
                    return True
                if event.keyval in (Gdk.KEY_minus, Gdk.KEY_underscore, Gdk.KEY_KP_Subtract):
                    self.adjust_zoom(-0.1)
                    return True
                if event.keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
                    self.reset_zoom()
                    return True
            if event.keyval == Gdk.KEY_F3 and self.search_bar.get_search_mode():
                if state & Gdk.ModifierType.SHIFT_MASK:
                    self.find_prev()
                else:
                    self.find_next()
                return True
            if event.keyval == Gdk.KEY_Escape and self.search_bar.get_search_mode():
                self.close_find()
                return True
            return False

        def _on_scroll_event(self, _webview, event) -> bool:
            state = event.state & Gtk.accelerator_get_default_mod_mask()
            if not (state & Gdk.ModifierType.CONTROL_MASK):
                return False
            if event.direction == Gdk.ScrollDirection.UP:
                self.adjust_zoom(0.1)
                return True
            if event.direction == Gdk.ScrollDirection.DOWN:
                self.adjust_zoom(-0.1)
                return True
            if event.direction == Gdk.ScrollDirection.SMOOTH:
                ok, _dx, dy = event.get_scroll_deltas()
                if ok and dy != 0:
                    self.adjust_zoom(0.1 if dy < 0 else -0.1)
                    return True
            return False

        def _on_sync_toggled(self, btn) -> None:
            self.sync_enabled = btn.get_active()

        def _on_delete_event(self, _win, _ev) -> bool:
            self.window.hide()
            if self.on_visibility_changed:
                self.on_visibility_changed(False)
            return True  # keep alive for fast re-open

        def _on_mouse_target(self, webview, hit, _modifiers) -> None:
            """Show the link's address in a tooltip while the pointer is over a link."""
            uri = hit.get_link_uri() if hit.context_is_link() else None
            if uri and self._base_uri and uri.startswith(self._base_uri + "#"):
                uri = uri[len(self._base_uri):]  # an in-page link shows as #id
            webview.set_tooltip_text(uri or None)

        def _on_decide_policy(self, _webview, decision, decision_type) -> bool:
            if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
                return False
            action = decision.get_navigation_action()
            if action.get_navigation_type() != WebKit2.NavigationType.LINK_CLICKED:
                return False
            uri = action.get_request().get_uri() or ""
            page = (self._base_uri or "") + "#"
            if uri.startswith(page) or not uri:
                return False  # a link inside the page: the page's own script scrolls to it
            if uri.startswith(("http://", "https://", "mailto:", "file:")):
                # Open through the preview window with the click's timestamp: on Wayland the
                # browser then gets an activation token and comes to the front, instead of
                # opening the tab behind the preview.
                try:
                    Gtk.show_uri_on_window(self.window, uri, Gtk.get_current_event_time())
                except GLib.Error as e:
                    print(f"duo-preview: cannot open {uri}: {e.message}", file=sys.stderr, flush=True)
                    try:
                        Gio.AppInfo.launch_default_for_uri(uri, None)
                    except GLib.Error as e2:
                        print(f"duo-preview: fallback failed: {e2.message}", file=sys.stderr, flush=True)
                decision.ignore()
                return True
            return False

        def _run_js(self, script: str) -> None:
            if hasattr(self.webview, "evaluate_javascript"):
                self.webview.evaluate_javascript(script, -1, None, None, None, None, None)
            else:
                self.webview.run_javascript(script, None, None, None)

        def _on_load_changed(self, _webview, event) -> None:
            if event == WebKit2.LoadEvent.FINISHED:
                self._loaded = True
                if self._pending_html is not None:
                    body = self._pending_html
                    self._pending_html = None
                    self._run_js(f"window.__duoUpdateBody({json.dumps(body)});")
                if self._pending_line is not None:
                    line = self._pending_line
                    self._pending_line = None
                    self._run_js(f"window.__duoScrollToLine({int(line)});")

        def _on_js_scroll(self, _ucm, js_result) -> None:
            if not self.sync_enabled or not self.window.get_visible():
                return
            try:
                val = js_result.get_js_value()
                line = int(val.to_int32())
            except Exception:
                return
            self.on_scroll_line(max(0, line))

        def is_visible(self) -> bool:
            return self.window.get_visible()

        def show(self) -> None:
            self.window.show_all()
            self.window.present()
            if self.on_visibility_changed:
                self.on_visibility_changed(True)

        def hide(self) -> None:
            self.window.hide()
            if self.on_visibility_changed:
                self.on_visibility_changed(False)

        def update(self, user_file: str, md_text: str) -> None:
            base_dir = os.path.dirname(os.path.abspath(user_file))
            base_uri = pathlib.Path(base_dir).as_uri() + "/"
            title = f"Preview — {os.path.basename(user_file)}"
            self.header.set_title(title)
            self.window.set_title(title)

            body_html = render_markdown_body(md_text)
            if not self._loaded or base_uri != self._base_uri or user_file != self._current_file:
                self._loaded = False
                self._base_uri = base_uri
                self._current_file = user_file
                self._pending_html = None
                full_html = build_preview_html(body_html, title)
                self.webview.load_html(full_html, base_uri)
            else:
                self._run_js(f"window.__duoUpdateBody({json.dumps(body_html)});")

        def scroll_to_line(self, line: int) -> None:
            if not self.sync_enabled or not self.window.get_visible():
                return
            if not self._loaded:
                self._pending_line = line
                return
            self._run_js(f"window.__duoScrollToLine({int(line)});")

        def destroy(self) -> None:
            self.window.destroy()

    return DuoPreviewWindow()
