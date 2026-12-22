"""Odoo 18 website snippet catalog, inspection, insertion, editing, and removal tools."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..api import (
    extract_snippet_spacing,
    find_repeatable_item,
    insert_child_at,
    insert_snippet_element,
    snippet_descriptions,
    snippet_descriptions_from_element,
)
from ..services import catalog, mutations, regions, rpc, views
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
    PageId,
    PageUrl,
    RemoveItemsParam,
    SnippetOccurrence,
    SpacingParam,
    TextAlignParam,
    TextClassesParam,
    TextsParam,
    TextStylesParam,
    TextTagsParam,
    WebsiteId,
)


@tool_name("list_snippets")
@odoo_versions("18.0")
def list_snippets(
    search: Annotated[
        str | None, Field(description="Filter by snippet title, technical key, or group.")
    ] = None,
    limit: Annotated[int, Field(description="Maximum snippets to return.")] = 500,
    website_id: WebsiteId = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    database: Database = None,
) -> dict:
    """List the blocks currently exposed by the Odoo 18 website editor, including grouped blocks and installable categories."""
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    website, url, page = views.editor_target(page_id, page_url, website_id, database)
    snippets = catalog.list_snippets(website, database, search=search, limit=limit)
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
    start_index: int = 0,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for slot in regions.discover_structural_slots(region, website, database):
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
        Field(
            description="Region to inspect: regular page blocks (default), header slots, footer blocks/slots, or a mega menu."
        ),
    ] = "page",
    menu_id: Annotated[
        int | None,
        Field(description="website.menu record ID when region is 'mega_menu'."),
    ] = None,
    database: Database = None,
) -> dict:
    """List page or structural region blocks with semantic IDs, spacing, visibility, and text/link formatting."""
    website, url, page = views.editor_target(page_id, page_url, website_id, database)
    if region == "header":
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "header",
            "snippets": _describe_structural_slots("header", website, database),
        }
    if region == "footer":
        _, _, footer_el = regions.active_footer_view(website, database)
        blocks: list[dict[str, Any]] = []
        for idx, block in enumerate(regions.footer_snippets(footer_el)):
            desc = snippet_descriptions_from_element(block)
            desc["snippet_key"] = block.get("data-snippet")
            desc["key"] = "o_footer"
            desc["occurrence"] = idx
            desc["page_index"] = idx
            desc["region"] = "footer"
            blocks.append(desc)
        blocks.extend(
            _describe_structural_slots("footer", website, database, start_index=len(blocks))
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
        record = rpc.read_one(
            "website.menu",
            menu_id,
            ["id", "name", "mega_menu_content", "mega_menu_classes"],
            database,
        )
        selected = regions.mega_menu_root(
            record.get("mega_menu_content") or "",
            record.get("mega_menu_classes") or "",
        )
        desc = snippet_descriptions_from_element(selected)
        section_el = next(
            (c for c in selected if isinstance(c.tag, str) and c.tag.casefold() == "section"),
            None,
        )
        if section_el is not None:
            section_spacing = extract_snippet_spacing(section_el)
            if section_spacing:
                desc["spacing"] = section_spacing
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
    _, root = views.page_view_arch(page, database)
    return {
        "website_id": website,
        "page_id": page["id"],
        "page_url": url,
        "snippets": snippet_descriptions(root),
    }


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
    snippet: Annotated[
        str,
        Field(description="Snippet technical key from list_snippets, for example s_instagram_page."),
    ],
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
        Field(
            description="Optional repeatable item or column ID (e.g. item_0 or col_0) inside target_snippet when placement='inside'."
        ),
    ] = None,
    position: Annotated[
        int | None,
        Field(
            description="Zero-based insertion position (top-level or inside target container); omitted appends."
        ),
    ] = None,
    options: OptionsParam = None,
    texts: TextsParam = None,
    links: LinksParam = None,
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
    link_classes: LinkClassesParam = None,
    database: Database = None,
) -> dict:
    """Insert an Odoo-rendered snippet at a semantic location and save it through protected APIs."""
    _validate_placement(placement, target_snippet, position)
    if target_occurrence < 0:
        raise ValueError("target_occurrence must not be negative")
    if position is not None and position < 0:
        raise ValueError("position must not be negative")
    website, url, page = views.editor_target(page_id, page_url, website_id, database)
    is_footer_insert = target_snippet == "o_footer" and placement == "inside"
    if page is None and not is_footer_insert:
        raise ValueError("page_id or page_url is required")
    with rpc.editor_lock(website, url, database):
        catalog_doc = catalog.render_snippet_catalog(website, database)
        source = catalog.snippet_source_from_catalog(catalog_doc, snippet, website, database)
        if is_footer_insert:
            footer_view_id, _, footer_el = regions.active_footer_view(website, database)
            container = footer_el
            if target_item is not None:
                blocks = regions.footer_snippets(footer_el)
                if target_occurrence >= len(blocks):
                    raise ValueError(f"footer snippet occurrence {target_occurrence} was not found")
                container = find_repeatable_item(blocks[target_occurrence], target_item)
            insert_child_at(container, source, position)
            inserted = source
            occurrence = len(regions.footer_snippets(footer_el)) - 1
            save_fn = lambda: views.save_view_section(
                footer_view_id, footer_el, "//div[@id='footer']", website, database
            )
            meta = {
                "snippet": "o_footer",
                "inserted_snippet": snippet,
                "occurrence": occurrence,
                "saved": True,
            }
        else:
            view_id, root = views.page_view_arch(page, database)
            inserted, occurrence = insert_snippet_element(
                root,
                source,
                placement,
                target_snippet,
                target_occurrence,
                position,
                catalog_doc,
                target_item=target_item,
            )
            save_fn = lambda: views.save_page_view(view_id, root, website, database)
            meta = {"snippet": snippet, "occurrence": occurrence, "saved": True}
        result = mutations.apply_element_mutations(
            catalog_doc,
            inserted,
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
            spacing=spacing,
            text_align=text_align,
            text_classes=text_classes,
            text_styles=text_styles,
            text_tags=text_tags,
        )
        save_fn()
        if not is_footer_insert:
            page = views.refresh_cow_page(page, website, url, database)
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
    icons: IconsParam = None,
    duplicate_items: DuplicateItemsParam = None,
    remove_items: RemoveItemsParam = None,
    device_visibility: DeviceVisibilityParam = None,
    spacing: SpacingParam = None,
    text_align: TextAlignParam = None,
    text_classes: TextClassesParam = None,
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
    website, url, page = views.editor_target(page_id, page_url, website_id, database)
    if page is None:
        raise ValueError("page_id or page_url is required")
    with rpc.editor_lock(website, url, database):
        catalog_doc = catalog.render_snippet_catalog(website, database)
        target_el, save_page = regions.open_editable_target(
            snippet, occurrence, item, page, website, database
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
            spacing=spacing,
            text_align=text_align,
            text_classes=text_classes,
            text_styles=text_styles,
            text_tags=text_tags,
        )
        save_page()
        page = views.refresh_cow_page(page, website, url, database)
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
    website, url, page = views.editor_target(page_id, page_url, website_id, database)
    if snippet == "o_header" or snippet.startswith("o_mega_menu_"):
        raise ValueError("header and mega-menu regions cannot be removed with remove_snippet")
    if snippet != "o_footer" and page is None:
        raise ValueError("page_id or page_url is required")
    with rpc.editor_lock(website, url, database):
        selected, save_target = regions.open_editable_target(
            snippet, occurrence, None, page, website, database
        )
        parent = selected.getparent()
        if parent is None:
            raise ValueError("the selected snippet has no parent")
        parent.remove(selected)
        save_target()
        if snippet != "o_footer":
            page = views.refresh_cow_page(page, website, url, database)
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "occurrence": occurrence,
        "removed": True,
    }
