"""Shared runtime context, editor locking, and view/region helpers for Odoo 18 website tools."""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from lxml import html as lxml_html
from pydantic import Field

from mcp_odoo.tools.runtime import call, call_public, config, fetch_page_html

from ..api import (
    WebsiteError,
    find_repeatable_item,
    find_snippet,
    list_snippets,
    page_wrap,
    parse_view_arch,
    render_snippet_catalog,
    render_template,
    serialize_view,
    snippet_descriptions_from_element,
    snippet_source_from_catalog,
)

_cfg = config
_call = call
_call_public = call_public
_fetch_page_html = fetch_page_html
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
TextTagName = Literal["p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"]
ItemParam = Annotated[
    str | None,
    Field(description="Optional sub-element ID (item_N, col_N, image_N, link_N, or text_N) inside the selected target."),
]
OptionsParam = Annotated[
    dict[str, Any] | None,
    Field(description="UI option IDs and values from list_customize_options."),
]
TextsParam = Annotated[
    dict[str, str] | None,
    Field(
        description=(
            "Text field IDs from list_page_snippets. Values accept safe inline HTML: "
            "b/strong, i/em, u, s/del, code, br, and a with href/title. "
            "Span/i/a elements retain only allowlisted Odoo utility and animation classes; "
            "animated spans (o_animated_text/o_animate) also retain validated animation-delay, "
            "animation-duration, --wanim-intensity styles and data-scroll-zone-start/end."
        ),
    ),
]
LinksParam = Annotated[
    dict[str, str] | None,
    Field(description="Semantic link field IDs and replacement URLs."),
]
LinkClassesParam = Annotated[
    dict[str, str] | None,
    Field(description="Link field IDs and allowlisted Odoo/Bootstrap button or link utility classes."),
]
ImagesParam = Annotated[
    dict[str, str] | None,
    Field(description="Semantic image field IDs and HTTP(S) or relative Odoo image URLs."),
]
BackgroundImagesParam = Annotated[
    dict[str, str] | None,
    Field(description="Background image field IDs and HTTP(S), relative URLs, or '' to clear."),
]
DuplicateItemsParam = Annotated[
    list[str] | None,
    Field(description="Repeatable item IDs to duplicate in the saved structure."),
]
RemoveItemsParam = Annotated[
    list[str] | None,
    Field(description="Sub-element IDs (item_N, text_N, link_N, image_N) to remove from the saved structure."),
]
DeviceVisibilityParam = Annotated[
    Literal["all", "desktop", "mobile"] | None,
    Field(description="Show the target on all devices, desktop only, or mobile only."),
]
SpacingParam = Annotated[
    dict[Literal["top", "bottom"], int] | None,
    Field(
        description=(
            "Optional top and/or bottom padding in pixels using Odoo pt*/pb* classes "
            "(0, 4, or multiples of 8 from 8 to 256) for the target."
        ),
    ),
]
TextAlignParam = Annotated[
    dict[str, Literal["left", "center", "right", "justify"]] | None,
    Field(description="Optional text field IDs and Bootstrap text alignment (left, center, right, justify)."),
]
TextStylesParam = Annotated[
    dict[str, TextStyleName] | None,
    Field(description="Optional text field IDs and Odoo/Bootstrap typography styles (default, display-1..4, h1..6, lead, small)."),
]
TextTagsParam = Annotated[
    dict[str, TextTagName] | None,
    Field(description="Optional block text field IDs and HTML block tags (p, h1..h6, blockquote)."),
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
    """Locate the active website footer view containing #footer."""
    try:
        footer_region = _rendered_region_element("footer", website_id, database)
    except Exception:
        footer_region = None
    if footer_region is not None:
        branded_footer = footer_region.xpath('.//div[@id="footer"][@data-oe-model="ir.ui.view"][@data-oe-id]')
        if branded_footer and str(branded_footer[0].get("data-oe-id") or "").isdigit():
            view_id = int(branded_footer[0].get("data-oe-id"))
            view = _read_one("ir.ui.view", view_id, ["id", "arch"], database)
            root = parse_view_arch(view["arch"])
            matches = root.xpath('.//div[@id="footer"]')
            if matches:
                return int(view["id"]), root, matches[0]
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
        raise ValueError("no active website footer view containing #footer was found")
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


_NON_EDITABLE_SLOT_TAGS = frozenset({"script", "link", "input", "textarea", "hr", "br", "owl-component"})
_EXCLUDED_SLOT_ANCESTOR_CLASSES = frozenset({"o_not_editable", "js_usermenu", "js_language_selector", "o_header_mobile"})
_EXCLUDED_SLOT_ANCESTOR_IDS = frozenset({"footer", "top_menu_collapse_mobile"})


@dataclass(frozen=True)
class DynamicStructuralSlot:
    """Dynamically discovered editable structural slot from Odoo's rendered branded HTML."""

    key: str
    region: str
    view_id: int
    view_key: str
    name: str
    xpath: str
    element: Any


def _is_excluded_slot_node(element: Any) -> bool:
    if not isinstance(element.tag, str) or element.tag.casefold() in _NON_EDITABLE_SLOT_TAGS:
        return True
    cur = element
    while cur is not None:
        if cur.get("data-oe-readonly") is not None:
            return True
        if cur.get("id") in _EXCLUDED_SLOT_ANCESTOR_IDS:
            return True
        if set(str(cur.get("class") or "").split()) & _EXCLUDED_SLOT_ANCESTOR_CLASSES:
            return True
        cur = cur.getparent()
    return False


def _rendered_region_element(
    region: str,
    website_id: int,
    database: str | None,
    page_url: str = "/",
) -> Any | None:
    """Fetch rendered branded HTML and return the <header> or <footer> element inside its document."""
    rendered_html = _fetch_page_html(page_url, website_id=website_id, database=database)
    doc = lxml_html.fromstring(rendered_html)
    region_nodes = doc.xpath(f"//div[@id='wrapwrap']/{region}") or doc.xpath(f"//{region}")
    return region_nodes[0] if region_nodes else None


def _nearest_branded_ancestor(element: Any) -> tuple[int, str] | None:
    """Return (view_id, xpath) for the nearest branded ir.ui.view ancestor-or-self."""
    cur = element
    while cur is not None:
        if (
            cur.get("data-oe-model") == "ir.ui.view"
            and str(cur.get("data-oe-id") or "").isdigit()
            and cur.get("data-oe-xpath")
        ):
            return int(cur.get("data-oe-id")), str(cur.get("data-oe-xpath"))
        cur = cur.getparent()
    return None


def _discover_structural_slots(
    region: str,
    website_id: int,
    database: str | None,
    page_url: str = "/",
) -> list[DynamicStructuralSlot]:
    """Discover active editable header/footer view slots dynamically from rendered branded HTML."""
    region_root = _rendered_region_element(region, website_id, database, page_url=page_url)
    if region_root is None:
        return []

    candidates: list[tuple[int, str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for el in region_root.xpath(".//*[@data-oe-model='ir.ui.view'][@data-oe-id][@data-oe-xpath]"):
        if _is_excluded_slot_node(el):
            continue
        if el.xpath(".//*[@data-oe-model='ir.ui.view']"):
            continue
        raw_id = str(el.get("data-oe-id") or "").strip()
        xpath = str(el.get("data-oe-xpath") or "").strip()
        if not raw_id.isdigit() or not xpath:
            continue
        pair = (int(raw_id), xpath)
        if pair in seen:
            continue
        desc = snippet_descriptions_from_element(el)
        if not (desc["text_fields"] or desc["links"] or desc["images"]):
            continue
        seen.add(pair)
        candidates.append((pair[0], xpath, el))

    if not candidates:
        return []
    view_ids = sorted({vid for vid, _, _ in candidates})
    view_rows = _call(
        "ir.ui.view",
        "read",
        [view_ids],
        {"fields": ["id", "key", "name"]},
        database,
    )
    view_meta = {int(row["id"]): row for row in view_rows}
    used_keys: dict[str, int] = {}
    slots: list[DynamicStructuralSlot] = []
    for view_id, xpath, el in candidates:
        meta = view_meta.get(view_id, {})
        view_key = str(meta.get("key") or f"ir.ui.view.{view_id}")
        count = used_keys.get(view_key, 0)
        used_keys[view_key] = count + 1
        slot_key = f"{view_key}#{count}" if count else view_key
        slots.append(
            DynamicStructuralSlot(
                key=slot_key,
                region=region,
                view_id=view_id,
                view_key=view_key,
                name=str(meta.get("name") or view_key),
                xpath=xpath,
                element=el,
            )
        )
    return slots


def _load_slot_arch_element(slot: DynamicStructuralSlot, database: str | None) -> Any:
    """Reload the clean unbranded element from ir.ui.view.arch using the discovered xpath."""
    view = _read_one("ir.ui.view", slot.view_id, ["arch"], database)
    root = parse_view_arch(view["arch"])
    matches = root.xpath(slot.xpath)
    if not matches:
        raise ValueError(f"structural view {slot.view_key!r} no longer matches xpath {slot.xpath!r}")
    return matches[0]


def _open_editable_target(
    snippet: str,
    occurrence: int,
    item: str | None,
    page: dict | None,
    website_id: int,
    database: str | None,
) -> tuple[Any, Callable[[], None]]:
    """Load an editable target element and a persistence callback for page, footer, or mega-menu blocks."""
    if snippet == "o_footer":
        footer_view_id, _, footer_el = _active_footer_view(website_id, database)
        blocks = _footer_snippets(footer_el)
        if occurrence < 0 or occurrence >= len(blocks):
            raise ValueError(f"footer snippet occurrence {occurrence} was not found")
        selected = blocks[occurrence]
        target_el = find_repeatable_item(selected, item) if item else selected

        def _save_footer() -> None:
            _save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website_id, database)

        return target_el, _save_footer

    if snippet.startswith("o_mega_menu_"):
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

        def _save_mega_menu() -> None:
            write_vals: dict[str, Any] = {
                "mega_menu_content": "".join(serialize_view(child) for child in selected),
            }
            new_classes = _mega_menu_classes_from_root(selected)
            if new_classes != (record.get("mega_menu_classes") or ""):
                write_vals["mega_menu_classes"] = new_classes
            _call("website.menu", "write", [[menu_id], write_vals], {}, database)

        return target_el, _save_mega_menu

    if page is None:
        raise ValueError("page_id or page_url is required")
    view_id, root = _page_view_arch(page, database)
    selected = find_snippet(root, snippet, occurrence)
    target_el = find_repeatable_item(selected, item) if item else selected

    def _save_page() -> None:
        _save_page_view(view_id, root, website_id, database)

    return target_el, _save_page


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


def _resolved_database(database: str | None) -> str:
    resolved = database or _cfg().instance.database
    if not resolved:
        raise WebsiteError("database is required for website API operations")
    return resolved


def _template_renderer(website_id: int, database: str | None) -> Callable[[str], Any]:
    db = _resolved_database(database)
    return lambda key: render_template(_call, db, website_id, key)


def _render_snippet_catalog(website_id: int, database: str | None) -> Any:
    return render_snippet_catalog(
        _call,
        _cfg().instance.url,
        _resolved_database(database),
        website_id,
    )


def _list_snippets(
    website_id: int,
    database: str | None,
    *,
    search: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    return list_snippets(
        _call,
        _cfg().instance.url,
        _resolved_database(database),
        website_id,
        search=search,
        limit=limit,
    )


def _snippet_source_from_catalog(
    catalog: Any,
    snippet: str,
    website_id: int,
    database: str | None,
) -> Any:
    return snippet_source_from_catalog(
        catalog,
        snippet,
        render_template_fn=_template_renderer(website_id, database),
    )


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
    """Call a void Odoo UI method, ignoring legacy None-marshalling transport errors."""
    try:
        _call_public(*args, **kwargs)
    except RuntimeError as exc:
        if "cannot marshal None" not in str(exc):
            raise
