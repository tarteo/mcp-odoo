"""Odoo 18 website language resolution and formatting helpers."""

from __future__ import annotations

from typing import Any

from . import rpc

LANG_FIELDS = ["id", "name", "code", "url_code", "active"]


def lang_summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(record["id"]),
        "name": record["name"],
        "code": record["code"],
        "url_code": record.get("url_code") or "",
        "active": bool(record.get("active")),
    }


def resolve_website_lang(identifier: object, database: str | None) -> dict[str, Any]:
    if isinstance(identifier, bool):
        raise ValueError("language must be a language code, name, or positive integer ID")
    ctx = {"context": {"active_test": False}}
    if isinstance(identifier, int):
        if identifier < 1:
            raise ValueError("language ID must be a positive integer")
        records = rpc.call(
            "res.lang",
            "search_read",
            [[("id", "=", identifier)]],
            {"fields": LANG_FIELDS, "limit": 1, **ctx},
            database,
        )
        if not records:
            raise ValueError(f"language ID {identifier} was not found in Odoo")
        return records[0]
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("language must be a non-empty string or positive integer ID")
    needle = identifier.strip()
    for field, op in (("code", "="), ("url_code", "="), ("name", "=ilike")):
        records = rpc.call(
            "res.lang",
            "search_read",
            [[(field, op, needle)]],
            {"fields": LANG_FIELDS, "limit": 5, **ctx},
            database,
        )
        if len(records) == 1:
            return records[0]
        if len(records) > 1:
            matches = ", ".join(f"{rec['name']} ({rec['code']})" for rec in records)
            raise ValueError(f"language {needle!r} matched multiple languages: {matches}")
    raise ValueError(f"language {needle!r} was not found in Odoo")


def require_active_lang(identifier: object, database: str | None) -> dict[str, Any]:
    lang = resolve_website_lang(identifier, database)
    if not lang.get("active"):
        raise ValueError(
            f"language {lang['name']!r} ({lang['code']}) is not active in Odoo; "
            "call activate_language first"
        )
    return lang


def read_website_languages(
    website: dict[str, Any], database: str | None
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    lang_ids = [int(lid) for lid in (website.get("language_ids") or [])]
    default_id = rpc.m2o_id(website.get("default_lang_id"))
    all_ids = list(lang_ids)
    if default_id is not None and default_id not in all_ids:
        all_ids.append(default_id)
    if not all_ids:
        return [], None
    rows = rpc.call(
        "res.lang",
        "read",
        [all_ids],
        {"fields": LANG_FIELDS, "context": {"active_test": False}},
        database,
    )
    by_id = {int(row["id"]): lang_summary(row) for row in (rows or [])}
    languages = [
        {**by_id[lid], "is_default": lid == default_id}
        for lid in lang_ids
        if lid in by_id
    ]
    default_lang = by_id.get(default_id) if default_id is not None else None
    return languages, default_lang
