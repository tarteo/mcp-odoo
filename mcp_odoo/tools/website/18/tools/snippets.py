"""Odoo 18 website snippet catalog, inspection, insertion, editing, and removal tools."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..api import (
    _insert_child_at,
    apply_local_customize_options,
    edit_snippet_elements,
    find_repeatable_item,
    insert_snippet_element,
    set_device_visibility,
    set_link_classes,
    set_snippet_spacing,
    set_text_alignment,
    set_text_styles,
    set_text_tags,
    snippet_descriptions,
    snippet_descriptions_from_element,
)
from . import context
from .context import (
    BackgroundImagesParam,
    DeviceVisibilityParam,
    DuplicateItemsParam,
    ImagesParam,
    ItemParam,
    LinkClassesParam,
    LinksParam,
    OptionsParam,
    PageId,
    PageUrl,
    RemoveItemsParam,
    SnippetOccurrence,
    SpacingParam,
    TextAlignParam,
    TextsParam,
    TextStyleName,
    TextStylesParam,
    TextTagName,
    TextTagsParam,
    WebsiteId,
)


@tool_name("list_snippets")
@odoo_versions("18.0")
def list_snippets(
    search: Annotated[str | None, Field(description="Filter by snippet title, technical key, or group.")] = None,
    limit: Annotated[int, Field(description="Maximum snippets to return.")] = 500,
    website_id: WebsiteId = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    database: Database = None,
) -> dict:
    """List the blocks currently exposed by the Odoo 18 website editor, including grouped blocks and installable categories."""
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    snippets = context._list_snippets(website, database, search=search, limit=limit)
    return {
        "website_id": website,
        "page_url": url,
        "page_id": page and page["id"],
        "snippets": snippets,
    }


def _describe_structural_slots(
    region: str,
    website: int,
    database: str | None,
    page_url: str,
    start_index: int = 0,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for slot in context._discover_structural_slots(region, website, database, page_url=page_url):
        desc = snippet_descriptions_from_element(slot.element)
        desc["key"] = slot.key
        desc["name"] = slot.name
        desc["region"] = region
        desc["occurrence"] = 0
        desc["page_index"] = start_index + len(blocks)
        blocks.append(desc)
    return blocks


@tool_name("list_page_snippets")
@odoo_versions("18.0")
def list_page_snippets(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    region: Annotated[
        Literal["page", "header", "footer", "mega_menu"],
        Field(description="Region to inspect: regular page blocks (default), header slots, footer blocks/slots, or a mega menu."),
    ] = "page",
    menu_id: Annotated[
        int | None,
        Field(description="website.menu record ID when region is 'mega_menu'."),
    ] = None,
    database: Database = None,
) -> dict:
    """List page or structural region blocks with semantic IDs, spacing, visibility, and text/link formatting."""
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    if region == "header":
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "header",
            "snippets": _describe_structural_slots("header", website, database, url),
        }
    if region == "footer":
        _, _, footer_el = context._active_footer_view(website, database)
        blocks: list[dict[str, Any]] = []
        for idx, block in enumerate(context._footer_snippets(footer_el)):
            desc = snippet_descriptions_from_element(block)
            desc["snippet_key"] = block.get("data-snippet")
            desc["key"] = "o_footer"
            desc["occurrence"] = idx
            desc["page_index"] = idx
            desc["region"] = "footer"
            blocks.append(desc)
        blocks.extend(
            _describe_structural_slots("footer", website, database, url, start_index=len(blocks))
        )
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "footer",
            "snippets": blocks,
        }
    if region == "mega_menu":
        if menu_id is None or menu_id < 1:
            raise ValueError("menu_id is required when region is 'mega_menu'")
        record = context._read_one(
            "website.menu", menu_id, ["id", "name", "mega_menu_content", "mega_menu_classes"], database
        )
        selected = context._mega_menu_root(
            record.get("mega_menu_content") or "",
            record.get("mega_menu_classes") or "",
        )
        desc = snippet_descriptions_from_element(selected)
        desc["key"] = f"o_mega_menu_{menu_id}"
        desc["name"] = record.get("name") or f"o_mega_menu_{menu_id}"
        desc["region"] = "mega_menu"
        desc["occurrence"] = 0
        desc["mega_menu_classes"] = record.get("mega_menu_classes") or ""
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "mega_menu",
            "snippets": [desc],
        }
    if page is None:
        raise ValueError("page_id or page_url is required")
    _, root = context._page_view_arch(page, database)
    return {
        "website_id": website,
        "page_id": page["id"],
        "page_url": url,
        "snippets": snippet_descriptions(root),
    }


def _apply_element_mutations(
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
    duplicate_items: list[str] | None = None,
    remove_items: list[str] | None = None,
    device_visibility: str | None = None,
    spacing: dict[str, int] | None = None,
    text_align: dict[str, str] | None = None,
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
    applied_align = set_text_alignment(target_el, text_align) if text_align is not None else None
    applied_styles = set_text_styles(target_el, text_styles) if text_styles is not None else None
    applied_lc = set_link_classes(target_el, link_classes) if link_classes is not None else None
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
    if applied_styles is not None:
        result["text_styles"] = applied_styles
    if applied_tags is not None:
        result["text_tags"] = applied_tags
    if applied_lc is not None:
        result["link_classes"] = applied_lc
    return result


def _validate_placement(
    placement: str,
    target_snippet: str | None,
    position: int | None,
) -> None:
    if placement == "append":
        if target_snippet is not None:
            raise ValueError("target_snippet is used with before, after, or inside, not append")
        return
    if target_snippet is None:
        if position is not None:
            raise ValueError("position can be used without target_snippet")
        raise ValueError("target_snippet is required for before, after, or inside placement")
    if position is not None and placement != "inside":
        raise ValueError("provide either target_snippet or position, not both")


@tool_name("insert_snippet")
@odoo_versions("18.0")
def insert_snippet(
    snippet: Annotated[str, Field(description="Snippet technical key from list_snippets, for example s_instagram_page.")],
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    placement: Annotated[
        Literal["append", "before", "after", "inside"],
        Field(description="Placement relative to the page or target snippet."),
    ] = "append",
    target_snippet: Annotated[
        str | None,
        Field(
            description=(
                "Existing snippet key or synthetic region key used as a semantic insertion "
                "anchor; use o_footer with placement='inside' to add blocks to the footer."
            ),
        ),
    ] = None,
    target_occurrence: SnippetOccurrence = 0,
    target_item: Annotated[
        str | None,
        Field(description="Optional repeatable item or column ID (e.g. item_0 or col_0) inside target_snippet when placement='inside'."),
    ] = None,
    position: Annotated[int | None, Field(description="Zero-based insertion position (top-level or inside target container); omitted appends.")] = None,
    options: OptionsParam = None,
    texts: TextsParam = None,
    links: LinksParam = None,
    images: ImagesParam = None,
    background_images: BackgroundImagesParam = None,
    duplicate_items: DuplicateItemsParam = None,
    remove_items: RemoveItemsParam = None,
    device_visibility: DeviceVisibilityParam = None,
    spacing: SpacingParam = None,
    text_align: TextAlignParam = None,
    text_styles: TextStylesParam = None,
    text_tags: TextTagsParam = None,
    link_classes: LinkClassesParam = None,
    database: Database = None,
) -> dict:
    """Insert an Odoo-rendered snippet at a semantic location and save it through protected APIs."""
    _validate_placement(placement, target_snippet, position)
    if target_occurrence < 0:
        raise ValueError("target_occurrence must not be negative")
    if position is not None and position < 0:
        raise ValueError("position must not be negative")
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    is_footer_insert = target_snippet == "o_footer" and placement == "inside"
    if page is None and not is_footer_insert:
        raise ValueError("page_id or page_url is required")
    with context._editor_lock(website, url, database):
        catalog = context._render_snippet_catalog(website, database)
        source = context._snippet_source_from_catalog(catalog, snippet, website, database)
        if is_footer_insert:
            footer_view_id, _, footer_el = context._active_footer_view(website, database)
            container = footer_el
            if target_item is not None:
                blocks = context._footer_snippets(footer_el)
                if target_occurrence >= len(blocks):
                    raise ValueError(f"footer snippet occurrence {target_occurrence} was not found")
                container = find_repeatable_item(blocks[target_occurrence], target_item)
            _insert_child_at(container, source, position)
            inserted = source
            occurrence = len(context._footer_snippets(footer_el)) - 1
            save_fn = lambda: context._save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
            meta = {"snippet": "o_footer", "inserted_snippet": snippet, "occurrence": occurrence, "saved": True}
        else:
            view_id, root = context._page_view_arch(page, database)
            inserted, occurrence = insert_snippet_element(
                root,
                source,
                placement,
                target_snippet,
                target_occurrence,
                position,
                catalog,
                target_item=target_item,
            )
            save_fn = lambda: context._save_page_view(view_id, root, website, database)
            meta = {"snippet": snippet, "occurrence": occurrence, "saved": True}
        result = _apply_element_mutations(
            catalog,
            inserted,
            render_template_fn=context._template_renderer(website, database),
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
        save_fn()
        result.update(meta)
    return {"website_id": website, "page_id": page and page["id"], "page_url": url, **result}


@tool_name("edit_snippet")
@odoo_versions("18.0")
def edit_snippet(
    snippet: Annotated[
        str,
        Field(
            description=(
                "Technical key from list_page_snippets for a page snippet. "
                "Use edit_header for header options/slots, edit_footer for footer options/blocks/copyright, "
                "and edit_mega_menu for mega menus."
            ),
        ),
    ],
    occurrence: SnippetOccurrence,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    item: ItemParam = None,
    options: OptionsParam = None,
    texts: TextsParam = None,
    links: LinksParam = None,
    images: ImagesParam = None,
    background_images: BackgroundImagesParam = None,
    duplicate_items: DuplicateItemsParam = None,
    remove_items: RemoveItemsParam = None,
    device_visibility: DeviceVisibilityParam = None,
    spacing: SpacingParam = None,
    text_align: TextAlignParam = None,
    text_styles: TextStylesParam = None,
    text_tags: TextTagsParam = None,
    link_classes: LinkClassesParam = None,
    database: Database = None,
) -> dict:
    """Edit a regular page snippet through Odoo's protected ir.ui.view.save API."""
    if snippet == "o_header":
        raise ValueError("use edit_header to edit header options and slots")
    if snippet == "o_footer":
        raise ValueError("use edit_footer to edit footer blocks and options")
    if snippet.startswith("o_mega_menu_"):
        raise ValueError("use edit_mega_menu to edit mega menus")
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    if page is None:
        raise ValueError("page_id or page_url is required")
    with context._editor_lock(website, url, database):
        catalog = context._render_snippet_catalog(website, database)
        target_el, save_page = context._open_editable_target(
            snippet, occurrence, item, page, website, database
        )
        result = _apply_element_mutations(
            catalog,
            target_el,
            render_template_fn=context._template_renderer(website, database),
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
        save_page()
        result.update({"snippet": snippet, "occurrence": occurrence, "saved": True})
    return {
        "website_id": website,
        "page_id": page["id"],
        "page_url": url,
        **result,
    }


@tool_name("remove_snippet")
@odoo_versions("18.0")
def remove_snippet(
    snippet: str,
    occurrence: SnippetOccurrence,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Remove a regular page or footer block through Odoo's editor save API."""
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    if snippet == "o_header" or snippet.startswith("o_mega_menu_"):
        raise ValueError("header and mega-menu regions cannot be removed with remove_snippet")
    if snippet != "o_footer" and page is None:
        raise ValueError("page_id or page_url is required")
    with context._editor_lock(website, url, database):
        selected, save_target = context._open_editable_target(
            snippet, occurrence, None, page, website, database
        )
        parent = selected.getparent()
        if parent is None:
            raise ValueError("the selected snippet has no parent")
        parent.remove(selected)
        save_target()
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "occurrence": occurrence,
        "removed": True,
    }
