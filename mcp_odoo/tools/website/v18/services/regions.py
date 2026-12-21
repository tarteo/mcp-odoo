"""Header, footer, structural slot, and mega-menu region resolution."""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..api import (
    find_repeatable_item,
    find_snippet,
    parse_view_arch,
    serialize_view,
    snippet_descriptions_from_element,
)
from . import rpc, views

REGION_SLOT_KEYS: dict[str, tuple[str, ...]] = {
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

SLOT_WRAPPER_TAGS = frozenset({"data", "xpath", "t", "li"})
NON_EDITABLE_SLOT_TAGS = frozenset(
    {"script", "link", "input", "textarea", "hr", "br", "owl-component"}
)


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


def mega_menu_id(snippet: str) -> int:
    if not snippet.startswith("o_mega_menu_"):
        raise ValueError(f"invalid mega-menu snippet key {snippet!r}")
    raw = snippet.removeprefix("o_mega_menu_")
    if not raw.isdigit() or int(raw) < 1:
        raise ValueError(f"invalid mega-menu snippet key {snippet!r}")
    return int(raw)


def mega_menu_root(content: str, classes: str = "") -> Any:
    try:
        root = parse_view_arch(f"<root>{content or ''}</root>")
    except Exception:
        from lxml import html as lxml_html

        root = lxml_html.fragment_fromstring(content or "", create_parent="root")
    tokens = ["o_mega_menu", *(t for t in str(classes or "").split() if t and t != "o_mega_menu")]
    root.set("class", " ".join(tokens))
    return root


def mega_menu_classes_from_root(root: Any) -> str:
    tokens = [t for t in str(root.get("class") or "").split() if t and t != "o_mega_menu"]
    return " ".join(tokens)


def active_footer_view(website_id: int, database: str | None) -> tuple[int, Any, Any]:
    """Locate the active website footer view containing #footer via ir.ui.view."""
    layout_views = rpc.call(
        "ir.ui.view",
        "search_read",
        [[("key", "=", "website.layout")]],
        {"fields": ["id"], "limit": 5, "order": "website_id desc, id"},
        database,
    )
    layout_ids = [int(v["id"]) for v in layout_views]
    records: list[dict] = []
    if layout_ids:
        raw_records = rpc.call(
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
        records = views.filter_active_website_views(raw_records, website_id)
    if not records:
        raw_records = rpc.call(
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
        records = views.filter_active_website_views(raw_records, website_id)
    if not records:
        raise ValueError("no active website footer view containing #footer was found")
    selected = next(
        (r for r in records if rpc.m2o_id(r.get("website_id")) == website_id),
        records[0],
    )
    root = parse_view_arch(selected["arch"])
    matches = root.xpath('.//div[@id="footer"]')
    if not matches:
        raise ValueError("active footer view does not contain #footer")
    return int(selected["id"]), root, matches[0]


def footer_snippets(footer_el: Any) -> list[Any]:
    return [
        el
        for el in footer_el.xpath(".//*[@data-snippet]")
        if el.getparent() is footer_el
        or not any(
            anc.get("data-snippet") is not None
            for anc in el.iterancestors()
            if anc is not footer_el
        )
    ]


def extract_header_text_mode(arch: str) -> str | None:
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


def header_text_mode(website_id: int, database: str | None) -> str | None:
    raw_headers = rpc.call(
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
    for rec in views.filter_active_website_views(raw_headers, website_id):
        arch = rec.get("arch")
        if not arch:
            continue
        mode = extract_header_text_mode(arch)
        if mode:
            return mode
    return None


def first_editable_slot_element(node: Any, *, header_text_mode_val: str | None = None) -> Any | None:
    if not isinstance(node.tag, str):
        return None
    tag = node.tag.casefold()
    if tag in NON_EDITABLE_SLOT_TAGS or node.get("data-oe-readonly") is not None:
        return None
    if tag not in SLOT_WRAPPER_TAGS:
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
        if header_text_mode_val:
            for branch in t_branches:
                cond = branch.get("t-if") or branch.get("t-elif") or ""
                if f"'{header_text_mode_val}'" in cond or f'"{header_text_mode_val}"' in cond:
                    found = first_editable_slot_element(
                        branch, header_text_mode_val=header_text_mode_val
                    )
                    if found is not None:
                        return found
        for branch in t_branches:
            if branch.get("t-else") is not None:
                found = first_editable_slot_element(
                    branch, header_text_mode_val=header_text_mode_val
                )
                if found is not None:
                    return found

    for child in children:
        found = first_editable_slot_element(child, header_text_mode_val=header_text_mode_val)
        if found is not None:
            return found
    return None


def slot_element_from_arch(
    arch: str,
    *,
    header_text_mode_val: str | None = None,
) -> tuple[Any, str] | None:
    root = parse_view_arch(arch)
    el = first_editable_slot_element(root, header_text_mode_val=header_text_mode_val)
    if el is None:
        return None
    return el, root.getroottree().getpath(el)


def nearest_branded_ancestor(element: Any) -> tuple[int, str] | None:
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


def build_slot(
    rec: dict,
    region: str,
    *,
    header_text_mode_val: str | None = None,
) -> StructuralSlot | None:
    view_key = str(rec.get("key") or f"ir.ui.view.{rec['id']}")
    arch = rec.get("arch")
    if not arch:
        return None
    resolved = slot_element_from_arch(arch, header_text_mode_val=header_text_mode_val)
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


def discover_structural_slots(
    region: str,
    website_id: int,
    database: str | None,
) -> list[StructuralSlot]:
    """Resolve active editable header/footer slots from region view keys via RPC."""
    slot_keys = REGION_SLOT_KEYS.get(region, ())
    if not slot_keys:
        return []
    query_keys = list(slot_keys)
    if region == "footer":
        query_keys.append("website.footer_no_copyright")

    active_views = views.search_active_views_by_keys(
        query_keys,
        website_id,
        database,
        fields=["id", "key", "name", "arch", "website_id", "active"],
    )
    by_key = {str(rec.get("key")): rec for rec in active_views if rec.get("key")}

    text_mode: str | None = None
    if region == "header" and "website.header_text_element" in by_key:
        text_mode = header_text_mode(website_id, database)

    hide_copyright = region == "footer" and "website.footer_no_copyright" in by_key
    slots: list[StructuralSlot] = []
    for key in slot_keys:
        if hide_copyright and key == "website.footer_copyright_company_name":
            continue
        rec = by_key.get(key)
        if rec is None:
            continue
        slot = build_slot(rec, region, header_text_mode_val=text_mode)
        if slot is not None:
            slots.append(slot)
    return slots


def find_structural_slot_by_key(
    region: str,
    slot_key: str,
    website_id: int,
    database: str | None,
) -> StructuralSlot | None:
    for slot in discover_structural_slots(region, website_id, database):
        if slot.key == slot_key:
            return slot
    if slot_key in REGION_SLOT_KEYS.get(region, ()):
        return None
    active_views = views.search_active_views_by_keys(
        [slot_key],
        website_id,
        database,
        fields=["id", "key", "name", "arch", "website_id", "active"],
    )
    if not active_views:
        return None
    return build_slot(active_views[0], region)


def synthetic_region_element(
    region: str,
    website_id: int,
    database: str | None,
) -> Any | None:
    """Build a synthetic <header> or <footer> region from active ir.ui.view records via RPC."""
    shell = parse_view_arch(f"<root><div id='wrapwrap'><{region}/></div></root>")
    region_root = shell.xpath(f".//{region}")[0]
    if region == "footer":
        try:
            footer_view_id, footer_root, footer_el = active_footer_view(website_id, database)
        except ValueError:
            footer_el = None
        if footer_el is not None:
            cloned_footer = copy.deepcopy(footer_el)
            cloned_footer.set("data-oe-model", "ir.ui.view")
            cloned_footer.set("data-oe-id", str(footer_view_id))
            cloned_footer.set("data-oe-xpath", footer_root.getroottree().getpath(footer_el))
            region_root.append(cloned_footer)

    for slot in discover_structural_slots(region, website_id, database):
        cloned = copy.deepcopy(slot.element)
        cloned.set("data-oe-model", "ir.ui.view")
        cloned.set("data-oe-id", str(slot.view_id))
        cloned.set("data-oe-xpath", slot.xpath)
        region_root.append(cloned)

    return region_root if len(region_root) > 0 else None


def load_slot_arch_element(slot: StructuralSlot, database: str | None) -> Any:
    """Reload the clean unbranded element from ir.ui.view.arch using the resolved xpath."""
    view = rpc.read_one("ir.ui.view", slot.view_id, ["arch"], database)
    root = parse_view_arch(view["arch"])
    matches = root.xpath(slot.xpath)
    if not matches:
        raise ValueError(f"structural view {slot.view_key!r} no longer matches xpath {slot.xpath!r}")
    return matches[0]


def open_editable_target(
    snippet: str,
    occurrence: int,
    item: str | None,
    page: dict | None,
    website_id: int,
    database: str | None,
) -> tuple[Any, Callable[[], None]]:
    """Load an editable target element and a persistence callback for page, footer, or mega-menu blocks."""
    if snippet == "o_footer":
        footer_view_id, _, footer_el = active_footer_view(website_id, database)
        blocks = footer_snippets(footer_el)
        if occurrence < 0 or occurrence >= len(blocks):
            raise ValueError(f"footer snippet occurrence {occurrence} was not found")
        selected = blocks[occurrence]
        target_el = find_repeatable_item(selected, item) if item else selected

        def _save_footer() -> None:
            views.save_view_section(
                footer_view_id, footer_el, "//div[@id='footer']", website_id, database
            )

        return target_el, _save_footer

    if snippet.startswith("o_mega_menu_"):
        menu_id = mega_menu_id(snippet)
        record = rpc.read_one(
            "website.menu", menu_id, ["mega_menu_content", "mega_menu_classes"], database
        )
        try:
            selected = mega_menu_root(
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
            new_classes = mega_menu_classes_from_root(selected)
            if new_classes != (record.get("mega_menu_classes") or ""):
                write_vals["mega_menu_classes"] = new_classes
            rpc.call("website.menu", "write", [[menu_id], write_vals], {}, database)

        return target_el, _save_mega_menu

    if page is None:
        raise ValueError("page_id or page_url is required")
    view_id, root = views.page_view_arch(page, database)
    selected = find_snippet(root, snippet, occurrence)
    target_el = find_repeatable_item(selected, item) if item else selected

    def _save_page() -> None:
        views.save_page_view(view_id, root, website_id, database)

    return target_el, _save_page
