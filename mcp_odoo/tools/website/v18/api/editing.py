"""Snippet insertion, content editing, visibility, spacing, and typography mutators."""

from __future__ import annotations

import copy
import re
from typing import Any

from lxml import etree

from mcp_odoo.website_html import (
    ALLOWED_LINK_CLASSES,
    filter_classes,
    parse_inline_html,
)

from .inspect import (
    FA_MODIFIER_CLASSES,
    TEXT_UTILITY_CLASSES,
    background_image_map,
    find_repeatable_item,
    find_snippet,
    icon_element_map,
    image_element_map,
    is_text_node,
    link_element_map,
    repeatable_item_map,
    text_element_map,
)
from .media import (
    apply_background_image,
    safe_inline_html_url,
    safe_web_url,
    validate_bg_image_url,
)
from .xml import (
    ALL_TEXT_STYLE_CLASSES,
    ALLOWED_SPACING_VALUES,
    SPACING_CLASS_PATTERNS,
    SPACING_EDGE_PREFIXES,
    TEXT_ALIGN_CLASSES,
    TEXT_STYLE_CLASSES,
    WebsiteError,
    element_classes,
    insert_child_at,
    page_wrap,
    replace_contents,
    selector_matches,
    set_classes,
    set_style,
    style_value,
)

ALLOWED_BLOCK_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"})
STRUCTURAL_LINK_CLASSES = frozenset(
    {"oe_unremovable", "btn_cta", "nav-link", "o_nav-link_secondary"}
)


def set_device_visibility(element: etree._Element, visibility: str) -> str:
    """Set Odoo's editor device visibility classes on a snippet or region."""
    if visibility not in {"all", "desktop", "mobile"}:
        raise WebsiteError("device_visibility must be 'all', 'desktop', or 'mobile'")
    classes = element_classes(element)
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
        raise WebsiteError("spacing must not be empty")
    invalid_edges = set(spacing) - set(SPACING_EDGE_PREFIXES)
    if invalid_edges:
        raise WebsiteError(f"unknown spacing edge(s): {sorted(invalid_edges)}")
    for edge, value in spacing.items():
        if isinstance(value, bool) or not isinstance(value, int) or value not in ALLOWED_SPACING_VALUES:
            raise WebsiteError(
                "spacing values must be Odoo pt/pb grid integers (0, 4, or multiples of 8 from 8 to 256)"
            )
    for edge, value in spacing.items():
        pattern = SPACING_CLASS_PATTERNS[edge]
        prefix = SPACING_EDGE_PREFIXES[edge]
        old_classes = [tok for tok in element_classes(element) if pattern.match(tok)]
        set_classes(element, old_classes, False)
        set_style(element, f"padding-{edge}", "")
        set_classes(element, [f"{prefix}{value}"], True)
    return dict(spacing)


def is_legal_inside_target(
    source: etree._Element,
    target: etree._Element,
    catalog: etree._Element | None,
) -> bool:
    if target.get("data-oe-type") == "html":
        return True
    if catalog is None:
        return "nav" == str(target.tag).casefold() or "oe_structure" in element_classes(target)
    if any(
        selector_matches(catalog, source, str(option.get("data-selector") or ""))
        and selector_matches(catalog, target, str(option.get("data-drop-in") or ""))
        for option in catalog.xpath('.//*[@id="snippet_options"]//*[@data-drop-in]')
    ):
        return True
    # Odoo content snippets (s_image, s_button, s_card, s_website_form, etc.) declare
    # data-drop-near="p, h1, h2, h3, ..." allowing insertion inside containers with such children.
    children = [c for c in target if isinstance(c.tag, str)]
    for option in catalog.xpath('.//*[@id="snippet_options"]//*[@data-drop-near]'):
        if not selector_matches(catalog, source, str(option.get("data-selector") or "")):
            continue
        drop_near = str(option.get("data-drop-near") or "")
        if any(selector_matches(catalog, child, drop_near) for child in children):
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
            raise WebsiteError(f"position must be between 0 and {len(children)}")
        wrap.insert(index, source)
    else:
        if not target_snippet:
            raise WebsiteError("target_snippet is required for this placement")
        target = find_snippet(root, target_snippet, target_occurrence)
        if target_item:
            target = find_repeatable_item(target, target_item)
        parent = target.getparent()
        if parent is None:
            raise WebsiteError("the selected target snippet has no parent")
        if placement == "before":
            parent.insert(parent.index(target), source)
        elif placement == "after":
            parent.insert(parent.index(target) + 1, source)
        elif placement == "inside":
            if not is_legal_inside_target(source, target, catalog):
                raise WebsiteError(
                    f"Odoo does not expose a legal inside insertion zone for {target_snippet!r}"
                )
            insert_child_at(target, source, position)
        else:
            raise WebsiteError(f"unknown placement {placement!r}")
    matches = wrap.xpath('.//*[@data-snippet=$snippet]', snippet=snippet)
    return source, matches.index(source)


def _validate_text_replacement(
    field_id: str,
    target: etree._Element,
    fragment: etree._Element,
) -> None:
    """Ensure non-empty inline HTML does not make target stop being a text node (e.g. shifting into a new inner <span>)."""
    old_text = target.text
    old_children = list(target)
    probe_children = [copy.deepcopy(child) for child in fragment]
    try:
        for child in old_children:
            target.remove(child)
        target.text = fragment.text
        for child in probe_children:
            target.append(child)
        still_text_node = is_text_node(target)
    finally:
        for child in list(target):
            target.remove(child)
        target.text = old_text
        for child in old_children:
            target.append(child)
    if not still_text_node:
        raise WebsiteError(
            f"cannot replace text field {field_id!r} (<{target.tag}>): "
            "the new value would shift or remove the text field"
        )


def edit_snippet_elements(
    snippet: etree._Element,
    texts: dict[str, str] | None,
    links: dict[str, str] | None,
    images: dict[str, str] | None,
    duplicate_items: list[str] | None,
    remove_items: list[str] | None,
    background_images: dict[str, str] | None = None,
) -> dict[str, Any]:
    text_elements = text_element_map(snippet)
    current_links = link_element_map(snippet)
    current_images = image_element_map(snippet)
    current_background_images = background_image_map(snippet)
    item_map = repeatable_item_map(snippet)

    unknown_text = set(texts or {}) - set(text_elements)
    if unknown_text:
        raise WebsiteError(f"unknown text field(s): {sorted(unknown_text)}")
    unknown_links = set(links or {}) - set(current_links)
    if unknown_links:
        raise WebsiteError(f"unknown link field(s): {sorted(unknown_links)}")
    unknown_images = set(images or {}) - set(current_images)
    if unknown_images:
        raise WebsiteError(f"unknown image field(s): {sorted(unknown_images)}")
    if (
        background_images
        and not current_background_images
        and "background_image_0" in background_images
        and str(snippet.tag).casefold() not in {"img", "a", "span", "i", "br", "hr"}
    ):
        current_background_images["background_image_0"] = snippet
    unknown_backgrounds = set(background_images or {}) - set(current_background_images)
    if unknown_backgrounds:
        raise WebsiteError(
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
        raise WebsiteError(f"unknown repeatable item(s): {sorted(unknown_dup)}")
    unknown_rem = set(remove_items or []) - set(removable_map)
    if unknown_rem:
        raise WebsiteError(f"unknown repeatable item(s): {sorted(unknown_rem)}")

    def _inline_classes_by_tag(element: etree._Element) -> dict[str, frozenset[str]]:
        by_tag: dict[str, set[str]] = {}
        for desc in element.iterdescendants():
            if not isinstance(desc.tag, str):
                continue
            tokens = str(desc.get("class") or "").split()
            if tokens:
                by_tag.setdefault(desc.tag.casefold(), set()).update(tokens)
        return {tag: frozenset(tokens) for tag, tokens in by_tag.items()}

    parsed_texts: list[tuple[etree._Element, etree._Element]] = []
    for field_id, value in (texts or {}).items():
        target = text_elements[field_id]
        fragment = parse_inline_html(
            value,
            safe_inline_html_url,
            preserved_classes=_inline_classes_by_tag(target),
        )
        if value.strip():
            _validate_text_replacement(field_id, target, fragment)
        parsed_texts.append((target, fragment))

    for target, fragment in parsed_texts:
        replace_contents(target, fragment)

    for field_id, value in (links or {}).items():
        current_links[field_id].set("href", safe_web_url(value))

    for field_id, value in (images or {}).items():
        url = str(value).strip()
        if not url or re.match(r"(?i)^(javascript|data|file):", url):
            raise WebsiteError("image URLs must be non-empty HTTP(S) or relative Odoo URLs")
        current_images[field_id].set("src", url)

    for field_id, value in (background_images or {}).items():
        if value == "":
            apply_background_image(current_background_images[field_id], "")
            continue
        url = validate_bg_image_url(value)
        css_url = url.replace("\\", "\\\\").replace('"', '\\"')
        target_bg = current_background_images[field_id]
        if (
            "oe_img_bg" not in element_classes(target_bg)
            and style_value(target_bg.get("style"), "background-image") is None
        ):
            set_classes(target_bg, ["oe_img_bg", "o_bg_img_center"], True)
        set_style(target_bg, "background-image", f'url("{css_url}")')

    for item_id in reversed(remove_items or []):
        element = removable_map[item_id]
        parent = element.getparent()
        if parent is not None and element is not snippet:
            parent.remove(element)
    for item_id in sorted(
        duplicate_items or [],
        key=lambda value: item_map[value].getparent().index(item_map[value]),
        reverse=True,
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
        raise WebsiteError("text_align must not be empty")
    text_elements = text_element_map(snippet)
    unknown = set(text_align) - set(text_elements)
    if unknown:
        raise WebsiteError(f"unknown text field(s) for text_align: {sorted(unknown)}")
    all_align = list(TEXT_ALIGN_CLASSES.values()) + ["text-left", "text-right"]
    applied: dict[str, str] = {}
    for field_id, align in text_align.items():
        if align not in TEXT_ALIGN_CLASSES:
            raise WebsiteError(
                f"invalid alignment {align!r}; choose one of {sorted(TEXT_ALIGN_CLASSES)}"
            )
        el = text_elements[field_id]
        set_classes(el, all_align, False)
        set_classes(el, [TEXT_ALIGN_CLASSES[align]], True)
        set_style(el, "text-align", "")
        applied[field_id] = align
    return applied


def set_text_styles(
    snippet: etree._Element,
    text_styles: dict[str, str],
) -> dict[str, str]:
    """Set Odoo/Bootstrap typography utility classes on semantic text fields."""
    if not text_styles:
        raise WebsiteError("text_styles must not be empty")
    text_elements = text_element_map(snippet)
    unknown = set(text_styles) - set(text_elements)
    if unknown:
        raise WebsiteError(f"unknown text field(s) for text_styles: {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, style_name in text_styles.items():
        if style_name not in TEXT_STYLE_CLASSES:
            raise WebsiteError(
                f"invalid text style {style_name!r}; choose one of {sorted(TEXT_STYLE_CLASSES)}"
            )
        el = text_elements[field_id]
        set_classes(el, ALL_TEXT_STYLE_CLASSES, False)
        set_classes(el, TEXT_STYLE_CLASSES[style_name], True)
        applied[field_id] = style_name
    return applied


def set_text_tags(
    snippet: etree._Element,
    text_tags: dict[str, str],
) -> dict[str, str]:
    """Change block-level HTML tags of semantic text fields (matching Odoo's block-format dropdown)."""
    if not text_tags:
        raise WebsiteError("text_tags must not be empty")
    text_elements = text_element_map(snippet)
    unknown = set(text_tags) - set(text_elements)
    if unknown:
        raise WebsiteError(f"unknown text field(s) for text_tags: {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, tag_name in text_tags.items():
        if tag_name not in ALLOWED_BLOCK_TAGS:
            raise WebsiteError(
                f"invalid text tag {tag_name!r}; choose one of {sorted(ALLOWED_BLOCK_TAGS)}"
            )
        el = text_elements[field_id]
        if el.tag.casefold() not in ALLOWED_BLOCK_TAGS:
            raise WebsiteError(
                f"text field {field_id!r} (<{el.tag}>) is not a block text element"
            )
        el.tag = tag_name
        set_classes(el, ALL_TEXT_STYLE_CLASSES, False)
        applied[field_id] = tag_name
    return applied


def set_text_classes(
    snippet: etree._Element,
    text_classes: dict[str, str],
) -> dict[str, str]:
    """Set allowlisted Odoo/Bootstrap utility classes on semantic text fields."""
    if not text_classes:
        raise WebsiteError("text_classes must not be empty")
    text_elements = text_element_map(snippet)
    unknown = set(text_classes) - set(text_elements)
    if unknown:
        raise WebsiteError(f"unknown text field(s) for text_classes: {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, raw_classes in text_classes.items():
        el = text_elements[field_id]
        preserved = [
            t for t in str(el.get("class") or "").split() if t not in TEXT_UTILITY_CLASSES
        ]
        filtered = filter_classes(raw_classes, TEXT_UTILITY_CLASSES)
        combined = list(dict.fromkeys([*preserved, *filtered]))
        if combined:
            el.set("class", " ".join(combined))
        else:
            el.attrib.pop("class", None)
        applied[field_id] = " ".join(combined)
    return applied


def set_link_classes(
    snippet: etree._Element,
    link_classes: dict[str, str],
) -> dict[str, str]:
    """Set allowlisted Odoo/Bootstrap button and link classes on semantic link fields."""
    if not link_classes:
        raise WebsiteError("link_classes must not be empty")
    link_elements = link_element_map(snippet)
    unknown = set(link_classes) - set(link_elements)
    if unknown:
        raise WebsiteError(f"unknown link field(s) for link_classes: {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, raw_classes in link_classes.items():
        el = link_elements[field_id]
        preserved = [
            t
            for t in str(el.get("class") or "").split()
            if t in STRUCTURAL_LINK_CLASSES or t not in ALLOWED_LINK_CLASSES
        ]
        filtered = filter_classes(raw_classes, ALLOWED_LINK_CLASSES)
        combined = list(dict.fromkeys([*preserved, *filtered]))
        if combined:
            el.set("class", " ".join(combined))
        else:
            el.attrib.pop("class", None)
        applied[field_id] = " ".join(combined)
    return applied


_ICON_GLYPH_RE = re.compile(r"^(?:fa|oi)-[a-z0-9-]+$")


def set_snippet_icons(
    snippet: etree._Element,
    icons: dict[str, str],
) -> dict[str, str]:
    """Replace standalone FontAwesome/Odoo icon glyph classes on icon_N elements while keeping styling classes."""
    if not icons:
        raise WebsiteError("icons must not be empty")
    icon_elements = icon_element_map(snippet)
    unknown = set(icons) - set(icon_elements)
    if unknown:
        raise WebsiteError(f"unknown icon field(s): {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, raw_glyph in icons.items():
        glyph = str(raw_glyph).strip()
        if not _ICON_GLYPH_RE.fullmatch(glyph) or glyph in FA_MODIFIER_CLASSES:
            raise WebsiteError(
                f"invalid icon glyph {raw_glyph!r}; expected a FontAwesome or Odoo icon class such as 'fa-leaf' or 'oi-chevron-up'"
            )
        el = icon_elements[field_id]
        tokens = str(el.get("class") or "").split()
        prefix = "fa" if glyph.startswith("fa-") else "oi"
        other_prefix = "oi" if prefix == "fa" else "fa"
        kept = [
            tok
            for tok in tokens
            if tok != other_prefix
            and not (tok.startswith("fa-") and tok not in FA_MODIFIER_CLASSES)
            and not tok.startswith("oi-")
        ]
        if prefix not in kept:
            kept.insert(0, prefix)
        kept.append(glyph)
        el.set("class", " ".join(dict.fromkeys(kept)))
        applied[field_id] = glyph
    return applied
