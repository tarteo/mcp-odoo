"""RPC-bound wrappers for Odoo 18 QWeb snippet catalog and template rendering."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..api import catalog as api_catalog
from . import rpc


def clear_catalog_cache(website_id: int | None = None) -> None:
    api_catalog.clear_catalog_cache(website_id)


def template_renderer(website_id: int, database: str | None) -> Callable[[str], Any]:
    db = rpc.resolved_database(database)
    return lambda key: api_catalog.render_template(rpc.call, db, website_id, key)


def render_snippet_catalog(website_id: int, database: str | None) -> Any:
    return api_catalog.render_snippet_catalog(
        rpc.call,
        rpc.cfg().instance.url,
        rpc.resolved_database(database),
        website_id,
    )


def list_snippets(
    website_id: int,
    database: str | None,
    *,
    search: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    return api_catalog.list_snippets(
        rpc.call,
        rpc.cfg().instance.url,
        rpc.resolved_database(database),
        website_id,
        search=search,
        limit=limit,
    )


def snippet_source_from_catalog(
    catalog_doc: Any,
    snippet: str,
    website_id: int,
    database: str | None,
) -> Any:
    return api_catalog.snippet_source_from_catalog(
        catalog_doc,
        snippet,
        render_template_fn=template_renderer(website_id, database),
    )
