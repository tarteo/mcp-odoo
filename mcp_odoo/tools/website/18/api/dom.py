"""DOM parsing, CSS selector matching, and snippet inspection for Odoo 18 website views."""

from __future__ import annotations

import copy
import re
from typing import Any
from urllib.parse import urlsplit

from lxml import etree, html
from lxml.cssselect import CSSSelector

from mcp_odoo.website_html import serialize_inner_html


class WebsiteApiError(RuntimeError):
    """Raised when an Odoo website QWeb/API operation cannot be completed."""


_TEXT_TAGS = {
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
    "figcaption",
    "button",
    "a",
}
_RESPONSIVE_SHOW_RE = re.compile(
    r"^d-(?:sm|md|lg|xl|xxl)-(?:block|flex|inline|inline-block|inline-flex|grid|table|table-row|table-cell)$"
)
_RESPONSIVE_HIDE_RE = re.compile(r"^d-(?:sm|md|lg|xl|xxl)-none$")
_COL_CLASS_RE = re.compile(r"^col(?:-(?:sm|md|lg|xl|xxl))?(?:-\d+)?$")
_COL_MOBILE_RE = re.compile(r"^col-\d+$")
_COL_LG_RE = re.compile(r"^col-lg-\d+$")
_OFFSET_LG_RE = re.compile(r"^offset-lg-\d+$")
_ALLOWED_SPACING_VALUES: frozenset[int] = frozenset({0, 4, *(i * 8 for i in range(1, 33))})
_SPACING_EDGE_PREFIXES: dict[str, str] = {"top": "pt", "bottom": "pb"}
_SPACING_CLASS_PATTERNS: dict[str, re.Pattern[str]] = {
    "top": re.compile(r"^pt(?:\d+|-[0-5]|-auto)$"),
    "bottom": re.compile(r"^pb(?:\d+|-[0-5]|-auto)$"),
}
_ODOO_SPACING_CLASS_PATTERNS: dict[str, re.Pattern[str]] = {
    "top": re.compile(r"^pt(\d+)$"),
    "bottom": re.compile(r"^pb(\d+)$"),
}
_CSS_COLOR_RE = re.compile(
    r"^(?:#[0-9a-fA-F]{3,8}|(?:rgb|rgba|hsl|hsla)\([^)]+\)|transparent)$",
    re.IGNORECASE,
)
_CSS_GRADIENT_RE = re.compile(r"^(?:linear|radial|conic)-gradient\(.+\)$", re.IGNORECASE)
_CSS_POSITION_RE = re.compile(r"^[0-9.%a-zA-Z\s-]+$")
_TEXT_ALIGN_CLASSES = {
    "left": "text-start",
    "center": "text-center",
    "right": "text-end",
    "justify": "text-justify",
}
_TEXT_ALIGN_BY_CLASS: dict[str, str] = {
    "text-start": "left",
    "text-left": "left",
    "text-center": "center",
    "text-end": "right",
    "text-right": "right",
    "text-justify": "justify",
}
_TEXT_ALIGN_BY_CSS: dict[str, str] = {
    "left": "left",
    "start": "left",
    "center": "center",
    "right": "right",
    "end": "right",
    "justify": "justify",
}
_TEXT_STYLE_CLASSES = {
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
}
_TEXT_STYLE_BY_CLASS: dict[str, str] = {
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
}
_ALL_TEXT_STYLE_CLASSES = [
    "display-1", "display-2", "display-3", "display-4",
    "display-1-fs", "display-2-fs", "display-3-fs", "display-4-fs",
    "h1-fs", "h2-fs", "h3-fs", "h4-fs", "h5-fs", "h6-fs",
    "lead", "small",
]


def parse_view_arch(arch: str) -> etree._Element:
    if not isinstance(arch, str) or not arch.strip():
        raise WebsiteApiError("the selected website view has no architecture")
    try:
        return etree.fromstring(arch.encode("utf-8"), parser=etree.XMLParser(remove_comments=False))
    except etree.XMLSyntaxError as exc:
        raise WebsiteApiError("the selected website view architecture is not valid XML") from exc


def serialize_view(value: etree._Element) -> str:
    return html.tostring(value, encoding="unicode", method="html", with_tail=False)


def page_wrap(root: etree._Element) -> etree._Element:
    matches = root.xpath('.//*[@id="wrap"]')
    if root.get("id") == "wrap":
        matches.insert(0, root)
    if not matches:
        raise WebsiteApiError("the selected page has no editable #wrap structure")
    return matches[0]


def _classes(element: etree._Element) -> set[str]:
    return set(str(element.get("class") or "").split())


def _set_classes(target: etree._Element, tokens: list[str], enabled: bool) -> None:
    classes = set(str(target.get("class") or "").split())
    if enabled:
        classes.update(token for token in tokens if token)
    else:
        classes.difference_update(tokens)
    if classes:
        target.set("class", " ".join(sorted(classes)))
    else:
        target.attrib.pop("class", None)


def _hidden(element: etree._Element) -> bool:
    current: etree._Element | None = element
    while current is not None:
        cls = _classes(current)
        if current.get("hidden") is not None or "o_snippet_invisible" in cls:
            return True
        if "d-none" in cls and not any(_RESPONSIVE_SHOW_RE.match(token) for token in cls):
            return True
        current = current.getparent()
    return False


def _element_text(element: etree._Element) -> str:
    return "".join(element.itertext())


def _style_value(style: str | None, name: str) -> str | None:
    if not style:
        return None
    for declaration in style.split(";"):
        key, separator, value = declaration.partition(":")
        if separator and key.strip().casefold() == name:
            return value.strip() or None
    return None


def _set_style(target: etree._Element, property_name: str, value: str) -> None:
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


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() in {"1", "true", "yes", "on"}


def _background_image_url(element: etree._Element) -> str:
    value = _style_value(element.get("style"), "background-image") or ""
    match = re.search(
        r"url\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^)]*))\s*\)",
        value,
        re.IGNORECASE,
    )
    if not match:
        return ""
    return next((part.strip() for part in match.groups() if part is not None), "")


def _background_image_nodes(snippet: etree._Element) -> list[etree._Element]:
    return [
        node
        for node in snippet.iter()
        if isinstance(node.tag, str)
        and not _hidden(node)
        and (
            "oe_img_bg" in _classes(node)
            or _style_value(node.get("style"), "background-image") is not None
        )
    ]


def _validate_bg_image_url(value: Any) -> str:
    url = str(value).strip()
    if not url or re.search(r"[\x00-\x1f\x7f]", url):
        raise WebsiteApiError("background image URLs must be non-empty HTTP(S) or relative URLs")
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise WebsiteApiError("background image URL is malformed") from exc
    if parsed.scheme.casefold() in {"http", "https"}:
        if not parsed.netloc or parsed.username or parsed.password:
            raise WebsiteApiError("background image URL must be a valid HTTP(S) URL")
    elif parsed.scheme or url.startswith("//"):
        raise WebsiteApiError("background image URLs must use HTTP(S) or a relative URL")
    return url


def _apply_background_image(target: etree._Element, raw_value: Any) -> None:
    if raw_value is None or raw_value is False or str(raw_value).strip() == "":
        _set_classes(target, ["oe_img_bg", "o_bg_img_center", "o_bg_img_origin_border_box"], False)
        _set_style(target, "background-image", "")
        flt = next((c for c in target if isinstance(c.tag, str) and "o_we_bg_filter" in _classes(c)), None)
        if flt is not None:
            target.remove(flt)
        return
    url = _validate_bg_image_url(raw_value)
    css_url = url.replace("\\", "\\\\").replace('"', '\\"')
    _set_classes(target, ["oe_img_bg", "o_bg_img_center"], True)
    _set_style(target, "background-image", f'url("{css_url}")')


def _remove_editor_only_content(element: etree._Element) -> None:
    classes = _classes(element)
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
            _remove_editor_only_content(child)


def _column_elements(snippet: etree._Element) -> list[etree._Element]:
    cols: list[etree._Element] = []
    seen: set[int] = set()
    for row in snippet.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " row ")]'):
        for child in row:
            if (
                isinstance(child.tag, str)
                and id(child) not in seen
                and any(_COL_CLASS_RE.match(token) for token in _classes(child))
            ):
                seen.add(id(child))
                cols.append(child)
    return cols


def _repeatable_elements(snippet: etree._Element) -> list[tuple[etree._Element, str]]:
    """Discover repeatable siblings generically via data-name or multi-column .row children."""
    ordered_nodes = list(snippet.iter())
    order_map = {id(node): idx for idx, node in enumerate(ordered_nodes)}
    found: dict[int, tuple[etree._Element, str]] = {}

    named: dict[tuple[int, str], list[etree._Element]] = {}
    for element in snippet.xpath(".//*[@data-name]"):
        parent = element.getparent()
        if parent is None:
            continue
        key_pair = (id(parent), str(element.get("data-name")))
        named.setdefault(key_pair, []).append(element)
    for siblings in named.values():
        if len(siblings) < 2:
            continue
        for element in siblings:
            found[id(element)] = (element, str(element.get("data-name")))

    for row in snippet.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " row ")]'):
        cols = [
            child
            for child in row
            if isinstance(child.tag, str)
            and any(_COL_CLASS_RE.match(token) for token in _classes(child))
        ]
        if len(cols) < 2:
            continue
        for element in cols:
            if id(element) not in found:
                found[id(element)] = (element, str(element.get("data-name") or "Column"))

    items = list(found.values())
    items.sort(key=lambda pair: order_map.get(id(pair[0]), 0))
    return items


def _text_element_map(snippet: etree._Element) -> dict[str, etree._Element]:
    description = snippet_descriptions_from_element(snippet)
    text_nodes = [node for node in snippet.iter() if _is_text_node(node)]
    return {
        entry["id"]: text_nodes[entry["dom_index"]]
        for entry in description["text_fields"]
        if entry["dom_index"] < len(text_nodes)
    }


def _link_element_map(snippet: etree._Element) -> dict[str, etree._Element]:
    links = [a for a in snippet.xpath("descendant-or-self::a[@href]") if not _hidden(a)]
    return {f"link_{idx}": el for idx, el in enumerate(links)}


def _image_element_map(snippet: etree._Element) -> dict[str, etree._Element]:
    images = [img for img in snippet.xpath("descendant-or-self::img") if not _hidden(img)]
    return {f"image_{idx}": el for idx, el in enumerate(images)}


def _background_image_map(snippet: etree._Element) -> dict[str, etree._Element]:
    return {f"background_image_{idx}": el for idx, el in enumerate(_background_image_nodes(snippet))}


def _repeatable_item_map(snippet: etree._Element) -> dict[str, etree._Element]:
    return {f"item_{idx}": el for idx, (el, _) in enumerate(_repeatable_elements(snippet))}


def find_repeatable_item(snippet: etree._Element, item_id: str) -> etree._Element:
    if item_id.startswith("col_"):
        col_map = {f"col_{idx}": el for idx, el in enumerate(_column_elements(snippet))}
        if item_id in col_map:
            return col_map[item_id]
        raise WebsiteApiError(f"unknown column item {item_id!r}")
    for prefix, label, resolver in (
        ("image_", "image", _image_element_map),
        ("link_", "link", _link_element_map),
        ("text_", "text", _text_element_map),
    ):
        if item_id.startswith(prefix):
            mapping = resolver(snippet)
            if item_id in mapping:
                return mapping[item_id]
            raise WebsiteApiError(f"unknown {label} item {item_id!r}")
    mapping = _repeatable_item_map(snippet)
    if item_id not in mapping:
        raise WebsiteApiError(f"unknown repeatable item {item_id!r}")
    return mapping[item_id]


def _is_text_node(node: etree._Element) -> bool:
    if not isinstance(node.tag, str) or _hidden(node):
        return False
    tag = node.tag.casefold()
    if tag in _TEXT_TAGS:
        return True
    if tag == "span":
        parent = node.getparent()
        parent_tag = parent.tag.casefold() if parent is not None and isinstance(parent.tag, str) else ""
        if parent_tag in _TEXT_TAGS:
            return False
        cls = _classes(node)
        if "fa" in cls or "oi" in cls or "visually-hidden" in cls or any(
            t.startswith(("fa-", "oi-", "carousel-")) for t in cls
        ):
            return False
        return bool(serialize_inner_html(node).strip())
    return False


def _extract_snippet_spacing(element: etree._Element) -> dict[str, int]:
    spacing: dict[str, int] = {}
    for token in str(element.get("class") or "").split():
        for edge, pattern in _ODOO_SPACING_CLASS_PATTERNS.items():
            if match := pattern.match(token):
                spacing[edge] = int(match.group(1))
    return spacing


def _extract_device_visibility(element: etree._Element) -> str:
    classes = _classes(element)
    if "o_snippet_mobile_invisible" in classes or {"d-none", "d-lg-block"} <= classes:
        return "desktop"
    if "o_snippet_desktop_invisible" in classes or ("d-lg-none" in classes and "d-none" not in classes):
        return "mobile"
    return "all"


def _extract_text_align(element: etree._Element) -> str | None:
    align: str | None = None
    for token in str(element.get("class") or "").split():
        if token in _TEXT_ALIGN_BY_CLASS:
            align = _TEXT_ALIGN_BY_CLASS[token]
    if align is not None:
        return align
    inline = re.sub(
        r"\s*!important\s*$",
        "",
        _style_value(element.get("style"), "text-align") or "",
        flags=re.IGNORECASE,
    ).strip().casefold()
    return _TEXT_ALIGN_BY_CSS.get(inline)


def _extract_text_style(element: etree._Element) -> str | None:
    style: str | None = None
    for token in str(element.get("class") or "").split():
        if token in _TEXT_STYLE_BY_CLASS:
            style = _TEXT_STYLE_BY_CLASS[token]
    return style


def _enclosing_owner_id(
    element: etree._Element,
    owner_map: dict[int, str],
    stop_at: etree._Element,
) -> str | None:
    current: etree._Element | None = element
    while current is not None:
        owner_id = owner_map.get(id(current))
        if owner_id is not None:
            return owner_id
        if current is stop_at:
            break
        current = current.getparent()
    return None


def snippet_descriptions(root: etree._Element, *, region: str = "page") -> list[dict[str, Any]]:
    wrap = page_wrap(root)
    occurrences: dict[str, int] = {}
    result: list[dict[str, Any]] = []
    snippets = wrap.xpath(".//*[@data-snippet]")
    for page_index, snippet in enumerate(snippets):
        key = str(snippet.get("data-snippet"))
        occurrence = occurrences.get(key, 0)
        occurrences[key] = occurrence + 1
        repeatable_pairs = _repeatable_elements(snippet)
        col_elements = _column_elements(snippet)
        item_id_by_node = {
            id(el): f"item_{index}" for index, (el, _) in enumerate(repeatable_pairs)
        }
        col_id_by_node = {
            id(col): f"col_{index}" for index, col in enumerate(col_elements)
        }

        text_fields: list[dict[str, Any]] = []
        text_nodes = [node for node in snippet.iter() if _is_text_node(node)]
        for field_index, element in enumerate(text_nodes):
            value = serialize_inner_html(element)
            if not value.strip():
                continue
            entry: dict[str, Any] = {
                "id": f"text_{len(text_fields)}",
                "dom_index": field_index,
                "tag": element.tag.casefold(),
                "value": value,
            }
            align = _extract_text_align(element)
            if align is not None:
                entry["align"] = align
            style = _extract_text_style(element)
            if style is not None:
                entry["style"] = style
            item_id = _enclosing_owner_id(element, item_id_by_node, snippet)
            if item_id is not None:
                entry["item_id"] = item_id
            col_id = _enclosing_owner_id(element, col_id_by_node, snippet)
            if col_id is not None:
                entry["col_id"] = col_id
            text_fields.append(entry)

        links = []
        for dom_index, link in enumerate(snippet.xpath("descendant-or-self::a[@href]")):
            if _hidden(link):
                continue
            link_entry: dict[str, Any] = {
                "id": f"link_{len(links)}",
                "dom_index": dom_index,
                "label": _element_text(link).strip() or link.get("aria-label") or "",
                "value": link.get("href") or "",
                "classes": link.get("class") or "",
                "item_id": _enclosing_owner_id(link, item_id_by_node, snippet),
            }
            col_id = _enclosing_owner_id(link, col_id_by_node, snippet)
            if col_id is not None:
                link_entry["col_id"] = col_id
            links.append(link_entry)

        images = []
        for dom_index, image in enumerate(snippet.xpath("descendant-or-self::img")):
            if _hidden(image):
                continue
            image_entry: dict[str, Any] = {
                "id": f"image_{len(images)}",
                "dom_index": dom_index,
                "value": image.get("src") or "",
                "alt": image.get("alt") or "",
                "item_id": _enclosing_owner_id(image, item_id_by_node, snippet),
            }
            col_id = _enclosing_owner_id(image, col_id_by_node, snippet)
            if col_id is not None:
                image_entry["col_id"] = col_id
            images.append(image_entry)

        background_images = []
        for dom_index, element in enumerate(_background_image_nodes(snippet)):
            background_images.append(
                {
                    "id": f"background_image_{dom_index}",
                    "dom_index": dom_index,
                    "value": _background_image_url(element),
                }
            )

        repeatable: list[dict[str, Any]] = []
        for index, (el, name) in enumerate(repeatable_pairs):
            rep_entry: dict[str, Any] = {
                "id": f"item_{index}",
                "name": name,
                "dom_index": index,
                "spacing": _extract_snippet_spacing(el),
            }
            rep_vis = _extract_device_visibility(el)
            if rep_vis != "all":
                rep_entry["device_visibility"] = rep_vis
            repeatable.append(rep_entry)

        columns: list[dict[str, Any]] = []
        for index, col in enumerate(col_elements):
            col_entry: dict[str, Any] = {
                "id": f"col_{index}",
                "classes": col.get("class") or "",
                "spacing": _extract_snippet_spacing(col),
            }
            col_vis = _extract_device_visibility(col)
            if col_vis != "all":
                col_entry["device_visibility"] = col_vis
            columns.append(col_entry)

        result.append(
            {
                "key": key,
                "name": snippet.get("data-name") or key,
                "occurrence": occurrence,
                "page_index": page_index,
                "region": region,
                "top_level": snippet.getparent() is wrap,
                "spacing": _extract_snippet_spacing(snippet),
                "device_visibility": _extract_device_visibility(snippet),
                "text_fields": text_fields,
                "links": links,
                "images": images,
                "background_images": background_images,
                "repeatable_items": repeatable,
                "columns": columns,
            }
        )
    return result


def snippet_descriptions_from_element(snippet: etree._Element) -> dict[str, Any]:
    wrapper = etree.Element("root")
    wrap = etree.SubElement(wrapper, "div", id="wrap")
    copy_snippet = copy.deepcopy(snippet)
    if copy_snippet.get("data-snippet") is None:
        copy_snippet.set("data-snippet", "__region__")
    wrap.append(copy_snippet)
    descriptions = snippet_descriptions(wrapper)
    if not descriptions:
        raise WebsiteApiError("the selected snippet could not be inspected")
    return descriptions[0]


def find_snippet(root: etree._Element, snippet: str, occurrence: int) -> etree._Element:
    if occurrence < 0:
        raise WebsiteApiError("snippet occurrence must not be negative")
    wrap = page_wrap(root)
    matches = wrap.xpath('.//*[@data-snippet=$snippet]', snippet=snippet)
    if occurrence >= len(matches):
        raise WebsiteApiError(
            f"snippet {snippet!r} occurrence {occurrence} was not found on the page"
        )
    return matches[occurrence]


def _split_selector_branches(selector: str) -> list[str]:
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


def _selector_branch_matches(target: etree._Element, branch: str) -> bool:
    tree = target.getroottree()
    try:
        return target in CSSSelector(branch)(tree)
    except Exception:
        # Handle simple CSS4 :has(> .cls) / :has(> tag) used in Odoo 18 snippet_options
        has_match = re.fullmatch(r"([a-zA-Z0-9_.*#-]*):has\(\s*>\s*([a-zA-Z0-9_.*#-]+)\s*\)", branch)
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


def _selector_matches(root: etree._Element, target: etree._Element, selector: str) -> bool:
    if not selector:
        return True
    for branch in _split_selector_branches(selector):
        if _selector_branch_matches(target, branch):
            return True
    return False
