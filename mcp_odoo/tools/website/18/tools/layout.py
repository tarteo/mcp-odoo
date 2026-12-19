"""Odoo 18 website header and footer structural editing tools."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..api import (
    apply_local_customize_options,
    customize_option_definitions,
    edit_snippet_elements,
    find_repeatable_item,
    parse_view_arch,
    serialize_view,
    set_link_classes,
)
from . import context, customize, snippets
from .context import WebsiteId
from .snippets import TextStyleName, TextTagName


def _edit_structural_slot(
    slot: context.StructuralViewSlot,
    website: int,
    database: str | None,
    *,
    texts: dict[str, str] | None = None,
    links: dict[str, str] | None = None,
    link_classes: dict[str, str] | None = None,
    duplicate_items: list[str] | None = None,
    remove_items: list[str] | None = None,
) -> dict[str, Any]:
    view_id, _, element, xpath = context._load_structural_slot(slot, website, database)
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
    context._save_view_section(view_id, element, xpath, website, database)
    out: dict[str, Any] = {
        "slot": slot.key,
        "texts": res["texts"],
    }
    if applied_lc is not None:
        out["link_classes"] = applied_lc
    return out


def _apply_footer_global_options(
    api: Any,
    catalog: Any,
    options: dict[str, Any],
    website: int,
    database: str | None,
) -> dict[str, Any]:
    all_defs = customize_option_definitions(catalog)
    scrolltop_ids = {
        opt["id"]
        for opt in all_defs
        if opt.get("apply_to") == "#o_footer_scrolltop_wrapper"
    }
    scrolltop_opts = {k: v for k, v in options.items() if k in scrolltop_ids}
    global_opts = {k: v for k, v in options.items() if k not in scrolltop_ids}
    applied = (
        customize._apply_global_customize_options(api, catalog, global_opts, website, database)
        if global_opts
        else {}
    )
    if scrolltop_opts:
        st_view = context._find_website_view_by_key("website.option_footer_scrolltop", website, database)
        st_root = parse_view_arch(st_view["arch"])
        st_matches = st_root.xpath('.//div[@id="o_footer_scrolltop_wrapper"]')
        if not st_matches:
            raise ValueError("footer scrolltop view has no #o_footer_scrolltop_wrapper")
        st_wrap = st_matches[0]
        footer_shell = parse_view_arch("<root><div id='wrapwrap'><footer></footer></div></root>")
        footer_shell.xpath(".//footer")[0].append(st_wrap)
        applied.update(
            apply_local_customize_options(catalog, footer_shell.xpath(".//footer")[0], scrolltop_opts, api=api)
        )
        context._save_view_section(
            int(st_view["id"]),
            st_wrap,
            "//div[@id='o_footer_scrolltop_wrapper']",
            website,
            database,
        )
    return applied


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
                "Header slot key from list_page_snippets(region='header') to edit "
                "(e.g. 'o_header', 'o_header_text', 'o_header_social_links', 'o_header_brand_name', "
                "or 'o_header_sign_in'). Defaults to 'o_header' when slot content arguments are provided."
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
    """Edit Odoo 18 website header options and editable header slots through protected APIs."""
    has_slot_edits = any((texts, links, link_classes, duplicate_items, remove_items))
    if not options and not has_slot_edits:
        raise ValueError("provide options, texts, links, link_classes, duplicate_items, and/or remove_items")
    website, url, _ = context._editor_target(None, None, website_id, database)
    header_slots = {s.key: s for s in context._structural_slots_for_region("header")}
    selected_slot: context.StructuralViewSlot | None = None
    if has_slot_edits or slot is not None:
        slot_key = slot or "o_header"
        selected_slot = header_slots.get(slot_key)
        if selected_slot is None:
            raise ValueError(
                f"unknown header slot {slot_key!r}; choose one of {sorted(header_slots)}"
            )
    with context._editor_lock(website, url, database):
        api = context._website_api(database)
        catalog = api.render_snippet_catalog(website)
        applied_opts = (
            customize._apply_global_customize_options(api, catalog, options, website, database)
            if options
            else {}
        )
        slot_result: dict[str, Any] = {"texts": []}
        if selected_slot is not None and has_slot_edits:
            slot_result = _edit_structural_slot(
                selected_slot,
                website,
                database,
                texts=texts,
                links=links,
                link_classes=link_classes,
                duplicate_items=duplicate_items,
                remove_items=remove_items,
            )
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
                "Footer structural view slot key from list_page_snippets(region='footer') "
                "(e.g. 'o_footer_copyright'). Cannot be combined with occurrence."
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
    """Edit Odoo 18 website footer options, structural footer slots, or footer blocks through protected APIs."""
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
            footer_slots = {s.key: s for s in context._structural_slots_for_region("footer")}
            selected_slot = footer_slots.get(slot)
            if selected_slot is None:
                raise ValueError(
                    f"unknown footer slot {slot!r}; choose one of {sorted(footer_slots)}"
                )
            if any((item, images, background_images, device_visibility, spacing, text_align, text_styles, text_tags)):
                raise ValueError("footer slot editing supports options, texts, links, link_classes, duplicate_items, and remove_items only")
            applied_opts = _apply_footer_global_options(api, catalog, options, website, database) if options else {}
            slot_result = (
                _edit_structural_slot(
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
                raise ValueError("occurrence is required to edit footer block content; use slot='o_footer_copyright' for copyright")
            applied_opts = _apply_footer_global_options(api, catalog, options or {}, website, database)
            return {
                "website_id": website,
                "page_url": url,
                "options": applied_opts,
                "saved": True,
            }
        footer_view_id, _, footer_el = context._active_footer_view(website, database)
        blocks = context._footer_snippets(footer_el)
        if occurrence < 0 or occurrence >= len(blocks):
            raise ValueError(f"footer snippet occurrence {occurrence} was not found")
        selected = blocks[occurrence]
        target_el = find_repeatable_item(selected, item) if item else selected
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
        context._save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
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
        record = context._read_one("website.menu", menu_id, ["mega_menu_content", "mega_menu_classes"], database)
        try:
            selected = context._mega_menu_root(
                record.get("mega_menu_content") or "",
                record.get("mega_menu_classes") or "",
            )
        except Exception as exc:
            raise ValueError(f"mega menu {menu_id} has invalid editable HTML") from exc
        target_el = find_repeatable_item(selected, item) if item else selected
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
        write_vals: dict[str, Any] = {
            "mega_menu_content": "".join(serialize_view(child) for child in selected),
        }
        new_classes = context._mega_menu_classes_from_root(selected)
        if new_classes != (record.get("mega_menu_classes") or ""):
            write_vals["mega_menu_classes"] = new_classes
        context._call(
            "website.menu",
            "write",
            [[menu_id], write_vals],
            {},
            database,
        )
        result.update({"menu_id": menu_id, "saved": True})
    return {
        "website_id": website,
        "page_url": url,
        **result,
    }
