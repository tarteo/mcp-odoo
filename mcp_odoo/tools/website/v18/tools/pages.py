"""Odoo 18 website page lifecycle and SEO tools."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..services import rpc, views
from .params import PageId, PageUrl, WebsiteId


@tool_name("list_pages")
@odoo_versions("18.0")
def list_pages(
    website_id: WebsiteId = None,
    search: str | None = None,
    limit: int = 100,
    database: Database = None,
) -> dict:
    """List website pages and publication state for use by page and snippet tools."""
    if limit < 1 or limit > 500:
        raise ValueError("limit must be between 1 and 500")
    resolved = views.resolve_website_id(website_id, database)
    domain: list[Any] = ["|", ("website_id", "=", resolved), ("website_id", "=", False)]
    if search:
        domain += ["|", ("name", "ilike", search), ("url", "ilike", search)]
    pages = rpc.call(
        "website.page",
        "search_read",
        [domain],
        {
            "fields": [
                "id",
                "name",
                "url",
                "website_id",
                "website_published",
                "website_indexed",
                "is_in_menu",
                "header_visible",
                "footer_visible",
            ],
            "limit": limit,
            "order": "website_id desc, url",
        },
        database,
    )
    return {"website_id": resolved, "pages": pages}


@tool_name("create_page")
@odoo_versions("18.0")
def create_page(
    name: Annotated[
        str,
        Field(description="Page name. Odoo slugifies it into the initial URL as the New Page dialog does."),
    ],
    website_id: WebsiteId = None,
    add_menu: bool = False,
    published: bool = False,
    template: Annotated[
        str,
        Field(description="Odoo page template XML ID. Defaults to the blank website page template."),
    ] = "website.default_page",
    database: Database = None,
) -> dict:
    """Create a website page through website.new_page; snippets are added later with insert_snippet rather than raw arch HTML."""
    if not name.strip():
        raise ValueError("name must not be empty")
    resolved = views.resolve_website_id(website_id, database)
    result = rpc.call_public(
        "website",
        "new_page",
        None,
        {
            "name": name.strip(),
            "add_menu": add_menu,
            "template": template,
            "page_values": {"website_id": resolved},
            "context": {"website_id": resolved},
        },
        database,
    )
    if not isinstance(result, dict) or "page_id" not in result:
        raise ValueError("Odoo did not return the created website page")
    page_id = int(result["page_id"])
    if published:
        page = rpc.read_one("website.page", page_id, ["website_published"], database)
        if not page["website_published"]:
            rpc.call_public(
                "website.page",
                "website_publish_button",
                [page_id],
                {"context": {"website_id": resolved}},
                database,
            )
    page = rpc.read_one(
        "website.page",
        page_id,
        ["id", "name", "url", "website_id", "view_id", "website_published"],
        database,
    )
    return {"website_id": resolved, "page": page}


@tool_name("edit_page")
@odoo_versions("18.0")
def edit_page(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    name: str | None = None,
    url: str | None = None,
    database: Database = None,
) -> dict:
    """Edit a website page's name and URL; page content remains snippet-only."""
    page = views.page_record(page_id, page_url, website_id, database)
    values: dict[str, Any] = {}
    for key, value in {"name": name, "url": url}.items():
        if value is not None:
            values[key] = value
    if not values:
        raise ValueError("provide at least one page property to edit")
    rpc.call("website.page", "write", [[page["id"]], values], {}, database)
    updated = views.page_record(int(page["id"]), None, website_id, database)
    return {"page": updated}


@tool_name("delete_page")
@odoo_versions("18.0")
def delete_page(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    allow_homepage: Annotated[
        bool,
        Field(description="Allow deleting the website's homepage. Defaults to False."),
    ] = False,
    database: Database = None,
) -> dict:
    """Delete a website page through website.page.unlink with Copy-On-Unlink website context."""
    page = views.page_record(page_id, page_url, website_id, database)
    page_website_id = rpc.m2o_id(page.get("website_id"))
    if website_id is not None and page_website_id not in (None, website_id):
        raise ValueError("the selected page belongs to a different website")
    resolved_website_id = views.resolve_website_id(page_website_id or website_id, database)
    website = rpc.read_one("website", resolved_website_id, ["homepage_url"], database)
    homepage_url = (website.get("homepage_url") or "/").rstrip("/") or "/"
    if not allow_homepage and page["url"] == homepage_url:
        raise ValueError(
            f"refusing to delete homepage {homepage_url!r}; pass allow_homepage=True to confirm"
        )
    deleted_page = {
        "id": int(page["id"]),
        "name": page.get("name"),
        "url": page["url"],
        "website_id": page.get("website_id"),
    }
    with rpc.editor_lock(resolved_website_id, page["url"], database):
        rpc.call(
            "website.page",
            "unlink",
            [[deleted_page["id"]]],
            {"context": {"website_id": resolved_website_id}},
            database,
        )
    return {
        "deleted": True,
        "website_id": resolved_website_id,
        "page": deleted_page,
    }


def _set_page_published(
    published: bool,
    page_id: int | None,
    page_url: str | None,
    website_id: int | None,
    database: str | None,
) -> dict:
    page = views.page_record(page_id, page_url, website_id, database)
    current = bool(page["website_published"])
    if current != published:
        rpc.call_public(
            "website.page",
            "website_publish_button",
            [int(page["id"])],
            {
                "context": {
                    "website_id": (
                        rpc.m2o_id(page.get("website_id"))
                        or website_id
                        or views.resolve_website_id(None, database)
                    )
                }
            },
            database,
        )
    page = rpc.read_one(
        "website.page",
        int(page["id"]),
        ["id", "name", "url", "website_id", "website_published", "website_url"],
        database,
    )
    return {"page": page, "published": bool(page["website_published"])}


@tool_name("publish_page")
@odoo_versions("18.0")
def publish_page(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Publish a page using Odoo's website_publish_button behavior."""
    return _set_page_published(True, page_id, page_url, website_id, database)


@tool_name("unpublish_page")
@odoo_versions("18.0")
def unpublish_page(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Unpublish a page using Odoo's website_publish_button behavior."""
    return _set_page_published(False, page_id, page_url, website_id, database)


@tool_name("optimize_seo")
@odoo_versions("18.0")
def optimize_seo(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    title: str | None = None,
    description: str | None = None,
    keywords: str | list[str] | None = None,
    social_image_url: str | None = None,
    indexed: bool | None = None,
    database: Database = None,
) -> dict:
    """Apply explicit SEO dialog fields to a page: title, description, keywords, social image, and indexing."""
    page = views.page_record(page_id, page_url, website_id, database)
    values: dict[str, Any] = {}
    if title is not None:
        values["website_meta_title"] = title
    if description is not None:
        values["website_meta_description"] = description
    if keywords is not None:
        values["website_meta_keywords"] = (
            ", ".join(keywords) if isinstance(keywords, list) else keywords
        )
    if social_image_url is not None:
        values["website_meta_og_img"] = social_image_url
    if indexed is not None:
        values["website_indexed"] = indexed
    if not values:
        raise ValueError("provide at least one SEO field")
    rpc.call("website.page", "write", [[page["id"]], values], {}, database)
    updated = rpc.read_one(
        "website.page",
        int(page["id"]),
        [
            "id",
            "name",
            "url",
            "website_meta_title",
            "website_meta_description",
            "website_meta_keywords",
            "website_meta_og_img",
            "website_indexed",
        ],
        database,
    )
    return {"page": updated, "applied_fields": sorted(values)}
