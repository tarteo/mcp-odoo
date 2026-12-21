"""Odoo 18 website menu tree management tools."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..services import rpc, views
from .params import WebsiteId


def menu_tree(website_id: int, database: str | None) -> dict:
    tree = rpc.call_public(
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


def save_menu_tree(
    website_id: int, tree: dict, to_delete: list[int], database: str | None
) -> None:
    rpc.call(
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
    resolved = views.resolve_website_id(website_id, database)
    tree = menu_tree(resolved, database)
    return {"website_id": resolved, "root_menu_id": tree["fields"]["id"], "menus": _menu_listing(tree)}


@tool_name("add_menu")
@odoo_versions("18.0")
def add_menu(
    name: Annotated[str, Field(description="Menu label shown to website visitors.")],
    url: Annotated[str, Field(description="Internal or external URL, or # for a dropdown container.")],
    parent_menu_id: Annotated[
        int | None, Field(description="Parent menu ID; omitted adds to the website's root menu.")
    ] = None,
    position: Annotated[
        int | None, Field(description="Zero-based position among siblings; omitted appends.")
    ] = None,
    new_window: bool = False,
    is_mega_menu: bool = False,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Add a menu through website.menu.save, matching the Odoo 18 Edit Menu dialog."""
    if not name.strip():
        raise ValueError("name must not be empty")
    resolved = views.resolve_website_id(website_id, database)
    tree = menu_tree(resolved, database)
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
    save_menu_tree(resolved, tree, [], database)
    records = rpc.call(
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
        (
            candidate
            for candidate in records
            if rpc.m2o_id(candidate.get("parent_id")) == expected_parent
        ),
        records[0] if records else None,
    )
    if record is None:
        raise ValueError("menu was saved but could not be re-read")
    return {"website_id": resolved, "menu": record}


@tool_name("remove_menu")
@odoo_versions("18.0")
def remove_menu(menu_id: int, website_id: WebsiteId = None, database: Database = None) -> dict:
    """Remove a menu and its descendants, as the Odoo 18 menu dialog does."""
    resolved = views.resolve_website_id(website_id, database)
    tree = menu_tree(resolved, database)
    if menu_id == tree["fields"]["id"]:
        raise ValueError("the root website menu cannot be removed")
    node = _remove_menu_node(tree, menu_id)
    if node is None:
        raise ValueError(f"menu {menu_id} was not found")
    deleted = [menu_id, *_descendant_ids(node)]
    save_menu_tree(resolved, tree, deleted, database)
    return {"website_id": resolved, "removed_menu_ids": deleted}


@tool_name("move_menu")
@odoo_versions("18.0")
def move_menu(
    menu_id: int,
    position: Annotated[int | None, Field(description="New zero-based position among siblings.")] = None,
    parent_menu_id: Annotated[
        int | None, Field(description="New parent ID; omitted keeps the current parent.")
    ] = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Move a menu to a new sibling position and/or parent through website.menu.save."""
    if position is None and parent_menu_id is None:
        raise ValueError("provide position and/or parent_menu_id")
    resolved = views.resolve_website_id(website_id, database)
    tree = menu_tree(resolved, database)
    if menu_id == tree["fields"]["id"]:
        raise ValueError("the root website menu cannot be moved")
    node = _find_menu(tree, menu_id)
    if node is None:
        raise ValueError(f"menu {menu_id} was not found")
    current_parent_id = rpc.m2o_id(node["fields"].get("parent_id"))
    new_parent = (
        _find_menu(tree, parent_menu_id)
        if parent_menu_id is not None
        else _find_menu(tree, current_parent_id)
    )
    if new_parent is None:
        raise ValueError("new parent menu was not found")
    if new_parent is node or _find_menu(node, new_parent["fields"]["id"]):
        raise ValueError("a menu cannot be moved below itself")
    _remove_menu_node(tree, menu_id)
    index = len(new_parent["children"]) if position is None else position
    if index < 0 or index > len(new_parent["children"]):
        raise ValueError(f"position must be between 0 and {len(new_parent['children'])}")
    new_parent["children"].insert(index, node)
    save_menu_tree(resolved, tree, [], database)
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
    resolved = views.resolve_website_id(website_id, database)
    tree = menu_tree(resolved, database)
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
    save_menu_tree(resolved, tree, [], database)
    return {"website_id": resolved, "menu": node["fields"]}
