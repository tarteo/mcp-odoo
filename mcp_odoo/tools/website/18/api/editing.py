"""Snippet insertion, content editing, visibility, spacing, and typography mutators."""

from __future__ import annotations

import copy
import re
from typing import Any
from urllib.parse import urlsplit

from lxml import etree

from mcp_odoo.website_html import _ALLOWED_LINK_CLASSES, _filter_classes, parse_inline_html

from .dom import (
    WebsiteApiError,
    _ALLOWED_SPACING_VALUES,
    _ALL_TEXT_STYLE_CLASSES,
    _SPACING_CLASS_PATTERNS,
    _SPACING_EDGE_PREFIXES,
    _TEXT_ALIGN_CLASSES,
    _TEXT_STYLE_CLASSES,
    _apply_background_image,
    _background_image_map,
    _classes,
    _image_element_map,
    _link_element_map,
    _repeatable_item_map,
    _selector_matches,
    _set_classes,
    _set_style,
    _style_value,
    _text_element_map,
    _validate_bg_image_url,
    find_repeatable_item,
    find_snippet,
    page_wrap,
)


def _insert_child_at(container: etree._Element, source: etree._Element, position: int | None) -> None:
    if position is None:
        container.append(source)
        return
    el_children = [c for c in container if isinstance(c.tag, str)]
    if position < 0 or position > len(el_children):
        raise WebsiteApiError(f"position must be between 0 and {len(el_children)}")
    if position == len(el_children):
        container.append(source)
    else:
        container.insert(container.index(el_children[position]), source)


def set_device_visibility(element: etree._Element, visibility: str) -> str:
    """Set Odoo's editor device visibility classes on a snippet or region."""
    if visibility not in {"all", "desktop", "mobile"}:
        raise WebsiteApiError("device_visibility must be 'all', 'desktop', or 'mobile'")
    classes = _classes(element)
    mobile_marker = "o_snippet_mobile_invisible" in classes
    desktop_marker = "o_snippet_desktop_invisible" in classes
    if mobile_marker:
        classes.difference_update({"d-none", "d-lg-block"})
    if desktop_marker:
        classes.discard("d-lg-none")
    classes.difference_update(
        {
            "o_snippet_mobile_invisible",
            "o_snippet_desktop_invisible",
            "o_snippet_override_invisible",
        }
    )
    if visibility == "desktop":
        classes.update({"d-none", "d-lg-block", "o_snippet_mobile_invisible"})
    elif visibility == "mobile":
        classes.update({"d-lg-none", "o_snippet_desktop_invisible"})
    if classes:
        element.set("class", " ".join(sorted(classes)))
    else:
        element.attrib.pop("class", None)
    return visibility


def set_snippet_spacing(element: etree._Element, spacing: dict[str, int]) -> dict[str, int]:
    """Set vertical padding on a selected snippet using Odoo's pt*/pb* utility classes."""
    if not spacing:
        raise WebsiteApiError("spacing must not be empty")
    invalid_edges = set(spacing) - set(_SPACING_EDGE_PREFIXES)
    if invalid_edges:
        raise WebsiteApiError(f"unknown spacing edge(s): {sorted(invalid_edges)}")
    for edge, value in spacing.items():
        if isinstance(value, bool) or not isinstance(value, int) or value not in _ALLOWED_SPACING_VALUES:
            raise WebsiteApiError(
                "spacing values must be Odoo pt/pb grid integers (0, 4, or multiples of 8 from 8 to 256)"
            )
    for edge, value in spacing.items():
        pattern = _SPACING_CLASS_PATTERNS[edge]
        prefix = _SPACING_EDGE_PREFIXES[edge]
        old_classes = [tok for tok in _classes(element) if pattern.match(tok)]
        _set_classes(element, old_classes, False)
        _set_style(element, f"padding-{edge}", "")
        _set_classes(element, [f"{prefix}{value}"], True)
    return dict(spacing)


def _is_legal_inside_target(
    source: etree._Element,
    target: etree._Element,
    catalog: etree._Element | None,
) -> bool:
    if target.get("data-oe-type") == "html":
        return True
    if catalog is None:
        return "nav" == str(target.tag).casefold() or "oe_structure" in _classes(target)
    if any(
        _selector_matches(catalog, source, str(option.get("data-selector") or ""))
        and _selector_matches(catalog, target, str(option.get("data-drop-in") or ""))
        for option in catalog.xpath('.//*[@id="snippet_options"]//*[@data-drop-in]')
    ):
        return True
    # Odoo content snippets (s_image, s_button, s_card, s_website_form, etc.) declare
    # data-drop-near="p, h1, h2, h3, ..." allowing insertion inside containers with such children.
    children = [c for c in target if isinstance(c.tag, str)]
    for option in catalog.xpath('.//*[@id="snippet_options"]//*[@data-drop-near]'):
        if not _selector_matches(catalog, source, str(option.get("data-selector") or "")):
            continue
        drop_near = str(option.get("data-drop-near") or "")
        if any(_selector_matches(catalog, child, drop_near) for child in children):
            return True
    return False


def insert_snippet_element(
    root: etree._Element,
    source: etree._Element,
    placement: str,
    target_snippet: str | None,
    target_occurrence: int,
    position: int | None,
    catalog: etree._Element | None = None,
    target_item: str | None = None,
) -> tuple[etree._Element, int]:
    wrap = page_wrap(root)
    snippet = str(source.get("data-snippet") or "")
    if placement == "append":
        children = [child for child in wrap if isinstance(child.tag, str)]
        index = len(children) if position is None else position
        if position is not None and (position < 0 or position > len(children)):
            raise WebsiteApiError(f"position must be between 0 and {len(children)}")
        wrap.insert(index, source)
    else:
        if not target_snippet:
            raise WebsiteApiError("target_snippet is required for this placement")
        target = find_snippet(root, target_snippet, target_occurrence)
        if target_item:
            target = find_repeatable_item(target, target_item)
        parent = target.getparent()
        if parent is None:
            raise WebsiteApiError("the selected target snippet has no parent")
        if placement == "before":
            parent.insert(parent.index(target), source)
        elif placement == "after":
            parent.insert(parent.index(target) + 1, source)
        elif placement == "inside":
            if not _is_legal_inside_target(source, target, catalog):
                raise WebsiteApiError(
                    f"Odoo does not expose a legal inside insertion zone for {target_snippet!r}"
                )
            _insert_child_at(target, source, position)
        else:
            raise WebsiteApiError(f"unknown placement {placement!r}")
    matches = wrap.xpath('.//*[@data-snippet=$snippet]', snippet=snippet)
    return source, matches.index(source)


def _replace_contents(element: etree._Element, fragment: etree._Element) -> None:
    for child in list(element):
        element.remove(child)
    element.text = fragment.text
    for child in list(fragment):
        fragment.remove(child)
        element.append(child)


def _safe_web_url(value: Any) -> str:
    url = str(value).strip()
    if not url or re.search(r"[\x00-\x1f\x7f]", url):
        raise WebsiteApiError("URLs must be non-empty and must not contain control characters")
    try:
        scheme = urlsplit(url).scheme.casefold()
    except ValueError as exc:
        raise WebsiteApiError("URL is malformed") from exc
    if scheme in {"javascript", "data", "file", "vbscript"}:
        raise WebsiteApiError("URLs must not use executable or local-resource schemes")
    return url


def _safe_inline_html_url(value: str) -> str:
    url = _safe_web_url(value)
    scheme = urlsplit(url).scheme.casefold()
    if scheme and scheme not in {"http", "https", "mailto", "tel"}:
        raise WebsiteApiError("Inline HTML links must use HTTP(S), mailto, tel, or a relative URL")
    return url


def edit_snippet_elements(
    snippet: etree._Element,
    texts: dict[str, str] | None,
    links: dict[str, str] | None,
    images: dict[str, str] | None,
    duplicate_items: list[str] | None,
    remove_items: list[str] | None,
    background_images: dict[str, str] | None = None,
) -> dict[str, Any]:
    text_elements = _text_element_map(snippet)
    current_links = _link_element_map(snippet)
    current_images = _image_element_map(snippet)
    current_background_images = _background_image_map(snippet)
    item_map = _repeatable_item_map(snippet)

    unknown_text = set(texts or {}) - set(text_elements)
    if unknown_text:
        raise WebsiteApiError(f"unknown text field(s): {sorted(unknown_text)}")
    unknown_links = set(links or {}) - set(current_links)
    if unknown_links:
        raise WebsiteApiError(f"unknown link field(s): {sorted(unknown_links)}")
    unknown_images = set(images or {}) - set(current_images)
    if unknown_images:
        raise WebsiteApiError(f"unknown image field(s): {sorted(unknown_images)}")
    if (
        background_images
        and not current_background_images
        and "background_image_0" in background_images
        and str(snippet.tag).casefold() not in {"img", "a", "span", "i", "br", "hr"}
    ):
        current_background_images["background_image_0"] = snippet
    unknown_backgrounds = set(background_images or {}) - set(current_background_images)
    if unknown_backgrounds:
        raise WebsiteApiError(
            f"unknown background image field(s): {sorted(unknown_backgrounds)}"
        )
    removable_map: dict[str, etree._Element] = {
        **item_map,
        **text_elements,
        **current_links,
        **current_images,
    }
    unknown_dup = set(duplicate_items or []) - set(item_map)
    if unknown_dup:
        raise WebsiteApiError(f"unknown repeatable item(s): {sorted(unknown_dup)}")
    unknown_rem = set(remove_items or []) - set(removable_map)
    if unknown_rem:
        raise WebsiteApiError(f"unknown repeatable item(s): {sorted(unknown_rem)}")

    for field_id, value in (texts or {}).items():
        fragment = parse_inline_html(value, _safe_inline_html_url)
        _replace_contents(text_elements[field_id], fragment)

    for field_id, value in (links or {}).items():
        current_links[field_id].set("href", _safe_web_url(value))

    for field_id, value in (images or {}).items():
        url = str(value).strip()
        if not url or re.match(r"(?i)^(javascript|data|file):", url):
            raise WebsiteApiError("image URLs must be non-empty HTTP(S) or relative Odoo URLs")
        current_images[field_id].set("src", url)

    for field_id, value in (background_images or {}).items():
        if value == "":
            _apply_background_image(current_background_images[field_id], "")
            continue
        url = _validate_bg_image_url(value)
        css_url = url.replace("\\", "\\\\").replace('"', '\\"')
        target_bg = current_background_images[field_id]
        if "oe_img_bg" not in _classes(target_bg) and _style_value(target_bg.get("style"), "background-image") is None:
            _set_classes(target_bg, ["oe_img_bg", "o_bg_img_center"], True)
        _set_style(
            target_bg,
            "background-image",
            f'url("{css_url}")',
        )

    for item_id in reversed(remove_items or []):
        element = removable_map[item_id]
        parent = element.getparent()
        if parent is not None and element is not snippet:
            parent.remove(element)
    for item_id in sorted(
        duplicate_items or [], key=lambda value: item_map[value].getparent().index(item_map[value]), reverse=True
    ):
        element = item_map[item_id]
        parent = element.getparent()
        if parent is not None:
            parent.insert(parent.index(element) + 1, copy.deepcopy(element))

    return {
        "texts": sorted((texts or {}).keys()),
        "options": {},
        "background_images": sorted((background_images or {}).keys()),
    }


def set_text_alignment(
    snippet: etree._Element,
    text_align: dict[str, str],
) -> dict[str, str]:
    """Set Bootstrap text alignment classes on semantic text fields of a snippet."""
    if not text_align:
        raise WebsiteApiError("text_align must not be empty")
    text_elements = _text_element_map(snippet)
    unknown = set(text_align) - set(text_elements)
    if unknown:
        raise WebsiteApiError(f"unknown text field(s) for text_align: {sorted(unknown)}")
    all_align = list(_TEXT_ALIGN_CLASSES.values()) + ["text-left", "text-right"]
    applied: dict[str, str] = {}
    for field_id, align in text_align.items():
        if align not in _TEXT_ALIGN_CLASSES:
            raise WebsiteApiError(
                f"invalid alignment {align!r}; choose one of {sorted(_TEXT_ALIGN_CLASSES)}"
            )
        el = text_elements[field_id]
        _set_classes(el, all_align, False)
        _set_classes(el, [_TEXT_ALIGN_CLASSES[align]], True)
        _set_style(el, "text-align", "")
        applied[field_id] = align
    return applied


def set_text_styles(
    snippet: etree._Element,
    text_styles: dict[str, str],
) -> dict[str, str]:
    """Set Odoo/Bootstrap typography utility classes on semantic text fields."""
    if not text_styles:
        raise WebsiteApiError("text_styles must not be empty")
    text_elements = _text_element_map(snippet)
    unknown = set(text_styles) - set(text_elements)
    if unknown:
        raise WebsiteApiError(f"unknown text field(s) for text_styles: {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, style_name in text_styles.items():
        if style_name not in _TEXT_STYLE_CLASSES:
            raise WebsiteApiError(
                f"invalid text style {style_name!r}; choose one of {sorted(_TEXT_STYLE_CLASSES)}"
            )
        el = text_elements[field_id]
        _set_classes(el, _ALL_TEXT_STYLE_CLASSES, False)
        _set_classes(el, _TEXT_STYLE_CLASSES[style_name], True)
        applied[field_id] = style_name
    return applied


_ALLOWED_BLOCK_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"})
_STRUCTURAL_LINK_CLASSES = frozenset({"oe_unremovable", "btn_cta", "nav-link", "o_nav-link_secondary"})


def set_text_tags(
    snippet: etree._Element,
    text_tags: dict[str, str],
) -> dict[str, str]:
    """Change block-level HTML tags of semantic text fields (matching Odoo's block-format dropdown)."""
    if not text_tags:
        raise WebsiteApiError("text_tags must not be empty")
    text_elements = _text_element_map(snippet)
    unknown = set(text_tags) - set(text_elements)
    if unknown:
        raise WebsiteApiError(f"unknown text field(s) for text_tags: {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, tag_name in text_tags.items():
        if tag_name not in _ALLOWED_BLOCK_TAGS:
            raise WebsiteApiError(
                f"invalid text tag {tag_name!r}; choose one of {sorted(_ALLOWED_BLOCK_TAGS)}"
            )
        el = text_elements[field_id]
        if el.tag.casefold() not in _ALLOWED_BLOCK_TAGS:
            raise WebsiteApiError(
                f"text field {field_id!r} (<{el.tag}>) is not a block text element"
            )
        el.tag = tag_name
        _set_classes(el, _ALL_TEXT_STYLE_CLASSES, False)
        applied[field_id] = tag_name
    return applied


def set_link_classes(
    snippet: etree._Element,
    link_classes: dict[str, str],
) -> dict[str, str]:
    """Set allowlisted Odoo/Bootstrap button and link classes on semantic link fields."""
    if not link_classes:
        raise WebsiteApiError("link_classes must not be empty")
    link_elements = _link_element_map(snippet)
    unknown = set(link_classes) - set(link_elements)
    if unknown:
        raise WebsiteApiError(f"unknown link field(s) for link_classes: {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, raw_classes in link_classes.items():
        el = link_elements[field_id]
        preserved = [t for t in str(el.get("class") or "").split() if t in _STRUCTURAL_LINK_CLASSES]
        filtered = _filter_classes(raw_classes, _ALLOWED_LINK_CLASSES)
        combined = list(dict.fromkeys([*preserved, *filtered]))
        if combined:
            el.set("class", " ".join(combined))
        else:
            el.attrib.pop("class", None)
        applied[field_id] = " ".join(combined)
    return applied
