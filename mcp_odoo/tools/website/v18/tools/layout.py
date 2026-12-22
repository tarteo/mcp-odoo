"""Odoo 18 website header, footer, and mega-menu structural editing tools."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..api import edit_snippet_elements, set_link_classes, set_snippet_spacing, set_text_classes
from ..api.xml import SPACING_CLASS_PATTERNS, element_classes, set_classes
from ..services import catalog, customize, mutations, regions, rpc, views
from .params import (
    BackgroundImagesParam,
    DeviceVisibilityParam,
    DuplicateItemsParam,
    IconsParam,
    ImagesParam,
    ItemParam,
    LinkClassesParam,
    LinksParam,
    OptionsParam,
    RemoveItemsParam,
    SpacingParam,
    TextAlignParam,
    TextClassesParam,
    TextsParam,
    TextStylesParam,
    TextTagsParam,
    WebsiteId,
)


def _resolve_dynamic_slot(
    region: str,
    slot_key: str | None,
    website: int,
    database: str | None,
) -> regions.StructuralSlot:
    if slot_key is not None:
        selected = regions.find_structural_slot_by_key(region, slot_key, website, database)
        if selected is not None:
            return selected
    slots = {
        slot.key: slot
        for slot in regions.discover_structural_slots(region, website, database)
    }
    if not slots:
        raise ValueError(f"no editable {region} slots were discovered on website {website}")
    if slot_key is None:
        if len(slots) == 1:
            return next(iter(slots.values()))
        raise ValueError(
            f"slot is required when editing {region} content; choose one of {sorted(slots)}"
        )
    raise ValueError(f"unknown {region} slot {slot_key!r}; choose one of {sorted(slots)}")


def _edit_dynamic_slot(
    slot: regions.StructuralSlot,
    website: int,
    database: str | None,
    *,
    texts: dict[str, str] | None = None,
    text_classes: dict[str, str] | None = None,
    links: dict[str, str] | None = None,
    link_classes: dict[str, str] | None = None,
    duplicate_items: list[str] | None = None,
    remove_items: list[str] | None = None,
) -> dict[str, Any]:
    element = regions.load_slot_arch_element(slot, database)
    applied_tc = set_text_classes(element, text_classes) if text_classes is not None else None
    applied_lc = set_link_classes(element, link_classes) if link_classes is not None else None
    res = edit_snippet_elements(element, texts, links, None, duplicate_items, remove_items, None)
    views.save_view_section(slot.view_id, element, slot.xpath, website, database)
    out: dict[str, Any] = {"slot": slot.key, "texts": res["texts"]}
    if applied_tc is not None:
        out["text_classes"] = applied_tc
    if applied_lc is not None:
        out["link_classes"] = applied_lc
    return out


@tool_name("edit_header")
@odoo_versions("18.0")
def edit_header(
    website_id: WebsiteId = None,
    options: Annotated[
        dict[str, Any] | None,
        Field(description="Header customize options from list_customize_options(snippet='o_header')."),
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
    texts: TextsParam = None,
    text_classes: TextClassesParam = None,
    links: LinksParam = None,
    link_classes: LinkClassesParam = None,
    duplicate_items: DuplicateItemsParam = None,
    remove_items: RemoveItemsParam = None,
    database: Database = None,
) -> dict:
    """Edit Odoo 18 website header options and structural header slots through protected APIs."""
    has_slot_edits = any((texts, text_classes, links, link_classes, duplicate_items, remove_items))
    if not options and not has_slot_edits:
        raise ValueError(
            "provide options, texts, text_classes, links, link_classes, duplicate_items, and/or remove_items"
        )
    website, url, _ = views.editor_target(None, None, website_id, database)
    with rpc.editor_lock(website, url, database):
        catalog_doc = catalog.render_snippet_catalog(website, database)
        render_fn = catalog.template_renderer(website, database)
        applied_opts = (
            customize.apply_region_customize_options(
                "header",
                catalog_doc,
                options,
                website,
                database,
                page_url=url,
                render_template_fn=render_fn,
            )
            if options
            else {}
        )
        slot_result: dict[str, Any] = {"texts": []}
        if has_slot_edits or slot is not None:
            selected_slot = _resolve_dynamic_slot("header", slot, website, database)
            slot_result = (
                _edit_dynamic_slot(
                    selected_slot,
                    website,
                    database,
                    texts=texts,
                    text_classes=text_classes,
                    links=links,
                    link_classes=link_classes,
                    duplicate_items=duplicate_items,
                    remove_items=remove_items,
                )
                if has_slot_edits
                else {"slot": selected_slot.key, "texts": []}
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
                "Footer customize options. Without occurrence, applies footer options from "
                "list_customize_options(snippet='o_footer'); with occurrence, applies local options "
                "to the selected footer block (or item)."
            ),
        ),
    ] = None,
    occurrence: Annotated[
        int | None,
        Field(
            description="Zero-based footer block occurrence from list_page_snippets(region='footer') to edit."
        ),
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
    item: ItemParam = None,
    texts: TextsParam = None,
    links: LinksParam = None,
    link_classes: LinkClassesParam = None,
    images: ImagesParam = None,
    background_images: BackgroundImagesParam = None,
    icons: IconsParam = None,
    duplicate_items: DuplicateItemsParam = None,
    remove_items: RemoveItemsParam = None,
    device_visibility: DeviceVisibilityParam = None,
    spacing: SpacingParam = None,
    text_align: TextAlignParam = None,
    text_classes: TextClassesParam = None,
    text_styles: TextStylesParam = None,
    text_tags: TextTagsParam = None,
    database: Database = None,
) -> dict:
    """Edit Odoo 18 website footer options, structural footer slots, or footer blocks."""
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
            icons,
            duplicate_items,
            remove_items,
            device_visibility,
            spacing,
            text_align,
            text_classes,
            text_styles,
            text_tags,
        )
    )
    if not options and not has_block_edits and slot is None:
        raise ValueError("provide options, slot, or block edits with occurrence")
    website, url, _ = views.editor_target(None, None, website_id, database)
    with rpc.editor_lock(website, url, database):
        catalog_doc = catalog.render_snippet_catalog(website, database)
        render_fn = catalog.template_renderer(website, database)
        if slot is not None:
            if any(
                (
                    item,
                    images,
                    background_images,
                    device_visibility,
                    spacing,
                    text_align,
                    text_styles,
                    text_tags,
                )
            ):
                raise ValueError(
                    "footer slot editing supports options, texts, text_classes, links, link_classes, duplicate_items, and remove_items only"
                )
            applied_opts = (
                customize.apply_region_customize_options(
                    "footer",
                    catalog_doc,
                    options,
                    website,
                    database,
                    page_url=url,
                    render_template_fn=render_fn,
                )
                if options
                else {}
            )
            selected_slot = _resolve_dynamic_slot("footer", slot, website, database)
            slot_result = (
                _edit_dynamic_slot(
                    selected_slot,
                    website,
                    database,
                    texts=texts,
                    text_classes=text_classes,
                    links=links,
                    link_classes=link_classes,
                    duplicate_items=duplicate_items,
                    remove_items=remove_items,
                )
                if any((texts, text_classes, links, link_classes, duplicate_items, remove_items))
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
            applied_opts = customize.apply_region_customize_options(
                "footer",
                catalog_doc,
                options or {},
                website,
                database,
                page_url=url,
                render_template_fn=render_fn,
            )
            return {
                "website_id": website,
                "page_url": url,
                "options": applied_opts,
                "saved": True,
            }

        target_el, save_footer = regions.open_editable_target(
            "o_footer", occurrence, item, None, website, database
        )
        result = mutations.apply_element_mutations(
            catalog_doc,
            target_el,
            render_template_fn=render_fn,
            options=options,
            texts=texts,
            links=links,
            link_classes=link_classes,
            images=images,
            background_images=background_images,
            icons=icons,
            duplicate_items=duplicate_items,
            remove_items=remove_items,
            device_visibility=device_visibility,
            spacing=spacing,
            text_align=text_align,
            text_classes=text_classes,
            text_styles=text_styles,
            text_tags=text_tags,
        )
        save_footer()
        result.update({"occurrence": occurrence, "saved": True})
    return {"website_id": website, "page_url": url, **result}


@tool_name("edit_mega_menu")
@odoo_versions("18.0")
def edit_mega_menu(
    menu_id: Annotated[int, Field(description="website.menu record ID of the mega menu to edit.")],
    website_id: WebsiteId = None,
    item: ItemParam = None,
    options: OptionsParam = None,
    texts: TextsParam = None,
    links: LinksParam = None,
    link_classes: LinkClassesParam = None,
    images: ImagesParam = None,
    background_images: BackgroundImagesParam = None,
    icons: IconsParam = None,
    duplicate_items: DuplicateItemsParam = None,
    remove_items: RemoveItemsParam = None,
    device_visibility: DeviceVisibilityParam = None,
    spacing: SpacingParam = None,
    text_align: TextAlignParam = None,
    text_classes: TextClassesParam = None,
    text_styles: TextStylesParam = None,
    text_tags: TextTagsParam = None,
    database: Database = None,
) -> dict:
    """Edit an Odoo 18 website mega menu's template, customize options, or content through website.menu.write."""
    if menu_id < 1:
        raise ValueError("menu_id must be a positive integer")
    website, url, _ = views.editor_target(None, None, website_id, database)
    with rpc.editor_lock(website, url, database):
        catalog_doc = catalog.render_snippet_catalog(website, database)
        target_el, save_mega_menu = regions.open_editable_target(
            f"o_mega_menu_{menu_id}", 0, item, None, website, database
        )
        section_child = (
            next(
                (c for c in target_el if isinstance(c.tag, str) and c.tag.casefold() == "section"),
                None,
            )
            if item is None
            else None
        )
        result = mutations.apply_element_mutations(
            catalog_doc,
            target_el,
            render_template_fn=catalog.template_renderer(website, database),
            options=options,
            texts=texts,
            links=links,
            link_classes=link_classes,
            images=images,
            background_images=background_images,
            icons=icons,
            duplicate_items=duplicate_items,
            remove_items=remove_items,
            device_visibility=device_visibility,
            spacing=None if (item is None and spacing is not None and section_child is not None) else spacing,
            text_align=text_align,
            text_classes=text_classes,
            text_styles=text_styles,
            text_tags=text_tags,
        )
        if item is None and spacing is not None:
            # Re-resolve <section> after options (e.g. mega_menu_template_opt may replace it)
            post_section = next(
                (c for c in target_el if isinstance(c.tag, str) and c.tag.casefold() == "section"),
                None,
            )
            if post_section is not None:
                # Never leave pt*/pb* on the transparent .o_mega_menu wrapper
                stray = [
                    tok
                    for tok in element_classes(target_el)
                    if any(pattern.match(tok) for pattern in SPACING_CLASS_PATTERNS.values())
                ]
                set_classes(target_el, stray, False)
                result["spacing"] = set_snippet_spacing(post_section, spacing)
        save_mega_menu()
        result.update({"menu_id": menu_id, "saved": True})
    return {"website_id": website, "page_url": url, **result}
