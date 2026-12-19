"""Odoo 18 website customize-option inspection and global/local application tools."""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..api import (
    WebsiteApi,
    apply_local_customize_options,
    customize_option_definitions,
    parse_view_arch,
)
from . import context
from .context import PageId, PageUrl, SnippetOccurrence, WebsiteId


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
    records = context._call(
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
            context._call_ui_void(model, "reset_arch", [record_id], {"mode": "hard"}, database)
    if enable_ids:
        context._call(model, "write", [enable_ids, {"active": True}], {}, database)
    if disable_ids:
        context._call(model, "write", [disable_ids, {"active": False}], {}, database)


_USER_VALUES_SCSS = "/website/static/src/scss/options/user_values.scss"
_USER_COLORS_SCSS = "/website/static/src/scss/options/colors/user_color_palette.scss"
_FALSY_STRINGS = frozenset({"false", "0", "no", "off"})


def _is_truthy(value: Any) -> bool:
    return bool(value) and str(value).strip().casefold() not in _FALSY_STRINGS


def _resolve_choice_attrs(
    definition: dict[str, Any],
    option_id: str,
    requested: Any,
) -> dict[str, Any]:
    attrs = dict(definition["attributes"])
    choices = definition["choices"]
    if not choices or (requested is False and len(choices) == 1):
        return attrs
    wanted = str(requested).casefold()
    choice = next(
        (
            item
            for item in choices
            if wanted in {str(item["value"]).casefold(), str(item["label"]).casefold()}
        ),
        None,
    )
    if choice is None:
        raise ValueError(
            f"invalid value {requested!r} for option {option_id!r}; choose one of "
            f"{[item['label'] for item in choices]}"
        )
    return {**attrs, **choice["attributes"]}


def _collect_scss_variables(
    selected_attrs: dict[str, Any],
    requested: Any,
    scss_values: dict[tuple[str, str], str],
) -> None:
    if "data-customize-website-variables" in selected_attrs:
        for item in str(selected_attrs["data-customize-website-variables"]).split(","):
            key, separator, raw_value = item.partition(":")
            if separator and key.strip():
                scss_values[(_USER_VALUES_SCSS, key.strip())] = _scss_literal(raw_value.strip())

    variable = selected_attrs.get("data-variable")
    if "data-customize-website-variable" in selected_attrs and variable:
        raw_value = selected_attrs.get("data-customize-website-variable")
        if isinstance(raw_value, str) and "|" in raw_value:
            off_val, on_val = raw_value.split("|", 1)
            raw_value = on_val if _is_truthy(requested) else off_val
        elif raw_value in ("", "null") and requested is not None:
            raw_value = requested
        scss_values[(_USER_VALUES_SCSS, str(variable))] = _scss_literal(raw_value)


def _collect_scss_color(
    selected_attrs: dict[str, Any],
    requested: Any,
    scss_values: dict[tuple[str, str], str],
) -> None:
    color_key = selected_attrs.get("data-color") or selected_attrs.get("data-variable")
    if "data-customize-website-color" not in selected_attrs or not color_key:
        return
    layer_color = selected_attrs.get("data-layer-color")
    layer_gradient = selected_attrs.get("data-layer-gradient")
    req_str = "" if requested is None else str(requested).strip()
    cc_match = re.fullmatch(r"(?:o_cc)?([1-5])", req_str, re.IGNORECASE)

    if cc_match:
        scss_values[(_USER_COLORS_SCSS, str(color_key))] = cc_match.group(1)
        if layer_color:
            scss_values[(_USER_COLORS_SCSS, str(layer_color))] = "null"
        if layer_gradient:
            scss_values[(_USER_VALUES_SCSS, str(layer_gradient))] = "null"
    elif layer_gradient and re.match(r"^(?:linear|radial|conic)-gradient\(", req_str, re.IGNORECASE):
        scss_values[(_USER_VALUES_SCSS, str(layer_gradient))] = _scss_literal(req_str)
        if layer_color:
            scss_values[(_USER_COLORS_SCSS, str(layer_color))] = "null"
    elif layer_color and "data-customize-website-layer2-color" in selected_attrs:
        scss_values[(_USER_COLORS_SCSS, str(layer_color))] = _scss_literal(requested, color=True)
        if layer_gradient:
            scss_values[(_USER_VALUES_SCSS, str(layer_gradient))] = "null"
    else:
        scss_values[(_USER_COLORS_SCSS, str(color_key))] = _scss_literal(requested, color=True)


def _collect_customize_data(
    definition: dict[str, Any],
    selected_attrs: dict[str, Any],
    requested: Any,
    customize_data: list[tuple[bool, list[str], list[str], bool]],
) -> None:
    choices = definition["choices"]
    is_single_disable = requested is False and len(choices) == 1
    is_bool_off = (not choices) and (definition.get("kind") == "boolean" or isinstance(requested, bool)) and not _is_truthy(requested)
    reset = bool(selected_attrs.get("data-reset-view-arch"))

    for data_type, is_view in (("views", True), ("assets", False)):
        attr_name = f"data-customize-website-{data_type}"
        possible = list(
            dict.fromkeys(
                key
                for item in (choices or [{"attributes": definition["attributes"]}])
                for part in str(item["attributes"].get(attr_name) or "").split("|")
                for key in _split_data_keys(part)
            )
        )
        if is_single_disable:
            if possible:
                customize_data.append((is_view, [], possible, reset))
            continue
        if attr_name not in selected_attrs:
            continue
        raw_attr = str(selected_attrs.get(attr_name) or "")
        if "|" in raw_attr:
            off_part, on_part = raw_attr.split("|", 1)
            enable = _split_data_keys(on_part if _is_truthy(requested) else off_part)
            all_parts = list(dict.fromkeys(_split_data_keys(off_part) + _split_data_keys(on_part)))
            disable = [key for key in all_parts if key not in enable]
        elif is_bool_off:
            enable, disable = [], _split_data_keys(raw_attr)
        else:
            enable = _split_data_keys(raw_attr)
            disable = [key for key in possible if key not in enable]
        customize_data.append((is_view, enable, disable, reset))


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
        selected_attrs = _resolve_choice_attrs(definition, option_id, requested)
        if not (requested is False and len(definition["choices"]) == 1):
            _collect_scss_variables(selected_attrs, requested, scss_values)
            _collect_scss_color(selected_attrs, requested, scss_values)
        _collect_customize_data(definition, selected_attrs, requested, customize_data)
        applied[definition["id"]] = requested

    for is_view, enable, disable, reset in customize_data:
        _apply_customize_data(is_view, enable, disable, reset, website_id, database)
    grouped: dict[str, dict[str, str]] = {}
    for (url, key), value in scss_values.items():
        grouped.setdefault(url, {})[key] = value
    for url, values in grouped.items():
        context._call_ui_void(
            "web_editor.assets",
            "make_scss_customization",
            None,
            {"url": url, "values": values, "context": {"website_id": website_id}},
            database,
        )
    return applied


def _apply_footer_global_options(
    api: WebsiteApi,
    catalog: Any,
    options: dict[str, Any],
    website: int,
    database: str | None,
) -> dict[str, Any]:
    scrolltop_ids = {
        opt["id"]
        for opt in customize_option_definitions(catalog)
        if opt.get("apply_to") == "#o_footer_scrolltop_wrapper"
    }
    scrolltop_opts = {k: v for k, v in options.items() if k in scrolltop_ids}
    global_opts = {k: v for k, v in options.items() if k not in scrolltop_ids}
    applied = (
        _apply_global_customize_options(api, catalog, global_opts, website, database)
        if global_opts
        else {}
    )
    if scrolltop_opts:
        st_view = context._find_website_view_by_key("website.option_footer_scrolltop", website, database)
        st_root = parse_view_arch(st_view["arch"])
        st_matches = st_root.xpath('.//div[@id="o_footer_scrolltop_wrapper"]')
        if not st_matches:
            raise ValueError("footer scrolltop view has no #o_footer_scrolltop_wrapper")
        st_wrap = st_matches[0]
        footer_shell = parse_view_arch("<root><div id='wrapwrap'><footer></footer></div></root>")
        footer_shell.xpath(".//footer")[0].append(st_wrap)
        applied.update(
            apply_local_customize_options(catalog, footer_shell.xpath(".//footer")[0], scrolltop_opts, api=api)
        )
        context._save_view_section(
            int(st_view["id"]),
            st_wrap,
            "//div[@id='o_footer_scrolltop_wrapper']",
            website,
            database,
        )
    return applied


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
        Field(description="Optional sub-element ID (item_N, col_N, image_N, or link_N) within the selected snippet to inspect item-level options."),
    ] = None,
    search: Annotated[str | None, Field(description="Filter option ID, label, or section.")] = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """List Odoo editor option definitions from the rendered protected snippet API."""
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    catalog = context._website_api(database).render_snippet_catalog(website)
    if snippet is None or snippet == "o_header" or (snippet == "o_footer" and item is None):
        options = _global_customize_definitions(catalog)
        if snippet == "o_header":
            options = [opt for opt in options if "header" in str(opt.get("selector", ""))]
        elif snippet == "o_footer":
            options = [opt for opt in options if "footer" in str(opt.get("selector", ""))]
            options.extend(
                opt
                for opt in customize_option_definitions(catalog)
                if opt.get("apply_to") == "#o_footer_scrolltop_wrapper"
            )
    else:
        target_el, _ = context._open_editable_target(snippet, occurrence, item, page, website, database)
        options = customize_option_definitions(catalog, target_el)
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
        Field(description="Optional sub-element ID (item_N, col_N, image_N, or link_N) within the selected snippet to apply item-level options."),
    ] = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Apply Odoo editor customization metadata through protected model/web APIs."""
    if not options:
        raise ValueError("options must not be empty")
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    api = context._website_api(database)
    catalog = api.render_snippet_catalog(website)
    with context._editor_lock(website, url, database):
        if snippet is None or snippet == "o_header":
            applied = _apply_global_customize_options(api, catalog, options, website, database)
        elif snippet == "o_footer" and item is None:
            applied = _apply_footer_global_options(api, catalog, options, website, database)
        else:
            target_el, save_target = context._open_editable_target(
                snippet, occurrence, item, page, website, database
            )
            applied = apply_local_customize_options(catalog, target_el, options, api=api)
            save_target()
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "applied": applied,
        "saved": True,
    }
