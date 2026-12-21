"""Odoo 18 website language management tools."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..services import languages, rpc, views
from .params import WebsiteId


@tool_name("list_languages")
@odoo_versions("18.0")
def list_languages(
    website_id: WebsiteId = None,
    include_inactive: Annotated[
        bool,
        Field(
            description="Include inactive Odoo languages that must be activated via activate_language before adding."
        ),
    ] = False,
    database: Database = None,
) -> dict:
    """List languages enabled on the website, the default language, and available Odoo languages."""
    resolved = views.resolve_website_id(website_id, database)
    website = rpc.read_one(
        "website",
        resolved,
        ["id", "name", "language_ids", "default_lang_id"],
        database,
    )
    website_lang_ids = [int(lid) for lid in (website.get("language_ids") or [])]
    website_lang_set = set(website_lang_ids)
    default_id = rpc.m2o_id(website.get("default_lang_id"))

    search_kwargs: dict[str, Any] = {
        "fields": languages.LANG_FIELDS,
        "order": "active desc, name",
    }
    if include_inactive:
        search_kwargs["context"] = {"active_test": False}
    available_rows = rpc.call("res.lang", "search_read", [[]], search_kwargs, database) or []
    by_id = {int(row["id"]): languages.lang_summary(row) for row in available_rows}

    missing_ids = [
        lid
        for lid in [*website_lang_ids, *([default_id] if default_id else [])]
        if lid not in by_id
    ]
    if missing_ids:
        extra_rows = (
            rpc.call(
                "res.lang",
                "read",
                [missing_ids],
                {"fields": languages.LANG_FIELDS, "context": {"active_test": False}},
                database,
            )
            or []
        )
        for row in extra_rows:
            by_id[int(row["id"])] = languages.lang_summary(row)

    website_languages = [
        {**by_id[lid], "is_default": lid == default_id}
        for lid in website_lang_ids
        if lid in by_id
    ]
    available_languages = [
        {
            **languages.lang_summary(row),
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
    resolved = views.resolve_website_id(website_id, database)
    lang = languages.require_active_lang(language, database)
    lang_id = int(lang["id"])
    website = rpc.read_one(
        "website", resolved, ["id", "language_ids", "default_lang_id"], database
    )
    existing_ids = [int(lid) for lid in (website.get("language_ids") or [])]

    added = lang_id not in existing_ids
    if added:
        rpc.call(
            "website",
            "write",
            [[resolved], {"language_ids": [[4, lang_id, 0]]}],
            {},
            database,
        )
        website = rpc.read_one(
            "website", resolved, ["id", "language_ids", "default_lang_id"], database
        )

    website_langs, default_lang = languages.read_website_languages(website, database)
    return {
        "website_id": resolved,
        "added": added,
        "language": languages.lang_summary(lang),
        "default_language": default_lang,
        "languages": website_langs,
    }


@tool_name("remove_language")
@odoo_versions("18.0")
def remove_language(
    language: Annotated[
        str | int,
        Field(
            description="Language code (for example 'fr_FR'), URL code, name, or res.lang ID to remove from the website."
        ),
    ],
    default_language: Annotated[
        str | int | None,
        Field(
            description="Replacement default language code, URL code, name, or ID; required when removing the current default language."
        ),
    ] = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Remove a language from the selected website, guarding the last and default languages."""
    resolved = views.resolve_website_id(website_id, database)
    lang = languages.resolve_website_lang(language, database)
    lang_id = int(lang["id"])
    website = rpc.read_one(
        "website", resolved, ["id", "language_ids", "default_lang_id"], database
    )
    existing_ids = [int(lid) for lid in (website.get("language_ids") or [])]
    if lang_id not in existing_ids:
        raise ValueError(f"language {lang['code']!r} is not enabled on website {resolved}")
    remaining_ids = [lid for lid in existing_ids if lid != lang_id]
    if not remaining_ids:
        raise ValueError("cannot remove the website's only remaining language")

    current_default_id = rpc.m2o_id(website.get("default_lang_id"))
    write_vals: dict[str, Any] = {"language_ids": [[3, lang_id, 0]]}
    if default_language is not None:
        new_default = languages.require_active_lang(default_language, database)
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

    rpc.call("website", "write", [[resolved], write_vals], {}, database)
    updated_website = rpc.read_one(
        "website",
        resolved,
        ["id", "language_ids", "default_lang_id"],
        database,
    )
    website_langs, default_lang = languages.read_website_languages(updated_website, database)
    return {
        "website_id": resolved,
        "removed": languages.lang_summary(lang),
        "default_language": default_lang,
        "languages": website_langs,
    }
