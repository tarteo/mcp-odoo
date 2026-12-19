"""Odoo 18 website design tools.

All website designer operations use protected Odoo model/web APIs. Snippet
edits call the same ``ir.ui.view.save`` contract as Odoo's website editor.
"""

from __future__ import annotations

import base64
import binascii
import re
import threading
from contextlib import contextmanager
from typing import Annotated, Any, Literal
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from pydantic import Field

from ... import odoo_versions, tool_name
from ...common import Database
from ...runtime import call, call_public, config
from .api import (
    WebsiteApi,
    apply_local_customize_options,
    customize_option_definitions,
    edit_snippet_elements,
    find_repeatable_item,
    find_snippet,
    insert_snippet_element,
    page_wrap,
    parse_view_arch,
    serialize_view,
    set_device_visibility,
    set_snippet_spacing,
    set_text_alignment,
    set_text_styles,
    snippet_descriptions,
    snippet_descriptions_from_element,
)


_cfg = config
_call = call
_call_public = call_public
_EDITOR_LOCKS: dict[tuple[int, str], threading.Lock] = {}
_EDITOR_LOCKS_GUARD = threading.Lock()
_MAX_WEBSITE_IMAGE_BYTES = 8 * 1024 * 1024
_WEBSITE_IMAGE_TIMEOUT = 30

WebsiteId = Annotated[
    int | None,
    Field(description="Odoo website ID. Defaults to the website that owns the selected page, or the first website."),
]
PageId = Annotated[
    int | None,
    Field(description="website.page record ID. Use this or page_url."),
]
PageUrl = Annotated[
    str | None,
    Field(description="Website page URL, for example /about-us. Use this or page_id."),
]
SnippetOccurrence = Annotated[
    int,
    Field(description="Zero-based occurrence of the snippet key on the page."),
]


def _mega_menu_root(content: str, classes: str = "") -> Any:
    try:
        root = parse_view_arch(f"<root>{content or ''}</root>")
    except Exception:
        from lxml import html as lxml_html

        root = lxml_html.fragment_fromstring(content or "", create_parent="root")
    tokens = ["o_mega_menu", *(t for t in str(classes or "").split() if t and t != "o_mega_menu")]
    root.set("class", " ".join(tokens))
    return root


def _mega_menu_classes_from_root(root: Any) -> str:
    tokens = [t for t in str(root.get("class") or "").split() if t and t != "o_mega_menu"]
    return " ".join(tokens)


def _find_website_view_by_key(key: str, website_id: int, database: str | None) -> dict:
    records = _call(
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
    specific = next((r for r in records if _m2o_id(r.get("website_id")) == website_id), None)
    return specific or records[0]


def _active_footer_view(website_id: int, database: str | None) -> tuple[int, Any, Any]:
    """Locate the active website footer view inheriting website.layout."""
    layout_views = _call(
        "ir.ui.view",
        "search_read",
        [[("key", "=", "website.layout")]],
        {"fields": ["id"], "limit": 5, "order": "website_id desc, id"},
        database,
    )
    layout_ids = [int(v["id"]) for v in layout_views]
    domain: list[Any] = [
        ("active", "=", True),
        ("arch_db", "ilike", 'id="footer"'),
        "|",
        ("website_id", "=", website_id),
        ("website_id", "=", False),
    ]
    if layout_ids:
        domain = [("inherit_id", "in", layout_ids), *domain]
    records = _call(
        "ir.ui.view",
        "search_read",
        [domain],
        {
            "fields": ["id", "key", "arch", "website_id"],
            "limit": 20,
            "order": "website_id desc, priority asc, id desc",
        },
        database,
    )
    if not records:
        records = [_find_website_view_by_key("website.footer_custom", website_id, database)]
    # Prefer website-specific override of an active footer view
    by_key: dict[str, dict] = {}
    for rec in records:
        rec_key = str(rec.get("key") or rec["id"])
        if rec_key not in by_key or _m2o_id(rec.get("website_id")) == website_id:
            by_key[rec_key] = rec
    selected = next(
        (r for r in by_key.values() if _m2o_id(r.get("website_id")) == website_id),
        next(iter(by_key.values())),
    )
    root = parse_view_arch(selected["arch"])
    matches = root.xpath('.//div[@id="footer"]')
    if not matches:
        raise ValueError("active footer view does not contain #footer")
    return int(selected["id"]), root, matches[0]


def _header_cta_view(website_id: int, database: str | None) -> tuple[int, Any, Any]:
    view = _find_website_view_by_key("website.header_call_to_action", website_id, database)
    root = parse_view_arch(view["arch"])
    matches = root.xpath(".//section")
    if not matches:
        raise ValueError("header call-to-action view has no editable section")
    return int(view["id"]), root, matches[0]


def _copyright_view(website_id: int, database: str | None) -> tuple[int, Any, Any]:
    view = _find_website_view_by_key("website.footer_copyright_company_name", website_id, database)
    root = parse_view_arch(view["arch"])
    matches = root.xpath('.//span[contains(concat(" ", normalize-space(@class), " "), " o_footer_copyright_name ")]')
    if not matches:
        raise ValueError("footer copyright view has no editable copyright span")
    return int(view["id"]), root, matches[0]


def _save_view_section(
    view_id: int,
    element: Any,
    xpath: str,
    website_id: int,
    database: str | None,
) -> None:
    _call_ui_void(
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


def _mega_menu_id(snippet: str) -> int:
    if not snippet.startswith("o_mega_menu_"):
        raise ValueError(f"invalid mega-menu snippet key {snippet!r}")
    raw = snippet.removeprefix("o_mega_menu_")
    if not raw.isdigit() or int(raw) < 1:
        raise ValueError(f"invalid mega-menu snippet key {snippet!r}")
    return int(raw)


def _m2o_id(value: object) -> int | None:
    if isinstance(value, (list, tuple)) and value:
        return int(value[0])
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _read_one(model: str, record_id: int, fields: list[str], database: str | None) -> dict:
    records = _call(model, "read", [[record_id]], {"fields": fields}, database)
    if not isinstance(records, list) or not records:
        raise ValueError(f"{model} record {record_id} was not found")
    return records[0]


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
        data = base64.b64decode(compact.encode("ascii"), validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error) as exc:
        raise ValueError(f"{field} must be valid base64 image data or an HTTP(S) image URL") from exc
    if len(data) > _MAX_WEBSITE_IMAGE_BYTES:
        raise ValueError(f"{field} image exceeds {_MAX_WEBSITE_IMAGE_BYTES} bytes")
    if len(data) == 0:
        raise ValueError(f"{field} image is empty")
    if not _is_image_bytes(data):
        raise ValueError(f"{field} is not a recognized image")
    return data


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
    if len(data) > _MAX_WEBSITE_IMAGE_BYTES:
        raise ValueError(f"{field} image exceeds {_MAX_WEBSITE_IMAGE_BYTES} bytes")
    if content_type and not content_type.startswith("image/") and content_type != "application/octet-stream":
        raise ValueError(f"{field} URL did not return an image Content-Type")
    if not _is_image_bytes(data):
        raise ValueError(f"{field} URL did not return a recognized image")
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
    if len(data) > _MAX_WEBSITE_IMAGE_BYTES:
        raise ValueError(f"{field} image exceeds {_MAX_WEBSITE_IMAGE_BYTES} bytes")
    if not _is_image_bytes(data):
        raise ValueError(f"{field} is not a recognized image")
    return base64.b64encode(data).decode("ascii")


def _resolve_website_id(website_id: int | None, database: str | None) -> int:
    if website_id is not None:
        if website_id < 1:
            raise ValueError("website_id must be a positive integer")
        _read_one("website", website_id, ["id"], database)
        return website_id
    records = _call(
        "website",
        "search_read",
        [[]],
        {"fields": ["id"], "limit": 1, "order": "id"},
        database,
    )
    if not records:
        raise ValueError("the database has no website")
    return int(records[0]["id"])


def _page_record(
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
        return _read_one("website.page", page_id, fields, database)
    if not page_url:
        raise ValueError("provide page_id or page_url")
    normalized = "/" + page_url.lstrip("/")
    if normalized != "/" and normalized.endswith("/"):
        normalized = normalized[:-1]
    domain: list[Any] = [("url", "=", normalized)]
    if website_id is not None:
        domain += ["|", ("website_id", "=", website_id), ("website_id", "=", False)]
    records = _call(
        "website.page",
        "search_read",
        [domain],
        {"fields": fields, "limit": 20, "order": "website_id desc, id"},
        database,
    )
    if not records:
        raise ValueError(f"website page {normalized!r} was not found")
    if website_id is None and len(records) > 1:
        raise ValueError(
            f"multiple pages use {normalized!r}; provide website_id or page_id"
        )
    return records[0]


def _editor_target(
    page_id: int | None,
    page_url: str | None,
    website_id: int | None,
    database: str | None,
) -> tuple[int, str, dict | None]:
    page = None
    if page_id is not None or page_url is not None:
        page = _page_record(page_id, page_url, website_id, database)
        page_website_id = _m2o_id(page.get("website_id"))
        if website_id is not None and page_website_id not in (None, website_id):
            raise ValueError("the selected page belongs to a different website")
        website_id = page_website_id or website_id
    resolved_website_id = _resolve_website_id(website_id, database)
    if page is not None:
        return resolved_website_id, page["url"], page
    website = _read_one("website", resolved_website_id, ["homepage_url"], database)
    return resolved_website_id, website.get("homepage_url") or "/", None


def _website_api(database: str | None) -> WebsiteApi:
    return WebsiteApi(_cfg().instance, database, _call)


def _page_view_arch(page: dict, database: str | None) -> tuple[int, Any]:
    view_id = _m2o_id(page.get("view_id"))
    if view_id is None:
        raise ValueError(f"website page {page.get('id')} has no associated view")
    view = _read_one("ir.ui.view", view_id, ["arch"], database)
    return view_id, parse_view_arch(view["arch"])


def _save_page_view(
    view_id: int,
    root: Any,
    website_id: int,
    database: str | None,
) -> None:
    _call_ui_void(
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


@contextmanager
def _editor_lock(website_id: int, page_url: str, _database: str | None):
    """Serialize editor work, including equivalent database argument forms."""
    key = (website_id, page_url)
    with _EDITOR_LOCKS_GUARD:
        lock = _EDITOR_LOCKS.setdefault(key, threading.Lock())
    with lock:
        yield


def _call_ui_void(*args: Any, **kwargs: Any) -> None:
    """Call a UI method whose successful Odoo JSON-RPC result is ``null``.

    Odoo 18 XML-RPC cannot marshal ``None`` in a response, although the model
    transaction has already committed. Treat exactly that transport quirk as a
    successful completion; propagate every other error.
    """
    try:
        _call_public(*args, **kwargs)
    except RuntimeError as exc:
        if "cannot marshal None" not in str(exc):
            raise


@tool_name("list_snippets")
@odoo_versions("18.0")
def list_snippets(
    search: Annotated[str | None, Field(description="Filter by snippet title, technical key, or group.")] = None,
    limit: Annotated[int, Field(description="Maximum snippets to return.")] = 500,
    website_id: WebsiteId = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    database: Database = None,
) -> dict:
    """List the blocks currently exposed by the Odoo 18 website editor, including grouped blocks and installable categories."""
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    snippets = _website_api(database).list_snippets(website, search=search, limit=limit)
    return {
        "website_id": website,
        "page_url": url,
        "page_id": page and page["id"],
        "snippets": snippets,
    }


def _footer_snippets(footer_el: Any) -> list[Any]:
    return [
        el
        for el in footer_el.xpath(".//*[@data-snippet]")
        if el.getparent() is footer_el or not any(
            anc.get("data-snippet") is not None for anc in el.iterancestors() if anc is not footer_el
        )
    ]


@tool_name("list_page_snippets")
@odoo_versions("18.0")
def list_page_snippets(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    region: Annotated[
        Literal["page", "header", "footer", "mega_menu"],
        Field(description="Region to inspect: regular page blocks (default), header CTA, footer blocks/copyright, or a mega menu."),
    ] = "page",
    menu_id: Annotated[
        int | None,
        Field(description="website.menu record ID when region is 'mega_menu'."),
    ] = None,
    database: Database = None,
) -> dict:
    """List page or structural region blocks with semantic IDs and raw inline HTML text values."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    if region == "header":
        _, _, cta_section = _header_cta_view(website, database)
        desc = snippet_descriptions_from_element(cta_section)
        desc["key"] = "o_header"
        desc["region"] = "header"
        desc["occurrence"] = 0
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "header",
            "snippets": [desc],
        }
    if region == "footer":
        _, _, footer_el = _active_footer_view(website, database)
        blocks: list[dict[str, Any]] = []
        for idx, block in enumerate(_footer_snippets(footer_el)):
            desc = snippet_descriptions_from_element(block)
            desc["snippet_key"] = block.get("data-snippet")
            desc["key"] = "o_footer"
            desc["occurrence"] = idx
            desc["page_index"] = idx
            desc["region"] = "footer"
            blocks.append(desc)
        try:
            _, _, cp_span = _copyright_view(website, database)
            from ....website_html import serialize_inner_html

            blocks.append(
                {
                    "key": "o_footer_copyright",
                    "name": "Copyright",
                    "occurrence": 0,
                    "page_index": len(blocks),
                    "region": "footer",
                    "top_level": True,
                    "text_fields": [
                        {
                            "id": "text_0",
                            "dom_index": 0,
                            "tag": "span",
                            "value": serialize_inner_html(cp_span),
                        }
                    ],
                    "links": [
                        {
                            "id": f"link_{i}",
                            "dom_index": i,
                            "label": "".join(a.itertext()).strip(),
                            "value": a.get("href") or "",
                            "item_id": None,
                        }
                        for i, a in enumerate(cp_span.xpath(".//a[@href]"))
                    ],
                    "images": [],
                    "background_images": [],
                    "repeatable_items": [],
                }
            )
        except ValueError:
            pass
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "footer",
            "snippets": blocks,
        }
    if region == "mega_menu":
        if menu_id is None or menu_id < 1:
            raise ValueError("menu_id is required when region is 'mega_menu'")
        record = _read_one("website.menu", menu_id, ["id", "name", "mega_menu_content", "mega_menu_classes"], database)
        selected = _mega_menu_root(
            record.get("mega_menu_content") or "",
            record.get("mega_menu_classes") or "",
        )
        desc = snippet_descriptions_from_element(selected)
        desc["key"] = f"o_mega_menu_{menu_id}"
        desc["name"] = record.get("name") or f"o_mega_menu_{menu_id}"
        desc["region"] = "mega_menu"
        desc["occurrence"] = 0
        desc["mega_menu_classes"] = record.get("mega_menu_classes") or ""
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "mega_menu",
            "snippets": [desc],
        }
    if page is None:
        raise ValueError("page_id or page_url is required")
    _, root = _page_view_arch(page, database)
    return {
        "website_id": website,
        "page_id": page["id"],
        "page_url": url,
        "snippets": snippet_descriptions(root),
    }


def _validate_placement(
    placement: str,
    target_snippet: str | None,
    position: int | None,
) -> None:
    if placement == "append":
        if target_snippet is not None:
            raise ValueError("target_snippet is used with before, after, or inside, not append")
        return
    if target_snippet is None:
        if position is not None:
            raise ValueError("position can be used without target_snippet")
        raise ValueError("target_snippet is required for before, after, or inside placement")
    if position is not None and placement != "inside":
        raise ValueError("provide either target_snippet or position, not both")


TextStyleName = Literal[
    "default",
    "display-1",
    "display-2",
    "display-3",
    "display-4",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "lead",
    "small",
]


@tool_name("insert_snippet")
@odoo_versions("18.0")
def insert_snippet(
    snippet: Annotated[str, Field(description="Snippet technical key from list_snippets, for example s_instagram_page.")],
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    placement: Annotated[
        Literal["append", "before", "after", "inside"],
        Field(description="Placement relative to the page or target snippet."),
    ] = "append",
    target_snippet: Annotated[
        str | None,
        Field(
            description=(
                "Existing snippet key or synthetic region key used as a semantic insertion "
                "anchor; use o_footer with placement='inside' to add blocks to the footer."
            ),
        ),
    ] = None,
    target_occurrence: SnippetOccurrence = 0,
    target_item: Annotated[
        str | None,
        Field(description="Optional repeatable item or column ID (e.g. item_0 or col_0) inside target_snippet when placement='inside'."),
    ] = None,
    position: Annotated[int | None, Field(description="Zero-based insertion position (top-level or inside target container); omitted appends.")] = None,
    options: Annotated[
        dict[str, Any] | None,
        Field(description="Option IDs and UI values from list_customize_options."),
    ] = None,
    texts: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Text field IDs from list_page_snippets. Values accept safe inline HTML: "
                "b/strong, i/em, u, s/del, code, br, and a with href/title. "
                "Span/i/a elements retain only allowlisted Odoo utility classes. "
                "Unsafe link schemes are rejected; unsupported tags and attributes are stripped."
            ),
        ),
    ] = None,
    links: Annotated[
        dict[str, str] | None,
        Field(description="Link field IDs and new URLs from list_page_snippets."),
    ] = None,
    images: Annotated[
        dict[str, str] | None,
        Field(description="Image field IDs and HTTP(S) or relative Odoo image URLs."),
    ] = None,
    background_images: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Background image field IDs from list_page_snippets. Values accept HTTP(S) "
                "or relative URLs and replace the image while preserving other inline styles."
            ),
        ),
    ] = None,
    duplicate_items: Annotated[
        list[str] | None,
        Field(description="Repeatable item IDs to duplicate in the saved snippet structure."),
    ] = None,
    remove_items: Annotated[
        list[str] | None,
        Field(description="Repeatable item IDs to remove from the saved snippet structure."),
    ] = None,
    device_visibility: Annotated[
        Literal["all", "desktop", "mobile"] | None,
        Field(
            description=(
                "Show the selected snippet on all devices, desktop only, or mobile only, "
                "using Odoo's device-visibility classes."
            ),
        ),
    ] = None,
    spacing: Annotated[
        dict[Literal["top", "bottom"], int] | None,
        Field(
            description=(
                "Optional top and/or bottom padding in pixels for the selected snippet; "
                "each value must be between 0 and 256."
            ),
        ),
    ] = None,
    text_align: Annotated[
        dict[str, Literal["left", "center", "right", "justify"]] | None,
        Field(description="Optional text field IDs and Bootstrap text alignment (left, center, right, justify)."),
    ] = None,
    text_styles: Annotated[
        dict[str, TextStyleName] | None,
        Field(description="Optional text field IDs and Odoo/Bootstrap typography styles (default, display-1..4, h1..6, lead, small)."),
    ] = None,
    database: Database = None,
) -> dict:
    """Insert an Odoo-rendered snippet at a semantic location and save it through protected APIs."""
    _validate_placement(placement, target_snippet, position)
    if target_occurrence < 0:
        raise ValueError("target_occurrence must not be negative")
    if position is not None and position < 0:
        raise ValueError("position must not be negative")
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    is_footer_insert = target_snippet == "o_footer" and placement == "inside"
    if page is None and not is_footer_insert:
        raise ValueError("page_id or page_url is required")
    with _editor_lock(website, url, database):
        api = _website_api(database)
        catalog = api.render_snippet_catalog(website)
        source = api.snippet_source_from_catalog(catalog, snippet)
        if is_footer_insert:
            footer_view_id, _, footer_el = _active_footer_view(website, database)
            container = footer_el
            if target_item is not None:
                blocks = _footer_snippets(footer_el)
                if target_occurrence >= len(blocks):
                    raise ValueError(f"footer snippet occurrence {target_occurrence} was not found")
                container = find_repeatable_item(blocks[target_occurrence], target_item)
            if position is not None:
                el_children = [c for c in container if isinstance(c.tag, str)]
                if position > len(el_children):
                    raise ValueError(f"position must be between 0 and {len(el_children)}")
                if position == len(el_children):
                    container.append(source)
                else:
                    container.insert(container.index(el_children[position]), source)
            else:
                container.append(source)
            inserted = source
            occurrence = len(_footer_snippets(footer_el)) - 1
        else:
            view_id, root = _page_view_arch(page, database)
            inserted, occurrence = insert_snippet_element(
                root,
                source,
                placement,
                target_snippet,
                target_occurrence,
                position,
                catalog,
                target_item=target_item,
            )
        if options:
            applied_options = apply_local_customize_options(catalog, inserted, options, api=api)
        else:
            applied_options = {}
        applied_align = set_text_alignment(inserted, text_align) if text_align is not None else None
        applied_styles = set_text_styles(inserted, text_styles) if text_styles is not None else None
        result = edit_snippet_elements(
            inserted,
            texts,
            links,
            images,
            duplicate_items,
            remove_items,
            background_images,
        )
        if applied_options:
            result["options"] = applied_options
        if device_visibility is not None:
            result["device_visibility"] = set_device_visibility(inserted, device_visibility)
        if spacing is not None:
            result["spacing"] = set_snippet_spacing(inserted, spacing)
        if applied_align is not None:
            result["text_align"] = applied_align
        if applied_styles is not None:
            result["text_styles"] = applied_styles
        if is_footer_insert:
            _save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
            result.update({"snippet": "o_footer", "inserted_snippet": snippet, "occurrence": occurrence, "saved": True})
        else:
            _save_page_view(view_id, root, website, database)
            result.update({"snippet": snippet, "occurrence": occurrence, "saved": True})
    return {"website_id": website, "page_id": page and page["id"], "page_url": url, **result}


@tool_name("edit_snippet")
@odoo_versions("18.0")
def edit_snippet(
    snippet: Annotated[
        str,
        Field(
            description=(
                "Technical key from list_page_snippets. Use o_header for the site header/CTA, "
                "o_footer for footer blocks, o_footer_copyright for the copyright text, or "
                "o_mega_menu_<id> for a mega-menu region."
            ),
        ),
    ],
    occurrence: SnippetOccurrence,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    item: Annotated[
        str | None,
        Field(description="Optional repeatable item ID (e.g. item_0) within the selected snippet to target for edits and customize options."),
    ] = None,
    options: Annotated[dict[str, Any] | None, Field(description="UI option IDs and values from list_customize_options.")] = None,
    texts: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Text field IDs from list_page_snippets. Values accept safe inline HTML: "
                "b/strong, i/em, u, s/del, code, br, and a with href/title. "
                "Span/i/a elements retain only allowlisted Odoo utility classes. "
                "Unsafe link schemes are rejected; unsupported tags and attributes are stripped."
            )
        ),
    ] = None,
    links: Annotated[dict[str, str] | None, Field(description="Semantic link field IDs and replacement URLs.")] = None,
    images: Annotated[dict[str, str] | None, Field(description="Semantic image field IDs and image URLs.")] = None,
    background_images: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Background image field IDs from list_page_snippets. Values accept HTTP(S) "
                "or relative URLs and replace the image while preserving other inline styles."
            ),
        ),
    ] = None,
    duplicate_items: Annotated[list[str] | None, Field(description="Repeatable item IDs to duplicate in the saved snippet structure.")] = None,
    remove_items: Annotated[list[str] | None, Field(description="Repeatable item IDs to remove from the saved snippet structure.")] = None,
    device_visibility: Annotated[
        Literal["all", "desktop", "mobile"] | None,
        Field(
            description=(
                "Show the selected snippet on all devices, desktop only, or mobile only, "
                "using Odoo's device-visibility classes."
            ),
        ),
    ] = None,
    spacing: Annotated[
        dict[Literal["top", "bottom"], int] | None,
        Field(
            description=(
                "Optional top and/or bottom padding in pixels for the selected snippet; "
                "each value must be between 0 and 256."
            ),
        ),
    ] = None,
    text_align: Annotated[
        dict[str, Literal["left", "center", "right", "justify"]] | None,
        Field(description="Optional text field IDs and Bootstrap text alignment (left, center, right, justify)."),
    ] = None,
    text_styles: Annotated[
        dict[str, TextStyleName] | None,
        Field(description="Optional text field IDs and Odoo/Bootstrap typography styles (default, display-1..4, h1..6, lead, small)."),
    ] = None,
    database: Database = None,
) -> dict:
    """Edit a page, header, footer, or mega-menu region through Odoo's protected APIs."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    structural = snippet in {"o_header", "o_footer", "o_footer_copyright"} or snippet.startswith("o_mega_menu_")
    if page is None and not structural:
        raise ValueError("page_id or page_url is required")
    with _editor_lock(website, url, database):
        api = _website_api(database)
        catalog = api.render_snippet_catalog(website)
        if snippet == "o_header":
            if any((images, background_images, duplicate_items, remove_items, device_visibility, spacing, text_align, text_styles)):
                raise ValueError("header content editing supports texts, links, and options only")
            applied_opts = _apply_global_customize_options(api, catalog, options or {}, website, database) if options else {}
            edited_texts: list[str] = []
            if texts or links:
                cta_view_id, _, cta_section = _header_cta_view(website, database)
                cta_res = edit_snippet_elements(cta_section, texts, links, None, None, None, None)
                edited_texts = cta_res["texts"]
                _save_view_section(cta_view_id, cta_section, "//section", website, database)
            result = {
                "options": applied_opts,
                "texts": edited_texts,
                "saved": True,
            }
        elif snippet == "o_footer_copyright":
            cp_view_id, _, cp_span = _copyright_view(website, database)
            from ....website_html import parse_inline_html
            from .api import _replace_contents, _safe_inline_html_url, _safe_web_url

            edited_texts = []
            if texts:
                unknown = set(texts) - {"text_0"}
                if unknown:
                    raise ValueError(f"unknown text field(s): {sorted(unknown)}")
                fragment = parse_inline_html(texts["text_0"], _safe_inline_html_url)
                _replace_contents(cp_span, fragment)
                edited_texts = ["text_0"]
            if links:
                a_nodes = cp_span.xpath(".//a[@href]")
                for key, href in links.items():
                    if not key.startswith("link_") or not key[5:].isdigit():
                        raise ValueError(f"unknown link field {key!r}")
                    idx = int(key[5:])
                    if idx >= len(a_nodes):
                        raise ValueError(f"unknown link field {key!r}")
                    a_nodes[idx].set("href", _safe_web_url(href))
            _save_view_section(
                cp_view_id,
                cp_span,
                "//span[contains(concat(' ', normalize-space(@class), ' '), ' o_footer_copyright_name ')]",
                website,
                database,
            )
            result = {"snippet": snippet, "occurrence": 0, "texts": edited_texts, "options": {}, "saved": True}
        elif snippet == "o_footer":
            footer_view_id, _, footer_el = _active_footer_view(website, database)
            blocks = _footer_snippets(footer_el)
            if occurrence < 0 or occurrence >= len(blocks):
                raise ValueError(f"footer snippet occurrence {occurrence} was not found")
            selected = blocks[occurrence]
            target_el = find_repeatable_item(selected, item) if item else selected
            applied_opts = apply_local_customize_options(catalog, target_el, options, api=api) if options else {}
            applied_align = set_text_alignment(target_el, text_align) if text_align is not None else None
            applied_styles = set_text_styles(target_el, text_styles) if text_styles is not None else None
            result = edit_snippet_elements(
                target_el,
                texts,
                links,
                images,
                duplicate_items,
                remove_items,
                background_images,
            )
            if applied_opts:
                result["options"] = applied_opts
            if device_visibility is not None:
                result["device_visibility"] = set_device_visibility(target_el, device_visibility)
            if spacing is not None:
                result["spacing"] = set_snippet_spacing(target_el, spacing)
            if applied_align is not None:
                result["text_align"] = applied_align
            if applied_styles is not None:
                result["text_styles"] = applied_styles
            _save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
            result.update({"snippet": snippet, "occurrence": occurrence, "saved": True})
        elif snippet.startswith("o_mega_menu_"):
            menu_id = _mega_menu_id(snippet)
            record = _read_one("website.menu", menu_id, ["mega_menu_content", "mega_menu_classes"], database)
            try:
                selected = _mega_menu_root(
                    record.get("mega_menu_content") or "",
                    record.get("mega_menu_classes") or "",
                )
            except Exception as exc:
                raise ValueError(f"mega menu {menu_id} has invalid editable HTML") from exc
            target_el = find_repeatable_item(selected, item) if item else selected
            applied_opts = apply_local_customize_options(catalog, target_el, options, api=api) if options else {}
            applied_align = set_text_alignment(target_el, text_align) if text_align is not None else None
            applied_styles = set_text_styles(target_el, text_styles) if text_styles is not None else None
            result = edit_snippet_elements(
                target_el,
                texts,
                links,
                images,
                duplicate_items,
                remove_items,
                background_images,
            )
            if applied_opts:
                result["options"] = applied_opts
            if device_visibility is not None:
                result["device_visibility"] = set_device_visibility(target_el, device_visibility)
            if spacing is not None:
                result["spacing"] = set_snippet_spacing(target_el, spacing)
            if applied_align is not None:
                result["text_align"] = applied_align
            if applied_styles is not None:
                result["text_styles"] = applied_styles
            write_vals: dict[str, Any] = {
                "mega_menu_content": "".join(serialize_view(child) for child in selected),
            }
            new_classes = _mega_menu_classes_from_root(selected)
            if new_classes != (record.get("mega_menu_classes") or ""):
                write_vals["mega_menu_classes"] = new_classes
            _call(
                "website.menu",
                "write",
                [[menu_id], write_vals],
                {},
                database,
            )
            result["saved"] = True
        else:
            view_id, root = _page_view_arch(page, database)
            selected = find_snippet(root, snippet, occurrence)
            target_el = find_repeatable_item(selected, item) if item else selected
            applied_opts = apply_local_customize_options(catalog, target_el, options, api=api) if options else {}
            applied_align = set_text_alignment(target_el, text_align) if text_align is not None else None
            applied_styles = set_text_styles(target_el, text_styles) if text_styles is not None else None
            result = edit_snippet_elements(
                target_el,
                texts,
                links,
                images,
                duplicate_items,
                remove_items,
                background_images,
            )
            if applied_opts:
                result["options"] = applied_opts
            if device_visibility is not None:
                result["device_visibility"] = set_device_visibility(target_el, device_visibility)
            if spacing is not None:
                result["spacing"] = set_snippet_spacing(target_el, spacing)
            if applied_align is not None:
                result["text_align"] = applied_align
            if applied_styles is not None:
                result["text_styles"] = applied_styles
            _save_page_view(view_id, root, website, database)
            result.update({"snippet": snippet, "occurrence": occurrence, "saved": True})
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        **result,
    }


@tool_name("remove_snippet")
@odoo_versions("18.0")
def remove_snippet(
    snippet: str,
    occurrence: SnippetOccurrence,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Remove a regular page or footer block through Odoo's editor save API."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    if snippet == "o_header" or snippet.startswith("o_mega_menu_"):
        raise ValueError("header and mega-menu regions are structural; use website/menu tools")
    if snippet != "o_footer" and page is None:
        raise ValueError("page_id or page_url is required")
    with _editor_lock(website, url, database):
        if snippet == "o_footer":
            footer_view_id, _, footer_el = _active_footer_view(website, database)
            blocks = _footer_snippets(footer_el)
            if occurrence < 0 or occurrence >= len(blocks):
                raise ValueError(f"footer snippet occurrence {occurrence} was not found")
            selected = blocks[occurrence]
            parent = selected.getparent()
            if parent is None:
                raise ValueError("the selected footer snippet has no parent")
            parent.remove(selected)
            _save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
        else:
            view_id, root = _page_view_arch(page, database)
            selected = find_snippet(root, snippet, occurrence)
            parent = selected.getparent()
            if parent is None:
                raise ValueError("the selected snippet has no parent")
            parent.remove(selected)
            _save_page_view(view_id, root, website, database)
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "occurrence": occurrence,
        "removed": True,
    }


def _find_customize_definition(definitions: list[dict], option_id: str) -> dict:
    definition = next((item for item in definitions if item["id"] == option_id), None)
    if definition is None:
        matches = [
            item
            for item in definitions
            if str(item["label"]).strip().casefold() == option_id.strip().casefold()
        ]
        definition = matches[0] if len(matches) == 1 else None
    if definition is None:
        raise ValueError(f"unknown customize option {option_id!r}")
    return definition


def _global_customize_definitions(catalog: Any) -> list[dict]:
    definitions = customize_option_definitions(catalog)
    result = []
    for definition in definitions:
        all_attrs = [definition["attributes"]]
        all_attrs.extend(choice["attributes"] for choice in definition["choices"])
        if any(
            key.startswith("data-customize-website-")
            for attrs in all_attrs
            for key in attrs
        ):
            result.append(definition)
    return result


def _apply_global_customize_options(
    api: WebsiteApi,
    catalog: Any,
    options: dict[str, Any],
    website_id: int,
    database: str | None,
) -> dict[str, Any]:
    definitions = _global_customize_definitions(catalog)
    applied: dict[str, Any] = {}
    scss_values: dict[tuple[str, str], str] = {}
    customize_data: list[tuple[bool, list[str], list[str], bool]] = []
    for option_id, requested in options.items():
        definition = _find_customize_definition(definitions, option_id)
        attrs = dict(definition["attributes"])
        selected_attrs = attrs
        if requested is False and len(definition["choices"]) == 1:
            disabled_data: list[tuple[bool, list[str], list[str], bool]] = []
            for data_type, is_view in (("views", True), ("assets", False)):
                attr_name = f"data-customize-website-{data_type}"
                possible = list(
                    dict.fromkeys(
                        key
                        for item in definition["choices"]
                        for part in str(item["attributes"].get(attr_name) or "").split("|")
                        for key in _split_data_keys(part)
                    )
                )
                if possible:
                    disabled_data.append(
                        (is_view, [], possible, bool(attrs.get("data-reset-view-arch")))
                    )
            if disabled_data:
                customize_data.extend(disabled_data)
                applied[definition["id"]] = False
                continue
        if definition["choices"]:
            wanted = str(requested).casefold()
            choice = next(
                (
                    item
                    for item in definition["choices"]
                    if wanted
                    in {
                        str(item["value"]).casefold(),
                        str(item["label"]).casefold(),
                    }
                ),
                None,
            )
            if choice is None:
                raise ValueError(
                    f"invalid value {requested!r} for option {option_id!r}; choose one of "
                    f"{[item['label'] for item in definition['choices']]}"
                )
            selected_attrs = {**attrs, **choice["attributes"]}

        is_bool_control = (not definition["choices"]) and (
            definition.get("kind") == "boolean" or isinstance(requested, bool)
        )

        if "data-customize-website-variables" in selected_attrs:
            raw_variables = selected_attrs["data-customize-website-variables"]
            for item in str(raw_variables).split(","):
                key, separator, raw_value = item.partition(":")
                if separator and key.strip():
                    scss_values[(
                        "/website/static/src/scss/options/user_values.scss",
                        key.strip(),
                    )] = _scss_literal(raw_value.strip())

        variable = selected_attrs.get("data-variable")
        if "data-customize-website-variable" in selected_attrs and variable:
            raw_value = selected_attrs.get("data-customize-website-variable")
            if isinstance(raw_value, str) and "|" in raw_value:
                off_val, on_val = raw_value.split("|", 1)
                raw_value = on_val if bool(requested) and str(requested).strip().casefold() not in {"false", "0", "no", "off"} else off_val
            elif raw_value in ("", "null") and requested is not None:
                raw_value = requested
            scss_values[(
                "/website/static/src/scss/options/user_values.scss",
                str(variable),
            )] = _scss_literal(raw_value)

        color_key = selected_attrs.get("data-color") or variable
        if "data-customize-website-color" in selected_attrs and color_key:
            layer_color = selected_attrs.get("data-layer-color")
            layer_gradient = selected_attrs.get("data-layer-gradient")
            req_str = "" if requested is None else str(requested).strip()
            cc_match = re.fullmatch(r"(?:o_cc)?([1-5])", req_str, re.IGNORECASE)
            if cc_match:
                scss_values[(
                    "/website/static/src/scss/options/colors/user_color_palette.scss",
                    str(color_key),
                )] = cc_match.group(1)
                if layer_color:
                    scss_values[(
                        "/website/static/src/scss/options/colors/user_color_palette.scss",
                        str(layer_color),
                    )] = "null"
                if layer_gradient:
                    scss_values[(
                        "/website/static/src/scss/options/user_values.scss",
                        str(layer_gradient),
                    )] = "null"
            elif layer_gradient and re.match(r"^(?:linear|radial|conic)-gradient\(", req_str, re.IGNORECASE):
                scss_values[(
                    "/website/static/src/scss/options/user_values.scss",
                    str(layer_gradient),
                )] = _scss_literal(req_str)
                if layer_color:
                    scss_values[(
                        "/website/static/src/scss/options/colors/user_color_palette.scss",
                        str(layer_color),
                    )] = "null"
            elif layer_color and "data-customize-website-layer2-color" in selected_attrs:
                scss_values[(
                    "/website/static/src/scss/options/colors/user_color_palette.scss",
                    str(layer_color),
                )] = _scss_literal(requested, color=True)
                if layer_gradient:
                    scss_values[(
                        "/website/static/src/scss/options/user_values.scss",
                        str(layer_gradient),
                    )] = "null"
            else:
                scss_values[(
                    "/website/static/src/scss/options/colors/user_color_palette.scss",
                    str(color_key),
                )] = _scss_literal(requested, color=True)

        for data_type, is_view in (("views", True), ("assets", False)):
            attr_name = f"data-customize-website-{data_type}"
            if attr_name not in selected_attrs:
                continue
            raw_attr = str(selected_attrs.get(attr_name) or "")
            if "|" in raw_attr:
                off_part, on_part = raw_attr.split("|", 1)
                truthy = bool(requested) and str(requested).strip().casefold() not in {"false", "0", "no", "off"}
                enable = _split_data_keys(on_part if truthy else off_part)
                all_parts = _split_data_keys(off_part) + _split_data_keys(on_part)
                disable = [key for key in dict.fromkeys(all_parts) if key not in enable]
            elif is_bool_control and not (
                bool(requested) and str(requested).strip().casefold() not in {"false", "0", "no", "off"}
            ):
                enable = []
                disable = _split_data_keys(raw_attr)
            else:
                possible = []
                for choice in definition["choices"] or [{"attributes": attrs}]:
                    possible.extend(_split_data_keys(choice["attributes"].get(attr_name)))
                enable = _split_data_keys(raw_attr)
                disable = [key for key in dict.fromkeys(possible) if key not in enable]
            customize_data.append(
                (is_view, enable, disable, bool(selected_attrs.get("data-reset-view-arch")))
            )
        applied[definition["id"]] = requested

    for is_view, enable, disable, reset in customize_data:
        _apply_customize_data(
            is_view,
            enable,
            disable,
            reset,
            website_id,
            database,
        )
    grouped: dict[str, dict[str, str]] = {}
    for (url, key), value in scss_values.items():
        grouped.setdefault(url, {})[key] = value
    for url, values in grouped.items():
        _call_ui_void(
            "web_editor.assets",
            "make_scss_customization",
            None,
            {"url": url, "values": values, "context": {"website_id": website_id}},
            database,
        )
    return applied


def _split_data_keys(value: Any) -> list[str]:
    return [key.strip() for key in str(value or "").split(",") if key.strip()]


def _apply_customize_data(
    is_view_data: bool,
    enable: list[str],
    disable: list[str],
    reset_view_arch: bool,
    website_id: int,
    database: str | None,
) -> None:
    """Implement Odoo's theme_customize_data controller through model RPC calls."""
    model = "ir.ui.view" if is_view_data else "ir.asset"
    all_keys = sorted(set(enable) | set(disable))
    if not all_keys:
        return
    records = _call(
        model,
        "search_read",
        [[
            ("key", "in", all_keys),
            "|",
            ("website_id", "=", website_id),
            ("website_id", "=", False),
        ]],
        {"fields": ["id", "key", "active"], "context": {"active_test": False}},
        database,
    )
    enable_ids = [int(item["id"]) for item in records if item.get("key") in enable]
    disable_records = [item for item in records if item.get("key") in disable and item.get("active")]
    disable_ids = [int(item["id"]) for item in disable_records]
    if reset_view_arch and is_view_data:
        for record_id in disable_ids:
            _call_ui_void(model, "reset_arch", [record_id], {"mode": "hard"}, database)
    if enable_ids:
        _call(model, "write", [enable_ids, {"active": True}], {}, database)
    if disable_ids:
        _call(model, "write", [disable_ids, {"active": False}], {}, database)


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
    item: Annotated[
        str | None,
        Field(description="Optional repeatable item ID (e.g. item_0) within the selected snippet to inspect item-level options."),
    ] = None,
    search: Annotated[str | None, Field(description="Filter option ID, label, or section.")] = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """List Odoo editor option definitions from the rendered protected snippet API."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    catalog = _website_api(database).render_snippet_catalog(website)
    if snippet and snippet not in {"o_header", "o_footer"}:
        if snippet.startswith("o_mega_menu_"):
            menu_id = _mega_menu_id(snippet)
            record = _read_one("website.menu", menu_id, ["mega_menu_content", "mega_menu_classes"], database)
            selected = _mega_menu_root(
                record.get("mega_menu_content") or "",
                record.get("mega_menu_classes") or "",
            )
        else:
            if page is None:
                raise ValueError("page_id or page_url is required for snippet options")
            _, root = _page_view_arch(page, database)
            selected = find_snippet(root, snippet, occurrence)
        target_el = find_repeatable_item(selected, item) if item else selected
        options = customize_option_definitions(catalog, target_el)
    elif snippet == "o_footer" and item is not None:
        _, _, footer_el = _active_footer_view(website, database)
        blocks = _footer_snippets(footer_el)
        if occurrence < 0 or occurrence >= len(blocks):
            raise ValueError(f"footer snippet occurrence {occurrence} was not found")
        target_el = find_repeatable_item(blocks[occurrence], item)
        options = customize_option_definitions(catalog, target_el)
    else:
        options = _global_customize_definitions(catalog)
        if snippet == "o_header":
            options = [
                option for option in options if "header" in str(option.get("selector", ""))
            ]
        elif snippet == "o_footer":
            options = [
                option for option in options if "footer" in str(option.get("selector", ""))
            ]
            # Also include footer scrolltop wrapper alignment derived from snippet_options
            for opt in customize_option_definitions(catalog):
                if opt.get("apply_to") == "#o_footer_scrolltop_wrapper":
                    options.append(opt)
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
    item: Annotated[
        str | None,
        Field(description="Optional repeatable item ID (e.g. item_0) within the selected snippet to apply item-level options."),
    ] = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Apply Odoo editor customization metadata through protected model/web APIs."""
    if not options:
        raise ValueError("options must not be empty")
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    api = _website_api(database)
    catalog = api.render_snippet_catalog(website)
    with _editor_lock(website, url, database):
        if snippet is None or snippet == "o_header" or (snippet == "o_footer" and item is None):
            scrolltop_opts: dict[str, Any] = {}
            global_opts: dict[str, Any] = {}
            if snippet == "o_footer":
                all_defs = customize_option_definitions(catalog)
                st_ids = {
                    opt["id"]
                    for opt in all_defs
                    if opt.get("apply_to") == "#o_footer_scrolltop_wrapper"
                }
                for k, v in options.items():
                    if k in st_ids:
                        scrolltop_opts[k] = v
                    else:
                        global_opts[k] = v
            else:
                global_opts = dict(options)
            applied = _apply_global_customize_options(api, catalog, global_opts, website, database) if global_opts else {}
            if scrolltop_opts:
                st_view = _find_website_view_by_key("website.option_footer_scrolltop", website, database)
                st_root = parse_view_arch(st_view["arch"])
                st_matches = st_root.xpath('.//div[@id="o_footer_scrolltop_wrapper"]')
                if not st_matches:
                    raise ValueError("footer scrolltop view has no #o_footer_scrolltop_wrapper")
                st_wrap = st_matches[0]
                footer_shell = parse_view_arch("<root><div id='wrapwrap'><footer></footer></div></root>")
                footer_shell.xpath(".//footer")[0].append(st_wrap)
                applied.update(apply_local_customize_options(catalog, footer_shell.xpath(".//footer")[0], scrolltop_opts, api=api))
                _save_view_section(int(st_view["id"]), st_wrap, "//div[@id='o_footer_scrolltop_wrapper']", website, database)
        elif snippet == "o_footer":
            footer_view_id, _, footer_el = _active_footer_view(website, database)
            blocks = _footer_snippets(footer_el)
            if occurrence < 0 or occurrence >= len(blocks):
                raise ValueError(f"footer snippet occurrence {occurrence} was not found")
            target_el = find_repeatable_item(blocks[occurrence], item)
            applied = apply_local_customize_options(catalog, target_el, options, api=api)
            _save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
        elif snippet.startswith("o_mega_menu_"):
            menu_id = _mega_menu_id(snippet)
            record = _read_one("website.menu", menu_id, ["mega_menu_content", "mega_menu_classes"], database)
            selected = _mega_menu_root(
                record.get("mega_menu_content") or "",
                record.get("mega_menu_classes") or "",
            )
            target_el = find_repeatable_item(selected, item) if item else selected
            applied = apply_local_customize_options(catalog, target_el, options, api=api)
            write_vals: dict[str, Any] = {
                "mega_menu_content": "".join(serialize_view(child) for child in selected),
            }
            new_classes = _mega_menu_classes_from_root(selected)
            if new_classes != (record.get("mega_menu_classes") or ""):
                write_vals["mega_menu_classes"] = new_classes
            _call(
                "website.menu",
                "write",
                [[menu_id], write_vals],
                {},
                database,
            )
        else:
            if page is None:
                raise ValueError("page_id or page_url is required for snippet options")
            view_id, root = _page_view_arch(page, database)
            selected = find_snippet(root, snippet, occurrence)
            target_el = find_repeatable_item(selected, item) if item else selected
            applied = apply_local_customize_options(catalog, target_el, options, api=api)
            _save_page_view(view_id, root, website, database)
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "applied": applied,
        "saved": True,
    }


# --------------------------- Website settings ---------------------------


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
    database: Database = None,
) -> dict:
    """Update website identity fields through one Odoo website.write call; image URLs and base64 are encoded for binary fields."""
    if all(value is None for value in (name, domain, logo, favicon)):
        raise ValueError("provide at least one website setting to edit")
    if name is not None and not name.strip():
        raise ValueError("name must not be empty")

    resolved = _resolve_website_id(website_id, database)
    values: dict[str, Any] = {}
    if name is not None:
        values["name"] = name.strip()
    if domain is not None:
        values["domain"] = domain.strip()
    if logo is not None:
        values["logo"] = _encode_website_image(logo, "logo")
    if favicon is not None:
        values["favicon"] = _encode_website_image(favicon, "favicon")

    _call("website", "write", [[resolved], values], {}, database)
    read_fields = ["id", "name", "domain"]
    read_images = []
    if logo is not None:
        read_images.append("logo")
        read_fields.append("logo")
    if favicon is not None:
        read_images.append("favicon")
        read_fields.append("favicon")
    website = _read_one("website", resolved, read_fields, database)
    result = {
        "id": website["id"],
        "name": website["name"],
        "domain": website.get("domain") or "",
    }
    if "logo" in read_images:
        result["has_logo"] = bool(website.get("logo"))
    if "favicon" in read_images:
        result["has_favicon"] = bool(website.get("favicon"))
    return {
        "website": result,
        "applied_fields": sorted(values),
    }


# --------------------------- Menu management ---------------------------


def _menu_tree(website_id: int, database: str | None) -> dict:
    tree = _call_public(
        "website.menu",
        "get_tree",
        None,
        {"website_id": website_id},
        database,
    )
    if not isinstance(tree, dict):
        raise ValueError("Odoo returned an invalid website menu tree")
    return tree


def _find_menu(node: dict, menu_id: int) -> dict | None:
    if node["fields"]["id"] == menu_id:
        return node
    for child in node["children"]:
        found = _find_menu(child, menu_id)
        if found:
            return found
    return None


def _remove_menu_node(node: dict, menu_id: int) -> dict | None:
    for child in list(node["children"]):
        if child["fields"]["id"] == menu_id:
            node["children"].remove(child)
            return child
        found = _remove_menu_node(child, menu_id)
        if found:
            return found
    return None


def _descendant_ids(node: dict) -> list[int]:
    values = []
    for child in node["children"]:
        values.append(child["fields"]["id"])
        values.extend(_descendant_ids(child))
    return values


def _menu_save_data(tree: dict) -> list[dict]:
    data: list[dict] = []

    def visit(node: dict) -> None:
        for sequence, child in enumerate(node["children"]):
            fields = dict(child["fields"])
            fields["parent_id"] = node["fields"]["id"]
            fields["sequence"] = sequence
            data.append(fields)
            visit(child)

    visit(tree)
    return data


def _save_menu_tree(website_id: int, tree: dict, to_delete: list[int], database: str | None) -> None:
    _call(
        "website.menu",
        "save",
        [website_id, {"data": _menu_save_data(tree), "to_delete": to_delete}],
        {},
        database,
    )


def _menu_listing(tree: dict) -> list[dict]:
    menus: list[dict] = []

    def visit(node: dict, depth: int) -> None:
        menus.append({**node["fields"], "depth": depth})
        for child in node["children"]:
            visit(child, depth + 1)

    visit(tree, 0)
    return menus


@tool_name("list_menus")
@odoo_versions("18.0")
def list_menus(website_id: WebsiteId = None, database: Database = None) -> dict:
    """List the selected website's Odoo menu tree, including IDs, parents, and positions."""
    resolved = _resolve_website_id(website_id, database)
    tree = _menu_tree(resolved, database)
    return {"website_id": resolved, "root_menu_id": tree["fields"]["id"], "menus": _menu_listing(tree)}


@tool_name("add_menu")
@odoo_versions("18.0")
def add_menu(
    name: Annotated[str, Field(description="Menu label shown to website visitors.")],
    url: Annotated[str, Field(description="Internal or external URL, or # for a dropdown container.")],
    parent_menu_id: Annotated[int | None, Field(description="Parent menu ID; omitted adds to the website's root menu.")] = None,
    position: Annotated[int | None, Field(description="Zero-based position among siblings; omitted appends.")] = None,
    new_window: bool = False,
    is_mega_menu: bool = False,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Add a menu through website.menu.save, matching the Odoo 18 Edit Menu dialog."""
    if not name.strip():
        raise ValueError("name must not be empty")
    resolved = _resolve_website_id(website_id, database)
    tree = _menu_tree(resolved, database)
    parent = _find_menu(tree, parent_menu_id) if parent_menu_id is not None else tree
    if parent is None:
        raise ValueError(f"parent menu {parent_menu_id} was not found")
    if position is not None and (position < 0 or position > len(parent["children"])):
        raise ValueError(f"position must be between 0 and {len(parent['children'])}")
    temporary_id = f"new-{id(object())}"
    node = {
        "fields": {
            "id": temporary_id,
            "name": name.strip(),
            "url": url.strip(),
            "new_window": new_window,
            "is_mega_menu": is_mega_menu,
            "sequence": position or 0,
            "parent_id": parent["fields"]["id"],
        },
        "children": [],
        "is_homepage": False,
    }
    parent["children"].insert(len(parent["children"]) if position is None else position, node)
    _save_menu_tree(resolved, tree, [], database)
    records = _call(
        "website.menu",
        "search_read",
        [[
            ("website_id", "=", resolved),
            ("name", "=", name.strip()),
            ("url", "=", url.strip()),
        ]],
        {"fields": ["id", "name", "url", "parent_id", "sequence"], "limit": 5, "order": "id desc"},
        database,
    )
    expected_parent = parent["fields"]["id"]
    record = next(
        (candidate for candidate in records if _m2o_id(candidate.get("parent_id")) == expected_parent),
        records[0] if records else None,
    )
    if record is None:
        raise ValueError("menu was saved but could not be re-read")
    return {"website_id": resolved, "menu": record}


@tool_name("remove_menu")
@odoo_versions("18.0")
def remove_menu(menu_id: int, website_id: WebsiteId = None, database: Database = None) -> dict:
    """Remove a menu and its descendants, as the Odoo 18 menu dialog does."""
    resolved = _resolve_website_id(website_id, database)
    tree = _menu_tree(resolved, database)
    if menu_id == tree["fields"]["id"]:
        raise ValueError("the root website menu cannot be removed")
    node = _remove_menu_node(tree, menu_id)
    if node is None:
        raise ValueError(f"menu {menu_id} was not found")
    deleted = [menu_id, *_descendant_ids(node)]
    _save_menu_tree(resolved, tree, deleted, database)
    return {"website_id": resolved, "removed_menu_ids": deleted}


@tool_name("move_menu")
@odoo_versions("18.0")
def move_menu(
    menu_id: int,
    position: Annotated[int | None, Field(description="New zero-based position among siblings.")] = None,
    parent_menu_id: Annotated[int | None, Field(description="New parent ID; omitted keeps the current parent.")] = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Move a menu to a new sibling position and/or parent through website.menu.save."""
    if position is None and parent_menu_id is None:
        raise ValueError("provide position and/or parent_menu_id")
    resolved = _resolve_website_id(website_id, database)
    tree = _menu_tree(resolved, database)
    if menu_id == tree["fields"]["id"]:
        raise ValueError("the root website menu cannot be moved")
    node = _find_menu(tree, menu_id)
    if node is None:
        raise ValueError(f"menu {menu_id} was not found")
    current_parent_id = _m2o_id(node["fields"].get("parent_id"))
    new_parent = _find_menu(tree, parent_menu_id) if parent_menu_id is not None else _find_menu(tree, current_parent_id)
    if new_parent is None:
        raise ValueError("new parent menu was not found")
    if new_parent is node or _find_menu(node, new_parent["fields"]["id"]):
        raise ValueError("a menu cannot be moved below itself")
    _remove_menu_node(tree, menu_id)
    index = len(new_parent["children"]) if position is None else position
    if index < 0 or index > len(new_parent["children"]):
        raise ValueError(f"position must be between 0 and {len(new_parent['children'])}")
    new_parent["children"].insert(index, node)
    _save_menu_tree(resolved, tree, [], database)
    return {
        "website_id": resolved,
        "menu_id": menu_id,
        "parent_menu_id": new_parent["fields"]["id"],
        "position": index,
    }


@tool_name("edit_menu")
@odoo_versions("18.0")
def edit_menu(
    menu_id: int,
    name: str | None = None,
    url: str | None = None,
    new_window: bool | None = None,
    is_mega_menu: bool | None = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Edit menu label, URL, new-window behavior, or mega-menu status through website.menu.save."""
    if all(value is None for value in (name, url, new_window, is_mega_menu)):
        raise ValueError("provide at least one menu field to edit")
    resolved = _resolve_website_id(website_id, database)
    tree = _menu_tree(resolved, database)
    node = _find_menu(tree, menu_id)
    if node is None:
        raise ValueError(f"menu {menu_id} was not found")
    if name is not None:
        if not name.strip():
            raise ValueError("name must not be empty")
        node["fields"]["name"] = name.strip()
    if url is not None:
        node["fields"]["url"] = url.strip()
    if new_window is not None:
        node["fields"]["new_window"] = new_window
    if is_mega_menu is not None:
        node["fields"]["is_mega_menu"] = is_mega_menu
    _save_menu_tree(resolved, tree, [], database)
    return {"website_id": resolved, "menu": node["fields"]}


# --------------------------- Page management ---------------------------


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
    resolved = _resolve_website_id(website_id, database)
    domain: list[Any] = ["|", ("website_id", "=", resolved), ("website_id", "=", False)]
    if search:
        domain += ["|", ("name", "ilike", search), ("url", "ilike", search)]
    pages = _call(
        "website.page",
        "search_read",
        [domain],
        {
            "fields": [
                "id", "name", "url", "website_id", "website_published",
                "website_indexed", "is_in_menu", "header_visible", "footer_visible",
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
    name: Annotated[str, Field(description="Page name. Odoo slugifies it into the initial URL as the New Page dialog does.")],
    website_id: WebsiteId = None,
    add_menu: bool = False,
    published: bool = False,
    template: Annotated[str, Field(description="Odoo page template XML ID. Defaults to the blank website page template.")] = "website.default_page",
    database: Database = None,
) -> dict:
    """Create a website page through website.new_page; snippets are added later with insert_snippet rather than raw arch HTML."""
    if not name.strip():
        raise ValueError("name must not be empty")
    resolved = _resolve_website_id(website_id, database)
    result = _call_public(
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
        page = _read_one("website.page", page_id, ["website_published"], database)
        if not page["website_published"]:
            _call_public(
                "website.page",
                "website_publish_button",
                [page_id],
                {"context": {"website_id": resolved}},
                database,
            )
    page = _read_one(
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
    page = _page_record(page_id, page_url, website_id, database)
    values: dict[str, Any] = {}
    for key, value in {"name": name, "url": url}.items():
        if value is not None:
            values[key] = value
    if not values:
        raise ValueError("provide at least one page property to edit")
    _call("website.page", "write", [[page["id"]], values], {}, database)
    updated = _page_record(int(page["id"]), None, website_id, database)
    return {"page": updated}


def _set_page_published(
    published: bool,
    page_id: int | None,
    page_url: str | None,
    website_id: int | None,
    database: str | None,
) -> dict:
    page = _page_record(page_id, page_url, website_id, database)
    current = bool(page["website_published"])
    if current != published:
        _call_public(
            "website.page",
            "website_publish_button",
            [int(page["id"])],
            {"context": {"website_id": _m2o_id(page.get("website_id")) or website_id or _resolve_website_id(None, database)}},
            database,
        )
    page = _read_one(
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
    page = _page_record(page_id, page_url, website_id, database)
    values: dict[str, Any] = {}
    if title is not None:
        values["website_meta_title"] = title
    if description is not None:
        values["website_meta_description"] = description
    if keywords is not None:
        values["website_meta_keywords"] = ", ".join(keywords) if isinstance(keywords, list) else keywords
    if social_image_url is not None:
        values["website_meta_og_img"] = social_image_url
    if indexed is not None:
        values["website_indexed"] = indexed
    if not values:
        raise ValueError("provide at least one SEO field")
    _call("website.page", "write", [[page["id"]], values], {}, database)
    updated = _read_one(
        "website.page",
        int(page["id"]),
        [
            "id", "name", "url", "website_meta_title", "website_meta_description",
            "website_meta_keywords", "website_meta_og_img", "website_indexed",
        ],
        database,
    )
    return {"page": updated, "applied_fields": sorted(values)}


# --------------------------- Theme management ---------------------------


def _available_themes(database: str | None) -> list[dict]:
    domain = _call_public("ir.module.module", "get_themes_domain", [], {}, database)
    records = _call(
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
    return records


def _scss_literal(
    value: str | int | float | bool | list[str] | None,
    *,
    color: bool = False,
) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        items = [_scss_literal(item, color=color) for item in value if str(item).strip()]
        if not items:
            return "null"
        return "(" + ", ".join(items) + ")"
    text = str(value).strip()
    if not text:
        return "null"
    if text.startswith(("'", '"')) or re.fullmatch(
        r"(?:null|true|false|inherit|initial|unset|revert|transparent|currentcolor|[-+]?(?:\d*\.)?\d+(?:[A-Za-z%]+)?|#[0-9A-Fa-f]{3,8}|(?:rgb|rgba|hsl|hsla|var|url|calc|linear-gradient|radial-gradient)\(.*\))",
        text,
        re.IGNORECASE,
    ):
        return text
    if color and re.fullmatch(r"[A-Za-z]+(?:[A-Za-z0-9_-]*)", text):
        return text
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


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
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    catalog = _website_api(database).render_snippet_catalog(website)
    options = _global_customize_definitions(catalog)
    if search:
        needle = search.casefold()
        options = [
            option
            for option in options
            if needle in str(option.get("id", "")).casefold()
            or needle in str(option.get("label", "")).casefold()
            or needle in str(option.get("section", "")).casefold()
        ]
    themes = _available_themes(database)
    website_record = _read_one("website", website, ["theme_id"], database)
    current_theme_id = _m2o_id(website_record.get("theme_id"))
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


@tool_name("set_theme_options")
@odoo_versions("18.0")
def set_theme_options(
    variables: Annotated[
        dict[str, str | int | float | bool | list[str] | None],
        Field(description="Semantic user_values.scss keys and values, such as layout, font, headings-font, google-fonts, and font-size-base."),
    ] | None = None,
    colors: Annotated[
        dict[str, str | int | float | bool | None],
        Field(description="user_color_palette.scss keys and CSS colors, such as o-color-1: #123456."),
    ] | None = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Simplified UI-equivalent SCSS customization through web_editor.assets.make_scss_customization."""
    resolved = _resolve_website_id(website_id, database)
    if not variables and not colors:
        raise ValueError("provide variables and/or colors")
    applied: dict[str, dict[str, str]] = {}
    if variables:
        invalid = [key for key in variables if not re.fullmatch(r"[A-Za-z0-9_-]+", key)]
        if invalid:
            raise ValueError(f"invalid theme variable key(s): {invalid}")
        values = {key: _scss_literal(value) for key, value in variables.items()}
        _call_ui_void(
            "web_editor.assets",
            "make_scss_customization",
            None,
            {
                "url": "/website/static/src/scss/options/user_values.scss",
                "values": values,
                "context": {"website_id": resolved},
            },
            database,
        )
        applied["variables"] = values
    if colors:
        invalid = [key for key in colors if not re.fullmatch(r"[A-Za-z0-9_-]+", key)]
        if invalid:
            raise ValueError(f"invalid color key(s): {invalid}")
        values = {key: _scss_literal(value, color=True) for key, value in colors.items()}
        _call_ui_void(
            "web_editor.assets",
            "make_scss_customization",
            None,
            {
                "url": "/website/static/src/scss/options/colors/user_color_palette.scss",
                "values": values,
                "context": {"website_id": resolved},
            },
            database,
        )
        applied["colors"] = values
    return {"website_id": resolved, "applied": applied}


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
    resolved = _resolve_website_id(website_id, database)
    asset_url = "/website/static/src/scss/user_custom_rules.scss"
    _call_ui_void(
        "web_editor.assets",
        "save_asset",
        None,
        {
            "url": asset_url,
            "bundle": "web.assets_frontend",
            "content": scss,
            "file_type": "scss",
            "context": {"website_id": resolved},
        },
        database,
        ("url", "bundle", "content", "file_type"),
    )
    return {
        "website_id": resolved,
        "asset": asset_url,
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
    resolved = _resolve_website_id(website_id, database)
    themes = _available_themes(database)
    needle = theme.strip().casefold()
    exact = [
        item
        for item in themes
        if needle in {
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
    result = _call_public(
        "ir.module.module",
        "button_choose_theme",
        [int(selected["id"])],
        {"context": {"website_id": resolved}},
        database,
    )
    return {
        "website_id": resolved,
        "theme": selected,
        "action": result,
    }


WEBSITE_18_TOOLS = (
    list_snippets,
    list_page_snippets,
    insert_snippet,
    edit_snippet,
    remove_snippet,
    list_customize_options,
    apply_customize_options,
    edit_website,
    list_menus,
    add_menu,
    remove_menu,
    move_menu,
    edit_menu,
    list_pages,
    create_page,
    edit_page,
    publish_page,
    unpublish_page,
    optimize_seo,
    list_theme_options,
    set_theme_options,
    set_custom_scss,
    switch_theme,
)
