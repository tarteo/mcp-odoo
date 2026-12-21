"""Odoo 18 website theme listing, SCSS customization, and theme switching tools."""

from __future__ import annotations

import base64
import re
from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..services import catalog, customize, rpc, views
from .params import PageId, PageUrl, WebsiteId

_CUSTOM_SCSS_ASSET = "/website/static/src/scss/user_custom_rules.scss"
_CUSTOM_SCSS_BUNDLE = "web.assets_frontend"
_CUSTOM_SCSS_ATTACHMENT_URL = f"/_custom/{_CUSTOM_SCSS_BUNDLE}{_CUSTOM_SCSS_ASSET}"


def available_themes(database: str | None) -> list[dict]:
    domain = rpc.call_public("ir.module.module", "get_themes_domain", [], {}, database)
    return rpc.call(
        "ir.module.module",
        "search_read",
        [domain],
        {
            "fields": ["id", "name", "shortdesc", "summary", "state", "category_id", "url"],
            "limit": 500,
            "order": "name",
        },
        database,
    )


@tool_name("list_theme_options")
@odoo_versions("18.0")
def list_theme_options(
    search: str | None = None,
    website_id: WebsiteId = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    database: Database = None,
) -> dict:
    """List protected Odoo theme controls and available themes for switch_theme."""
    website, url, page = views.editor_target(page_id, page_url, website_id, database)
    catalog_doc = catalog.render_snippet_catalog(website, database)
    options = customize.global_customize_definitions(catalog_doc)
    if search:
        needle = search.casefold()
        options = [
            option
            for option in options
            if needle in str(option.get("id", "")).casefold()
            or needle in str(option.get("label", "")).casefold()
            or needle in str(option.get("section", "")).casefold()
        ]
    themes = available_themes(database)
    website_record = rpc.read_one("website", website, ["theme_id"], database)
    current_theme_id = rpc.m2o_id(website_record.get("theme_id"))
    for theme in themes:
        theme["current"] = theme["id"] == current_theme_id
    if search:
        needle = search.casefold()
        themes = [
            theme
            for theme in themes
            if needle in str(theme.get("name", "")).casefold()
            or needle in str(theme.get("shortdesc", "")).casefold()
        ]
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "current_theme_id": current_theme_id,
        "options": options,
        "themes": themes,
    }


def _apply_scss_group(
    entries: dict[str, Any],
    *,
    kind: str,
    url: str,
    color: bool,
    website_id: int,
    database: str | None,
) -> dict[str, str]:
    invalid = [key for key in entries if not re.fullmatch(r"[A-Za-z0-9_-]+", key)]
    if invalid:
        raise ValueError(f"invalid {kind} key(s): {invalid}")
    values = {key: customize.scss_literal(value, color=color) for key, value in entries.items()}
    rpc.call_ui_void(
        "web_editor.assets",
        "make_scss_customization",
        None,
        {"url": url, "values": values, "context": {"website_id": website_id}},
        database,
    )
    return values


@tool_name("set_theme_options")
@odoo_versions("18.0")
def set_theme_options(
    variables: Annotated[
        dict[str, str | int | float | bool | list[str] | None],
        Field(
            description="Semantic user_values.scss keys and values, such as layout, font, headings-font, google-fonts, and font-size-base."
        ),
    ]
    | None = None,
    colors: Annotated[
        dict[str, str | int | float | bool | None],
        Field(description="user_color_palette.scss keys and CSS colors, such as o-color-1: #123456."),
    ]
    | None = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Simplified UI-equivalent SCSS customization through web_editor.assets.make_scss_customization."""
    resolved = views.resolve_website_id(website_id, database)
    if not variables and not colors:
        raise ValueError("provide variables and/or colors")
    applied: dict[str, dict[str, str]] = {}
    if variables:
        applied["variables"] = _apply_scss_group(
            variables,
            kind="theme variable",
            url=customize.USER_VALUES_SCSS,
            color=False,
            website_id=resolved,
            database=database,
        )
    if colors:
        applied["colors"] = _apply_scss_group(
            colors,
            kind="color",
            url=customize.USER_COLORS_SCSS,
            color=True,
            website_id=resolved,
            database=database,
        )
    return {"website_id": resolved, "applied": applied}


@tool_name("get_custom_scss")
@odoo_versions("18.0")
def get_custom_scss(
    website_id: Annotated[
        int | None,
        Field(description="Odoo website ID. Defaults to the first website."),
    ] = None,
    database: Database = None,
) -> dict:
    """Read the Odoo 18 website's customized user_custom_rules.scss source."""
    resolved = views.resolve_website_id(website_id, database)
    records = rpc.call(
        "ir.attachment",
        "search_read",
        [[
            ("url", "=", _CUSTOM_SCSS_ATTACHMENT_URL),
            ("website_id", "=", resolved),
        ]],
        {"fields": ["id", "datas"], "limit": 1, "order": "id desc"},
        database,
    )
    if not records:
        return {
            "website_id": resolved,
            "asset": _CUSTOM_SCSS_ASSET,
            "customized": False,
            "scss": "",
        }
    raw_datas = records[0].get("datas")
    if isinstance(raw_datas, bytes):
        scss = base64.b64decode(raw_datas).decode("utf-8")
    elif isinstance(raw_datas, str) and raw_datas:
        scss = base64.b64decode(raw_datas).decode("utf-8")
    else:
        scss = ""
    return {
        "website_id": resolved,
        "asset": _CUSTOM_SCSS_ASSET,
        "customized": True,
        "scss": scss,
    }


@tool_name("set_custom_scss")
@odoo_versions("18.0")
def set_custom_scss(
    scss: Annotated[
        str,
        Field(description="Complete SCSS source to replace user_custom_rules.scss."),
    ],
    website_id: Annotated[
        int | None,
        Field(description="Odoo website ID. Defaults to the first website."),
    ] = None,
    database: Database = None,
) -> dict:
    """Replace the Odoo 18 website's user_custom_rules.scss through the editor API."""
    resolved = views.resolve_website_id(website_id, database)
    rpc.call_ui_void(
        "web_editor.assets",
        "save_asset",
        None,
        {
            "url": _CUSTOM_SCSS_ASSET,
            "bundle": _CUSTOM_SCSS_BUNDLE,
            "content": scss,
            "file_type": "scss",
            "context": {"website_id": resolved},
        },
        database,
        ("url", "bundle", "content", "file_type"),
    )
    return {
        "website_id": resolved,
        "asset": _CUSTOM_SCSS_ASSET,
        "replaced": True,
    }


@tool_name("switch_theme")
@odoo_versions("18.0")
def switch_theme(
    theme: Annotated[str, Field(description="Theme technical module name or displayed theme name.")],
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Switch or install an Odoo 18 website theme using ir.module.module.button_choose_theme."""
    if not theme.strip():
        raise ValueError("theme must not be empty")
    resolved = views.resolve_website_id(website_id, database)
    themes = available_themes(database)
    needle = theme.strip().casefold()
    exact = [
        item
        for item in themes
        if needle
        in {
            str(item.get("name", "")).casefold(),
            str(item.get("shortdesc", "")).casefold(),
            str(item.get("shortdesc", "")).casefold().replace("theme", "").strip(),
        }
    ]
    if not exact:
        partial = [
            item
            for item in themes
            if needle in str(item.get("name", "")).casefold()
            or needle in str(item.get("shortdesc", "")).casefold()
        ]
        exact = partial if len(partial) == 1 else []
    if len(exact) != 1:
        raise ValueError(
            f"theme {theme!r} is missing or ambiguous; use a technical name from list_theme_options"
        )
    selected = exact[0]
    result = rpc.call_public(
        "ir.module.module",
        "button_choose_theme",
        [int(selected["id"])],
        {"context": {"website_id": resolved}},
        database,
    )
    catalog.clear_catalog_cache(resolved)
    refreshed = next(
        (item for item in available_themes(database) if item.get("id") == selected["id"]),
        selected,
    )
    return {
        "website_id": resolved,
        "theme": refreshed,
        "action": result,
    }
