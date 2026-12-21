"""Shared runtime context, editor locking, and view/region helpers for Odoo 18 website tools."""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import Field

from mcp_odoo.tools.runtime import call, call_public, config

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


def _filter_active_website_views(records: list[dict], website_id: int) -> list[dict]:
    """Deduplicate ir.ui.view records by key (preferring website_id) and keep active ones."""
    specific_by_key: dict[str, dict] = {}
    generic_by_key: dict[str, dict] = {}
    ordered_keys: list[str] = []
    for rec in records:
        rec_key = str(rec.get("key") or f"__id_{rec['id']}")
        rec_website_id = _m2o_id(rec.get("website_id"))
        if rec_website_id not in (None, website_id):
            continue
        if rec_key not in ordered_keys:
            ordered_keys.append(rec_key)
        if rec_website_id == website_id:
            specific_by_key.setdefault(rec_key, rec)
        else:
            generic_by_key.setdefault(rec_key, rec)
    resolved: list[dict] = []
    for key in ordered_keys:
        selected = specific_by_key.get(key) or generic_by_key[key]
        if selected.get("active", True):
            resolved.append(selected)
    return resolved


def _search_active_views_by_keys(
    keys: list[str] | tuple[str, ...],
    website_id: int,
    database: str | None,
    *,
    fields: list[str],
) -> list[dict]:
    if not keys:
        return []
    records = _call(
        "ir.ui.view",
        "search_read",
        [[
            ("key", "in", list(keys)),
            "|",
            ("website_id", "=", website_id),
            ("website_id", "=", False),
        ]],
        {
            "fields": fields,
            "limit": max(20, len(keys) * 4),
            "order": "website_id desc, id desc",
            "context": {"active_test": False, "website_id": website_id},
        },
        database,
    )
    return _filter_active_website_views(records, website_id)


def _active_footer_view(website_id: int, database: str | None) -> tuple[int, Any, Any]:
    """Locate the active website footer view containing #footer via ir.ui.view."""
    layout_views = _call(
        "ir.ui.view",
        "search_read",
        [[("key", "=", "website.layout")]],
        {"fields": ["id"], "limit": 5, "order": "website_id desc, id"},
        database,
    )
    layout_ids = [int(v["id"]) for v in layout_views]
    records: list[dict] = []
    if layout_ids:
        raw_records = _call(
            "ir.ui.view",
            "search_read",
            [[
                ("inherit_id", "in", layout_ids),
                ("arch_db", "ilike", 'id="footer"'),
                "|",
                ("website_id", "=", website_id),
                ("website_id", "=", False),
            ]],
            {
                "fields": ["id", "key", "arch", "website_id", "active"],
                "limit": 20,
                "order": "website_id desc, priority asc, id desc",
                "context": {"active_test": False, "website_id": website_id},
            },
            database,
        )
        records = _filter_active_website_views(raw_records, website_id)
    if not records:
        raw_records = _call(
            "ir.ui.view",
            "search_read",
            [[
                ("type", "=", "qweb"),
                ("inherit_id", "!=", False),
                ("key", "not in", ["web.frontend_layout", "digest.digest_mail_main"]),
                ("arch_db", "ilike", 'id="footer"'),
                "|",
                ("website_id", "=", website_id),
                ("website_id", "=", False),
            ]],
            {
                "fields": ["id", "key", "arch", "website_id", "active"],
                "limit": 20,
                "order": "website_id desc, priority asc, id desc",
                "context": {"active_test": False, "website_id": website_id},
            },
            database,
        )
        records = _filter_active_website_views(raw_records, website_id)
    if not records:
        raise ValueError("no active website footer view containing #footer was found")
    selected = next(
        (r for r in records if _m2o_id(r.get("website_id")) == website_id),
        records[0],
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


_REGION_SLOT_KEYS: dict[str, tuple[str, ...]] = {
    "header": (
        "website.header_call_to_action",
        "website.header_text_element",
        "website.header_social_links",
        "website.option_header_brand_name",
    ),
    "footer": (
        "website.footer_copyright_company_name",
        "website.option_footer_scrolltop",
    ),
}

_SLOT_WRAPPER_TAGS = frozenset({"data", "xpath", "t", "li"})
_NON_EDITABLE_SLOT_TAGS = frozenset({"script", "link", "input", "textarea", "hr", "br", "owl-component"})


@dataclass(frozen=True)
class StructuralSlot:
    """Editable header/footer view slot resolved from region view keys via RPC."""

    key: str
    region: str
    view_id: int
    view_key: str
    name: str
    xpath: str
    element: Any


def _extract_header_text_mode(arch: str) -> str | None:
    root = parse_view_arch(arch)
    for call_el in root.xpath(".//t[@t-call='website.placeholder_header_text_element']"):
        for set_el in call_el.xpath("./t[@t-set='_txt_elt_content']"):
            if set_el.get("t-valuef") is not None:
                return set_el.get("t-valuef")
            raw = (set_el.get("t-value") or "").strip()
            if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
                return raw[1:-1]
            if raw:
                return raw
    return None


def _header_text_mode(website_id: int, database: str | None) -> str | None:
    raw_headers = _call(
        "ir.ui.view",
        "search_read",
        [[
            ("type", "=", "qweb"),
            ("inherit_id", "!=", False),
            ("arch_db", "ilike", "placeholder_header_text_element"),
            "|",
            ("website_id", "=", website_id),
            ("website_id", "=", False),
        ]],
        {
            "fields": ["id", "key", "arch", "website_id", "active"],
            "limit": 20,
            "order": "website_id desc, id desc",
            "context": {"active_test": False, "website_id": website_id},
        },
        database,
    )
    for rec in _filter_active_website_views(raw_headers, website_id):
        arch = rec.get("arch")
        if not arch:
            continue
        mode = _extract_header_text_mode(arch)
        if mode:
            return mode
    return None


def _first_editable_slot_element(node: Any, *, header_text_mode: str | None = None) -> Any | None:
    if not isinstance(node.tag, str):
        return None
    tag = node.tag.casefold()
    if tag in _NON_EDITABLE_SLOT_TAGS or node.get("data-oe-readonly") is not None:
        return None
    if tag not in _SLOT_WRAPPER_TAGS:
        desc = snippet_descriptions_from_element(node)
        return node if (desc["text_fields"] or desc["links"] or desc["images"]) else None

    children = [c for c in node if isinstance(c.tag, str)]
    t_branches = [
        c
        for c in children
        if c.tag.casefold() == "t"
        and (c.get("t-if") is not None or c.get("t-elif") is not None or c.get("t-else") is not None)
    ]
    if t_branches:
        if header_text_mode:
            for branch in t_branches:
                cond = branch.get("t-if") or branch.get("t-elif") or ""
                if f"'{header_text_mode}'" in cond or f'"{header_text_mode}"' in cond:
                    found = _first_editable_slot_element(branch, header_text_mode=header_text_mode)
                    if found is not None:
                        return found
        for branch in t_branches:
            if branch.get("t-else") is not None:
                found = _first_editable_slot_element(branch, header_text_mode=header_text_mode)
                if found is not None:
                    return found

    for child in children:
        found = _first_editable_slot_element(child, header_text_mode=header_text_mode)
        if found is not None:
            return found
    return None


def _slot_element_from_arch(
    arch: str,
    *,
    header_text_mode: str | None = None,
) -> tuple[Any, str] | None:
    root = parse_view_arch(arch)
    el = _first_editable_slot_element(root, header_text_mode=header_text_mode)
    if el is None:
        return None
    return el, root.getroottree().getpath(el)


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


def _build_slot(
    rec: dict,
    region: str,
    *,
    header_text_mode: str | None = None,
) -> StructuralSlot | None:
    view_key = str(rec.get("key") or f"ir.ui.view.{rec['id']}")
    arch = rec.get("arch")
    if not arch:
        return None
    resolved = _slot_element_from_arch(arch, header_text_mode=header_text_mode)
    if resolved is None:
        return None
    el, xpath = resolved
    return StructuralSlot(
        key=view_key,
        region=region,
        view_id=int(rec["id"]),
        view_key=view_key,
        name=str(rec.get("name") or view_key),
        xpath=xpath,
        element=el,
    )


def _discover_structural_slots(
    region: str,
    website_id: int,
    database: str | None,
) -> list[StructuralSlot]:
    """Resolve active editable header/footer slots from region view keys via RPC."""
    slot_keys = _REGION_SLOT_KEYS.get(region, ())
    if not slot_keys:
        return []
    query_keys = list(slot_keys)
    if region == "footer":
        query_keys.append("website.footer_no_copyright")

    active_views = _search_active_views_by_keys(
        query_keys,
        website_id,
        database,
        fields=["id", "key", "name", "arch", "website_id", "active"],
    )
    by_key = {str(rec.get("key")): rec for rec in active_views if rec.get("key")}

    header_text_mode: str | None = None
    if region == "header" and "website.header_text_element" in by_key:
        header_text_mode = _header_text_mode(website_id, database)

    hide_copyright = region == "footer" and "website.footer_no_copyright" in by_key
    slots: list[StructuralSlot] = []
    for key in slot_keys:
        if hide_copyright and key == "website.footer_copyright_company_name":
            continue
        rec = by_key.get(key)
        if rec is None:
            continue
        slot = _build_slot(rec, region, header_text_mode=header_text_mode)
        if slot is not None:
            slots.append(slot)
    return slots


def _find_structural_slot_by_key(
    region: str,
    slot_key: str,
    website_id: int,
    database: str | None,
) -> StructuralSlot | None:
    for slot in _discover_structural_slots(region, website_id, database):
        if slot.key == slot_key:
            return slot
    if slot_key in _REGION_SLOT_KEYS.get(region, ()):
        return None
    active_views = _search_active_views_by_keys(
        [slot_key],
        website_id,
        database,
        fields=["id", "key", "name", "arch", "website_id", "active"],
    )
    if not active_views:
        return None
    return _build_slot(active_views[0], region)


def _synthetic_region_element(
    region: str,
    website_id: int,
    database: str | None,
) -> Any | None:
    """Build a synthetic <header> or <footer> region from active ir.ui.view records via RPC."""
    shell = parse_view_arch(f"<root><div id='wrapwrap'><{region}/></div></root>")
    region_root = shell.xpath(f".//{region}")[0]
    if region == "footer":
        try:
            footer_view_id, footer_root, footer_el = _active_footer_view(website_id, database)
        except ValueError:
            footer_el = None
        if footer_el is not None:
            cloned_footer = copy.deepcopy(footer_el)
            cloned_footer.set("data-oe-model", "ir.ui.view")
            cloned_footer.set("data-oe-id", str(footer_view_id))
            cloned_footer.set("data-oe-xpath", footer_root.getroottree().getpath(footer_el))
            region_root.append(cloned_footer)

    for slot in _discover_structural_slots(region, website_id, database):
        cloned = copy.deepcopy(slot.element)
        cloned.set("data-oe-model", "ir.ui.view")
        cloned.set("data-oe-id", str(slot.view_id))
        cloned.set("data-oe-xpath", slot.xpath)
        region_root.append(cloned)

    return region_root if len(region_root) > 0 else None


def _load_slot_arch_element(slot: StructuralSlot, database: str | None) -> Any:
    """Reload the clean unbranded element from ir.ui.view.arch using the resolved xpath."""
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
