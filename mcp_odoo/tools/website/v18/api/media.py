"""URL sanitization and background-image DOM helpers for Odoo 18 snippets."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from lxml import etree

from .xml import WebsiteError, element_classes, is_hidden, set_classes, set_style, style_value


def safe_web_url(value: Any) -> str:
    url = str(value).strip()
    if not url or re.search(r"[\x00-\x1f\x7f]", url):
        raise WebsiteError("URLs must be non-empty and must not contain control characters")
    try:
        scheme = urlsplit(url).scheme.casefold()
    except ValueError as exc:
        raise WebsiteError("URL is malformed") from exc
    if scheme in {"javascript", "data", "file", "vbscript"}:
        raise WebsiteError("URLs must not use executable or local-resource schemes")
    return url


def safe_inline_html_url(value: str) -> str:
    url = safe_web_url(value)
    scheme = urlsplit(url).scheme.casefold()
    if scheme and scheme not in {"http", "https", "mailto", "tel"}:
        raise WebsiteError("Inline HTML links must use HTTP(S), mailto, tel, or a relative URL")
    return url


def validate_bg_image_url(value: Any) -> str:
    url = str(value).strip()
    if not url or re.search(r"[\x00-\x1f\x7f]", url):
        raise WebsiteError("background image URLs must be non-empty HTTP(S) or relative URLs")
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise WebsiteError("background image URL is malformed") from exc
    if parsed.scheme.casefold() in {"http", "https"}:
        if not parsed.netloc or parsed.username or parsed.password:
            raise WebsiteError("background image URL must be a valid HTTP(S) URL")
    elif parsed.scheme or url.startswith("//"):
        raise WebsiteError("background image URLs must use HTTP(S) or a relative URL")
    return url


def background_image_url(element: etree._Element) -> str:
    value = style_value(element.get("style"), "background-image") or ""
    match = re.search(
        r"url\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^)]*))\s*\)",
        value,
        re.IGNORECASE,
    )
    if not match:
        return ""
    return next((part.strip() for part in match.groups() if part is not None), "")


def background_image_nodes(snippet: etree._Element) -> list[etree._Element]:
    return [
        node
        for node in snippet.iter()
        if isinstance(node.tag, str)
        and not is_hidden(node)
        and (
            "oe_img_bg" in element_classes(node)
            or style_value(node.get("style"), "background-image") is not None
        )
    ]


def apply_background_image(target: etree._Element, raw_value: Any) -> None:
    if raw_value is None or raw_value is False or str(raw_value).strip() == "":
        set_classes(target, ["oe_img_bg", "o_bg_img_center", "o_bg_img_origin_border_box"], False)
        set_style(target, "background-image", "")
        flt = next(
            (c for c in target if isinstance(c.tag, str) and "o_we_bg_filter" in element_classes(c)),
            None,
        )
        if flt is not None:
            target.remove(flt)
        return
    url = validate_bg_image_url(raw_value)
    css_url = url.replace("\\", "\\\\").replace('"', '\\"')
    set_classes(target, ["oe_img_bg", "o_bg_img_center"], True)
    set_style(target, "background-image", f'url("{css_url}")')
