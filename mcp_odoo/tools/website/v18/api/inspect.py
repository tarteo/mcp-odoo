"""Snippet discovery, semantic ID mapping, and inspection for Odoo 18 views."""

from __future__ import annotations

import copy
import re
from typing import Any

from lxml import etree

from mcp_odoo.website_html import ALLOWED_TEXT_CLASSES, filter_classes, serialize_inner_html

from .media import background_image_nodes, background_image_url
from .xml import (
    ALL_TEXT_STYLE_CLASSES,
    COL_CLASS_RE,
    ODOO_SPACING_CLASS_PATTERNS,
    TEXT_ALIGN_BY_CLASS,
    TEXT_ALIGN_BY_CSS,
    TEXT_STYLE_BY_CLASS,
    TEXT_TAGS,
    WebsiteError,
    element_classes,
    element_text,
    is_hidden,
    page_wrap,
    style_value,
)

TEXT_UTILITY_CLASSES = ALLOWED_TEXT_CLASSES - frozenset(ALL_TEXT_STYLE_CLASSES)


def column_elements(snippet: etree._Element) -> list[etree._Element]:
    cols: list[etree._Element] = []
    seen: set[int] = set()
    for row in snippet.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " row ")]'):
        for child in row:
            if (
                isinstance(child.tag, str)
                and id(child) not in seen
                and any(COL_CLASS_RE.match(token) for token in element_classes(child))
            ):
                seen.add(id(child))
                cols.append(child)
    return cols


def repeatable_elements(snippet: etree._Element) -> list[tuple[etree._Element, str]]:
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
            and any(COL_CLASS_RE.match(token) for token in element_classes(child))
        ]
        if len(cols) < 2:
            continue
        for element in cols:
            if id(element) not in found:
                found[id(element)] = (element, str(element.get("data-name") or "Column"))

    items = list(found.values())
    items.sort(key=lambda pair: order_map.get(id(pair[0]), 0))
    return items


INLINE_TEXT_TAGS = frozenset(
    {
        "span",
        "b",
        "strong",
        "i",
        "em",
        "u",
        "s",
        "del",
        "code",
        "small",
        "font",
        "mark",
        "sub",
        "sup",
        "ins",
        "abbr",
        "cite",
        "q",
        "time",
        "label",
    }
)
STANDALONE_INLINE_TEXT_TAGS = INLINE_TEXT_TAGS - {"i"}
FA_MODIFIER_CLASSES = frozenset(
    {
        "fa-fw",
        "fa-lg",
        "fa-1x",
        "fa-2x",
        "fa-3x",
        "fa-4x",
        "fa-5x",
        "fa-spin",
        "fa-pulse",
        "fa-border",
        "fa-pull-left",
        "fa-pull-right",
        "fa-ul",
        "fa-li",
        "fa-stack",
        "fa-stack-1x",
        "fa-stack-2x",
        "fa-inverse",
        "fa-rotate-90",
        "fa-rotate-180",
        "fa-rotate-270",
        "fa-flip-horizontal",
        "fa-flip-vertical",
    }
)


def is_standalone_icon(node: etree._Element, snippet: etree._Element) -> bool:
    if not isinstance(node.tag, str) or is_hidden(node):
        return False
    if node.tag.casefold() not in {"i", "span"}:
        return False
    cls = element_classes(node)
    if "fa" not in cls and "oi" not in cls:
        return False
    cur = node.getparent()
    while cur is not None:
        if isinstance(cur.tag, str) and cur.tag.casefold() in (TEXT_TAGS - {"blockquote"}):
            return False
        if cur is snippet:
            break
        cur = cur.getparent()
    return True


def icon_glyph_class(element: etree._Element) -> str:
    tokens = str(element.get("class") or "").split()
    for token in tokens:
        if token.startswith("fa-") and token not in FA_MODIFIER_CLASSES:
            return token
        if token.startswith("oi-"):
            return token
    return ""


def icon_element_map(snippet: etree._Element) -> dict[str, etree._Element]:
    icons = [node for node in snippet.iter() if is_standalone_icon(node, snippet)]
    return {f"icon_{idx}": el for idx, el in enumerate(icons)}


def _has_direct_text(element: etree._Element) -> bool:
    if (element.text or "").strip():
        return True
    return any((child.tail or "").strip() for child in element)


def _is_span_layout_wrapper(element: etree._Element) -> bool:
    """True when an element arranges child <span>/<br>/<img> elements without direct prose."""
    if _has_direct_text(element):
        return False
    has_span_child = False
    for child in element:
        if not isinstance(child.tag, str):
            continue
        child_tag = child.tag.casefold()
        if child_tag == "span":
            has_span_child = True
        elif child_tag not in {"br", "img"}:
            return False
    return has_span_child


def is_text_node(node: etree._Element) -> bool:
    if not isinstance(node.tag, str) or is_hidden(node):
        return False
    tag = node.tag.casefold()
    if tag in TEXT_TAGS:
        return True
    if tag in STANDALONE_INLINE_TEXT_TAGS:
        cls = element_classes(node)
        if (
            "fa" in cls
            or "oi" in cls
            or "visually-hidden" in cls
            or any(t.startswith(("fa-", "oi-", "carousel-")) for t in cls)
        ):
            return False
        if not element_text(node).strip() or _is_span_layout_wrapper(node):
            return False
        anc = node.getparent()
        while anc is not None and isinstance(anc.tag, str):
            anc_tag = anc.tag.casefold()
            if anc_tag in TEXT_TAGS:
                return _is_span_layout_wrapper(anc)
            if anc_tag in {"span", "label"}:
                if not _is_span_layout_wrapper(anc):
                    return False
            elif anc_tag in INLINE_TEXT_TAGS:
                return False
            else:
                return not _has_direct_text(anc)
            anc = anc.getparent()
        return True
    return False


def text_element_map(snippet: etree._Element) -> dict[str, etree._Element]:
    description = snippet_descriptions_from_element(snippet)
    text_nodes = [node for node in snippet.iter() if is_text_node(node)]
    return {
        entry["id"]: text_nodes[entry["dom_index"]]
        for entry in description["text_fields"]
        if entry["dom_index"] < len(text_nodes)
    }


def link_element_map(snippet: etree._Element) -> dict[str, etree._Element]:
    links = [a for a in snippet.xpath("descendant-or-self::a[@href]") if not is_hidden(a)]
    return {f"link_{idx}": el for idx, el in enumerate(links)}


def image_element_map(snippet: etree._Element) -> dict[str, etree._Element]:
    images = [img for img in snippet.xpath("descendant-or-self::img") if not is_hidden(img)]
    return {f"image_{idx}": el for idx, el in enumerate(images)}


def background_image_map(snippet: etree._Element) -> dict[str, etree._Element]:
    return {f"background_image_{idx}": el for idx, el in enumerate(background_image_nodes(snippet))}


def repeatable_item_map(snippet: etree._Element) -> dict[str, etree._Element]:
    return {f"item_{idx}": el for idx, (el, _) in enumerate(repeatable_elements(snippet))}


def find_repeatable_item(snippet: etree._Element, item_id: str) -> etree._Element:
    if item_id.startswith("col_"):
        col_map = {f"col_{idx}": el for idx, el in enumerate(column_elements(snippet))}
        if item_id in col_map:
            return col_map[item_id]
        raise WebsiteError(f"unknown column item {item_id!r}")
    for prefix, label, resolver in (
        ("image_", "image", image_element_map),
        ("link_", "link", link_element_map),
        ("text_", "text", text_element_map),
    ):
        if item_id.startswith(prefix):
            mapping = resolver(snippet)
            if item_id in mapping:
                return mapping[item_id]
            raise WebsiteError(f"unknown {label} item {item_id!r}")
    mapping = repeatable_item_map(snippet)
    if item_id not in mapping:
        raise WebsiteError(f"unknown repeatable item {item_id!r}")
    return mapping[item_id]


def extract_snippet_spacing(element: etree._Element) -> dict[str, int]:
    spacing: dict[str, int] = {}
    for token in str(element.get("class") or "").split():
        for edge, pattern in ODOO_SPACING_CLASS_PATTERNS.items():
            if match := pattern.match(token):
                spacing[edge] = int(match.group(1))
    return spacing


def extract_device_visibility(element: etree._Element) -> str:
    classes = element_classes(element)
    if "o_snippet_mobile_invisible" in classes or {"d-none", "d-lg-block"} <= classes:
        return "desktop"
    if "o_snippet_desktop_invisible" in classes or (
        "d-lg-none" in classes and "d-none" not in classes
    ):
        return "mobile"
    return "all"


def extract_text_align(element: etree._Element) -> str | None:
    align: str | None = None
    for token in str(element.get("class") or "").split():
        if token in TEXT_ALIGN_BY_CLASS:
            align = TEXT_ALIGN_BY_CLASS[token]
    if align is not None:
        return align
    inline = re.sub(
        r"\s*!important\s*$",
        "",
        style_value(element.get("style"), "text-align") or "",
        flags=re.IGNORECASE,
    ).strip().casefold()
    return TEXT_ALIGN_BY_CSS.get(inline)


def extract_text_style(element: etree._Element) -> str | None:
    style: str | None = None
    for token in str(element.get("class") or "").split():
        if token in TEXT_STYLE_BY_CLASS:
            style = TEXT_STYLE_BY_CLASS[token]
    return style


def extract_text_classes(element: etree._Element) -> str | None:
    classes = filter_classes(element.get("class"), TEXT_UTILITY_CLASSES)
    return " ".join(classes) if classes else None


def enclosing_owner_id(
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
        repeatable_pairs = repeatable_elements(snippet)
        col_elements = column_elements(snippet)
        item_id_by_node = {
            id(el): f"item_{index}" for index, (el, _) in enumerate(repeatable_pairs)
        }
        col_id_by_node = {
            id(col): f"col_{index}" for index, col in enumerate(col_elements)
        }

        text_fields: list[dict[str, Any]] = []
        text_nodes = [node for node in snippet.iter() if is_text_node(node)]
        text_node_ids = {id(node) for node in text_nodes}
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
            if any(
                (id(desc) in text_node_ids or (isinstance(desc.tag, str) and desc.tag.casefold() == "img"))
                for desc in element.iterdescendants()
            ):
                entry["composite"] = True
            align = extract_text_align(element)
            if align is not None:
                entry["align"] = align
            style = extract_text_style(element)
            if style is not None:
                entry["style"] = style
            classes = extract_text_classes(element)
            if classes is not None:
                entry["classes"] = classes
            item_id = enclosing_owner_id(element, item_id_by_node, snippet)
            if item_id is not None:
                entry["item_id"] = item_id
            col_id = enclosing_owner_id(element, col_id_by_node, snippet)
            if col_id is not None:
                entry["col_id"] = col_id
            text_fields.append(entry)

        links = []
        for dom_index, link in enumerate(snippet.xpath("descendant-or-self::a[@href]")):
            if is_hidden(link):
                continue
            link_entry: dict[str, Any] = {
                "id": f"link_{len(links)}",
                "dom_index": dom_index,
                "label": element_text(link).strip() or link.get("aria-label") or "",
                "value": link.get("href") or "",
                "classes": link.get("class") or "",
                "item_id": enclosing_owner_id(link, item_id_by_node, snippet),
            }
            col_id = enclosing_owner_id(link, col_id_by_node, snippet)
            if col_id is not None:
                link_entry["col_id"] = col_id
            links.append(link_entry)

        images = []
        for dom_index, image in enumerate(snippet.xpath("descendant-or-self::img")):
            if is_hidden(image):
                continue
            image_entry: dict[str, Any] = {
                "id": f"image_{len(images)}",
                "dom_index": dom_index,
                "value": image.get("src") or "",
                "alt": image.get("alt") or "",
                "item_id": enclosing_owner_id(image, item_id_by_node, snippet),
            }
            col_id = enclosing_owner_id(image, col_id_by_node, snippet)
            if col_id is not None:
                image_entry["col_id"] = col_id
            images.append(image_entry)

        background_images = []
        for dom_index, element in enumerate(background_image_nodes(snippet)):
            background_images.append(
                {
                    "id": f"background_image_{dom_index}",
                    "dom_index": dom_index,
                    "value": background_image_url(element),
                }
            )

        icons = []
        for dom_index, icon_el in enumerate(
            [node for node in snippet.iter() if is_standalone_icon(node, snippet)]
        ):
            icon_entry: dict[str, Any] = {
                "id": f"icon_{len(icons)}",
                "dom_index": dom_index,
                "tag": icon_el.tag.casefold(),
                "value": icon_glyph_class(icon_el),
                "classes": icon_el.get("class") or "",
            }
            item_id = enclosing_owner_id(icon_el, item_id_by_node, snippet)
            if item_id is not None:
                icon_entry["item_id"] = item_id
            col_id = enclosing_owner_id(icon_el, col_id_by_node, snippet)
            if col_id is not None:
                icon_entry["col_id"] = col_id
            icons.append(icon_entry)

        repeatable: list[dict[str, Any]] = []
        for index, (el, name) in enumerate(repeatable_pairs):
            rep_entry: dict[str, Any] = {
                "id": f"item_{index}",
                "name": name,
                "dom_index": index,
                "spacing": extract_snippet_spacing(el),
            }
            rep_vis = extract_device_visibility(el)
            if rep_vis != "all":
                rep_entry["device_visibility"] = rep_vis
            repeatable.append(rep_entry)

        columns: list[dict[str, Any]] = []
        for index, col in enumerate(col_elements):
            col_entry: dict[str, Any] = {
                "id": f"col_{index}",
                "classes": col.get("class") or "",
                "spacing": extract_snippet_spacing(col),
            }
            col_vis = extract_device_visibility(col)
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
                "spacing": extract_snippet_spacing(snippet),
                "device_visibility": extract_device_visibility(snippet),
                "text_fields": text_fields,
                "links": links,
                "images": images,
                "background_images": background_images,
                "icons": icons,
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
        raise WebsiteError("the selected snippet could not be inspected")
    return descriptions[0]


def find_snippet(root: etree._Element, snippet: str, occurrence: int) -> etree._Element:
    if occurrence < 0:
        raise WebsiteError("snippet occurrence must not be negative")
    wrap = page_wrap(root)
    matches = wrap.xpath('.//*[@data-snippet=$snippet]', snippet=snippet)
    if occurrence >= len(matches):
        raise WebsiteError(
            f"snippet {snippet!r} occurrence {occurrence} was not found on the page"
        )
    return matches[occurrence]
