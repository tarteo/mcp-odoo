"""Local snippet customize-option discovery and DOM mutation for Odoo 18."""

from __future__ import annotations

import copy
import re
from typing import TYPE_CHECKING, Any

from lxml import etree
from lxml.cssselect import CSSSelector

from .dom import (
    WebsiteApiError,
    _COL_LG_RE,
    _COL_MOBILE_RE,
    _CSS_COLOR_RE,
    _CSS_GRADIENT_RE,
    _CSS_POSITION_RE,
    _OFFSET_LG_RE,
    _apply_background_image,
    _as_bool,
    _background_image_url,
    _classes,
    _remove_editor_only_content,
    _selector_branch_matches,
    _selector_matches,
    _set_classes,
    _set_style,
    _split_selector_branches,
    _style_value,
)

if TYPE_CHECKING:
    from .catalog import WebsiteApi


_OPTION_TAGS = {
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
_COLUMN_COUNT_CLASSES = {
    1: "col-lg-12",
    2: "col-lg-6",
    3: "col-lg-4",
    4: "col-lg-3",
    5: "col-lg-2",
    6: "col-lg-2",
}


def _resolve_relative_targets(element: etree._Element, relative_selector: str | None) -> list[etree._Element]:
    """Resolve all elements matching Odoo's data-target / data-apply-to relative selector."""
    if not relative_selector or not relative_selector.strip():
        return [element]
    tree = element.getroottree()
    results: list[etree._Element] = []
    seen: set[int] = set()
    for branch in _split_selector_branches(relative_selector):
        direct_child = branch.startswith(">")
        sub = branch[1:].strip() if direct_child else branch
        candidates = (
            [c for c in element if isinstance(c.tag, str)]
            if direct_child
            else [c for c in element.iterdescendants() if isinstance(c.tag, str)]
        )
        branch_found = False
        for candidate in candidates:
            if _selector_branch_matches(candidate, sub):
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


def _resolve_relative_target(element: etree._Element, relative_selector: str | None) -> etree._Element | None:
    """Resolve Odoo's data-target / data-apply-to relative selector against an element."""
    matches = _resolve_relative_targets(element, relative_selector)
    return matches[0] if matches else None


def _match_option_elements(
    catalog: etree._Element,
    selected: etree._Element,
    selector: str,
    exclude: str | None,
    target_sel: str | None,
    apply_to: str | None = None,
) -> list[etree._Element]:
    candidates = [selected, *selected.iterdescendants()]
    matched = None
    for candidate in candidates:
        if not isinstance(candidate.tag, str):
            continue
        if not _selector_matches(catalog, candidate, selector):
            continue
        if exclude and _selector_matches(catalog, candidate, exclude):
            continue
        matched = candidate
        break
    if matched is None:
        return []
    resolved = _resolve_relative_target(matched, target_sel)
    if resolved is None:
        return []
    if apply_to:
        return _resolve_relative_targets(resolved, apply_to)
    return [resolved]


def _match_option_element(
    catalog: etree._Element,
    selected: etree._Element,
    selector: str,
    exclude: str | None,
    target_sel: str | None,
    apply_to: str | None = None,
) -> etree._Element | None:
    matches = _match_option_elements(catalog, selected, selector, exclude, target_sel, apply_to)
    return matches[0] if matches else None


def customize_option_definitions(
    catalog: etree._Element,
    selected: etree._Element | None = None,
) -> list[dict[str, Any]]:
    """Extract stable option metadata from Odoo's rendered snippets template."""
    containers = catalog.xpath('.//*[@id="snippet_options"]//*[@data-selector]')
    definitions: list[dict[str, Any]] = []
    used: dict[str, int] = {}
    for container in containers:
        selector = str(container.get("data-selector") or "")
        exclude = container.get("data-exclude")
        target_sel = container.get("data-target")
        container_js = container.get("data-js") or container.get("id") or "Customize"
        base_target = None
        if selected is not None:
            base_target = _match_option_element(catalog, selected, selector, exclude, target_sel)
            if base_target is None:
                continue

        # Odoo's sizing_x option represents column width/offset handles on .row > div
        if container_js == "sizing_x" and selected is not None and base_target is not None:
            for opt_name, opt_label, choices_list in (
                (
                    "column_width",
                    "Column Width (1-12)",
                    [{"value": str(n), "label": str(n), "attributes": {"data-column-width": str(n)}} for n in range(1, 13)],
                ),
                (
                    "column_offset",
                    "Column Offset (0-11)",
                    [{"value": str(n), "label": str(n), "attributes": {"data-column-offset": str(n)}} for n in range(0, 12)],
                ),
                (
                    "mobile_column_width",
                    "Mobile Column Width (auto or 1-12)",
                    [
                        {"value": "auto", "label": "auto", "attributes": {"data-mobile-column-width": "auto"}},
                        *[
                            {"value": str(n), "label": str(n), "attributes": {"data-mobile-column-width": str(n)}}
                            for n in range(1, 13)
                        ],
                    ],
                ),
            ):
                index = used.get(opt_name, 0)
                used[opt_name] = index + 1
                opt_id = f"{opt_name}_{index}" if index else opt_name
                current = None
                for token in _classes(base_target):
                    if opt_name == "column_width" and _COL_LG_RE.match(token):
                        current = token.removeprefix("col-lg-")
                    elif opt_name == "column_offset" and _OFFSET_LG_RE.match(token):
                        current = token.removeprefix("offset-lg-")
                    elif opt_name == "mobile_column_width" and _COL_MOBILE_RE.match(token):
                        current = token.removeprefix("col-")
                default_val = "0" if opt_name == "column_offset" else ("auto" if opt_name == "mobile_column_width" else None)
                for ch in choices_list:
                    ch["active"] = ch["value"] == (current or default_val)
                definitions.append(
                    {
                        "id": opt_id,
                        "label": opt_label,
                        "section": "sizing_x",
                        "kind": "select",
                        "value": current,
                        "choices": choices_list,
                        "attributes": {f"data-{opt_name.replace('_', '-')}": ""},
                        "selector": selector,
                        "exclude": exclude,
                        "target": target_sel,
                        "apply_to": None,
                        "target_tag": base_target.tag,
                        "target_class": base_target.get("class"),
                    }
                )
            continue

        controls = [
            control
            for control in container.iterdescendants()
            if str(control.tag).casefold() in _OPTION_TAGS
            and (
                control.getparent() is None
                or str(control.getparent().tag).casefold()
                not in {"we-select", "we-button-group", "we-select-pager", "we-select-page"}
            )
            and not any(
                str(anc.tag).casefold() in {"we-select", "we-button-group", "we-select-pager"}
                for anc in control.iterancestors()
                if anc is not container
            )
        ]
        for control in controls:
            apply_to = control.get("data-apply-to")
            target = base_target
            if selected is not None and apply_to and base_target is not None:
                target = _resolve_relative_target(base_target, apply_to)
                if target is None:
                    continue
            label = (
                control.get("string")
                or control.get("title")
                or control.get("aria-label")
                or control.get("data-name")
                or control.get("data-variable")
                or control.get("data-color")
                or " ".join(" ".join(control.itertext()).split())
                or " ".join(
                    str(ch.get("string") or "").strip()
                    for ch in control.xpath(".//we-button[@string]")
                    if ch.get("string")
                )
            )
            label = " ".join(str(label).split()).strip() or container_js or "option"
            base = control.get("data-name") or control.get("data-variable") or control.get("data-color")
            if not base:
                base = re.sub(r"[^a-z0-9]+", "-", label.casefold()).strip("-") or "option"
            index = used.get(base, 0)
            used[base] = index + 1
            option_id = f"{base}_{index}" if index else base
            choices = []
            choice_nodes = control.xpath(
                ".//we-button[not(ancestor::we-selection-items//we-selection-items)]"
            )
            if str(control.tag).casefold() == "we-button":
                choice_nodes = [control]
            for choice in choice_nodes:
                choice_label = " ".join(choice.itertext()).split()
                choices.append(
                    {
                        "value": _choice_value(choice),
                        "label": " ".join(choice_label)
                        or choice.get("data-select-label")
                        or choice.get("string")
                        or choice.get("title")
                        or "",
                        "attributes": dict(choice.attrib),
                    }
                )
            if (
                not choices
                and str(control.tag).casefold() == "we-range"
                and "|" in str(control.get("data-select-class") or "")
            ):
                for part in str(control.get("data-select-class") or "").split("|"):
                    token = part.strip()
                    choices.append(
                        {
                            "value": token,
                            "label": token or "none",
                            "attributes": {"data-select-class": token},
                        }
                    )
            kind = _option_kind(control, choices)
            current_value = _option_current_value(target, control, choices, kind)
            for choice in choices:
                choice["active"] = _choice_active(target, control, choice)
            definitions.append(
                {
                    "id": option_id,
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
            )
    return definitions


def _choice_value(element: etree._Element) -> str:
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


def _choice_active(
    target: etree._Element | None,
    control: etree._Element,
    choice: dict[str, Any],
) -> bool:
    if target is None:
        return False
    attrs = {**dict(control.attrib), **choice["attributes"]}
    select_class = str(attrs.get("data-select-class") or "")
    if select_class:
        return bool(set(select_class.split()) <= _classes(target))
    toggle_class = str(attrs.get("data-toggle-class") or "")
    if toggle_class:
        return bool(set(toggle_class.split()) <= _classes(target))
    if "data-shape" in attrs:
        shape = str(attrs.get("data-shape") or "")
        return bool(shape and shape in str(target.get("data-oe-shape-data") or ""))
    if "data-select-count" in attrs:
        rows = [c for c in target if isinstance(c.tag, str) and "row" in _classes(c)]
        count = len([c for c in rows[0] if isinstance(c.tag, str)]) if rows else 0
        return str(count) == str(attrs.get("data-select-count"))
    css_property = attrs.get("data-css-property")
    if css_property:
        return _style_value(target.get("style"), str(css_property)) == choice["value"]
    attribute = attrs.get("data-attribute-name")
    if attribute:
        return target.get(str(attribute)) == choice["value"]
    return False


def _option_current_value(
    target: etree._Element | None,
    control: etree._Element,
    choices: list[dict[str, Any]],
    kind: str,
) -> Any:
    if target is None:
        return None
    active = [choice for choice in choices if _choice_active(target, control, choice)]
    if active:
        return active[-1]["value"]
    if kind == "boolean":
        toggle_class = str(control.get("data-toggle-class") or "")
        return bool(toggle_class and set(toggle_class.split()) <= _classes(target))
    if kind == "color":
        if "data-select-filter-color" in control.attrib:
            flt = next((c for c in target if isinstance(c.tag, str) and "o_we_bg_filter" in _classes(c)), None)
            if flt is None:
                return ""
            return (
                _style_value(flt.get("style"), "background-color")
                or _style_value(flt.get("style"), "background-image")
                or next((t for t in _classes(flt) if t.startswith("bg-")), "")
            )
        for token in sorted(_classes(target)):
            if re.fullmatch(r"o_cc[1-5]", token):
                return token
        prefix = str(control.get("data-color-prefix") or "")
        if prefix:
            cls_match = next((t for t in sorted(_classes(target)) if t.startswith(prefix)), None)
            if cls_match:
                return cls_match
        return _style_value(target.get("style"), control.get("data-css-property") or "background-color")
    if "data-background" in control.attrib:
        return _background_image_url(target)
    css_property = control.get("data-css-property")
    if css_property:
        return _style_value(target.get("style"), css_property)
    return None


def _option_kind(control: etree._Element, choices: list[dict[str, Any]]) -> str:
    tag = str(control.tag).casefold()
    if tag == "we-colorpicker":
        return "color"
    if tag == "we-imagepicker":
        return "image"
    if tag == "we-range" and choices:
        return "select"
    if tag in {"we-input", "we-range", "we-urlpicker", "we-gpspicker", "we-datetimepicker", "we-datepicker"}:
        return "input"
    if tag == "we-checkbox" or "data-toggle-class" in control.attrib:
        return "boolean"
    if tag in {"we-select", "we-button-group", "we-select-pager"} or choices:
        return "select"
    return "action"


def _last_pre_filter_child(target: etree._Element) -> etree._Element | None:
    for cls in ("o_bg_video_container", "s_parallax_bg"):
        found = next((c for c in target if isinstance(c.tag, str) and cls in _classes(c)), None)
        if found is not None:
            return found
    return None


def _last_pre_shape_child(target: etree._Element) -> etree._Element | None:
    for cls in ("o_we_bg_filter", "o_bg_video_container", "s_parallax_bg"):
        found = next((c for c in target if isinstance(c.tag, str) and cls in _classes(c)), None)
        if found is not None:
            return found
    return None


def _apply_color_option(target: etree._Element, attrs: dict[str, Any], raw_value: Any) -> None:
    value = "" if raw_value is None or raw_value is False else str(raw_value).strip()
    if "data-select-filter-color" in attrs:
        existing = next(
            (c for c in target if isinstance(c.tag, str) and "o_we_bg_filter" in _classes(c)),
            None,
        )
        if not value or value.casefold() == "none":
            if existing is not None:
                target.remove(existing)
            return
        if existing is None:
            existing = etree.Element("div")
            existing.set("class", "o_we_bg_filter")
            anchor = _last_pre_filter_child(target)
            if anchor is not None:
                target.insert(target.index(anchor) + 1, existing)
            else:
                target.insert(0, existing)
        bg_classes = [t for t in _classes(existing) if t.startswith("bg-")]
        _set_classes(existing, bg_classes, False)
        _set_style(existing, "background-color", "")
        _set_style(existing, "background-image", "")
        if _CSS_GRADIENT_RE.match(value):
            _set_style(existing, "background-image", f"{value} !important")
        elif _CSS_COLOR_RE.match(value):
            _set_style(existing, "background-color", f"{value} !important")
        else:
            token = value if value.startswith("bg-") else f"bg-{value}"
            _set_classes(existing, ["o_we_bg_filter", token], True)
        return

    prefix = str(attrs.get("data-color-prefix") or "bg-")
    css_prop = str(attrs.get("data-css-property") or ("background-color" if prefix == "bg-" else "color"))
    with_combinations = bool(attrs.get("data-with-combinations"))
    cc_classes = ["o_cc", "o_cc1", "o_cc2", "o_cc3", "o_cc4", "o_cc5"]
    prefixed_classes = [t for t in _classes(target) if t.startswith(prefix)]

    if not value or value.casefold() == "none":
        if with_combinations:
            _set_classes(target, cc_classes, False)
        _set_classes(target, prefixed_classes, False)
        _set_style(target, css_prop, "")
        return

    cc_match = re.fullmatch(r"(?:o_cc)?([1-5])", value, re.IGNORECASE)
    if with_combinations and cc_match:
        _set_classes(target, cc_classes + prefixed_classes, False)
        _set_style(target, "background-color", "")
        _set_classes(target, ["o_cc", f"o_cc{cc_match.group(1)}", "o_colored_level"], True)
        return

    if _CSS_GRADIENT_RE.match(value):
        if with_combinations:
            _set_classes(target, cc_classes, False)
        _set_classes(target, prefixed_classes, False)
        _set_style(target, "background-color", "")
        _set_style(target, "background-image", f"{value} !important")
        if prefix == "bg-":
            _set_classes(target, ["o_colored_level"], True)
        return

    if _CSS_COLOR_RE.match(value):
        if with_combinations:
            _set_classes(target, cc_classes, False)
        _set_classes(target, prefixed_classes, False)
        _set_style(target, css_prop, f"{value} !important")
        if prefix == "bg-":
            _set_classes(target, ["o_colored_level"], True)
        return

    token = value if value.startswith(prefix) else f"{prefix}{value}"
    if with_combinations:
        _set_classes(target, cc_classes, False)
    _set_classes(target, prefixed_classes, False)
    _set_style(target, css_prop, "")
    add_tokens = [token]
    if prefix == "bg-":
        add_tokens.append("o_colored_level")
    _set_classes(target, add_tokens, True)


def _apply_shape_option(target: etree._Element, raw_value: Any) -> None:
    shape = "" if raw_value is None or raw_value is False else str(raw_value).strip()
    existing = next((c for c in target if isinstance(c.tag, str) and "o_we_shape" in _classes(c)), None)
    if existing is not None:
        target.remove(existing)
    if not shape or shape.casefold() == "none":
        target.attrib.pop("data-oe-shape-data", None)
        return
    slug = shape.replace("/", "_")
    target.set("data-oe-shape-data", f"{{'shape':'{shape}','showOnMobile': true}}")
    shape_el = etree.Element("div")
    shape_el.set("class", f"o_we_shape o_{slug} o_shape_show_mobile")
    anchor = _last_pre_shape_child(target)
    if anchor is not None:
        target.insert(target.index(anchor) + 1, shape_el)
    else:
        target.insert(0, shape_el)


def _apply_column_count(target: etree._Element, raw_value: Any) -> None:
    if str(raw_value).strip().casefold() == "custom":
        return
    try:
        count = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise WebsiteApiError(f"invalid column count {raw_value!r}") from exc
    if count < 0 or count > 6:
        raise WebsiteApiError("column count must be between 0 and 6")
    row = next((c for c in target if isinstance(c.tag, str) and "row" in _classes(c)), None)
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
    col_class = _COLUMN_COUNT_CLASSES[count]
    for col in cols:
        old_cols = [t for t in _classes(col) if _COL_LG_RE.match(t)]
        _set_classes(col, old_cols, False)
        _set_classes(col, [col_class, "o_colored_level"], True)


def apply_local_customize_options(
    catalog: etree._Element,
    selected: etree._Element,
    options: dict[str, Any],
    *,
    api: WebsiteApi | None = None,
) -> dict[str, Any]:
    applied: dict[str, Any] = {}
    for option_id, requested in options.items():
        # Recompute definitions per option so earlier structural changes (e.g. layout_column)
        # immediately expose newly applicable targets.
        definitions = customize_option_definitions(catalog, selected)
        definition = next((item for item in definitions if item["id"] == option_id), None)
        if definition is None:
            matches = [
                item
                for item in definitions
                if str(item["label"]).strip().casefold() == option_id.strip().casefold()
            ]
            definition = matches[0] if len(matches) == 1 else None
        if definition is None:
            raise WebsiteApiError(f"unknown customize option {option_id!r}")
        targets = _match_option_elements(
            catalog,
            selected,
            definition["selector"],
            definition.get("exclude"),
            definition.get("target"),
            definition.get("apply_to"),
        )
        if not targets:
            targets = [selected]
        attrs = definition["attributes"]

        if "data-column-width" in attrs:
            try:
                width = int(requested)
            except (TypeError, ValueError) as exc:
                raise WebsiteApiError(f"invalid column_width {requested!r}") from exc
            if not 1 <= width <= 12:
                raise WebsiteApiError("column_width must be between 1 and 12")
            for target in targets:
                old = [t for t in _classes(target) if _COL_LG_RE.match(t)]
                _set_classes(target, old, False)
                _set_classes(target, [f"col-lg-{width}"], True)
            applied[definition["id"]] = width
            continue

        if "data-column-offset" in attrs:
            try:
                offset = int(requested)
            except (TypeError, ValueError) as exc:
                raise WebsiteApiError(f"invalid column_offset {requested!r}") from exc
            if not 0 <= offset <= 11:
                raise WebsiteApiError("column_offset must be between 0 and 11")
            for target in targets:
                old = [t for t in _classes(target) if _OFFSET_LG_RE.match(t)]
                _set_classes(target, old, False)
                if offset > 0:
                    _set_classes(target, [f"offset-lg-{offset}"], True)
            applied[definition["id"]] = offset
            continue

        if "data-mobile-column-width" in attrs:
            raw_m = str(requested).strip().casefold()
            if raw_m in {"", "auto", "none"}:
                for target in targets:
                    old = [t for t in _classes(target) if _COL_MOBILE_RE.match(t)]
                    _set_classes(target, old, False)
                applied[definition["id"]] = "auto"
                continue
            try:
                m_width = int(requested)
            except (TypeError, ValueError) as exc:
                raise WebsiteApiError(f"invalid mobile_column_width {requested!r}") from exc
            if not 1 <= m_width <= 12:
                raise WebsiteApiError("mobile_column_width must be 'auto' or between 1 and 12")
            for target in targets:
                old = [t for t in _classes(target) if _COL_MOBILE_RE.match(t)]
                _set_classes(target, old, False)
                _set_classes(target, [f"col-{m_width}"], True)
            applied[definition["id"]] = m_width
            continue

        if definition["kind"] == "color":
            for target in targets:
                _apply_color_option(target, attrs, requested)
            applied[definition["id"]] = requested
            continue

        if definition["kind"] == "image" or "data-background" in attrs:
            for target in targets:
                _apply_background_image(target, requested)
            applied[definition["id"]] = requested
            continue

        if "data-background-position-overlay" in attrs:
            pos = str(requested or "").strip()
            if pos and not _CSS_POSITION_RE.match(pos):
                raise WebsiteApiError(f"invalid background position {requested!r}")
            for target in targets:
                _set_style(target, "background-position", pos)
            applied[definition["id"]] = requested
            continue

        if "data-toggle-bg-image" in attrs and (requested is False or str(requested).strip() == ""):
            for target in targets:
                _apply_background_image(target, "")
            applied[definition["id"]] = requested
            continue

        if definition["choices"]:
            # Allow clearing shape via "" / "none" / False even when not listed as a button
            if any("data-shape" in ch["attributes"] for ch in definition["choices"]) and (
                requested is False or str(requested).strip().casefold() in {"", "none"}
            ):
                for target in targets:
                    _apply_shape_option(target, "")
                applied[definition["id"]] = requested
                continue
            # Single-choice standalone we-button toggle (e.g., rounded-circle, shadow)
            if len(definition["choices"]) == 1 and isinstance(requested, bool):
                only_choice = definition["choices"][0]
                only_attrs = {**attrs, **only_choice["attributes"]}
                toggle_tokens = str(
                    only_attrs.get("data-select-class")
                    or only_attrs.get("data-toggle-class")
                    or ""
                ).split()
                if toggle_tokens:
                    for target in targets:
                        _set_classes(target, toggle_tokens, requested)
                    applied[definition["id"]] = requested
                    continue
            wanted = str(requested).casefold()
            choice = next(
                (
                    item
                    for item in definition["choices"]
                    if wanted in {str(item["value"]).casefold(), str(item["label"]).casefold()}
                ),
                None,
            )
            if choice is None:
                raise WebsiteApiError(
                    f"invalid value {requested!r} for option {option_id!r}; choose one of "
                    f"{[item['label'] for item in definition['choices']]}"
                )
            for target in targets:
                _apply_choice(target, definition["choices"], choice, attrs, api=api, requested=requested)
        elif definition["kind"] == "boolean":
            desired = _as_bool(requested)
            token = attrs.get("data-toggle-class") or attrs.get("data-select-class") or ""
            for target in targets:
                _set_classes(target, token.split(), desired)
        else:
            for target in targets:
                _apply_control_value(target, attrs, str(requested))
        applied[definition["id"]] = requested
    return applied


def _apply_choice(
    target: etree._Element,
    choices: list[dict[str, Any]],
    choice: dict[str, Any],
    control_attrs: dict[str, Any] | None = None,
    *,
    api: WebsiteApi | None = None,
    requested: Any = None,
) -> None:
    attrs = {**(control_attrs or {}), **choice["attributes"]}
    if "data-select-template" in attrs:
        template_key = str(attrs.get("data-select-template") or "").strip()
        if not template_key:
            raise WebsiteApiError("empty template key in select-template option")
        if api is None:
            raise WebsiteApiError("WebsiteApi is required to apply template selection")
        rendered = api.render_template(template_key)
        pieces = list(rendered) if rendered.tag in {"_fragment", "t"} else [rendered]
        for child in list(target):
            target.remove(child)
        target.text = None
        for piece in pieces:
            cleaned = copy.deepcopy(piece)
            _remove_editor_only_content(cleaned)
            target.append(cleaned)
        return
    if "data-shape" in attrs:
        _apply_shape_option(target, attrs.get("data-shape"))
        return
    if "data-select-count" in attrs:
        _apply_column_count(target, attrs.get("data-select-count"))
        return
    if "data-set-shadow" in attrs:
        shadow_cls = str(attrs.get("data-shadow-class") or "shadow")
        shadow_val = str(attrs.get("data-set-shadow") or "").strip().casefold()
        if not shadow_val or shadow_val == "none":
            _set_classes(target, shadow_cls.split(), False)
            _set_style(target, "box-shadow", "")
        else:
            _set_classes(target, shadow_cls.split(), True)
        return
    if "data-select-class" in attrs:
        all_classes = {
            token
            for item in choices
            for token in str(item["attributes"].get("data-select-class") or "").split()
        }
        _set_classes(target, list(all_classes), False)
        _set_classes(target, str(attrs.get("data-select-class") or "").split(), True)
    if "data-toggle-class" in attrs:
        desired = True if requested is None else (False if requested is False else True)
        _set_classes(target, str(attrs.get("data-toggle-class") or "").split(), desired)
    _apply_control_value(target, attrs, choice["value"])


def _apply_control_value(target: etree._Element, attrs: dict[str, Any], value: str) -> None:
    property_name = attrs.get("data-css-property")
    style_attr = attrs.get("data-select-style")
    unit = attrs.get("data-unit")
    if property_name and (style_attr is not None or unit is not None):
        formatted = value.strip()
        if formatted and unit and re.fullmatch(r"-?(?:\d+\.?\d*|\.\d+)", formatted):
            formatted = f"{formatted}{unit}"
        if formatted and property_name in {"border-width", "border-radius", "width"} and "!important" not in formatted:
            formatted = f"{formatted} !important"
        _set_style(target, property_name, formatted)
        extra_cls = str(attrs.get("data-extra-class") or "").strip()
        if extra_cls:
            is_zero = not formatted or bool(re.fullmatch(r"0(?:[a-z%]+)?(?:\s*!important)?", formatted, re.IGNORECASE))
            _set_classes(target, extra_cls.split(), not is_zero)
    if "data-select-attribute" in attrs:
        attribute = str(attrs.get("data-attribute-name") or attrs.get("data-name") or "")
        if attribute:
            target.set(attribute, value)
    if "data-select-data-attribute" in attrs:
        attribute = str(attrs.get("data-attribute-name") or attrs.get("data-name") or "")
        if attribute:
            target.set("data-" + attribute.removeprefix("data-"), value)
    if "data-select-property" in attrs:
        property_name = str(attrs.get("data-property-name") or attrs.get("data-name") or "")
        if property_name:
            target.set(property_name, value)
    for name, raw in attrs.items():
        if name.startswith("data-set-"):
            suffix = name.removeprefix("data-set-")
            if suffix:
                target.set(suffix, value or str(raw or ""))
