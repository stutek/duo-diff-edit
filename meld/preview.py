"""In-process Markdown preview window (WebKit2GTK 4.1) with bidirectional lock scrolling.

Runs as a second Gtk.Window inside the same DuoApp process — zero HTTP server,
zero ports, instant DOM updates, and source-line-accurate scroll synchronization
using markdown-it-py's token line maps (`data-line="N"`).
"""
from __future__ import annotations

import html as html_lib
import json
import os
import pathlib
import re
from typing import Callable, Optional, Tuple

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
        return md.renderer.render(tokens, md.options, {})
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
  padding: 24px 32px 60vh 32px;
  max-width: 960px;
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
  width: 100%;
  margin: 1em 0;
  font-size: 0.92em;
}
th, td {
  border: 1px solid #d1d5db;
  padding: 6px 10px;
  text-align: left;
  vertical-align: top;
}
th { background: #f3f4f6; font-weight: 600; }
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

    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import Gio, GLib, Gtk, WebKit2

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
            self.window.set_default_size(820, 960)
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

            self.window.add(self.webview)
            self.window.connect("delete-event", self._on_delete_event)

        def _on_sync_toggled(self, btn) -> None:
            self.sync_enabled = btn.get_active()

        def _on_delete_event(self, _win, _ev) -> bool:
            self.window.hide()
            if self.on_visibility_changed:
                self.on_visibility_changed(False)
            return True  # keep alive for fast re-open

        def _on_decide_policy(self, _webview, decision, decision_type) -> bool:
            if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
                return False
            action = decision.get_navigation_action()
            if action.get_navigation_type() != WebKit2.NavigationType.LINK_CLICKED:
                return False
            uri = action.get_request().get_uri() or ""
            if uri.startswith(("http://", "https://")):
                try:
                    Gio.AppInfo.launch_default_for_uri(uri, None)
                except GLib.Error:
                    pass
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
