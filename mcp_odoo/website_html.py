"""Safe inline HTML parsing and serialization for Odoo website text fields."""

from __future__ import annotations

import re
from collections.abc import Callable
from xml.sax.saxutils import escape

from lxml import etree, html


class InlineHtmlError(ValueError):
    """Raised when inline HTML cannot be represented safely."""


_ALLOWED_INLINE_TAGS = frozenset(
    {
        "a",
        "abbr",
        "b",
        "br",
        "cite",
        "code",
        "del",
        "em",
        "font",
        "i",
        "ins",
        "mark",
        "q",
        "s",
        "small",
        "span",
        "strong",
        "sub",
        "sup",
        "time",
        "u",
    }
)
_FA_ICON_CLASS_RE = re.compile(r"^fa(?:-[a-z0-9-]+)?$")
_ALLOWED_SPACING_CLASSES = frozenset(
    {
        *(
            f"{kind}{side}-{size}"
            for kind in ("m", "p")
            for side in ("", "t", "b", "s", "e", "x", "y")
            for size in range(6)
        ),
        "ms-auto",
        "me-auto",
        "mx-auto",
        "my-auto",
    }
)
_ALLOWED_GRAYSCALE_CLASSES = frozenset(
    {f"{prefix}-{shade}" for prefix in ("text", "bg") for shade in range(100, 1000, 100)}
)
_ALLOWED_ANIMATION_CLASSES = frozenset(
    {
        "o_animated_text",
        "o_animate",
        "o_animate_on_scroll",
        "o_animate_on_hover",
        "o_animate_out",
        "o_animate_both_scroll",
        "o_animate_preview",
        "o_anim_fade_in",
        "o_anim_fade_out",
        "o_anim_slide_in",
        "o_anim_bounce_in",
        "o_anim_rotate_in",
        "o_anim_zoom_out",
        "o_anim_zoom_in",
        "o_anim_flash",
        "o_anim_pulse",
        "o_anim_shake",
        "o_anim_tada",
        "o_anim_flip_in_x",
        "o_anim_flip_in_y",
        "o_anim_from_right",
        "o_anim_from_left",
        "o_anim_from_bottom",
        "o_anim_from_top",
        "o_anim_from_top_right",
        "o_anim_from_top_left",
        "o_anim_from_bottom_right",
        "o_anim_from_bottom_left",
    }
)
_ANIMATION_TIME_RE = re.compile(r"^(?:\d+(?:\.\d+)?|\.\d+)(?:s|ms)$", re.IGNORECASE)
_ANIMATION_NUMBER_RE = re.compile(r"^(?:\d+(?:\.\d+)?|\.\d+)$")
_SCROLL_ZONE_RE = re.compile(r"^(?:\d+(?:\.\d+)?|\.\d+)%?$")
_ALLOWED_COLOR_CLASSES = (
    frozenset(
        {
            "text-o-color-1",
            "text-o-color-2",
            "text-o-color-3",
            "text-o-color-4",
            "text-o-color-5",
            "bg-o-color-1",
            "bg-o-color-2",
            "bg-o-color-3",
            "bg-o-color-4",
            "bg-o-color-5",
            "text-white",
            "text-black",
            "text-muted",
            "bg-white",
            "bg-black",
            "bg-transparent",
        }
    )
    | _ALLOWED_GRAYSCALE_CLASSES
)
_ALLOWED_OPACITY_CLASSES = frozenset(
    {
        "text-opacity-25",
        "text-opacity-50",
        "text-opacity-75",
        "opacity-25",
        "opacity-50",
        "opacity-75",
    }
)
_ALLOWED_TYPOGRAPHY_CLASSES = frozenset(
    {
        "fw-bold",
        "fw-semibold",
        "fw-normal",
        "fw-medium",
        "fw-bolder",
        "fw-light",
        "fw-lighter",
        "text-uppercase",
        "fs-1",
        "fs-2",
        "fs-3",
        "fs-4",
        "fs-5",
        "fs-6",
        "h1-fs",
        "h2-fs",
        "h3-fs",
        "h4-fs",
        "h5-fs",
        "h6-fs",
        "display-1-fs",
        "display-2-fs",
        "display-3-fs",
        "display-4-fs",
        "base-fs",
        "o_small",
        "o_small-fs",
        "small",
    }
)
_ALLOWED_BOX_DECORATION_CLASSES = frozenset(
    {
        "rounded",
        "rounded-circle",
        "rounded-pill",
        "shadow",
        "shadow-sm",
    }
)
_ALLOWED_SPAN_CLASSES = (
    _ALLOWED_COLOR_CLASSES
    | _ALLOWED_OPACITY_CLASSES
    | _ALLOWED_TYPOGRAPHY_CLASSES
    | _ALLOWED_ANIMATION_CLASSES
    | frozenset({"o_translate_inline"})
)
_ALLOWED_ICON_CLASSES = (
    _ALLOWED_COLOR_CLASSES
    | _ALLOWED_OPACITY_CLASSES
    | _ALLOWED_SPACING_CLASSES
    | _ALLOWED_BOX_DECORATION_CLASSES
    | frozenset({"fs-1", "fs-2", "fs-3", "fs-4", "fs-5", "fs-6", "o_translate_inline"})
)
ALLOWED_TEXT_CLASSES = (
    _ALLOWED_SPAN_CLASSES
    | _ALLOWED_SPACING_CLASSES
    | _ALLOWED_BOX_DECORATION_CLASSES
    | frozenset({"text-decoration-none"})
)
ALLOWED_LINK_CLASSES = (
    frozenset(
        {
            "btn",
            "btn-primary",
            "btn-secondary",
            "btn-fill-primary",
            "btn-fill-secondary",
            "btn-outline-primary",
            "btn-outline-secondary",
            "btn-outline-light",
            "btn-outline-dark",
            "btn-outline-custom",
            "btn-link",
            "btn-custom",
            "btn-sm",
            "btn-lg",
            "flat",
            "w-100",
            "border-0",
            "stretched-link",
            "nav-link",
            "o_nav-link_secondary",
            "text-decoration-none",
        }
    )
    | _ALLOWED_COLOR_CLASSES
    | _ALLOWED_OPACITY_CLASSES
    | _ALLOWED_TYPOGRAPHY_CLASSES
    | _ALLOWED_BOX_DECORATION_CLASSES
)
_MAX_HTML_LENGTH = 100_000


def filter_classes(raw: str | None, allowed: frozenset[str], *, allow_fa: bool = False) -> list[str]:
    result: list[str] = []
    for token in (raw or "").split():
        if token in allowed or (allow_fa and _FA_ICON_CLASS_RE.match(token)):
            result.append(token)
    return result


def _filter_animation_style(raw: str | None) -> str:
    kept: dict[str, str] = {}
    for declaration in (raw or "").split(";"):
        prop, separator, value = declaration.partition(":")
        if not separator:
            continue
        name = prop.strip().casefold()
        val = value.strip()
        if name in {"animation-delay", "animation-duration"}:
            if _ANIMATION_TIME_RE.match(val):
                kept[name] = val.lower()
        elif name == "--wanim-intensity":
            if _ANIMATION_NUMBER_RE.match(val) and 1.0 <= float(val) <= 100.0:
                kept[name] = val
    return "; ".join(f"{name}: {val}" for name, val in kept.items())


def _filter_scroll_zone(raw: str | None) -> str | None:
    if raw is None:
        return None
    val = raw.strip()
    if _SCROLL_ZONE_RE.match(val) and 0.0 <= float(val.rstrip("%")) <= 100.0:
        return val
    return None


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
    preserved_classes: dict[str, frozenset[str]] | None = None,
) -> None:
    preserved = preserved_classes or {}
    _append_text(target, source.text)
    for child in source:
        tag = child.tag.casefold() if isinstance(child.tag, str) else ""
        if isinstance(child.tag, str):
            if tag not in _ALLOWED_INLINE_TAGS:
                allowed = ", ".join(sorted(_ALLOWED_INLINE_TAGS))
                raise InlineHtmlError(
                    f"unsupported HTML tag <{tag}> in text field; allowed inline tags are: {allowed}"
                )
            copied = etree.SubElement(target, tag)
            if tag == "a":
                href = child.get("href")
                if href is not None:
                    copied.set("href", safe_url(href))
                title = child.get("title")
                if title is not None:
                    copied.set("title", title)
                classes = filter_classes(
                    child.get("class"),
                    ALLOWED_LINK_CLASSES | preserved.get("a", frozenset()),
                )
                if classes:
                    copied.set("class", " ".join(classes))
            elif tag in {"span", "font"}:
                classes = filter_classes(
                    child.get("class"),
                    _ALLOWED_SPAN_CLASSES | preserved.get(tag, frozenset()),
                    allow_fa=True,
                )
                if classes:
                    copied.set("class", " ".join(classes))
                if "o_animated_text" in classes or "o_animate" in classes:
                    style = _filter_animation_style(child.get("style"))
                    if style:
                        copied.set("style", style)
                    for attr in ("data-scroll-zone-start", "data-scroll-zone-end"):
                        zone = _filter_scroll_zone(child.get(attr))
                        if zone is not None:
                            copied.set(attr, zone)
            elif tag == "i":
                classes = filter_classes(
                    child.get("class"),
                    _ALLOWED_ICON_CLASSES | preserved.get("i", frozenset()),
                    allow_fa=True,
                )
                if classes:
                    copied.set("class", " ".join(classes))
            elif tag != "br" and tag in preserved:
                classes = filter_classes(child.get("class"), preserved[tag])
                if classes:
                    copied.set("class", " ".join(classes))
            _copy_contents(child, copied, safe_url, preserved)
        _append_text(target, child.tail)


def parse_inline_html(
    source: str,
    safe_url: Callable[[str], str],
    *,
    preserved_classes: dict[str, frozenset[str]] | None = None,
) -> etree._Element:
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
    _copy_contents(parsed, sanitized, safe_url, preserved_classes)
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
