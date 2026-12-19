"""Odoo 18 website header, footer, and mega-menu structural editing tools."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..api import edit_snippet_elements, set_link_classes
from . import context, customize, snippets
from .context import WebsiteId
from .snippets import TextStyleName, TextTagName


def _resolve_dynamic_slot(
    region: str,
    slot_key: str | None,
    website: int,
    database: str | None,
    page_url: str,
) -> context.DynamicStructuralSlot:
    slots = {
        slot.key: slot
        for slot in context._discover_structural_slots(region, website, database, page_url=page_url)
    }
    if not slots:
        raise ValueError(f"no editable {region} slots were discovered on website {website}")
    if slot_key is None:
        if len(slots) == 1:
            return next(iter(slots.values()))
        raise ValueError(
            f"slot is required when editing {region} content; choose one of {sorted(slots)}"
        )
    selected = slots.get(slot_key)
    if selected is None:
        raise ValueError(f"unknown {region} slot {slot_key!r}; choose one of {sorted(slots)}")
    return selected


def _edit_dynamic_slot(
    slot: context.DynamicStructuralSlot,
    website: int,
    database: str | None,
    *,
    texts: dict[str, str] | None = None,
    links: dict[str, str] | None = None,
    link_classes: dict[str, str] | None = None,
    duplicate_items: list[str] | None = None,
    remove_items: list[str] | None = None,
) -> dict[str, Any]:
    element = context._load_slot_arch_element(slot, database)
    applied_lc = set_link_classes(element, link_classes) if link_classes is not None else None
    res = edit_snippet_elements(
        element,
        texts,
        links,
        None,
        duplicate_items,
        remove_items,
        None,
    )
    context._save_view_section(slot.view_id, element, slot.xpath, website, database)
    out: dict[str, Any] = {
        "slot": slot.key,
        "texts": res["texts"],
    }
    if applied_lc is not None:
        out["link_classes"] = applied_lc
    return out


@tool_name("edit_header")
@odoo_versions("18.0")
def edit_header(
    website_id: WebsiteId = None,
    options: Annotated[
        dict[str, Any] | None,
        Field(description="Global header customize options from list_customize_options(snippet='o_header')."),
    ] = None,
    slot: Annotated[
        str | None,
        Field(
            description=(
                "Header slot key (full ir.ui.view key) from list_page_snippets(region='header'), "
                "for example 'website.header_call_to_action' or 'website.header_text_element'."
            ),
        ),
    ] = None,
    texts: Annotated[
        dict[str, str] | None,
        Field(description="Text field IDs and safe inline HTML values for the selected header slot."),
    ] = None,
    links: Annotated[
        dict[str, str] | None,
        Field(description="Link field IDs and replacement URLs for the selected header slot."),
    ] = None,
    link_classes: Annotated[
        dict[str, str] | None,
        Field(description="Link field IDs and allowlisted Odoo/Bootstrap button or link classes for the selected header slot."),
    ] = None,
    duplicate_items: Annotated[
        list[str] | None,
        Field(description="Repeatable item IDs to duplicate inside the selected header slot."),
    ] = None,
    remove_items: Annotated[
        list[str] | None,
        Field(description="Sub-element IDs (e.g. link_N or text_N) to remove from the selected header slot."),
    ] = None,
    database: Database = None,
) -> dict:
    """Edit Odoo 18 website header options and dynamically discovered header slots through protected APIs."""
    has_slot_edits = any((texts, links, link_classes, duplicate_items, remove_items))
    if not options and not has_slot_edits:
        raise ValueError("provide options, texts, links, link_classes, duplicate_items, and/or remove_items")
    website, url, _ = context._editor_target(None, None, website_id, database)
    with context._editor_lock(website, url, database):
        api = context._website_api(database)
        catalog = api.render_snippet_catalog(website)
        applied_opts = (
            customize._apply_global_customize_options(api, catalog, options, website, database)
            if options
            else {}
        )
        slot_result: dict[str, Any] = {"texts": []}
        if has_slot_edits or slot is not None:
            selected_slot = _resolve_dynamic_slot("header", slot, website, database, url)
            if has_slot_edits:
                slot_result = _edit_dynamic_slot(
                    selected_slot,
                    website,
                    database,
                    texts=texts,
                    links=links,
                    link_classes=link_classes,
                    duplicate_items=duplicate_items,
                    remove_items=remove_items,
                )
            else:
                slot_result = {"slot": selected_slot.key, "texts": []}
    return {
        "website_id": website,
        "page_url": url,
        "options": applied_opts,
        **slot_result,
        "saved": True,
    }


@tool_name("edit_footer")
@odoo_versions("18.0")
def edit_footer(
    website_id: WebsiteId = None,
    options: Annotated[
        dict[str, Any] | None,
        Field(
            description=(
                "Footer customize options. Without occurrence, applies global footer options "
                "from list_customize_options(snippet='o_footer'); with occurrence, applies "
                "local options to the selected footer block (or item)."
            ),
        ),
    ] = None,
    occurrence: Annotated[
        int | None,
        Field(description="Zero-based footer block occurrence from list_page_snippets(region='footer') to edit."),
    ] = None,
    slot: Annotated[
        str | None,
        Field(
            description=(
                "Footer structural view slot key (full ir.ui.view key) from list_page_snippets(region='footer'), "
                "for example 'website.footer_copyright_company_name'. Cannot be combined with occurrence."
            ),
        ),
    ] = None,
    item: Annotated[
        str | None,
        Field(description="Optional sub-element ID (item_N, col_N, image_N, link_N, text_N) inside the selected footer block."),
    ] = None,
    texts: Annotated[dict[str, str] | None, Field(description="Text field IDs and safe inline HTML values.")] = None,
    links: Annotated[dict[str, str] | None, Field(description="Link field IDs and replacement URLs.")] = None,
    link_classes: Annotated[
        dict[str, str] | None,
        Field(description="Link field IDs and allowlisted Odoo/Bootstrap button or link utility classes."),
    ] = None,
    images: Annotated[dict[str, str] | None, Field(description="Image field IDs and HTTP(S) or relative Odoo image URLs.")] = None,
    background_images: Annotated[
        dict[str, str] | None,
        Field(description="Background image field IDs and HTTP(S), relative URLs, or '' to clear."),
    ] = None,
    duplicate_items: Annotated[list[str] | None, Field(description="Repeatable item IDs to duplicate inside the footer block.")] = None,
    remove_items: Annotated[list[str] | None, Field(description="Sub-element IDs to remove from the footer block.")] = None,
    device_visibility: Annotated[
        Literal["all", "desktop", "mobile"] | None,
        Field(description="Show the selected footer block on all devices, desktop only, or mobile only."),
    ] = None,
    spacing: Annotated[
        dict[Literal["top", "bottom"], int] | None,
        Field(description="Optional top and/or bottom padding in pixels (0..256) for the selected footer block."),
    ] = None,
    text_align: Annotated[
        dict[str, Literal["left", "center", "right", "justify"]] | None,
        Field(description="Optional text field IDs and Bootstrap text alignment."),
    ] = None,
    text_styles: Annotated[
        dict[str, TextStyleName] | None,
        Field(description="Optional text field IDs and Odoo/Bootstrap typography styles."),
    ] = None,
    text_tags: Annotated[
        dict[str, TextTagName] | None,
        Field(description="Optional block text field IDs and HTML block tags (p, h1..h6, blockquote)."),
    ] = None,
    database: Database = None,
) -> dict:
    """Edit Odoo 18 website footer options, dynamically discovered footer slots, or footer blocks."""
    if occurrence is not None and slot is not None:
        raise ValueError("provide either occurrence or slot, not both")
    has_block_edits = any(
        (
            item,
            texts,
            links,
            link_classes,
            images,
            background_images,
            duplicate_items,
            remove_items,
            device_visibility,
            spacing,
            text_align,
            text_styles,
            text_tags,
        )
    )
    if not options and not has_block_edits and slot is None:
        raise ValueError("provide options, slot, or block edits with occurrence")
    website, url, _ = context._editor_target(None, None, website_id, database)
    with context._editor_lock(website, url, database):
        api = context._website_api(database)
        catalog = api.render_snippet_catalog(website)
        if slot is not None:
            if any((item, images, background_images, device_visibility, spacing, text_align, text_styles, text_tags)):
                raise ValueError(
                    "footer slot editing supports options, texts, links, link_classes, duplicate_items, and remove_items only"
                )
            applied_opts = customize._apply_footer_global_options(api, catalog, options, website, database) if options else {}
            selected_slot = _resolve_dynamic_slot("footer", slot, website, database, url)
            slot_result = (
                _edit_dynamic_slot(
                    selected_slot,
                    website,
                    database,
                    texts=texts,
                    links=links,
                    link_classes=link_classes,
                    duplicate_items=duplicate_items,
                    remove_items=remove_items,
                )
                if any((texts, links, link_classes, duplicate_items, remove_items))
                else {"slot": selected_slot.key, "texts": []}
            )
            return {
                "website_id": website,
                "page_url": url,
                "options": applied_opts,
                **slot_result,
                "saved": True,
            }
        if occurrence is None:
            if has_block_edits:
                raise ValueError(
                    "occurrence is required to edit footer block content; pass slot from list_page_snippets(region='footer') for structural slots"
                )
            applied_opts = customize._apply_footer_global_options(api, catalog, options or {}, website, database)
            return {
                "website_id": website,
                "page_url": url,
                "options": applied_opts,
                "saved": True,
            }
        target_el, save_footer = context._open_editable_target(
            "o_footer", occurrence, item, None, website, database
        )
        result = snippets._apply_element_mutations(
            catalog,
            target_el,
            api=api,
            options=options,
            texts=texts,
            links=links,
            link_classes=link_classes,
            images=images,
            background_images=background_images,
            duplicate_items=duplicate_items,
            remove_items=remove_items,
            device_visibility=device_visibility,
            spacing=spacing,
            text_align=text_align,
            text_styles=text_styles,
            text_tags=text_tags,
        )
        save_footer()
        result.update({"occurrence": occurrence, "saved": True})
    return {
        "website_id": website,
        "page_url": url,
        **result,
    }


@tool_name("edit_mega_menu")
@odoo_versions("18.0")
def edit_mega_menu(
    menu_id: Annotated[int, Field(description="website.menu record ID of the mega menu to edit.")],
    website_id: WebsiteId = None,
    item: Annotated[
        str | None,
        Field(description="Optional sub-element ID (item_N, col_N, image_N, link_N, text_N) inside the mega menu."),
    ] = None,
    options: Annotated[
        dict[str, Any] | None,
        Field(description="Mega-menu customize options from list_customize_options(snippet='o_mega_menu_<id>'), including mega_menu_template_opt."),
    ] = None,
    texts: Annotated[dict[str, str] | None, Field(description="Text field IDs and safe inline HTML values.")] = None,
    links: Annotated[dict[str, str] | None, Field(description="Link field IDs and replacement URLs.")] = None,
    link_classes: Annotated[
        dict[str, str] | None,
        Field(description="Link field IDs and allowlisted Odoo/Bootstrap button or link utility classes."),
    ] = None,
    images: Annotated[dict[str, str] | None, Field(description="Image field IDs and HTTP(S) or relative Odoo image URLs.")] = None,
    background_images: Annotated[
        dict[str, str] | None,
        Field(description="Background image field IDs and HTTP(S), relative URLs, or '' to clear."),
    ] = None,
    duplicate_items: Annotated[list[str] | None, Field(description="Repeatable item IDs to duplicate inside the mega menu.")] = None,
    remove_items: Annotated[list[str] | None, Field(description="Sub-element IDs to remove from the mega menu.")] = None,
    device_visibility: Annotated[
        Literal["all", "desktop", "mobile"] | None,
        Field(description="Show the mega-menu target on all devices, desktop only, or mobile only."),
    ] = None,
    spacing: Annotated[
        dict[Literal["top", "bottom"], int] | None,
        Field(description="Optional top and/or bottom padding in pixels (0..256) for the mega-menu target."),
    ] = None,
    text_align: Annotated[
        dict[str, Literal["left", "center", "right", "justify"]] | None,
        Field(description="Optional text field IDs and Bootstrap text alignment."),
    ] = None,
    text_styles: Annotated[
        dict[str, TextStyleName] | None,
        Field(description="Optional text field IDs and Odoo/Bootstrap typography styles."),
    ] = None,
    text_tags: Annotated[
        dict[str, TextTagName] | None,
        Field(description="Optional block text field IDs and HTML block tags (p, h1..h6, blockquote)."),
    ] = None,
    database: Database = None,
) -> dict:
    """Edit an Odoo 18 website mega menu's template, customize options, or content through website.menu.write."""
    if menu_id < 1:
        raise ValueError("menu_id must be a positive integer")
    website, url, _ = context._editor_target(None, None, website_id, database)
    with context._editor_lock(website, url, database):
        api = context._website_api(database)
        catalog = api.render_snippet_catalog(website)
        target_el, save_mega_menu = context._open_editable_target(
            f"o_mega_menu_{menu_id}", 0, item, None, website, database
        )
        result = snippets._apply_element_mutations(
            catalog,
            target_el,
            api=api,
            options=options,
            texts=texts,
            links=links,
            link_classes=link_classes,
            images=images,
            background_images=background_images,
            duplicate_items=duplicate_items,
            remove_items=remove_items,
            device_visibility=device_visibility,
            spacing=spacing,
            text_align=text_align,
            text_styles=text_styles,
            text_tags=text_tags,
        )
        save_mega_menu()
        result.update({"menu_id": menu_id, "saved": True})
    return {
        "website_id": website,
        "page_url": url,
        **result,
    }
