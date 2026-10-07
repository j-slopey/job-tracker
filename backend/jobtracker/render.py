"""Markdown -> safe HTML for report display.

commonmark + table + strikethrough, raw HTML disabled. Links with an http(s) (or protocol-relative)
href open in a new tab; links with any other scheme are rendered as plain text (both the opening and
closing tokens are hidden so no stray ``</a>`` is emitted).
"""

from __future__ import annotations

import re

from markdown_it import MarkdownIt
from markdown_it.rules_core import StateCore
from markdown_it.token import Token

_SCHEME = re.compile(r"^([^/?#]*):")
_CONTROL = re.compile(r"[\x00-\x20\x7f-\x9f]+")


def _is_external(href: str) -> bool:
    """True for http(s):// and protocol-relative //host links."""
    h = _CONTROL.sub("", href)
    if h.startswith("//"):
        return True
    m = _SCHEME.match(h)
    return bool(m and m.group(1).lower() in ("http", "https"))


def _has_scheme(href: str) -> bool:
    return bool(_SCHEME.match(_CONTROL.sub("", href)))


def _link_policy(state: StateCore) -> None:
    """Hide unsafe link_open/link_close pairs; tag external ones with target/rel."""
    for block in state.tokens:
        if block.type != "inline" or not block.children:
            continue
        stack: list[Token | None] = []  # open token, or None if it was hidden
        for tok in block.children:
            if tok.type == "link_open":
                href = tok.attrGet("href")
                href = href if isinstance(href, str) else ""
                if _is_external(href):
                    tok.attrSet("target", "_blank")
                    tok.attrSet("rel", "noopener noreferrer")
                    stack.append(tok)
                elif _has_scheme(href):
                    tok.hidden = True
                    stack.append(None)
                else:  # relative path or #anchor
                    stack.append(tok)
            elif tok.type == "link_close":
                opened = stack.pop() if stack else tok
                if opened is None:
                    tok.hidden = True


def _build() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable(["table", "strikethrough"])
    md.core.ruler.push("link_policy", _link_policy)
    return md


_MD = _build()


def render_markdown(text: str) -> str:
    return _MD.render(text)
