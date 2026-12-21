"""Website/page target resolution and ir.ui.view lookup and persistence."""

from __future__ import annotations

from typing import Any

from ..api import page_wrap, parse_view_arch, serialize_view
from . import rpc


def resolve_website_id(website_id: int | None, database: str | None) -> int:
    if website_id is not None:
        if website_id < 1:
            raise ValueError("website_id must be a positive integer")
        rpc.read_one("website", website_id, ["id"], database)
        return website_id
    records = rpc.call(
        "website",
        "search_read",
        [[]],
        {"fields": ["id"], "limit": 1, "order": "id"},
        database,
    )
    if not records:
        raise ValueError("the database has no website")
    return int(records[0]["id"])


def page_record(
    page_id: int | None,
    page_url: str | None,
    website_id: int | None,
    database: str | None,
) -> dict:
    fields = [
        "id",
        "name",
        "url",
        "website_id",
        "view_id",
        "website_published",
        "website_indexed",
        "date_publish",
        "header_visible",
        "footer_visible",
        "header_overlay",
        "header_color",
        "header_text_color",
        "visibility",
        "website_meta_title",
        "website_meta_description",
        "website_meta_keywords",
        "website_meta_og_img",
    ]
    if page_id is not None:
        if page_id < 1:
            raise ValueError("page_id must be a positive integer")
        return rpc.read_one("website.page", page_id, fields, database)
    if not page_url:
        raise ValueError("provide page_id or page_url")
    normalized = "/" + page_url.lstrip("/")
    if normalized != "/" and normalized.endswith("/"):
        normalized = normalized[:-1]
    domain: list[Any] = [("url", "=", normalized)]
    if website_id is not None:
        domain += ["|", ("website_id", "=", website_id), ("website_id", "=", False)]
    records = rpc.call(
        "website.page",
        "search_read",
        [domain],
        {"fields": fields, "limit": 20, "order": "website_id desc, id"},
        database,
    )
    if not records:
        raise ValueError(f"website page {normalized!r} was not found")
    if website_id is None and len(records) > 1:
        distinct_websites = {
            rpc.m2o_id(rec.get("website_id"))
            for rec in records
            if rpc.m2o_id(rec.get("website_id")) is not None
        }
        specific = [rec for rec in records if rpc.m2o_id(rec.get("website_id")) is not None]
        if len(distinct_websites) == 1 and len(specific) == 1:
            return specific[0]
        matching = [(rec["id"], rpc.m2o_id(rec.get("website_id"))) for rec in records]
        raise ValueError(
            f"multiple pages use {normalized!r}; provide website_id or page_id "
            f"(matching (page_id, website_id): {matching})"
        )
    return records[0]


def refresh_cow_page(
    page: dict | None,
    website_id: int,
    page_url: str,
    database: str | None,
) -> dict | None:
    """Re-resolve website.page after ir.ui.view.save in case Copy-on-Write forked a shared page."""
    if page is None or "website_id" not in page or rpc.m2o_id(page.get("website_id")) is not None:
        return page
    try:
        return page_record(None, page_url, website_id, database)
    except ValueError:
        return page


def editor_target(
    page_id: int | None,
    page_url: str | None,
    website_id: int | None,
    database: str | None,
) -> tuple[int, str, dict | None]:
    page = None
    if page_id is not None or page_url is not None:
        page = page_record(page_id, page_url, website_id, database)
        page_website_id = rpc.m2o_id(page.get("website_id"))
        if website_id is not None and page_website_id not in (None, website_id):
            raise ValueError("the selected page belongs to a different website")
        website_id = page_website_id or website_id
    resolved_website_id = resolve_website_id(website_id, database)
    if page is not None:
        return resolved_website_id, page["url"], page
    website = rpc.read_one("website", resolved_website_id, ["homepage_url"], database)
    return resolved_website_id, website.get("homepage_url") or "/", None


def find_website_view_by_key(key: str, website_id: int, database: str | None) -> dict:
    records = rpc.call(
        "ir.ui.view",
        "search_read",
        [[
            ("key", "=", key),
            "|",
            ("website_id", "=", website_id),
            ("website_id", "=", False),
        ]],
        {
            "fields": ["id", "key", "arch", "website_id", "active"],
            "limit": 10,
            "order": "website_id desc, id desc",
        },
        database,
    )
    if not records:
        raise ValueError(f"Odoo view {key!r} was not found")
    specific = next((r for r in records if rpc.m2o_id(r.get("website_id")) == website_id), None)
    return specific or records[0]


def filter_active_website_views(records: list[dict], website_id: int) -> list[dict]:
    """Deduplicate ir.ui.view records by key (preferring website_id) and keep active ones."""
    specific_by_key: dict[str, dict] = {}
    generic_by_key: dict[str, dict] = {}
    ordered_keys: list[str] = []
    for rec in records:
        rec_key = str(rec.get("key") or f"__id_{rec['id']}")
        rec_website_id = rpc.m2o_id(rec.get("website_id"))
        if rec_website_id not in (None, website_id):
            continue
        if rec_key not in ordered_keys:
            ordered_keys.append(rec_key)
        if rec_website_id == website_id:
            specific_by_key.setdefault(rec_key, rec)
        else:
            generic_by_key.setdefault(rec_key, rec)
    resolved: list[dict] = []
    for key in ordered_keys:
        selected = specific_by_key.get(key) or generic_by_key[key]
        if selected.get("active", True):
            resolved.append(selected)
    return resolved


def search_active_views_by_keys(
    keys: list[str] | tuple[str, ...],
    website_id: int,
    database: str | None,
    *,
    fields: list[str],
) -> list[dict]:
    if not keys:
        return []
    records = rpc.call(
        "ir.ui.view",
        "search_read",
        [[
            ("key", "in", list(keys)),
            "|",
            ("website_id", "=", website_id),
            ("website_id", "=", False),
        ]],
        {
            "fields": fields,
            "limit": max(20, len(keys) * 4),
            "order": "website_id desc, id desc",
            "context": {"active_test": False, "website_id": website_id},
        },
        database,
    )
    return filter_active_website_views(records, website_id)


def page_view_arch(page: dict, database: str | None) -> tuple[int, Any]:
    view_id = rpc.m2o_id(page.get("view_id"))
    if view_id is None:
        raise ValueError(f"website page {page.get('id')} has no associated view")
    view = rpc.read_one("ir.ui.view", view_id, ["arch"], database)
    return view_id, parse_view_arch(view["arch"])


def save_page_view(
    view_id: int,
    root: Any,
    website_id: int,
    database: str | None,
) -> None:
    rpc.call_ui_void(
        "ir.ui.view",
        "save",
        [view_id],
        {
            "value": serialize_view(page_wrap(root)),
            "xpath": "//*[@id='wrap']",
            "context": {"website_id": website_id, "delay_translations": False},
        },
        database,
    )


def save_view_section(
    view_id: int,
    element: Any,
    xpath: str,
    website_id: int,
    database: str | None,
) -> None:
    rpc.call_ui_void(
        "ir.ui.view",
        "save",
        [view_id],
        {
            "value": serialize_view(element),
            "xpath": xpath,
            "context": {"website_id": website_id, "delay_translations": False},
        },
        database,
    )
