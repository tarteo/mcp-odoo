"""Odoo 18 website design tools.

Browser-backed tools drive Odoo's actual website editor. Model-backed tools use
the same menu, page, publication, theme, and asset methods as the UI.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Annotated, Any, Callable, Literal, TypeVar
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from mcp.server.fastmcp import Image
from mcp.types import CallToolResult, TextContent
from pydantic import Field

from .. import odoo_versions, tool_name
from ..common import Database
from ..runtime import call, call_public, config
from ...website_browser import WebsiteBrowser


_cfg = config
_call = call
_call_public = call_public
_EDITOR_LOCKS: dict[tuple[int, str], threading.Lock] = {}
_EDITOR_LOCKS_GUARD = threading.Lock()
_BrowserResult = TypeVar("_BrowserResult")
_SCREENSHOT_VIEWPORTS = {
    "desktop": (1440, 1000),
    "tablet": (1024, 900),
    "mobile": (390, 844),
}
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


def _browser(database: str | None) -> WebsiteBrowser:
    return WebsiteBrowser(_cfg().instance, database)


def _run_browser(
    database: str | None,
    operation: Callable[[WebsiteBrowser], _BrowserResult],
) -> _BrowserResult:
    """Run Playwright's synchronous API outside FastMCP's asyncio loop."""
    def run() -> _BrowserResult:
        with _browser(database) as browser:
            return operation(browser)

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="mcp-odoo-browser") as executor:
        return executor.submit(run).result()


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


@tool_name("screenshot_page")
@odoo_versions("18.0")
def screenshot_page(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    viewport: Annotated[
        Literal["desktop", "tablet", "mobile"],
        Field(description="Responsive viewport preset."),
    ] = "desktop",
    width: Annotated[
        int | None,
        Field(description="Custom viewport width. Must be provided together with height."),
    ] = None,
    height: Annotated[
        int | None,
        Field(description="Custom viewport height. Must be provided together with width."),
    ] = None,
    full_page: Annotated[bool, Field(description="Capture the entire scrollable page.")] = False,
    snippet: Annotated[
        str | None,
        Field(description="Optional snippet technical key to capture instead of the whole page."),
    ] = None,
    occurrence: SnippetOccurrence = 0,
    mega_menu_id: Annotated[
        int | None,
        Field(description="Open this Odoo mega menu before capturing the viewport."),
    ] = None,
    settle_ms: Annotated[
        int,
        Field(description="Additional render wait after images and fonts are ready, in milliseconds."),
    ] = 750,
    database: Database = None,
) -> CallToolResult:
    """Capture an authenticated Odoo page or semantic snippet as inline PNG content for visual verification."""
    if (width is None) != (height is None):
        raise ValueError("width and height must be provided together")
    if width is None:
        width, height = _SCREENSHOT_VIEWPORTS[viewport]
    if width < 320 or width > 2560:
        raise ValueError("width must be between 320 and 2560 pixels")
    if height < 240 or height > 2160:
        raise ValueError("height must be between 240 and 2160 pixels")
    if settle_ms < 0 or settle_ms > 15_000:
        raise ValueError("settle_ms must be between 0 and 15000")
    if occurrence < 0:
        raise ValueError("occurrence must not be negative")
    if snippet is not None and full_page:
        raise ValueError("full_page cannot be used together with snippet")
    if mega_menu_id is not None and snippet is not None:
        raise ValueError("mega_menu_id cannot be used together with snippet")
    if mega_menu_id is not None and full_page:
        raise ValueError("full_page cannot be used together with mega_menu_id")

    website, url, page = _editor_target(page_id, page_url, website_id, database)
    if page is None:
        raise ValueError("page_id or page_url is required")
    mega_menu = _screenshot_mega_menu(website, mega_menu_id, database) if mega_menu_id is not None else None

    def capture(browser: WebsiteBrowser) -> tuple[bytes, dict[str, Any]]:
        args = (website, url, width, height, full_page, snippet, occurrence, settle_ms)
        if mega_menu is None:
            return browser.capture_page_screenshot(*args)
        return browser.capture_page_screenshot(*args, mega_menu["name"])

    with _editor_lock(website, url, database):
        image_data, capture_result = _run_browser(database, capture)

    if mega_menu is not None:
        capture_result["mega_menu"] = {
            **capture_result.get("mega_menu", {}),
            "id": mega_menu["id"],
            "name": mega_menu["name"],
        }
    metadata = {
        "website_id": website,
        "page_id": page["id"],
        "page_url": url,
        "page_name": page.get("name"),
        "published": bool(page.get("website_published")),
        **capture_result,
    }
    return CallToolResult(
        content=[
            TextContent(type="text", text=json.dumps(metadata, indent=2)),
            Image(data=image_data, format="png").to_image_content(),
        ],
        structuredContent=metadata,
    )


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

    def list_in_editor(browser: WebsiteBrowser) -> list[dict]:
        browser.open_editor(website, url)
        return browser.list_snippets(search=search, limit=limit)

    with _editor_lock(website, url, database):
        snippets = _run_browser(database, list_in_editor)
    return {
        "website_id": website,
        "page_url": url,
        "page_id": page and page["id"],
        "snippets": snippets,
    }


@tool_name("list_page_snippets")
@odoo_versions("18.0")
def list_page_snippets(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """List page blocks, the editable header, and mega menus with semantic field IDs. Do not edit raw HTML."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    if page is None:
        raise ValueError("page_id or page_url is required")

    def inspect_page(browser: WebsiteBrowser) -> list[dict]:
        browser.open_editor(website, url)
        return browser.page_snippets()

    with _editor_lock(website, url, database):
        snippets = _run_browser(database, inspect_page)
    return {"website_id": website, "page_id": page["id"], "page_url": url, "snippets": snippets}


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
    if position is not None:
        raise ValueError("provide either target_snippet or position, not both")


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
                "anchor; o_header and o_mega_menu_<id> are legal only when Odoo exposes a matching drop zone."
            ),
        ),
    ] = None,
    target_occurrence: SnippetOccurrence = 0,
    position: Annotated[int | None, Field(description="Zero-based legal top-level insertion position; omitted appends.")] = None,
    options: Annotated[
        dict[str, Any] | None,
        Field(description="Option IDs and UI values from list_customize_options."),
    ] = None,
    content: Annotated[
        dict[str, str] | None,
        Field(description="Text field IDs and literal replacement text from list_page_snippets."),
    ] = None,
    content_markdown: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Text field IDs and restricted inline Markdown. Supports **bold**, *italic*, "
                "~~strikethrough~~, and [label](URL), applied through Odoo's toolbar."
            ),
        ),
    ] = None,
    formatting: Annotated[
        dict[str, dict[str, Any]] | None,
        Field(
            description=(
                "Semantic inline formatting by text field ID. Supports bold, italic, underline, "
                "strikethrough, color, background_color, alignment, text_style, font_size, list_style, "
                "link, remove_format, animate, highlight, icon, and ranges."
            ),
        ),
    ] = None,
    links: Annotated[
        dict[str, str] | None,
        Field(description="Link field IDs and new URLs from list_page_snippets."),
    ] = None,
    images: Annotated[
        dict[str, str] | None,
        Field(description="Image field IDs and image URLs, changed through Odoo's media dialog."),
    ] = None,
    duplicate_items: Annotated[
        list[str] | None,
        Field(description="Repeatable item IDs to duplicate through Odoo's Duplicate Container control."),
    ] = None,
    remove_items: Annotated[
        list[str] | None,
        Field(description="Repeatable item IDs to remove through Odoo's Remove control."),
    ] = None,
    database: Database = None,
) -> dict:
    """Drag/drop an Odoo 18 snippet through legal data-drop-in/data-drop-near zones, optionally edit its content/options, and Save."""
    _validate_placement(placement, target_snippet, position)
    if target_occurrence < 0:
        raise ValueError("target_occurrence must not be negative")
    if position is not None and position < 0:
        raise ValueError("position must not be negative")
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    if page is None:
        raise ValueError("page_id or page_url is required")
    overlap = set(content or {}) & set(content_markdown or {})
    if overlap:
        raise ValueError(f"fields cannot be both content and content_markdown: {sorted(overlap)}")

    def insert_in_editor(browser: WebsiteBrowser) -> dict:
        browser.open_editor(website, url)
        return browser.insert_snippet(
            snippet,
            target_snippet,
            target_occurrence,
            placement,
            position,
            options,
            content,
            content_markdown,
            formatting,
            links,
            images,
            duplicate_items,
            remove_items,
        )

    with _editor_lock(website, url, database):
        result = _run_browser(database, insert_in_editor)
    return {"website_id": website, "page_id": page["id"], "page_url": url, **result}


@tool_name("edit_snippet")
@odoo_versions("18.0")
def edit_snippet(
    snippet: Annotated[
        str,
        Field(
            description=(
                "Technical key from list_page_snippets. Use o_header for the site header or "
                "the listed o_mega_menu_<id> key for a mega-menu region."
            ),
        ),
    ],
    occurrence: SnippetOccurrence,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    options: Annotated[dict[str, Any] | None, Field(description="UI option IDs and values from list_customize_options.")] = None,
    content: Annotated[dict[str, str] | None, Field(description="Semantic text field IDs and literal replacement text.")] = None,
    content_markdown: Annotated[
        dict[str, str] | None,
        Field(description="Text field IDs with **bold**, *italic*, ~~strikethrough~~, and [link](URL) markup."),
    ] = None,
    formatting: Annotated[
        dict[str, dict[str, Any]] | None,
        Field(description="Semantic toolbar formatting by text field ID, with optional partial ranges."),
    ] = None,
    links: Annotated[dict[str, str] | None, Field(description="Semantic link field IDs and replacement URLs.")] = None,
    images: Annotated[dict[str, str] | None, Field(description="Semantic image field IDs and image URLs.")] = None,
    duplicate_items: Annotated[list[str] | None, Field(description="Repeatable item IDs to duplicate with Odoo UI controls.")] = None,
    remove_items: Annotated[list[str] | None, Field(description="Repeatable item IDs to remove with Odoo UI controls.")] = None,
    database: Database = None,
) -> dict:
    """Edit a page block, header, or mega menu through Odoo typing, media/link, and option controls."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    if page is None:
        raise ValueError("page_id or page_url is required")
    overlap = set(content or {}) & set(content_markdown or {})
    if overlap:
        raise ValueError(f"fields cannot be both content and content_markdown: {sorted(overlap)}")

    def edit_in_editor(browser: WebsiteBrowser) -> dict:
        browser.open_editor(website, url)
        return browser.edit_snippet(
            snippet,
            occurrence,
            options,
            content,
            content_markdown,
            formatting,
            links,
            images,
            duplicate_items,
            remove_items,
        )

    with _editor_lock(website, url, database):
        result = _run_browser(database, edit_in_editor)
    return {"website_id": website, "page_id": page["id"], "page_url": url, **result}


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
    """Remove a snippet using the selected block's Odoo 18 Remove Block control and save the page."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)
    if page is None:
        raise ValueError("page_id or page_url is required")

    def remove_in_editor(browser: WebsiteBrowser) -> None:
        browser.open_editor(website, url)
        browser.remove_snippet(snippet, occurrence)

    with _editor_lock(website, url, database):
        _run_browser(database, remove_in_editor)
    return {
        "website_id": website,
        "page_id": page["id"],
        "page_url": url,
        "snippet": snippet,
        "occurrence": occurrence,
        "removed": True,
    }


@tool_name("list_customize_options")
@odoo_versions("18.0")
def list_customize_options(
    snippet: Annotated[
        str | None,
        Field(
            description=(
                "Snippet key to inspect. Use o_header for header template/options or an "
                "o_mega_menu_<id> key from list_page_snippets; omit for global theme controls."
            ),
        ),
    ] = None,
    occurrence: SnippetOccurrence = 0,
    search: Annotated[str | None, Field(description="Filter option ID, label, or section.")] = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Inspect the live Odoo 18 Customize panel and return semantic option IDs, current values, and UI choices."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)

    def inspect_options(browser: WebsiteBrowser) -> list[dict]:
        browser.open_editor(website, url)
        return browser.list_customize_options(snippet, occurrence, search)

    with _editor_lock(website, url, database):
        options = _run_browser(database, inspect_options)
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "occurrence": occurrence,
        "options": options,
    }


@tool_name("apply_customize_options")
@odoo_versions("18.0")
def apply_customize_options(
    options: Annotated[dict[str, Any], Field(description="Option IDs and values returned by list_customize_options.")],
    snippet: Annotated[
        str | None,
        Field(
            description=(
                "Snippet/region key. Use o_header for header customization or an "
                "o_mega_menu_<id> key from list_page_snippets; omit for global theme controls."
            ),
        ),
    ] = None,
    occurrence: SnippetOccurrence = 0,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Apply UI customization choices through Odoo's real input, select, toggle, and theme controls."""
    if not options:
        raise ValueError("options must not be empty")
    website, url, page = _editor_target(page_id, page_url, website_id, database)

    def apply_in_editor(browser: WebsiteBrowser) -> dict[str, Any]:
        browser.open_editor(website, url)
        if snippet is not None:
            browser._select_snippet(snippet, occurrence)
        else:
            browser.page.locator(".o_we_customize_theme_btn").click()
            browser.page.wait_for_timeout(800)
        applied_values = browser.apply_customize_options(options)
        browser.save()
        return applied_values

    with _editor_lock(website, url, database):
        applied = _run_browser(database, apply_in_editor)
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


def _screenshot_mega_menu(website_id: int, menu_id: int, database: str | None) -> dict:
    tree = _menu_tree(website_id, database)
    node = _find_menu(tree, menu_id)
    if node is None:
        raise ValueError(f"menu {menu_id} was not found on website {website_id}")
    fields = node["fields"]
    if not fields.get("is_mega_menu"):
        raise ValueError(f"menu {menu_id} is not a mega menu")
    matches: list[int] = []

    def collect(current: dict) -> None:
        current_fields = current["fields"]
        if current_fields.get("is_mega_menu") and current_fields.get("name") == fields.get("name"):
            matches.append(current_fields["id"])
        for child in current["children"]:
            collect(child)

    collect(tree)
    if len(matches) > 1:
        raise ValueError(
            f"mega menu {menu_id} cannot be targeted because multiple mega menus are named "
            f"{fields.get('name')!r}; use distinct menu labels"
        )
    return {"id": fields["id"], "name": fields["name"]}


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
    header_visible: bool | None = None,
    footer_visible: bool | None = None,
    header_overlay: bool | None = None,
    header_color: str | None = None,
    header_text_color: str | None = None,
    visibility: Literal["public", "connected", "password", "restricted_group"] | None = None,
    visibility_password: str | None = None,
    groups_id: list[int] | None = None,
    date_publish: str | None = None,
    database: Database = None,
) -> dict:
    """Edit semantic website page properties as the page settings UI does; page content remains snippet-only."""
    page = _page_record(page_id, page_url, website_id, database)
    values: dict[str, Any] = {}
    for key, value in {
        "name": name,
        "url": url,
        "header_visible": header_visible,
        "footer_visible": footer_visible,
        "header_overlay": header_overlay,
        "header_color": header_color,
        "header_text_color": header_text_color,
        "visibility": visibility,
        "date_publish": date_publish,
    }.items():
        if value is not None:
            values[key] = value
    if values.get("visibility") == "public":
        values["visibility"] = ""
    if visibility_password is not None:
        if visibility != "password":
            raise ValueError("visibility_password requires visibility='password'")
        values["visibility_password_display"] = visibility_password
    if groups_id is not None:
        if visibility != "restricted_group":
            raise ValueError("groups_id requires visibility='restricted_group'")
        values["groups_id"] = [(6, 0, groups_id)]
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


def _scss_literal(value: str | int | float | bool | None, *, color: bool = False) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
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
    """List live Odoo 18 Theme controls plus available website themes for switch_theme."""
    website, url, page = _editor_target(page_id, page_url, website_id, database)

    def inspect_theme_options(browser: WebsiteBrowser) -> list[dict]:
        browser.open_editor(website, url)
        return browser.list_customize_options(None, 0, search)

    with _editor_lock(website, url, database):
        options = _run_browser(database, inspect_theme_options)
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
        dict[str, str | int | float | bool | None],
        Field(description="Semantic user_values.scss keys and values, such as layout, font, and font-size-base."),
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
    screenshot_page,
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
    switch_theme,
)
