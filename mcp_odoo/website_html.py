"""Safe inline HTML parsing and serialization for Odoo website text fields."""

from __future__ import annotations

from collections.abc import Callable
from xml.sax.saxutils import escape

from lxml import etree, html


class InlineHtmlError(ValueError):
    """Raised when inline HTML cannot be represented safely."""


_ALLOWED_INLINE_TAGS = frozenset(
    {"a", "b", "strong", "i", "em", "u", "s", "del", "code", "br"}
)
_DROP_CONTENT_TAGS = frozenset(
    {"embed", "iframe", "math", "noscript", "object", "script", "style", "svg", "template"}
)
_MAX_HTML_LENGTH = 100_000


def _append_text(element: etree._Element, text: str | None) -> None:
    if not text:
        return
    if len(element):
        element[-1].tail = (element[-1].tail or "") + text
    else:
        element.text = (element.text or "") + text


def _copy_contents(
    source: etree._Element,
    target: etree._Element,
    safe_url: Callable[[str], str],
) -> None:
    _append_text(target, source.text)
    for child in source:
        tag = child.tag.casefold() if isinstance(child.tag, str) else ""
        if tag in _DROP_CONTENT_TAGS:
            pass
        elif tag in _ALLOWED_INLINE_TAGS:
            copied = etree.SubElement(target, tag)
            if tag == "a":
                href = child.get("href")
                if href is not None:
                    copied.set("href", safe_url(href))
                title = child.get("title")
                if title is not None:
                    copied.set("title", title)
            _copy_contents(child, copied, safe_url)
        elif isinstance(child.tag, str):
            # Keep harmless text and safe descendants, but discard unsupported markup.
            _copy_contents(child, target, safe_url)
        _append_text(target, child.tail)


def parse_inline_html(source: str, safe_url: Callable[[str], str]) -> etree._Element:
    """Parse an HTML fragment, retaining only safe inline tags and link attributes."""
    if not isinstance(source, str):
        raise InlineHtmlError("HTML content must be a string")
    if len(source) > _MAX_HTML_LENGTH:
        raise InlineHtmlError("HTML content exceeds the 100000 character limit")

    try:
        parsed = html.fragment_fromstring(source, create_parent="div")
    except (etree.ParserError, ValueError) as exc:
        raise InlineHtmlError("HTML content is not a valid fragment") from exc

    sanitized = etree.Element("div")
    _copy_contents(parsed, sanitized, safe_url)
    return sanitized


def serialize_inner_html(element: etree._Element) -> str:
    """Serialize an element's inner HTML without converting it to text ranges."""
    parts: list[str] = []
    if element.text:
        parts.append(escape(element.text))
    for child in element:
        parts.append(
            html.tostring(child, encoding="unicode", method="html", with_tail=False)
        )
        if child.tail:
            parts.append(escape(child.tail))
    return "".join(parts)
