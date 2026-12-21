"""Odoo 18 website identity settings tool."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..services import languages, media, rpc, views
from .params import WebsiteId


@tool_name("edit_website")
@odoo_versions("18.0")
def edit_website(
    website_id: WebsiteId = None,
    name: Annotated[str | None, Field(description="Website display name.")] = None,
    domain: Annotated[
        str | None,
        Field(description="Website domain. Odoo normalizes protocol and trailing slash."),
    ] = None,
    logo: Annotated[
        str | None,
        Field(
            description="Logo image as an HTTP(S) URL, image base64 data URL, raw base64, or empty string to clear."
        ),
    ] = None,
    favicon: Annotated[
        str | None,
        Field(
            description="Favicon image as an HTTP(S) URL, image base64 data URL, raw base64, or empty string to clear."
        ),
    ] = None,
    default_language: Annotated[
        str | int | None,
        Field(
            description="Default website language code (for example 'en_US'), URL code, name, or res.lang ID."
        ),
    ] = None,
    database: Database = None,
) -> dict:
    """Update website identity fields and default language through one Odoo website.write call; image URLs and base64 are encoded for binary fields."""
    if all(value is None for value in (name, domain, logo, favicon, default_language)):
        raise ValueError("provide at least one website setting to edit")
    if name is not None and not name.strip():
        raise ValueError("name must not be empty")

    resolved = views.resolve_website_id(website_id, database)
    values: dict[str, Any] = {}
    if name is not None:
        values["name"] = name.strip()
    if domain is not None:
        values["domain"] = domain.strip()
    if logo is not None:
        values["logo"] = media.encode_website_image(logo, "logo")
    if favicon is not None:
        values["favicon"] = media.encode_website_image(favicon, "favicon")
    selected_default_lang: dict[str, Any] | None = None
    if default_language is not None:
        selected_default_lang = languages.require_active_lang(default_language, database)
        current = rpc.read_one("website", resolved, ["language_ids"], database)
        enabled_ids = [int(lid) for lid in (current.get("language_ids") or [])]
        if int(selected_default_lang["id"]) not in enabled_ids:
            raise ValueError(
                f"language {selected_default_lang['code']!r} is not enabled on website {resolved}; "
                "call add_language first"
            )
        values["default_lang_id"] = int(selected_default_lang["id"])

    rpc.call("website", "write", [[resolved], values], {}, database)
    read_fields = ["id", "name", "domain"]
    read_images = []
    if logo is not None:
        read_images.append("logo")
        read_fields.append("logo")
    if favicon is not None:
        read_images.append("favicon")
        read_fields.append("favicon")
    if default_language is not None:
        read_fields.append("default_lang_id")
    website = rpc.read_one("website", resolved, read_fields, database)
    result = {
        "id": website["id"],
        "name": website["name"],
        "domain": website.get("domain") or "",
    }
    if "logo" in read_images:
        result["has_logo"] = bool(website.get("logo"))
    if "favicon" in read_images:
        result["has_favicon"] = bool(website.get("favicon"))
    if selected_default_lang is not None:
        result["default_language"] = languages.lang_summary(selected_default_lang)
    return {
        "website": result,
        "applied_fields": sorted(values),
    }
