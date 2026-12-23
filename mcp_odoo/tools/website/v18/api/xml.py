"""Low-level XML/HTML parsing, CSS class/style manipulation, and selector matching."""

from __future__ import annotations

import re
from typing import Any

from lxml import etree, html
from lxml.cssselect import CSSSelector


class WebsiteError(RuntimeError):
    """Raised when an Odoo website QWeb/API operation cannot be completed."""


TEXT_TAGS = {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "li",
    "dt",
    "dd",
    "blockquote",
    "pre",
    "figcaption",
    "button",
    "a",
}
RESPONSIVE_SHOW_RE = re.compile(
    r"^d-(?:sm|md|lg|xl|xxl)-(?:block|flex|inline|inline-block|inline-flex|grid|table|table-row|table-cell)$"
)
RESPONSIVE_HIDE_RE = re.compile(r"^d-(?:sm|md|lg|xl|xxl)-none$")
COL_CLASS_RE = re.compile(r"^col(?:-(?:sm|md|lg|xl|xxl))?(?:-\d+)?$")
COL_MOBILE_RE = re.compile(r"^col-\d+$")
COL_LG_RE = re.compile(r"^col-lg-\d+$")
OFFSET_LG_RE = re.compile(r"^offset-lg-\d+$")
ALLOWED_SPACING_VALUES: frozenset[int] = frozenset({0, 4, *(i * 8 for i in range(1, 33))})
SPACING_EDGE_PREFIXES: dict[str, str] = {"top": "pt", "bottom": "pb"}
SPACING_CLASS_PATTERNS: dict[str, re.Pattern[str]] = {
    "top": re.compile(r"^pt(?:\d+|-[0-5]|-auto)$"),
    "bottom": re.compile(r"^pb(?:\d+|-[0-5]|-auto)$"),
}
ODOO_SPACING_CLASS_PATTERNS: dict[str, re.Pattern[str]] = {
    "top": re.compile(r"^pt(\d+)$"),
    "bottom": re.compile(r"^pb(\d+)$"),
}
CSS_COLOR_RE = re.compile(
    r"^(?:#[0-9a-fA-F]{3,8}|(?:rgb|rgba|hsl|hsla)\([^)]+\)|transparent)$",
    re.IGNORECASE,
)
CSS_GRADIENT_RE = re.compile(r"^(?:linear|radial|conic)-gradient\(.+\)$", re.IGNORECASE)
CSS_POSITION_RE = re.compile(r"^[0-9.%a-zA-Z\s-]+$")
TEXT_ALIGN_CLASSES = {
    "left": "text-start",
    "center": "text-center",
    "right": "text-end",
    "justify": "text-justify",
}
TEXT_ALIGN_BY_CLASS: dict[str, str] = {
    "text-start": "left",
    "text-left": "left",
    "text-center": "center",
    "text-end": "right",
    "text-right": "right",
    "text-justify": "justify",
}
TEXT_ALIGN_BY_CSS: dict[str, str] = {
    "left": "left",
    "start": "left",
    "center": "center",
    "right": "right",
    "end": "right",
    "justify": "justify",
}
TEXT_STYLE_CLASSES = {
    "default": [],
    "display-1": ["display-1-fs"],
    "display-2": ["display-2-fs"],
    "display-3": ["display-3-fs"],
    "display-4": ["display-4-fs"],
    "h1": ["h1-fs"],
    "h2": ["h2-fs"],
    "h3": ["h3-fs"],
    "h4": ["h4-fs"],
    "h5": ["h5-fs"],
    "h6": ["h6-fs"],
    "lead": ["lead"],
    "small": ["small"],
    "o_small": ["o_small-fs"],
}
TEXT_STYLE_BY_CLASS: dict[str, str] = {
    "display-1": "display-1",
    "display-2": "display-2",
    "display-3": "display-3",
    "display-4": "display-4",
    "display-1-fs": "display-1",
    "display-2-fs": "display-2",
    "display-3-fs": "display-3",
    "display-4-fs": "display-4",
    "h1-fs": "h1",
    "h2-fs": "h2",
    "h3-fs": "h3",
    "h4-fs": "h4",
    "h5-fs": "h5",
    "h6-fs": "h6",
    "lead": "lead",
    "small": "small",
    "o_small": "o_small",
    "o_small-fs": "o_small",
}
ALL_TEXT_STYLE_CLASSES = [
    "display-1",
    "display-2",
    "display-3",
    "display-4",
    "display-1-fs",
    "display-2-fs",
    "display-3-fs",
    "display-4-fs",
    "h1-fs",
    "h2-fs",
    "h3-fs",
    "h4-fs",
    "h5-fs",
    "h6-fs",
    "lead",
    "small",
    "o_small",
    "o_small-fs",
]


def parse_view_arch(arch: str) -> etree._Element:
    if not isinstance(arch, str) or not arch.strip():
        raise WebsiteError("the selected website view has no architecture")
    try:
        return etree.fromstring(arch.encode("utf-8"), parser=etree.XMLParser(remove_comments=False))
    except etree.XMLSyntaxError as exc:
        raise WebsiteError("the selected website view architecture is not valid XML") from exc


def parse_rendered_fragment(rendered: str) -> etree._Element:
    text = rendered.strip()
    if not text:
        raise WebsiteError("Odoo returned an empty rendered template")
    try:
        return etree.fromstring(
            f"<_fragment>{text}</_fragment>".encode("utf-8"),
            parser=etree.XMLParser(remove_comments=False),
        )
    except etree.XMLSyntaxError:
        return html.fragment_fromstring(text, create_parent="_fragment")


def serialize_view(value: etree._Element) -> str:
    return html.tostring(value, encoding="unicode", method="html", with_tail=False)


def page_wrap(root: etree._Element) -> etree._Element:
    matches = root.xpath('.//*[@id="wrap"]')
    if root.get("id") == "wrap":
        matches.insert(0, root)
    if not matches:
        raise WebsiteError("the selected page has no editable #wrap structure")
    return matches[0]


def element_classes(element: etree._Element) -> set[str]:
    return set(str(element.get("class") or "").split())


def set_classes(target: etree._Element, tokens: list[str], enabled: bool) -> None:
    classes = set(str(target.get("class") or "").split())
    if enabled:
        classes.update(token for token in tokens if token)
    else:
        classes.difference_update(tokens)
    if classes:
        target.set("class", " ".join(sorted(classes)))
    else:
        target.attrib.pop("class", None)


def is_hidden(element: etree._Element) -> bool:
    current: etree._Element | None = element
    while current is not None:
        cls = element_classes(current)
        if current.get("hidden") is not None or "o_snippet_invisible" in cls:
            return True
        if "d-none" in cls and not any(RESPONSIVE_SHOW_RE.match(token) for token in cls):
            return True
        current = current.getparent()
    return False


def element_text(element: etree._Element) -> str:
    return "".join(element.itertext())


def style_value(style: str | None, name: str) -> str | None:
    if not style:
        return None
    for declaration in style.split(";"):
        key, separator, value = declaration.partition(":")
        if separator and key.strip().casefold() == name:
            return value.strip() or None
    return None


def set_style(target: etree._Element, property_name: str, value: str) -> None:
    styles: dict[str, str] = {}
    for declaration in str(target.get("style") or "").split(";"):
        key, separator, raw = declaration.partition(":")
        if separator and key.strip():
            styles[key.strip()] = raw.strip()
    if value:
        styles[str(property_name).strip()] = value
    else:
        styles.pop(str(property_name).strip(), None)
    if styles:
        target.set("style", "; ".join(f"{key}: {raw}" for key, raw in styles.items()))
    else:
        target.attrib.pop("style", None)


def as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() in {"1", "true", "yes", "on"}


def dataset_attr_name(name: str) -> str:
    """Convert a DOM dataset key (e.g. 'scrollZoneStart') to its HTML data-* attribute."""
    raw = str(name).strip().removeprefix("data-")
    kebab = re.sub(r"(?<!-)([A-Z])", lambda m: f"-{m.group(1).lower()}", raw).lstrip("-")
    return f"data-{kebab}"


def insert_child_at(container: etree._Element, source: etree._Element, position: int | None) -> None:
    if position is None:
        container.append(source)
        return
    el_children = [c for c in container if isinstance(c.tag, str)]
    if position < 0 or position > len(el_children):
        raise WebsiteError(f"position must be between 0 and {len(el_children)}")
    if position == len(el_children):
        container.append(source)
    else:
        container.insert(container.index(el_children[position]), source)


def replace_contents(element: etree._Element, fragment: etree._Element) -> None:
    for child in list(element):
        element.remove(child)
    element.text = fragment.text
    for child in list(fragment):
        fragment.remove(child)
        element.append(child)


def remove_editor_only_content(element: etree._Element) -> None:
    classes = element_classes(element)
    classes.discard("oe_snippet_body")
    classes.discard("o_editable")
    classes.discard("o_is_inline_editable")
    classes.discard("o_default_snippet_text")
    if classes:
        element.set("class", " ".join(sorted(classes)))
    else:
        element.attrib.pop("class", None)
    for attribute in tuple(element.attrib):
        if attribute.startswith("data-oe-") or attribute in {"contenteditable"}:
            element.attrib.pop(attribute, None)
    for child in element:
        if isinstance(child.tag, str):
            remove_editor_only_content(child)


def split_selector_branches(selector: str) -> list[str]:
    """Split a comma-separated CSS selector list, respecting parentheses."""
    branches: list[str] = []
    current: list[str] = []
    depth = 0
    for ch in selector:
        if ch == "(":
            depth += 1
            current.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            current.append(ch)
        elif ch == "," and depth == 0:
            part = "".join(current).strip()
            if part:
                branches.append(part)
            current = []
        else:
            current.append(ch)
    part = "".join(current).strip()
    if part:
        branches.append(part)
    return branches


def selector_branch_matches(target: etree._Element, branch: str) -> bool:
    tree = target.getroottree()
    try:
        return target in CSSSelector(branch)(tree)
    except Exception:
        # Handle simple CSS4 :has(> .cls) / :has(> tag) used in Odoo 18 snippet_options
        has_match = re.fullmatch(
            r"([a-zA-Z0-9_.*#-]*):has\(\s*>\s*([a-zA-Z0-9_.*#-]+)\s*\)",
            branch,
        )
        if has_match:
            base_sel, child_sel = has_match.group(1) or "*", has_match.group(2)
            try:
                if target not in CSSSelector(base_sel)(tree):
                    return False
                child_matches = set(CSSSelector(child_sel)(tree))
                return any(c in child_matches for c in target if isinstance(c.tag, str))
            except Exception:
                return False
        return False


def selector_matches(root: etree._Element, target: etree._Element, selector: str) -> bool:
    if not selector:
        return True
    for branch in split_selector_branches(selector):
        if selector_branch_matches(target, branch):
            return True
    return False
