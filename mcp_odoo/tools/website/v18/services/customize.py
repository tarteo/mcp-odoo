"""Global, SCSS, and region-level website customization services for Odoo 18."""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from typing import Any

from ..api import (
    apply_single_local_option,
    customize_option_definitions,
    match_option_element,
    match_option_elements,
    parse_view_arch,
)
from . import catalog as catalog_service
from . import regions, rpc, views

USER_VALUES_SCSS = "/website/static/src/scss/options/user_values.scss"
USER_COLORS_SCSS = "/website/static/src/scss/options/colors/user_color_palette.scss"
FALSY_STRINGS = frozenset({"false", "0", "no", "off"})


def scss_literal(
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
        items = [scss_literal(item, color=color) for item in value if str(item).strip()]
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


def find_customize_definition(definitions: list[dict], option_id: str) -> dict:
    definition = next((item for item in definitions if item["id"] == option_id), None)
    if definition is None:
        matches = [
            item
            for item in definitions
            if str(item["label"]).strip().casefold() == option_id.strip().casefold()
        ]
        definition = matches[0] if len(matches) == 1 else None
    if definition is None:
        all_ids = [item["id"] for item in definitions]
        close = difflib.get_close_matches(option_id, all_ids, n=5, cutoff=0.3)
        hint = f"; did you mean {close}?" if close else f"; available options: {all_ids[:15]}"
        raise ValueError(f"unknown customize option {option_id!r}{hint}")
    return definition


def global_customize_definitions(catalog: Any) -> list[dict]:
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


def split_data_keys(value: Any) -> list[str]:
    return [key.strip() for key in str(value or "").split(",") if key.strip()]


def filter_duplicate_customize_records(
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
        rec_website_id = (
            raw_site[0] if isinstance(raw_site, (list, tuple)) and raw_site else raw_site
        )
        if rec_website_id and rec_website_id != website_id:
            continue
        if key not in ordered_keys:
            ordered_keys.append(key)
        if rec_website_id == website_id:
            specific_by_key.setdefault(key, item)
        else:
            generic_by_key.setdefault(key, item)
    return [specific_by_key.get(key) or generic_by_key[key] for key in ordered_keys]


def apply_customize_data(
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
    records = rpc.call(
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
    deduped = filter_duplicate_customize_records(records, website_id)
    disable_set = set(disable)
    enable_set = set(enable)
    disable_records = [
        item for item in deduped if item.get("key") in disable_set and item.get("active")
    ]
    disable_ids = [int(item["id"]) for item in disable_records]
    enable_ids = [
        int(item["id"]) for item in deduped if item.get("key") in enable_set and not item.get("active")
    ]
    if disable_ids:
        if reset_view_arch and is_view_data:
            for record_id in disable_ids:
                rpc.call_ui_void(
                    model,
                    "reset_arch",
                    [record_id],
                    {"mode": "hard", "context": write_ctx},
                    database,
                )
        rpc.call(model, "write", [disable_ids, {"active": False}], {"context": write_ctx}, database)
    if enable_ids:
        rpc.call(model, "write", [enable_ids, {"active": True}], {"context": write_ctx}, database)


def is_truthy(value: Any) -> bool:
    return bool(value) and str(value).strip().casefold() not in FALSY_STRINGS


def resolve_choice_attrs(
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


def parse_scss_variable_pairs(raw_pairs: Any, target: dict[tuple[str, str], str]) -> None:
    for item in str(raw_pairs or "").split(","):
        key, separator, raw_value = item.partition(":")
        if separator and key.strip():
            target[(USER_VALUES_SCSS, key.strip())] = scss_literal(raw_value.strip())


def collect_scss_variables(
    selected_attrs: dict[str, Any],
    requested: Any,
    scss_values: dict[tuple[str, str], str],
    default_scss_values: dict[tuple[str, str], str] | None = None,
) -> None:
    if default_scss_values is not None and "data-default-variables" in selected_attrs:
        parse_scss_variable_pairs(selected_attrs["data-default-variables"], default_scss_values)

    if "data-customize-website-variables" in selected_attrs:
        parse_scss_variable_pairs(selected_attrs["data-customize-website-variables"], scss_values)

    variable = selected_attrs.get("data-variable")
    if "data-customize-website-variable" in selected_attrs and variable:
        raw_value = selected_attrs.get("data-customize-website-variable")
        if isinstance(raw_value, str) and "|" in raw_value:
            off_val, on_val = raw_value.split("|", 1)
            raw_value = on_val if is_truthy(requested) else off_val
        elif raw_value in ("", "null") and requested is not None:
            raw_value = requested
        scss_values[(USER_VALUES_SCSS, str(variable))] = scss_literal(raw_value)


def collect_scss_color(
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
        scss_values[(USER_COLORS_SCSS, str(color_key))] = cc_match.group(1)
        if layer_color:
            scss_values[(USER_COLORS_SCSS, str(layer_color))] = "null"
        if layer_gradient:
            scss_values[(USER_VALUES_SCSS, str(layer_gradient))] = "null"
    elif layer_gradient and re.match(
        r"^(?:linear|radial|conic)-gradient\(", req_str, re.IGNORECASE
    ):
        scss_values[(USER_VALUES_SCSS, str(layer_gradient))] = scss_literal(req_str)
        if layer_color:
            scss_values[(USER_COLORS_SCSS, str(layer_color))] = "null"
    elif layer_color and "data-customize-website-layer2-color" in selected_attrs:
        scss_values[(USER_COLORS_SCSS, str(layer_color))] = scss_literal(requested, color=True)
        if layer_gradient:
            scss_values[(USER_VALUES_SCSS, str(layer_gradient))] = "null"
    else:
        scss_values[(USER_COLORS_SCSS, str(color_key))] = scss_literal(requested, color=True)


def collect_customize_data(
    definition: dict[str, Any],
    selected_attrs: dict[str, Any],
    requested: Any,
    customize_data: list[tuple[bool, list[str], list[str], bool]],
) -> None:
    choices = definition["choices"]
    is_single_disable = requested is False and len(choices) == 1
    is_bool_off = (
        (not choices)
        and (definition.get("kind") == "boolean" or isinstance(requested, bool))
        and not is_truthy(requested)
    )
    reset = bool(selected_attrs.get("data-reset-view-arch"))

    for data_type, is_view in (("views", True), ("assets", False)):
        attr_name = f"data-customize-website-{data_type}"
        possible = list(
            dict.fromkeys(
                key
                for item in (choices or [{"attributes": definition["attributes"]}])
                for part in str(item["attributes"].get(attr_name) or "").split("|")
                for key in split_data_keys(part)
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
            enable = split_data_keys(on_part if is_truthy(requested) else off_part)
            all_parts = list(dict.fromkeys(split_data_keys(off_part) + split_data_keys(on_part)))
            disable = [key for key in all_parts if key not in enable]
        elif is_bool_off:
            enable, disable = [], split_data_keys(raw_attr)
        else:
            enable = split_data_keys(raw_attr)
            disable = [key for key in possible if key not in enable]
        customize_data.append((is_view, enable, disable, reset))


def apply_global_customize_options(
    catalog: Any,
    options: dict[str, Any],
    website_id: int,
    database: str | None,
) -> dict[str, Any]:
    definitions = global_customize_definitions(catalog)
    applied: dict[str, Any] = {}
    default_scss_values: dict[tuple[str, str], str] = {}
    scss_values: dict[tuple[str, str], str] = {}
    customize_data: list[tuple[bool, list[str], list[str], bool]] = []
    for option_id, requested in options.items():
        definition = find_customize_definition(definitions, option_id)
        selected_attrs = resolve_choice_attrs(definition, option_id, requested)
        if not (requested is False and len(definition["choices"]) == 1):
            collect_scss_variables(selected_attrs, requested, scss_values, default_scss_values)
            collect_scss_color(selected_attrs, requested, scss_values)
        collect_customize_data(definition, selected_attrs, requested, customize_data)
        applied[definition["id"]] = requested

    for is_view, enable, disable, reset in customize_data:
        apply_customize_data(is_view, enable, disable, reset, website_id, database)
    if customize_data:
        catalog_service.clear_catalog_cache(website_id)
    merged_scss_values = {**default_scss_values, **scss_values}
    grouped: dict[str, dict[str, str]] = {}
    for (url, key), value in merged_scss_values.items():
        grouped.setdefault(url, {})[key] = value
    for url, values in grouped.items():
        rpc.call_ui_void(
            "web_editor.assets",
            "make_scss_customization",
            None,
            {"url": url, "values": values, "context": {"website_id": website_id}},
            database,
        )
    return applied


def live_region_local_options(
    catalog: Any,
    live_region: Any,
    exclude_ids: set[str],
) -> list[dict[str, Any]]:
    """Discover local DOM customize options targeting branded views inside a rendered region."""
    results: list[dict[str, Any]] = []
    for opt in customize_option_definitions(catalog, live_region, direct_only=True):
        if opt["id"] in exclude_ids:
            continue
        target = match_option_element(
            catalog,
            live_region,
            opt["selector"],
            opt.get("exclude"),
            opt.get("target"),
            opt.get("apply_to"),
            direct_only=True,
        )
        if target is None or regions.nearest_branded_ancestor(target) is None:
            continue
        results.append(opt)
    return results


def apply_region_customize_options(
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
    global_defs = global_customize_definitions(catalog)
    global_keys = {d["id"] for d in global_defs} | {
        str(d["label"]).strip().casefold() for d in global_defs
    }
    global_opts: dict[str, Any] = {}
    local_opts: dict[str, Any] = {}
    for key, value in options.items():
        if key in global_keys or key.strip().casefold() in global_keys:
            global_opts[key] = value
        else:
            local_opts[key] = value

    applied = (
        apply_global_customize_options(catalog, global_opts, website, database)
        if global_opts
        else {}
    )
    if not local_opts:
        return applied

    live_region = regions.synthetic_region_element(region, website, database)
    if live_region is None:
        raise ValueError(f"active <{region}> region was not found")
    local_defs = live_region_local_options(catalog, live_region, set())
    for opt_id, opt_val in local_opts.items():
        definition = find_customize_definition(local_defs, opt_id)
        target = match_option_element(
            catalog,
            live_region,
            definition["selector"],
            definition.get("exclude"),
            definition.get("target"),
            definition.get("apply_to"),
            direct_only=True,
        )
        branded = regions.nearest_branded_ancestor(target) if target is not None else None
        if branded is None:
            raise ValueError(
                f"option {opt_id!r} did not resolve to an editable view inside <{region}>"
            )
        view_id, xpath = branded
        view = rpc.read_one("ir.ui.view", view_id, ["arch"], database)
        arch_root = parse_view_arch(view["arch"])
        matches = arch_root.xpath(xpath)
        if not matches:
            raise ValueError(f"view {view_id} no longer matches xpath {xpath!r}")
        arch_el = matches[0]
        shell = parse_view_arch(f"<root><div id='wrapwrap'><{region}/></div></root>")
        region_shell = shell.xpath(f".//{region}")[0]
        region_shell.append(arch_el)
        targets = match_option_elements(
            catalog,
            region_shell,
            definition["selector"],
            definition.get("exclude"),
            definition.get("target"),
            definition.get("apply_to"),
            direct_only=True,
        ) or [arch_el]
        applied[definition["id"]] = apply_single_local_option(
            targets, definition, opt_id, opt_val, render_template_fn
        )
        views.save_view_section(view_id, arch_el, xpath, website, database)
    return applied
