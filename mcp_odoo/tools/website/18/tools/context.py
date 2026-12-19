"""Shared runtime context, editor locking, and view/region helpers for Odoo 18 website tools."""

from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools.runtime import call, call_public, config

from ..api import WebsiteApi, page_wrap, parse_view_arch, serialize_view

_cfg = config
_call = call
_call_public = call_public
_EDITOR_LOCKS: dict[tuple[int, str], threading.Lock] = {}
_EDITOR_LOCKS_GUARD = threading.Lock()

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


def _footer_snippets(footer_el: Any) -> list[Any]:
    return [
        el
        for el in footer_el.xpath(".//*[@data-snippet]")
        if el.getparent() is footer_el or not any(
            anc.get("data-snippet") is not None for anc in el.iterancestors() if anc is not footer_el
        )
    ]


@dataclass(frozen=True)
class StructuralViewSlot:
    """Declarative descriptor for an Odoo structural view slot editable via ir.ui.view.save."""

    key: str
    region: str
    view_key: str
    xpaths: tuple[str, ...]
    label: str | None = None
    optional: bool = False
    require_active: bool = False
    global_options: bool = False
    variant_param: str | None = None


STRUCTURAL_VIEW_SLOTS: dict[str, StructuralViewSlot] = {
    slot.key: slot
    for slot in (
        StructuralViewSlot(
            key="o_header",
            region="header",
            view_key="website.header_call_to_action",
            xpaths=("//section",),
            label="Header Call to Action",
            global_options=True,
        ),
        StructuralViewSlot(
            key="o_header_text",
            region="header",
            view_key="website.header_text_element",
            xpaths=("//t[@t-else]/div", "//li/div"),
            label="Header Text",
            optional=True,
            require_active=True,
            variant_param="_txt_elt_content",
        ),
        StructuralViewSlot(
            key="o_header_social_links",
            region="header",
            view_key="website.header_social_links",
            xpaths=("//div[@data-snippet]", "//li/div/div", "//li/div"),
            label="Header Social Links",
            optional=True,
            require_active=True,
        ),
        StructuralViewSlot(
            key="o_header_brand_name",
            region="header",
            view_key="website.option_header_brand_name",
            xpaths=("//a",),
            label="Header Brand Name",
            optional=True,
            require_active=True,
        ),
        StructuralViewSlot(
            key="o_header_sign_in",
            region="header",
            view_key="portal.user_sign_in",
            xpaths=("//a",),
            label="Header Sign In",
            optional=True,
            require_active=True,
        ),
        StructuralViewSlot(
            key="o_footer_copyright",
            region="footer",
            view_key="website.footer_copyright_company_name",
            xpaths=(
                "//span[contains(concat(' ', normalize-space(@class), ' '), ' o_footer_copyright_name ')]",
            ),
            label="Copyright",
            optional=True,
        ),
        StructuralViewSlot(
            key="o_footer_scrolltop",
            region="footer",
            view_key="website.option_footer_scrolltop",
            xpaths=("//div[@id='o_footer_scrolltop_wrapper']",),
            label="Scroll to Top",
            optional=True,
            require_active=True,
        ),
    )
}


def _structural_slots_for_region(region: str) -> list[StructuralViewSlot]:
    return [slot for slot in STRUCTURAL_VIEW_SLOTS.values() if slot.region == region]


def _active_region_variant_param(
    region: str,
    param_name: str,
    website_id: int,
    database: str | None,
) -> str | None:
    """Detect a QWeb t-set variant value declared by the active layout template for a region."""
    records = _call(
        "ir.ui.view",
        "search_read",
        [[
            ("active", "=", True),
            ("key", "like", f"website.template_{region}_%"),
            ("arch_db", "ilike", param_name),
            "|",
            ("website_id", "=", website_id),
            ("website_id", "=", False),
        ]],
        {
            "fields": ["id", "arch", "website_id"],
            "limit": 10,
            "order": "website_id desc, priority asc, id desc",
        },
        database,
    )
    if not records:
        return None
    arch = str(records[0].get("arch") or "")
    match = re.search(
        rf't-set=["\']{re.escape(param_name)}["\'][^>]*t-valuef=["\']([A-Za-z0-9_-]+)["\']',
        arch,
    )
    if match:
        return match.group(1)
    match = re.search(
        rf't-set=["\']{re.escape(param_name)}["\'][^>]*t-value=["\']\'([A-Za-z0-9_-]+)\'["\']',
        arch,
    )
    return match.group(1) if match else None


def _load_structural_slot(
    slot: StructuralViewSlot,
    website_id: int,
    database: str | None,
) -> tuple[int, Any, Any, str]:
    view = _find_website_view_by_key(slot.view_key, website_id, database)
    if slot.require_active and not view.get("active", True):
        raise ValueError(f"structural view {slot.view_key!r} is inactive")
    root = parse_view_arch(view["arch"])
    candidate_xpaths = list(slot.xpaths)
    if slot.variant_param:
        try:
            variant_val = _active_region_variant_param(slot.region, slot.variant_param, website_id, database)
        except Exception:
            variant_val = None
        if variant_val:
            candidate_xpaths = [
                f"//t[@t-if=\"{slot.variant_param} == '{variant_val}'\"]/div",
                f"//t[@t-elif=\"{slot.variant_param} == '{variant_val}'\"]/div",
                *candidate_xpaths,
            ]
    for xpath in candidate_xpaths:
        rel_xpath = "." + xpath if xpath.startswith("//") else xpath
        matches = root.xpath(rel_xpath)
        if matches:
            return int(view["id"]), root, matches[0], xpath
    raise ValueError(f"structural view {slot.view_key!r} has no editable element")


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
        distinct_websites = {
            _m2o_id(rec.get("website_id"))
            for rec in records
            if _m2o_id(rec.get("website_id")) is not None
        }
        specific = [rec for rec in records if _m2o_id(rec.get("website_id")) is not None]
        if len(distinct_websites) == 1 and len(specific) == 1:
            return specific[0]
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
