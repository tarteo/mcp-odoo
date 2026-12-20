"""Odoo 18 website language management tools."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from . import context
from .context import WebsiteId

_LANG_FIELDS = ["id", "name", "code", "url_code", "active"]


def _lang_summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(record["id"]),
        "name": record["name"],
        "code": record["code"],
        "url_code": record.get("url_code") or "",
        "active": bool(record.get("active")),
    }


def _resolve_website_lang(identifier: object, database: str | None) -> dict[str, Any]:
    if isinstance(identifier, bool):
        raise ValueError("language must be a language code, name, or positive integer ID")
    ctx = {"context": {"active_test": False}}
    if isinstance(identifier, int):
        if identifier < 1:
            raise ValueError("language ID must be a positive integer")
        records = context._call(
            "res.lang",
            "search_read",
            [[("id", "=", identifier)]],
            {"fields": _LANG_FIELDS, "limit": 1, **ctx},
            database,
        )
        if not records:
            raise ValueError(f"language ID {identifier} was not found in Odoo")
        return records[0]
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("language must be a non-empty string or positive integer ID")
    needle = identifier.strip()
    for field, op in (("code", "="), ("url_code", "="), ("name", "=ilike")):
        records = context._call(
            "res.lang",
            "search_read",
            [[(field, op, needle)]],
            {"fields": _LANG_FIELDS, "limit": 5, **ctx},
            database,
        )
        if len(records) == 1:
            return records[0]
        if len(records) > 1:
            matches = ", ".join(f"{rec['name']} ({rec['code']})" for rec in records)
            raise ValueError(f"language {needle!r} matched multiple languages: {matches}")
    raise ValueError(f"language {needle!r} was not found in Odoo")


def _require_active_lang(identifier: object, database: str | None) -> dict[str, Any]:
    lang = _resolve_website_lang(identifier, database)
    if not lang.get("active"):
        raise ValueError(
            f"language {lang['name']!r} ({lang['code']}) is not active in Odoo; "
            "call activate_language first"
        )
    return lang


def _read_website_languages(
    website: dict[str, Any], database: str | None
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    lang_ids = [int(lid) for lid in (website.get("language_ids") or [])]
    default_id = context._m2o_id(website.get("default_lang_id"))
    all_ids = list(lang_ids)
    if default_id is not None and default_id not in all_ids:
        all_ids.append(default_id)
    if not all_ids:
        return [], None
    rows = context._call(
        "res.lang",
        "read",
        [all_ids],
        {"fields": _LANG_FIELDS, "context": {"active_test": False}},
        database,
    )
    by_id = {int(row["id"]): _lang_summary(row) for row in (rows or [])}
    languages = [
        {**by_id[lid], "is_default": lid == default_id}
        for lid in lang_ids
        if lid in by_id
    ]
    default_lang = by_id.get(default_id) if default_id is not None else None
    return languages, default_lang


@tool_name("list_languages")
@odoo_versions("18.0")
def list_languages(
    website_id: WebsiteId = None,
    include_inactive: Annotated[
        bool,
        Field(description="Include inactive Odoo languages that must be activated via activate_language before adding."),
    ] = False,
    database: Database = None,
) -> dict:
    """List languages enabled on the website, the default language, and available Odoo languages."""
    resolved = context._resolve_website_id(website_id, database)
    website = context._read_one(
        "website",
        resolved,
        ["id", "name", "language_ids", "default_lang_id"],
        database,
    )
    website_lang_ids = [int(lid) for lid in (website.get("language_ids") or [])]
    website_lang_set = set(website_lang_ids)
    default_id = context._m2o_id(website.get("default_lang_id"))

    search_kwargs: dict[str, Any] = {"fields": _LANG_FIELDS, "order": "active desc, name"}
    if include_inactive:
        search_kwargs["context"] = {"active_test": False}
    available_rows = context._call("res.lang", "search_read", [[]], search_kwargs, database) or []
    by_id = {int(row["id"]): _lang_summary(row) for row in available_rows}

    missing_ids = [lid for lid in [*website_lang_ids, *([default_id] if default_id else [])] if lid not in by_id]
    if missing_ids:
        extra_rows = context._call(
            "res.lang",
            "read",
            [missing_ids],
            {"fields": _LANG_FIELDS, "context": {"active_test": False}},
            database,
        ) or []
        for row in extra_rows:
            by_id[int(row["id"])] = _lang_summary(row)

    website_languages = [
        {**by_id[lid], "is_default": lid == default_id}
        for lid in website_lang_ids
        if lid in by_id
    ]
    available_languages = [
        {
            **_lang_summary(row),
            "on_website": int(row["id"]) in website_lang_set,
            "is_default": int(row["id"]) == default_id,
        }
        for row in available_rows
    ]
    return {
        "website_id": resolved,
        "default_language": by_id.get(default_id) if default_id is not None else None,
        "website_languages": website_languages,
        "available_languages": available_languages,
    }


@tool_name("add_language")
@odoo_versions("18.0")
def add_language(
    language: Annotated[
        str | int,
        Field(description="Active language code (for example 'fr_FR'), URL code, name, or res.lang ID to add."),
    ],
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Add an already-active Odoo language to the selected website."""
    resolved = context._resolve_website_id(website_id, database)
    lang = _require_active_lang(language, database)
    lang_id = int(lang["id"])
    website = context._read_one("website", resolved, ["id", "language_ids", "default_lang_id"], database)
    existing_ids = [int(lid) for lid in (website.get("language_ids") or [])]

    added = lang_id not in existing_ids
    if added:
        context._call(
            "website",
            "write",
            [[resolved], {"language_ids": [[4, lang_id, 0]]}],
            {},
            database,
        )
        website = context._read_one("website", resolved, ["id", "language_ids", "default_lang_id"], database)

    languages, default_lang = _read_website_languages(website, database)
    return {
        "website_id": resolved,
        "added": added,
        "language": _lang_summary(lang),
        "default_language": default_lang,
        "languages": languages,
    }


@tool_name("remove_language")
@odoo_versions("18.0")
def remove_language(
    language: Annotated[
        str | int,
        Field(description="Language code (for example 'fr_FR'), URL code, name, or res.lang ID to remove from the website."),
    ],
    default_language: Annotated[
        str | int | None,
        Field(description="Replacement default language code, URL code, name, or ID; required when removing the current default language."),
    ] = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Remove a language from the selected website, guarding the last and default languages."""
    resolved = context._resolve_website_id(website_id, database)
    lang = _resolve_website_lang(language, database)
    lang_id = int(lang["id"])
    website = context._read_one("website", resolved, ["id", "language_ids", "default_lang_id"], database)
    existing_ids = [int(lid) for lid in (website.get("language_ids") or [])]
    if lang_id not in existing_ids:
        raise ValueError(f"language {lang['code']!r} is not enabled on website {resolved}")
    remaining_ids = [lid for lid in existing_ids if lid != lang_id]
    if not remaining_ids:
        raise ValueError("cannot remove the website's only remaining language")

    current_default_id = context._m2o_id(website.get("default_lang_id"))
    write_vals: dict[str, Any] = {"language_ids": [[3, lang_id, 0]]}
    if default_language is not None:
        new_default = _require_active_lang(default_language, database)
        new_default_id = int(new_default["id"])
        if new_default_id not in remaining_ids:
            raise ValueError(
                f"new default language {new_default['code']!r} must be one of the remaining website languages"
            )
        write_vals["default_lang_id"] = new_default_id
    elif current_default_id == lang_id:
        raise ValueError(
            f"cannot remove current default language {lang['code']!r} without providing default_language"
        )

    context._call("website", "write", [[resolved], write_vals], {}, database)
    updated_website = context._read_one(
        "website",
        resolved,
        ["id", "language_ids", "default_lang_id"],
        database,
    )
    languages, default_lang = _read_website_languages(updated_website, database)
    return {
        "website_id": resolved,
        "removed": _lang_summary(lang),
        "default_language": default_lang,
        "languages": languages,
    }
