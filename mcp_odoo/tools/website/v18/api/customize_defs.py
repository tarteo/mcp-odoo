"""Local snippet customize-option discovery and relative target matching for Odoo 18."""

from __future__ import annotations

import re
from typing import Any

from lxml import etree
from lxml.cssselect import CSSSelector

from .media import background_image_url
from .xml import (
    COL_LG_RE,
    COL_MOBILE_RE,
    OFFSET_LG_RE,
    dataset_attr_name,
    element_classes,
    selector_branch_matches,
    selector_matches,
    split_selector_branches,
    style_value,
)

OPTION_TAGS = {
    "we-input",
    "we-select",
    "we-select-pager",
    "we-imagepicker",
    "we-colorpicker",
    "we-fontfamilypicker",
    "we-button-group",
    "we-checkbox",
    "we-range",
    "we-urlpicker",
    "we-datetimepicker",
    "we-datepicker",
    "we-gpspicker",
    "we-button",
}

SIZING_SPECS: tuple[tuple[str, str, str, str, re.Pattern[str], int, int, bool], ...] = (
    ("column_width", "Column Width (1-12)", "data-column-width", "col-lg-", COL_LG_RE, 1, 12, False),
    ("column_offset", "Column Offset (0-11)", "data-column-offset", "offset-lg-", OFFSET_LG_RE, 0, 11, False),
    (
        "mobile_column_width",
        "Mobile Column Width (auto or 1-12)",
        "data-mobile-column-width",
        "col-",
        COL_MOBILE_RE,
        1,
        12,
        True,
    ),
)
SIZING_SPEC_BY_ATTR = {spec[2]: spec for spec in SIZING_SPECS}


def resolve_relative_targets(
    element: etree._Element, relative_selector: str | None
) -> list[etree._Element]:
    """Resolve all elements matching Odoo's data-target / data-apply-to relative selector."""
    if not relative_selector or not relative_selector.strip():
        return [element]
    tree = element.getroottree()
    results: list[etree._Element] = []
    seen: set[int] = set()
    for branch in split_selector_branches(relative_selector):
        direct_child = branch.startswith(">")
        sub = branch[1:].strip() if direct_child else branch
        candidates = (
            [c for c in element if isinstance(c.tag, str)]
            if direct_child
            else [c for c in element.iterdescendants() if isinstance(c.tag, str)]
        )
        branch_found = False
        for candidate in candidates:
            if selector_branch_matches(candidate, sub):
                branch_found = True
                if id(candidate) not in seen:
                    seen.add(id(candidate))
                    results.append(candidate)
        if not branch_found and not direct_child:
            try:
                matched = set(CSSSelector(sub)(tree))
                for candidate in candidates:
                    if candidate in matched and id(candidate) not in seen:
                        seen.add(id(candidate))
                        results.append(candidate)
            except Exception:
                pass
    return results


def resolve_relative_target(
    element: etree._Element, relative_selector: str | None
) -> etree._Element | None:
    """Resolve Odoo's data-target / data-apply-to relative selector against an element."""
    matches = resolve_relative_targets(element, relative_selector)
    return matches[0] if matches else None


def match_option_elements(
    catalog: etree._Element,
    selected: etree._Element,
    selector: str,
    exclude: str | None,
    target_sel: str | None,
    apply_to: str | None = None,
    *,
    direct_only: bool = False,
) -> list[etree._Element]:
    candidates = [selected] if direct_only else [selected, *selected.iterdescendants()]
    matched = None
    for candidate in candidates:
        if not isinstance(candidate.tag, str):
            continue
        if not selector_matches(catalog, candidate, selector):
            continue
        if exclude and selector_matches(catalog, candidate, exclude):
            continue
        matched = candidate
        break
    if matched is None:
        return []
    resolved = resolve_relative_target(matched, target_sel)
    if resolved is None:
        return []
    if apply_to:
        return resolve_relative_targets(resolved, apply_to)
    return [resolved]


def match_option_element(
    catalog: etree._Element,
    selected: etree._Element,
    selector: str,
    exclude: str | None,
    target_sel: str | None,
    apply_to: str | None = None,
    *,
    direct_only: bool = False,
) -> etree._Element | None:
    matches = match_option_elements(
        catalog, selected, selector, exclude, target_sel, apply_to, direct_only=direct_only
    )
    return matches[0] if matches else None


def control_elements(container: etree._Element) -> list[etree._Element]:
    nested_containers = {"we-select", "we-button-group", "we-select-pager"}
    return [
        control
        for control in container.iterdescendants()
        if str(control.tag).casefold() in OPTION_TAGS
        and (
            control.getparent() is None
            or str(control.getparent().tag).casefold()
            not in (nested_containers | {"we-select-page"})
        )
        and not any(
            str(anc.tag).casefold() in nested_containers
            for anc in control.iterancestors()
            if anc is not container
        )
    ]


def control_label(control: etree._Element, fallback: str) -> str:
    parent = control.getparent()
    parent_row_label = (
        parent.get("string")
        if parent is not None and isinstance(parent.tag, str) and parent.tag.casefold() == "we-row"
        else None
    )
    css_prop = control.get("data-css-property")
    attr_name = control.get("data-attribute-name")
    raw = (
        control.get("string")
        or control.get("title")
        or control.get("aria-label")
        or control.get("data-name")
        or control.get("data-variable")
        or control.get("data-color")
        or (f"{parent_row_label} {css_prop}" if parent_row_label and css_prop else None)
        or parent_row_label
        or css_prop
        or attr_name
        or " ".join(" ".join(control.itertext()).split())
        or " ".join(
            str(ch.get("string") or "").strip()
            for ch in control.xpath(".//we-button[@string]")
            if ch.get("string")
        )
    )
    return " ".join(str(raw).split()).strip() or fallback or "option"


def choice_value(element: etree._Element) -> str:
    for name in (
        "data-select-class",
        "data-toggle-class",
        "data-select-template",
        "data-shape",
        "data-select-count",
        "data-customize-website-variable",
        "data-customize-website-views",
        "data-customize-website-assets",
        "data-customize-website-color",
        "data-select-style",
        "data-select-attribute",
        "data-select-data-attribute",
        "data-select-property",
        "data-name",
    ):
        if name in element.attrib:
            return str(element.get(name) or "")
    text = " ".join(" ".join(element.itertext()).split())
    return text or ""


def extract_choices(control: etree._Element) -> list[dict[str, Any]]:
    choice_nodes = (
        [control]
        if str(control.tag).casefold() == "we-button"
        else control.xpath(".//we-button[not(ancestor::we-selection-items//we-selection-items)]")
    )
    choices = [
        {
            "value": choice_value(choice),
            "label": " ".join(" ".join(choice.itertext()).split())
            or choice.get("data-select-label")
            or choice.get("string")
            or choice.get("title")
            or "",
            "attributes": dict(choice.attrib),
        }
        for choice in choice_nodes
    ]
    if (
        not choices
        and str(control.tag).casefold() == "we-range"
        and "|" in str(control.get("data-select-class") or "")
    ):
        choices = [
            {
                "value": part.strip(),
                "label": part.strip() or "none",
                "attributes": {"data-select-class": part.strip()},
            }
            for part in str(control.get("data-select-class") or "").split("|")
        ]
    return choices


def choice_active(
    target: etree._Element | None,
    control: etree._Element,
    choice: dict[str, Any],
) -> bool:
    if target is None:
        return False
    attrs = {**dict(control.attrib), **choice["attributes"]}
    select_class = str(attrs.get("data-select-class") or "")
    if select_class:
        return bool(set(select_class.split()) <= element_classes(target))
    toggle_class = str(attrs.get("data-toggle-class") or "")
    if toggle_class:
        return bool(set(toggle_class.split()) <= element_classes(target))
    if "data-shape" in attrs:
        shape = str(attrs.get("data-shape") or "")
        return bool(shape and shape in str(target.get("data-oe-shape-data") or ""))
    if "data-select-count" in attrs:
        rows = [c for c in target if isinstance(c.tag, str) and "row" in element_classes(c)]
        count = len([c for c in rows[0] if isinstance(c.tag, str)]) if rows else 0
        return str(count) == str(attrs.get("data-select-count"))
    css_property = attrs.get("data-css-property")
    if css_property:
        return style_value(target.get("style"), str(css_property)) == choice["value"]
    if "data-select-data-attribute" in attrs:
        attribute = str(attrs.get("data-attribute-name") or attrs.get("data-name") or "")
        if attribute:
            return target.get(dataset_attr_name(attribute)) == choice["value"]
    attribute = attrs.get("data-attribute-name")
    if attribute:
        return target.get(str(attribute)) == choice["value"]
    return False


def option_current_value(
    target: etree._Element | None,
    control: etree._Element,
    choices: list[dict[str, Any]],
    kind: str,
) -> Any:
    if target is None:
        return None
    active = [choice for choice in choices if choice_active(target, control, choice)]
    if active:
        return active[-1]["value"]
    if kind == "boolean":
        toggle_class = str(control.get("data-toggle-class") or "")
        return bool(toggle_class and set(toggle_class.split()) <= element_classes(target))
    if kind == "color":
        if "data-select-filter-color" in control.attrib:
            flt = next(
                (c for c in target if isinstance(c.tag, str) and "o_we_bg_filter" in element_classes(c)),
                None,
            )
            if flt is None:
                return ""
            return (
                style_value(flt.get("style"), "background-color")
                or style_value(flt.get("style"), "background-image")
                or next((t for t in element_classes(flt) if t.startswith("bg-")), "")
            )
        for token in sorted(element_classes(target)):
            if re.fullmatch(r"o_cc[1-5]", token):
                return token
        prefix = str(control.get("data-color-prefix") or "")
        if prefix:
            cls_match = next((t for t in sorted(element_classes(target)) if t.startswith(prefix)), None)
            if cls_match:
                return cls_match
        return style_value(target.get("style"), control.get("data-css-property") or "background-color")
    if "data-background" in control.attrib:
        return background_image_url(target)
    css_property = control.get("data-css-property")
    if css_property:
        return style_value(target.get("style"), css_property)
    if "data-select-data-attribute" in control.attrib or any(
        "data-select-data-attribute" in ch["attributes"] for ch in choices
    ):
        attribute = str(control.get("data-attribute-name") or control.get("data-name") or "")
        if attribute:
            return target.get(dataset_attr_name(attribute))
    if "data-select-attribute" in control.attrib or any(
        "data-select-attribute" in ch["attributes"] for ch in choices
    ):
        attribute = str(control.get("data-attribute-name") or control.get("data-name") or "")
        if attribute:
            return target.get(attribute)
    return None


def option_kind(control: etree._Element, choices: list[dict[str, Any]]) -> str:
    tag = str(control.tag).casefold()
    if tag == "we-colorpicker":
        return "color"
    if tag == "we-imagepicker":
        return "image"
    if tag == "we-range" and choices:
        return "select"
    if tag in {
        "we-input",
        "we-range",
        "we-urlpicker",
        "we-gpspicker",
        "we-datetimepicker",
        "we-datepicker",
    }:
        return "input"
    if tag == "we-checkbox" or "data-toggle-class" in control.attrib:
        return "boolean"
    if tag in {"we-select", "we-button-group", "we-select-pager"} or choices:
        return "select"
    return "action"


def sizing_option_definitions(
    base_target: etree._Element,
    selector: str,
    exclude: str | None,
    target_sel: str | None,
    used: dict[str, int],
) -> list[dict[str, Any]]:
    defs: list[dict[str, Any]] = []
    target_classes = element_classes(base_target)
    for opt_name, opt_label, attr_name, prefix, pattern, min_val, max_val, allow_auto in SIZING_SPECS:
        choices_list = [
            *(
                [{"value": "auto", "label": "auto", "attributes": {attr_name: "auto"}}]
                if allow_auto
                else []
            ),
            *[
                {"value": str(n), "label": str(n), "attributes": {attr_name: str(n)}}
                for n in range(min_val, max_val + 1)
            ],
        ]
        index = used.get(opt_name, 0)
        used[opt_name] = index + 1
        opt_id = f"{opt_name}_{index}" if index else opt_name
        current = next(
            (tok.removeprefix(prefix) for tok in target_classes if pattern.match(tok)),
            None,
        )
        default_val = "auto" if allow_auto else ("0" if min_val == 0 else None)
        for ch in choices_list:
            ch["active"] = ch["value"] == (current or default_val)
        defs.append(
            {
                "id": opt_id,
                "label": opt_label,
                "section": "sizing_x",
                "kind": "select",
                "value": current,
                "choices": choices_list,
                "attributes": {attr_name: ""},
                "selector": selector,
                "exclude": exclude,
                "target": target_sel,
                "apply_to": None,
                "target_tag": base_target.tag,
                "target_class": base_target.get("class"),
            }
        )
    return defs


def _is_descendant_target(
    catalog: etree._Element,
    selected: etree._Element | None,
    base_target: etree._Element | None,
    selector: str,
) -> bool:
    return bool(
        selected is not None
        and base_target is not None
        and not selector_matches(catalog, selected, selector)
        and not (
            selected.tag == "root"
            and "o_mega_menu" in element_classes(selected)
            and base_target.getparent() is selected
            and str(base_target.tag).casefold() == "section"
        )
    )


def _assign_option_ids(entries: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    # Number root-level options before descendant options so child elements (like <img> or .fa)
    # cannot shift root option IDs (e.g. MegaMenuLayout's `size`) across template changes.
    used: dict[str, int] = {}
    for scope_descendant in (False, True):
        for base, entry in entries:
            if (entry.get("scope") == "descendant") != scope_descendant:
                continue
            index = used.get(base, 0)
            used[base] = index + 1
            entry["id"] = f"{base}_{index}" if index else base
    return [entry for _, entry in entries]


def customize_option_definitions(
    catalog: etree._Element,
    selected: etree._Element | None = None,
    *,
    direct_only: bool = False,
) -> list[dict[str, Any]]:
    """Extract stable option metadata from Odoo's rendered snippets template."""
    pending: list[tuple[str, dict[str, Any]]] = []
    for container in catalog.xpath('.//*[@id="snippet_options"]//*[@data-selector]'):
        selector = str(container.get("data-selector") or "")
        exclude = container.get("data-exclude")
        target_sel = container.get("data-target")
        container_js = container.get("data-js") or container.get("id") or "Customize"
        base_target = (
            match_option_element(
                catalog, selected, selector, exclude, target_sel, direct_only=direct_only
            )
            if selected is not None
            else None
        )
        if selected is not None and base_target is None:
            continue

        if container_js == "sizing_x" and selected is not None and base_target is not None:
            sizing_defs = sizing_option_definitions(
                base_target, selector, exclude, target_sel, {}
            )
            for sizing_entry in sizing_defs:
                pending.append((sizing_entry["id"], sizing_entry))
            continue

        for control in control_elements(container):
            apply_to = control.get("data-apply-to")
            target = base_target
            if selected is not None and apply_to and base_target is not None:
                target = resolve_relative_target(base_target, apply_to)
                if target is None:
                    continue
            label = control_label(control, container_js)
            base = (
                control.get("data-name")
                or control.get("data-variable")
                or control.get("data-color")
                or re.sub(r"[^a-z0-9]+", "-", label.casefold()).strip("-")
                or "option"
            )
            choices = extract_choices(control)
            kind = option_kind(control, choices)
            current_value = option_current_value(target, control, choices, kind)
            for choice in choices:
                choice["active"] = choice_active(target, control, choice)
            entry: dict[str, Any] = {
                "id": base,
                "label": label,
                "section": container_js,
                "kind": kind,
                "value": current_value,
                "choices": choices,
                "attributes": dict(control.attrib),
                "selector": selector,
                "exclude": exclude,
                "target": target_sel,
                "apply_to": apply_to,
                "target_tag": target.tag if target is not None else None,
                "target_class": target.get("class") if target is not None else None,
            }
            if _is_descendant_target(catalog, selected, base_target, selector):
                entry["scope"] = "descendant"
            pending.append((base, entry))
    return _assign_option_ids(pending)
