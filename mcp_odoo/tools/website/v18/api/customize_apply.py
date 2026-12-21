"""Local snippet customize-option DOM mutation for Odoo 18."""

from __future__ import annotations

import copy
import difflib
import re
from collections.abc import Callable
from typing import Any

from lxml import etree

from .customize_defs import (
    SIZING_SPEC_BY_ATTR,
    customize_option_definitions,
    match_option_elements,
)
from .media import apply_background_image
from .xml import (
    COL_LG_RE,
    CSS_COLOR_RE,
    CSS_GRADIENT_RE,
    CSS_POSITION_RE,
    WebsiteError,
    as_bool,
    dataset_attr_name,
    element_classes,
    remove_editor_only_content,
    set_classes,
    set_style,
)

COLUMN_COUNT_CLASSES = {
    1: "col-lg-12",
    2: "col-lg-6",
    3: "col-lg-4",
    4: "col-lg-3",
    5: "col-lg-2",
    6: "col-lg-2",
}


def insert_after_classes(
    target: etree._Element,
    element: etree._Element,
    before_classes: tuple[str, ...],
) -> None:
    anchor = next(
        (
            c
            for cls in before_classes
            for c in target
            if isinstance(c.tag, str) and cls in element_classes(c)
        ),
        None,
    )
    if anchor is not None:
        target.insert(target.index(anchor) + 1, element)
    else:
        target.insert(0, element)


def apply_filter_color(target: etree._Element, value: str) -> None:
    existing = next(
        (c for c in target if isinstance(c.tag, str) and "o_we_bg_filter" in element_classes(c)),
        None,
    )
    if not value or value.casefold() == "none":
        if existing is not None:
            target.remove(existing)
        return
    if existing is None:
        existing = etree.Element("div", {"class": "o_we_bg_filter"})
        insert_after_classes(target, existing, ("o_bg_video_container", "oe_img_bg"))
    set_classes(existing, [t for t in element_classes(existing) if t.startswith("bg-")], False)
    set_style(existing, "background-color", "")
    set_style(existing, "background-image", "")
    if CSS_GRADIENT_RE.match(value):
        set_style(existing, "background-image", f"{value} !important")
    elif CSS_COLOR_RE.match(value):
        set_style(existing, "background-color", f"{value} !important")
    else:
        token = value if value.startswith("bg-") else f"bg-{value}"
        set_classes(existing, ["o_we_bg_filter", token], True)


def apply_color_option(target: etree._Element, attrs: dict[str, Any], raw_value: Any) -> None:
    value = "" if raw_value is None or raw_value is False else str(raw_value).strip()
    if "data-select-filter-color" in attrs:
        apply_filter_color(target, value)
        return

    prefix = str(attrs.get("data-color-prefix") or "bg-")
    css_prop = str(attrs.get("data-css-property") or ("background-color" if prefix == "bg-" else "color"))
    with_combinations = bool(attrs.get("data-with-combinations"))
    clear_classes = [t for t in element_classes(target) if t.startswith(prefix)]
    if with_combinations:
        clear_classes.extend(["o_cc", "o_cc1", "o_cc2", "o_cc3", "o_cc4", "o_cc5"])
    set_classes(target, clear_classes, False)
    set_style(target, css_prop, "")

    if not value or value.casefold() == "none":
        return

    cc_match = re.fullmatch(r"(?:o_cc)?([1-5])", value, re.IGNORECASE)
    if with_combinations and cc_match:
        set_style(target, "background-color", "")
        set_classes(target, ["o_cc", f"o_cc{cc_match.group(1)}", "o_colored_level"], True)
        return

    if CSS_GRADIENT_RE.match(value):
        set_style(target, "background-color", "")
        set_style(target, "background-image", f"{value} !important")
    elif CSS_COLOR_RE.match(value):
        set_style(target, css_prop, f"{value} !important")
    else:
        token = value if value.startswith(prefix) else f"{prefix}{value}"
        set_classes(target, [token], True)

    if prefix == "bg-":
        set_classes(target, ["o_colored_level"], True)


def apply_shape_option(target: etree._Element, raw_value: Any) -> None:
    shape = "" if raw_value is None or raw_value is False else str(raw_value).strip()
    existing = next(
        (c for c in target if isinstance(c.tag, str) and "o_we_shape" in element_classes(c)),
        None,
    )
    if existing is not None:
        target.remove(existing)
    if not shape or shape.casefold() == "none":
        target.attrib.pop("data-oe-shape-data", None)
        return
    slug = shape.replace("/", "_")
    target.set("data-oe-shape-data", f"{{'shape':'{shape}','showOnMobile': true}}")
    shape_el = etree.Element("div", {"class": f"o_we_shape o_{slug} o_shape_show_mobile"})
    insert_after_classes(target, shape_el, ("o_we_bg_filter", "o_bg_video_container", "oe_img_bg"))


def apply_column_count(target: etree._Element, raw_value: Any) -> None:
    if str(raw_value).strip().casefold() == "custom":
        return
    try:
        count = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise WebsiteError(f"invalid column count {raw_value!r}") from exc
    if count < 0 or count > 6:
        raise WebsiteError("column count must be between 0 and 6")
    row = next((c for c in target if isinstance(c.tag, str) and "row" in element_classes(c)), None)
    if count == 0:
        if row is not None:
            idx = target.index(row)
            target.remove(row)
            offset = 0
            for col in list(row):
                for child in list(col):
                    col.remove(child)
                    target.insert(idx + offset, child)
                    offset += 1
        return
    if row is None:
        row = etree.Element("div")
        row.set("class", "row")
        col = etree.SubElement(row, "div")
        col.set("class", "col-lg-12 o_colored_level")
        for child in list(target):
            target.remove(child)
            col.append(child)
        target.append(row)
    cols = [c for c in row if isinstance(c.tag, str)]
    while len(cols) < count:
        template_col = copy.deepcopy(cols[-1]) if cols else etree.Element("div")
        row.append(template_col)
        cols.append(template_col)
    while len(cols) > count:
        row.remove(cols.pop())
    col_class = COLUMN_COUNT_CLASSES[count]
    for col in cols:
        old_cols = [t for t in element_classes(col) if COL_LG_RE.match(t)]
        set_classes(col, old_cols, False)
        set_classes(col, [col_class, "o_colored_level"], True)


def apply_sizing_spec(
    targets: list[etree._Element],
    spec: tuple[str, str, str, str, re.Pattern[str], int, int, bool],
    requested: Any,
) -> int | str:
    opt_name, _, _, prefix, pattern, min_val, max_val, allow_auto = spec
    if allow_auto and str(requested).strip().casefold() in {"", "auto", "none"}:
        for target in targets:
            set_classes(target, [t for t in element_classes(target) if pattern.match(t)], False)
        return "auto"
    try:
        value = int(requested)
    except (TypeError, ValueError) as exc:
        raise WebsiteError(f"invalid {opt_name} {requested!r}") from exc
    if not min_val <= value <= max_val:
        suffix = "'auto' or " if allow_auto else ""
        raise WebsiteError(f"{opt_name} must be {suffix}between {min_val} and {max_val}")
    for target in targets:
        set_classes(target, [t for t in element_classes(target) if pattern.match(t)], False)
        if value > 0:
            set_classes(target, [f"{prefix}{value}"], True)
    return value


def apply_bg_position(targets: list[etree._Element], requested: Any) -> Any:
    pos = str(requested or "").strip()
    if pos and not CSS_POSITION_RE.match(pos):
        raise WebsiteError(f"invalid background position {requested!r}")
    for target in targets:
        set_style(target, "background-position", pos)
    return requested


def apply_choices_option(
    targets: list[etree._Element],
    definition: dict[str, Any],
    option_id: str,
    requested: Any,
    render_template_fn: Callable[[str], etree._Element] | None,
) -> Any:
    attrs = definition["attributes"]
    choices = definition["choices"]
    if any("data-shape" in ch["attributes"] for ch in choices) and (
        requested is False or str(requested).strip().casefold() in {"", "none"}
    ):
        for target in targets:
            apply_shape_option(target, "")
        return requested
    if len(choices) == 1 and isinstance(requested, bool):
        only_attrs = {**attrs, **choices[0]["attributes"]}
        toggle_tokens = str(
            only_attrs.get("data-select-class") or only_attrs.get("data-toggle-class") or ""
        ).split()
        if toggle_tokens:
            for target in targets:
                set_classes(target, toggle_tokens, requested)
            return requested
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
        raise WebsiteError(
            f"invalid value {requested!r} for option {option_id!r}; choose one of "
            f"{[item['label'] for item in choices]}"
        )
    for target in targets:
        apply_choice(
            target,
            choices,
            choice,
            attrs,
            render_template_fn=render_template_fn,
            requested=requested,
        )
    return requested


def apply_single_local_option(
    targets: list[etree._Element],
    definition: dict[str, Any],
    option_id: str,
    requested: Any,
    render_template_fn: Callable[[str], etree._Element] | None,
) -> Any:
    attrs = definition["attributes"]
    for attr_name, spec in SIZING_SPEC_BY_ATTR.items():
        if attr_name in attrs:
            return apply_sizing_spec(targets, spec, requested)
    if definition["kind"] == "color":
        for target in targets:
            apply_color_option(target, attrs, requested)
        return requested
    if definition["kind"] == "image" or "data-background" in attrs:
        for target in targets:
            apply_background_image(target, requested)
        return requested
    if "data-background-position-overlay" in attrs:
        return apply_bg_position(targets, requested)
    if "data-toggle-bg-image" in attrs and (requested is False or str(requested).strip() == ""):
        for target in targets:
            apply_background_image(target, "")
        return requested
    if definition["choices"]:
        return apply_choices_option(targets, definition, option_id, requested, render_template_fn)
    if definition["kind"] == "boolean":
        desired = as_bool(requested)
        tokens = (attrs.get("data-toggle-class") or attrs.get("data-select-class") or "").split()
        for target in targets:
            if tokens:
                set_classes(target, tokens, desired)
            if "data-select-data-attribute" in attrs or "data-select-attribute" in attrs:
                apply_control_value(
                    target,
                    attrs,
                    str(attrs.get("data-select-data-attribute") or attrs.get("data-select-attribute") or "true")
                    if desired
                    else "",
                )
        return requested
    for target in targets:
        apply_control_value(target, attrs, str(requested))
    return requested


def _definition_signature(definition: dict[str, Any]) -> tuple[Any, ...]:
    return (
        definition.get("section"),
        definition.get("selector"),
        definition.get("exclude"),
        definition.get("target"),
        definition.get("apply_to"),
        definition.get("label"),
        definition.get("kind"),
        tuple(sorted(dict(definition.get("attributes") or {}).items())),
        tuple(
            (str(ch.get("value") or ""), str(ch.get("label") or ""))
            for ch in (definition.get("choices") or ())
        ),
    )


def _lookup_definition(definitions: list[dict[str, Any]], option_id: str) -> dict[str, Any] | None:
    definition = next((item for item in definitions if item["id"] == option_id), None)
    if definition is None:
        matches = [
            item
            for item in definitions
            if str(item["label"]).strip().casefold() == option_id.strip().casefold()
        ]
        definition = matches[0] if len(matches) == 1 else None
    return definition


def apply_local_customize_options(
    catalog: etree._Element,
    selected: etree._Element,
    options: dict[str, Any],
    *,
    render_template_fn: Callable[[str], etree._Element] | None = None,
) -> dict[str, Any]:
    applied: dict[str, Any] = {}
    initial_definitions = customize_option_definitions(catalog, selected)
    for option_id, requested in options.items():
        # Recompute definitions per option so earlier structural changes (e.g. layout_column or
        # mega_menu_template_opt) immediately expose newly applicable targets, while preserving
        # pre-mutation control identities if option indices shift.
        definitions = customize_option_definitions(catalog, selected)
        initial_def = _lookup_definition(initial_definitions, option_id)
        definition = None
        if initial_def is not None:
            sig = _definition_signature(initial_def)
            sig_matches = [item for item in definitions if _definition_signature(item) == sig]
            if len(sig_matches) == 1:
                definition = sig_matches[0]
            elif len(sig_matches) > 1:
                same_sig_initial = [
                    item for item in initial_definitions if _definition_signature(item) == sig
                ]
                occ = next(
                    (idx for idx, item in enumerate(same_sig_initial) if item["id"] == initial_def["id"]),
                    0,
                )
                definition = sig_matches[min(occ, len(sig_matches) - 1)]
        else:
            definition = _lookup_definition(definitions, option_id)
        if definition is None:
            all_ids = [item["id"] for item in definitions]
            close = difflib.get_close_matches(option_id, all_ids, n=5, cutoff=0.3)
            hint = f"; did you mean {close}?" if close else f"; available options: {all_ids[:15]}"
            raise WebsiteError(f"unknown customize option {option_id!r}{hint}")
        if definition.get("scope") == "descendant" and (
            selected.get("data-snippet") is not None
            or str(selected.tag).casefold() == "section"
            or "o_mega_menu" in element_classes(selected)
        ):
            raise WebsiteError(
                f"option {option_id!r} targets a child element (<{definition.get('target_tag')}>) "
                "rather than the snippet root; pass item='col_0' / 'item_0' / 'image_0' to target a specific element"
            )
        targets = match_option_elements(
            catalog,
            selected,
            definition["selector"],
            definition.get("exclude"),
            definition.get("target"),
            definition.get("apply_to"),
        ) or [selected]
        applied[definition["id"]] = apply_single_local_option(
            targets, definition, option_id, requested, render_template_fn
        )
    return applied


def apply_choice(
    target: etree._Element,
    choices: list[dict[str, Any]],
    choice: dict[str, Any],
    control_attrs: dict[str, Any] | None = None,
    *,
    render_template_fn: Callable[[str], etree._Element] | None = None,
    requested: Any = None,
) -> None:
    attrs = {**(control_attrs or {}), **choice["attributes"]}
    if "data-select-template" in attrs:
        template_key = str(attrs.get("data-select-template") or "").strip()
        if not template_key:
            raise WebsiteError("empty template key in select-template option")
        if render_template_fn is None:
            raise WebsiteError("render_template_fn is required to apply template selection")
        rendered = render_template_fn(template_key)
        pieces = list(rendered) if rendered.tag in {"_fragment", "t"} else [rendered]
        for child in list(target):
            target.remove(child)
        target.text = None
        for piece in pieces:
            cleaned = copy.deepcopy(piece)
            remove_editor_only_content(cleaned)
            target.append(cleaned)
        return
    if "data-shape" in attrs:
        apply_shape_option(target, attrs.get("data-shape"))
        return
    if "data-select-count" in attrs:
        apply_column_count(target, attrs.get("data-select-count"))
        return
    if "data-set-shadow" in attrs:
        shadow_cls = str(attrs.get("data-shadow-class") or "shadow")
        shadow_val = str(attrs.get("data-set-shadow") or "").strip().casefold()
        if not shadow_val or shadow_val == "none":
            set_classes(target, shadow_cls.split(), False)
            set_style(target, "box-shadow", "")
        else:
            set_classes(target, shadow_cls.split(), True)
        return
    if "data-select-class" in attrs:
        all_classes = {
            token
            for item in choices
            for token in str(item["attributes"].get("data-select-class") or "").split()
        }
        set_classes(target, list(all_classes), False)
        selected_classes = str(attrs.get("data-select-class") or "").split()
        set_classes(target, selected_classes, True)
        if "data-is-animation-type-selection" in attrs:
            if not selected_classes:
                anim_classes = [
                    tok
                    for tok in element_classes(target)
                    if tok == "o_animate" or tok.startswith(("o_animate_", "o_anim_"))
                ]
                set_classes(target, anim_classes, False)
                for prop in ("animation-delay", "animation-duration", "--wanim-intensity"):
                    set_style(target, prop, "")
            if "o_animate_on_scroll" in selected_classes:
                if "data-scroll-zone-start" not in target.attrib:
                    target.set("data-scroll-zone-start", "0")
                if "data-scroll-zone-end" not in target.attrib:
                    target.set("data-scroll-zone-end", "100")
            else:
                target.attrib.pop("data-scroll-zone-start", None)
                target.attrib.pop("data-scroll-zone-end", None)
                target.attrib.pop("data-scrollzonestart", None)
                target.attrib.pop("data-scrollzoneend", None)
    if "data-toggle-class" in attrs:
        desired = True if requested is None else (False if requested is False else True)
        set_classes(target, str(attrs.get("data-toggle-class") or "").split(), desired)
    apply_control_value(target, attrs, choice["value"])


def apply_control_value(target: etree._Element, attrs: dict[str, Any], value: str) -> None:
    property_name = attrs.get("data-css-property")
    style_attr = attrs.get("data-select-style")
    unit = attrs.get("data-unit")
    if property_name and (style_attr is not None or unit is not None):
        formatted = value.strip()
        if formatted and unit and re.fullmatch(r"-?(?:\d+\.?\d*|\.\d+)", formatted):
            formatted = f"{formatted}{unit}"
        if (
            formatted
            and property_name in {"border-width", "border-radius", "width"}
            and "!important" not in formatted
        ):
            formatted = f"{formatted} !important"
        set_style(target, property_name, formatted)
        extra_cls = str(attrs.get("data-extra-class") or "").strip()
        if extra_cls:
            is_zero = not formatted or bool(
                re.fullmatch(r"0(?:[a-z%]+)?(?:\s*!important)?", formatted, re.IGNORECASE)
            )
            set_classes(target, extra_cls.split(), not is_zero)
    if "data-select-attribute" in attrs:
        attribute = str(attrs.get("data-attribute-name") or attrs.get("data-name") or "")
        if attribute:
            if value:
                target.set(attribute, value)
            else:
                target.attrib.pop(attribute, None)
    if "data-select-data-attribute" in attrs:
        attribute = str(attrs.get("data-attribute-name") or attrs.get("data-name") or "")
        if attribute:
            attr_key = dataset_attr_name(attribute)
            formatted = value.strip()
            save_unit = str(attrs.get("data-save-unit") or attrs.get("data-unit") or "")
            if (
                save_unit
                and "data-with-unit" not in attrs
                and formatted.endswith(save_unit)
                and re.fullmatch(
                    r"-?(?:\d+\.?\d*|\.\d+)", formatted.removesuffix(save_unit).strip()
                )
            ):
                formatted = formatted.removesuffix(save_unit).strip()
            target.set(attr_key, formatted)
            legacy_attr = "data-" + attribute.removeprefix("data-")
            if legacy_attr != attr_key:
                target.attrib.pop(legacy_attr, None)
                target.attrib.pop(legacy_attr.lower(), None)
    if "data-select-property" in attrs:
        prop_name = str(attrs.get("data-property-name") or attrs.get("data-name") or "")
        if prop_name:
            target.set(prop_name, value)
    for name, raw in attrs.items():
        if name.startswith("data-set-"):
            suffix = name.removeprefix("data-set-")
            if suffix:
                target.set(suffix, value or str(raw or ""))
