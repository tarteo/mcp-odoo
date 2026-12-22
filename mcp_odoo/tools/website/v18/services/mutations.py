"""Shared DOM mutation orchestration for snippet, footer block, and mega-menu tools."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..api import (
    apply_local_customize_options,
    edit_snippet_elements,
    set_device_visibility,
    set_link_classes,
    set_snippet_icons,
    set_snippet_spacing,
    set_text_alignment,
    set_text_classes,
    set_text_styles,
    set_text_tags,
)


def apply_element_mutations(
    catalog: Any,
    target_el: Any,
    *,
    render_template_fn: Callable[[str], Any] | None = None,
    options: dict[str, Any] | None = None,
    texts: dict[str, str] | None = None,
    links: dict[str, str] | None = None,
    link_classes: dict[str, str] | None = None,
    images: dict[str, str] | None = None,
    background_images: dict[str, str] | None = None,
    icons: dict[str, str] | None = None,
    duplicate_items: list[str] | None = None,
    remove_items: list[str] | None = None,
    device_visibility: str | None = None,
    spacing: dict[str, int] | None = None,
    text_align: dict[str, str] | None = None,
    text_classes: dict[str, str] | None = None,
    text_styles: dict[str, str] | None = None,
    text_tags: dict[str, str] | None = None,
) -> dict[str, Any]:
    applied_opts = (
        apply_local_customize_options(
            catalog, target_el, options, render_template_fn=render_template_fn
        )
        if options
        else {}
    )
    applied_tags = set_text_tags(target_el, text_tags) if text_tags is not None else None
    applied_tc = set_text_classes(target_el, text_classes) if text_classes is not None else None
    applied_align = set_text_alignment(target_el, text_align) if text_align is not None else None
    applied_styles = set_text_styles(target_el, text_styles) if text_styles is not None else None
    applied_lc = set_link_classes(target_el, link_classes) if link_classes is not None else None
    applied_icons = set_snippet_icons(target_el, icons) if icons is not None else None
    result = edit_snippet_elements(
        target_el,
        texts,
        links,
        images,
        duplicate_items,
        remove_items,
        background_images,
    )
    if applied_opts:
        result["options"] = applied_opts
    if device_visibility is not None:
        result["device_visibility"] = set_device_visibility(target_el, device_visibility)
    if spacing is not None:
        result["spacing"] = set_snippet_spacing(target_el, spacing)
    if applied_align is not None:
        result["text_align"] = applied_align
    if applied_tc is not None:
        result["text_classes"] = applied_tc
    if applied_styles is not None:
        result["text_styles"] = applied_styles
    if applied_tags is not None:
        result["text_tags"] = applied_tags
    if applied_lc is not None:
        result["link_classes"] = applied_lc
    if applied_icons is not None:
        result["icons"] = applied_icons
    return result
