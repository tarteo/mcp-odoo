"""Odoo 18 website identity settings and logo/favicon image encoding tools."""

from __future__ import annotations

import base64
import binascii
from typing import Annotated, Any
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from . import context
from .context import WebsiteId
from .languages import _lang_summary, _require_active_lang

_MAX_WEBSITE_IMAGE_BYTES = 8 * 1024 * 1024
_WEBSITE_IMAGE_TIMEOUT = 30


def _is_image_bytes(data: bytes) -> bool:
    """Recognize image formats accepted by Odoo's binary image fields."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if data.startswith(b"\xff\xd8\xff"):
        return True
    if data.startswith((b"GIF87a", b"GIF89a")):
        return True
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return True
    if data.startswith(b"BM"):
        return True
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return True
    if data.startswith((b"\x00\x00\x01\x00", b"\x00\x00\x02\x00")):
        return True
    prefix = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return prefix.startswith(b"<svg") or (prefix.startswith(b"<?xml") and b"<svg" in prefix)


def _decode_website_image(value: str, field: str) -> bytes:
    compact = "".join(value.split())
    try:
        return base64.b64decode(compact.encode("ascii"), validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error) as exc:
        raise ValueError(f"{field} must be valid base64 image data or an HTTP(S) image URL") from exc


def _download_website_image(url: str, field: str) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{field} URL must use HTTP or HTTPS")
    if parsed.username or parsed.password:
        raise ValueError(f"{field} URL must not contain credentials")
    request = Request(
        url,
        headers={
            "User-Agent": "mcp-odoo/1.0",
            "Accept": "image/*",
        },
    )
    try:
        with urlopen(request, timeout=_WEBSITE_IMAGE_TIMEOUT) as response:
            final_scheme = urlsplit(response.geturl()).scheme.lower()
            if final_scheme not in ("http", "https"):
                raise ValueError(f"{field} URL redirected to a non-HTTP(S) resource")
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > _MAX_WEBSITE_IMAGE_BYTES:
                        raise ValueError(f"{field} image exceeds {_MAX_WEBSITE_IMAGE_BYTES} bytes")
                except ValueError as exc:
                    if str(exc).startswith(f"{field} image"):
                        raise
            data = response.read(_MAX_WEBSITE_IMAGE_BYTES + 1)
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    except URLError as exc:
        raise ValueError(f"could not download {field} image: {exc.reason}") from exc
    except TimeoutError as exc:
        raise ValueError(f"timed out downloading {field} image") from exc
    if content_type and not content_type.startswith("image/") and content_type != "application/octet-stream":
        raise ValueError(f"{field} URL did not return an image Content-Type")
    return data


def _encode_website_image(value: str, field: str) -> str:
    """Convert a data URL, raw base64, or HTTP(S) URL to Odoo binary base64."""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    value = value.strip()
    if not value:
        return ""
    if value.lower().startswith("data:"):
        try:
            header, encoded = value.split(",", 1)
        except ValueError as exc:
            raise ValueError(f"{field} data URL is invalid") from exc
        media_type = header[5:].split(";", 1)[0].strip().lower()
        if not media_type.startswith("image/") or ";base64" not in header.lower():
            raise ValueError(f"{field} must be an image base64 data URL")
        data = _decode_website_image(encoded, field)
    else:
        scheme = urlsplit(value).scheme.lower()
        if scheme in ("http", "https"):
            data = _download_website_image(value, field)
        elif scheme:
            raise ValueError(f"{field} URL must use HTTP or HTTPS")
        else:
            data = _decode_website_image(value, field)
    if not data:
        raise ValueError(f"{field} image is empty")
    if len(data) > _MAX_WEBSITE_IMAGE_BYTES:
        raise ValueError(f"{field} image exceeds {_MAX_WEBSITE_IMAGE_BYTES} bytes")
    if not _is_image_bytes(data):
        raise ValueError(f"{field} is not a recognized image")
    return base64.b64encode(data).decode("ascii")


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
        Field(description="Logo image as an HTTP(S) URL, image base64 data URL, raw base64, or empty string to clear."),
    ] = None,
    favicon: Annotated[
        str | None,
        Field(description="Favicon image as an HTTP(S) URL, image base64 data URL, raw base64, or empty string to clear."),
    ] = None,
    default_language: Annotated[
        str | int | None,
        Field(description="Default website language code (for example 'en_US'), URL code, name, or res.lang ID."),
    ] = None,
    database: Database = None,
) -> dict:
    """Update website identity fields and default language through one Odoo website.write call; image URLs and base64 are encoded for binary fields."""
    if all(value is None for value in (name, domain, logo, favicon, default_language)):
        raise ValueError("provide at least one website setting to edit")
    if name is not None and not name.strip():
        raise ValueError("name must not be empty")

    resolved = context._resolve_website_id(website_id, database)
    values: dict[str, Any] = {}
    if name is not None:
        values["name"] = name.strip()
    if domain is not None:
        values["domain"] = domain.strip()
    if logo is not None:
        values["logo"] = _encode_website_image(logo, "logo")
    if favicon is not None:
        values["favicon"] = _encode_website_image(favicon, "favicon")
    selected_default_lang: dict[str, Any] | None = None
    if default_language is not None:
        selected_default_lang = _require_active_lang(default_language, database)
        current = context._read_one("website", resolved, ["language_ids"], database)
        enabled_ids = [int(lid) for lid in (current.get("language_ids") or [])]
        if int(selected_default_lang["id"]) not in enabled_ids:
            raise ValueError(
                f"language {selected_default_lang['code']!r} is not enabled on website {resolved}; "
                "call add_language first"
            )
        values["default_lang_id"] = int(selected_default_lang["id"])

    context._call("website", "write", [[resolved], values], {}, database)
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
    website = context._read_one("website", resolved, read_fields, database)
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
        result["default_language"] = _lang_summary(selected_default_lang)
    return {
        "website": result,
        "applied_fields": sorted(values),
    }
