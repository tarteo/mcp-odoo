"""Odoo 18 website customize-option inspection and application MCP tools."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..api import apply_local_customize_options, customize_option_definitions
from ..services import catalog, customize, regions, rpc, views
from .params import ItemParam, PageId, PageUrl, SnippetOccurrence, WebsiteId

_REGION_TAGS = {"o_header": "header", "o_footer": "footer"}


@tool_name("list_customize_options")
@odoo_versions("18.0")
def list_customize_options(
    snippet: Annotated[
        str | None,
        Field(
            description=(
                "Snippet key to inspect. Use o_header for header template/options, o_footer for footer options, "
                "or an o_mega_menu_<id> key from list_page_snippets; omit for global theme controls."
            ),
        ),
    ] = None,
    occurrence: SnippetOccurrence = 0,
    item: ItemParam = None,
    search: Annotated[str | None, Field(description="Filter option ID, label, or section.")] = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """List Odoo editor option definitions from the rendered protected snippet API."""
    website, url, page = views.editor_target(page_id, page_url, website_id, database)
    catalog_doc = catalog.render_snippet_catalog(website, database)
    region = _REGION_TAGS.get(snippet or "")
    if snippet is None or (region is not None and item is None):
        options = customize.global_customize_definitions(catalog_doc)
        if region is not None:
            options = [opt for opt in options if region in str(opt.get("selector", ""))]
            try:
                live_region = regions.synthetic_region_element(region, website, database)
            except Exception:
                live_region = None
            if live_region is not None:
                existing_ids = {opt["id"] for opt in options}
                options.extend(
                    customize.live_region_local_options(catalog_doc, live_region, existing_ids)
                )
    else:
        target_el, _ = regions.open_editable_target(
            snippet, occurrence, item, page, website, database
        )
        options = customize_option_definitions(catalog_doc, target_el)
    if search:
        needle = search.casefold()
        options = [
            option
            for option in options
            if needle in str(option.get("id", "")).casefold()
            or needle in str(option.get("label", "")).casefold()
            or needle in str(option.get("section", "")).casefold()
        ]
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "occurrence": occurrence,
        "item": item,
        "options": options,
    }


@tool_name("apply_customize_options")
@odoo_versions("18.0")
def apply_customize_options(
    options: Annotated[
        dict[str, Any],
        Field(
            description=(
                "Option IDs and values returned by list_customize_options. A single-choice "
                "website view/asset toggle may be set to false to disable that customization."
            ),
        ),
    ],
    snippet: Annotated[
        str | None,
        Field(
            description=(
                "Snippet/region key. Use o_header for header customization, o_footer for footer customization, "
                "or an o_mega_menu_<id> key from list_page_snippets; omit for global theme controls."
            ),
        ),
    ] = None,
    occurrence: SnippetOccurrence = 0,
    item: ItemParam = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Apply Odoo editor customization metadata through protected model/web APIs."""
    if not options:
        raise ValueError("options must not be empty")
    website, url, page = views.editor_target(page_id, page_url, website_id, database)
    catalog_doc = catalog.render_snippet_catalog(website, database)
    render_fn = catalog.template_renderer(website, database)
    region = _REGION_TAGS.get(snippet or "")
    with rpc.editor_lock(website, url, database):
        if snippet is None:
            applied = customize.apply_global_customize_options(
                catalog_doc, options, website, database
            )
        elif region is not None and item is None:
            applied = customize.apply_region_customize_options(
                region,
                catalog_doc,
                options,
                website,
                database,
                page_url=url,
                render_template_fn=render_fn,
            )
        else:
            target_el, save_target = regions.open_editable_target(
                snippet, occurrence, item, page, website, database
            )
            applied = apply_local_customize_options(
                catalog_doc, target_el, options, render_template_fn=render_fn
            )
            save_target()
            if snippet != "o_footer" and not snippet.startswith("o_mega_menu_"):
                page = views.refresh_cow_page(page, website, url, database)
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "applied": applied,
        "saved": True,
    }
