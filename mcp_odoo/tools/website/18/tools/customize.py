"""Odoo 18 website customize-option inspection and global/local application tools."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Annotated, Any

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database

from ..api import (
    apply_local_customize_options,
    customize_option_definitions,
    parse_view_arch,
)
from ..api.customize import _apply_single_local_option, _match_option_element, _match_option_elements
from . import context
from .context import ItemParam, PageId, PageUrl, SnippetOccurrence, WebsiteId

_REGION_TAGS = {"o_header": "header", "o_footer": "footer"}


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


def _filter_duplicate_customize_records(
    records: list[dict[str, Any]],
    website_id: int,
) -> list[dict[str, Any]]:
    """Mirror Odoo's ir.ui.view/ir.asset filter_duplicate() for a target website."""
    specific_by_key: dict[str, dict[str, Any]] = {}
    generic_by_key: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []
    for item in records:
        key = str(item.get("key") or "")
        if not key:
            continue
        raw_site = item.get("website_id")
        rec_website_id = raw_site[0] if isinstance(raw_site, (list, tuple)) and raw_site else raw_site
        if rec_website_id and rec_website_id != website_id:
            continue
        if key not in ordered_keys:
            ordered_keys.append(key)
        if rec_website_id == website_id:
            specific_by_key.setdefault(key, item)
        else:
            generic_by_key.setdefault(key, item)
    return [specific_by_key.get(key) or generic_by_key[key] for key in ordered_keys]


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
    write_ctx = {"website_id": website_id}
    records = context._call(
        model,
        "search_read",
        [[
            ("key", "in", all_keys),
            "|",
            ("website_id", "=", website_id),
            ("website_id", "=", False),
        ]],
        {
            "fields": ["id", "key", "active", "website_id"],
            "context": {"active_test": False, "website_id": website_id},
        },
        database,
    )
    deduped = _filter_duplicate_customize_records(records, website_id)
    disable_set = set(disable)
    enable_set = set(enable)
    disable_records = [item for item in deduped if item.get("key") in disable_set and item.get("active")]
    disable_ids = [int(item["id"]) for item in disable_records]
    enable_ids = [int(item["id"]) for item in deduped if item.get("key") in enable_set and not item.get("active")]
    if disable_ids:
        if reset_view_arch and is_view_data:
            for record_id in disable_ids:
                context._call_ui_void(
                    model,
                    "reset_arch",
                    [record_id],
                    {"mode": "hard", "context": write_ctx},
                    database,
                )
        context._call(model, "write", [disable_ids, {"active": False}], {"context": write_ctx}, database)
    if enable_ids:
        context._call(model, "write", [enable_ids, {"active": True}], {"context": write_ctx}, database)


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


def _parse_scss_variable_pairs(raw_pairs: Any, target: dict[tuple[str, str], str]) -> None:
    for item in str(raw_pairs or "").split(","):
        key, separator, raw_value = item.partition(":")
        if separator and key.strip():
            target[(_USER_VALUES_SCSS, key.strip())] = _scss_literal(raw_value.strip())


def _collect_scss_variables(
    selected_attrs: dict[str, Any],
    requested: Any,
    scss_values: dict[tuple[str, str], str],
    default_scss_values: dict[tuple[str, str], str] | None = None,
) -> None:
    if default_scss_values is not None and "data-default-variables" in selected_attrs:
        _parse_scss_variable_pairs(selected_attrs["data-default-variables"], default_scss_values)

    if "data-customize-website-variables" in selected_attrs:
        _parse_scss_variable_pairs(selected_attrs["data-customize-website-variables"], scss_values)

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
    catalog: Any,
    options: dict[str, Any],
    website_id: int,
    database: str | None,
) -> dict[str, Any]:
    definitions = _global_customize_definitions(catalog)
    applied: dict[str, Any] = {}
    default_scss_values: dict[tuple[str, str], str] = {}
    scss_values: dict[tuple[str, str], str] = {}
    customize_data: list[tuple[bool, list[str], list[str], bool]] = []
    for option_id, requested in options.items():
        definition = _find_customize_definition(definitions, option_id)
        selected_attrs = _resolve_choice_attrs(definition, option_id, requested)
        if not (requested is False and len(definition["choices"]) == 1):
            _collect_scss_variables(selected_attrs, requested, scss_values, default_scss_values)
            _collect_scss_color(selected_attrs, requested, scss_values)
        _collect_customize_data(definition, selected_attrs, requested, customize_data)
        applied[definition["id"]] = requested

    for is_view, enable, disable, reset in customize_data:
        _apply_customize_data(is_view, enable, disable, reset, website_id, database)
    merged_scss_values = {**default_scss_values, **scss_values}
    grouped: dict[str, dict[str, str]] = {}
    for (url, key), value in merged_scss_values.items():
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


def _live_region_local_options(
    catalog: Any,
    live_region: Any,
    exclude_ids: set[str],
) -> list[dict[str, Any]]:
    """Discover local DOM customize options targeting branded views inside a rendered region."""
    results: list[dict[str, Any]] = []
    for opt in customize_option_definitions(catalog, live_region, direct_only=True):
        if opt["id"] in exclude_ids:
            continue
        target = _match_option_element(
            catalog,
            live_region,
            opt["selector"],
            opt.get("exclude"),
            opt.get("target"),
            opt.get("apply_to"),
            direct_only=True,
        )
        if target is None or context._nearest_branded_ancestor(target) is None:
            continue
        results.append(opt)
    return results


def _apply_region_customize_options(
    region: str,
    catalog: Any,
    options: dict[str, Any],
    website: int,
    database: str | None,
    page_url: str = "/",
    *,
    render_template_fn: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Apply global and live-discovered local customize options for a structural region (header/footer)."""
    global_defs = _global_customize_definitions(catalog)
    global_keys = {d["id"] for d in global_defs} | {str(d["label"]).strip().casefold() for d in global_defs}
    global_opts: dict[str, Any] = {}
    local_opts: dict[str, Any] = {}
    for key, value in options.items():
        if key in global_keys or key.strip().casefold() in global_keys:
            global_opts[key] = value
        else:
            local_opts[key] = value

    applied = (
        _apply_global_customize_options(catalog, global_opts, website, database)
        if global_opts
        else {}
    )
    if not local_opts:
        return applied

    live_region = context._rendered_region_element(region, website, database, page_url=page_url)
    if live_region is None:
        raise ValueError(f"rendered <{region}> region was not found")
    local_defs = _live_region_local_options(catalog, live_region, set())
    for opt_id, opt_val in local_opts.items():
        definition = _find_customize_definition(local_defs, opt_id)
        target = _match_option_element(
            catalog,
            live_region,
            definition["selector"],
            definition.get("exclude"),
            definition.get("target"),
            definition.get("apply_to"),
            direct_only=True,
        )
        branded = context._nearest_branded_ancestor(target) if target is not None else None
        if branded is None:
            raise ValueError(f"option {opt_id!r} did not resolve to an editable view inside <{region}>")
        view_id, xpath = branded
        view = context._read_one("ir.ui.view", view_id, ["arch"], database)
        arch_root = parse_view_arch(view["arch"])
        matches = arch_root.xpath(xpath)
        if not matches:
            raise ValueError(f"view {view_id} no longer matches xpath {xpath!r}")
        arch_el = matches[0]
        shell = parse_view_arch(f"<root><div id='wrapwrap'><{region}/></div></root>")
        region_shell = shell.xpath(f".//{region}")[0]
        region_shell.append(arch_el)
        targets = _match_option_elements(
            catalog,
            region_shell,
            definition["selector"],
            definition.get("exclude"),
            definition.get("target"),
            definition.get("apply_to"),
            direct_only=True,
        ) or [arch_el]
        applied[definition["id"]] = _apply_single_local_option(
            targets, definition, opt_id, opt_val, render_template_fn
        )
        context._save_view_section(view_id, arch_el, xpath, website, database)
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
    item: ItemParam = None,
    search: Annotated[str | None, Field(description="Filter option ID, label, or section.")] = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """List Odoo editor option definitions from the rendered protected snippet API."""
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    catalog = context._render_snippet_catalog(website, database)
    region = _REGION_TAGS.get(snippet or "")
    if snippet is None or (region is not None and item is None):
        options = _global_customize_definitions(catalog)
        if region is not None:
            options = [opt for opt in options if region in str(opt.get("selector", ""))]
            try:
                live_region = context._rendered_region_element(region, website, database, page_url=url)
            except Exception:
                live_region = None
            if live_region is not None:
                existing_ids = {opt["id"] for opt in options}
                options.extend(_live_region_local_options(catalog, live_region, existing_ids))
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
    item: ItemParam = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Apply Odoo editor customization metadata through protected model/web APIs."""
    if not options:
        raise ValueError("options must not be empty")
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    catalog = context._render_snippet_catalog(website, database)
    render_fn = context._template_renderer(website, database)
    region = _REGION_TAGS.get(snippet or "")
    with context._editor_lock(website, url, database):
        if snippet is None:
            applied = _apply_global_customize_options(catalog, options, website, database)
        elif region is not None and item is None:
            applied = _apply_region_customize_options(
                region,
                catalog,
                options,
                website,
                database,
                page_url=url,
                render_template_fn=render_fn,
            )
        else:
            target_el, save_target = context._open_editable_target(
                snippet, occurrence, item, page, website, database
            )
            applied = apply_local_customize_options(
                catalog, target_el, options, render_template_fn=render_fn
            )
            save_target()
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "applied": applied,
        "saved": True,
    }
