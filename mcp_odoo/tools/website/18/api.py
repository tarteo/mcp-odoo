"""RPC helpers for Odoo 18 website editing from combined QWeb views.

Snippet catalogues and options come from public ``ir.ui.view.get_combined_arch``
calls. Persistence still goes through Odoo's public ``ir.ui.view.save`` editor
contract rather than a raw ``arch_db`` write.
"""

from __future__ import annotations

import copy
import re
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlsplit

from lxml import etree, html
from lxml.cssselect import CSSSelector

from ....website_html import parse_inline_html, serialize_inner_html

if TYPE_CHECKING:
    from ....config import InstanceConfig


class WebsiteApiError(RuntimeError):
    """Raised when an Odoo website QWeb/API operation cannot be completed."""


_TEXT_TAGS = {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "li",
    "dt",
    "dd",
    "blockquote",
    "figcaption",
    "button",
    "a",
}
_HIDDEN_CLASSES = {"d-none", "o_snippet_invisible", "o_snippet_mobile_invisible"}
_RESPONSIVE_SHOW_RE = re.compile(
    r"^d-(?:sm|md|lg|xl|xxl)-(?:block|flex|inline|inline-block|inline-flex|grid|table|table-row|table-cell)$"
)
_RESPONSIVE_HIDE_RE = re.compile(r"^d-(?:sm|md|lg|xl|xxl)-none$")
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
_ICON_IMAGE_PRESERVED_CLASSES = frozenset(
    {
        "me-1",
        "me-2",
        "me-3",
        "ms-1",
        "ms-2",
        "ms-3",
        "mx-auto",
        "d-block",
        "rounded",
        "rounded-circle",
        "shadow",
        "shadow-sm",
    }
)
_COLUMN_COUNT_CLASSES = {
    1: "col-lg-12",
    2: "col-lg-6",
    3: "col-lg-4",
    4: "col-lg-3",
    5: "col-lg-2",
    6: "col-lg-2",
}


def _rpc_error_message(value: object) -> str:
    if not isinstance(value, dict):
        return str(value)
    data = value.get("data")
    if isinstance(data, dict):
        message = data.get("message") or data.get("name")
        if message:
            return str(message)
    return str(value.get("message") or value)


class WebsiteApi:
    """Read Odoo's editor views and public model APIs through the configured RPC key."""

    def __init__(
        self,
        instance: InstanceConfig,
        database: str | None = None,
        rpc: Callable[..., Any] | None = None,
    ):
        self.instance = instance
        self.database = database or instance.database
        if not self.database:
            raise WebsiteApiError("database is required for website API operations")
        if rpc is None:
            raise WebsiteApiError("an authenticated Odoo RPC callback is required")
        self._rpc = rpc
        self._arch_cache: dict[str, str] = {}

    def _call(
        self,
        model: str,
        method: str,
        args: list | None = None,
        kwargs: dict | None = None,
    ) -> Any:
        return self._rpc(model, method, args or [], kwargs or {}, self.database)

    def _view_id(self, key: str) -> int | None:
        records = self._call(
            "ir.ui.view",
            "search_read",
            [[("key", "=", key)]],
            {"fields": ["id"], "limit": 1},
        )
        if not records:
            return None
        return int(records[0]["id"])

    def _combined_arch(self, key: str) -> str:
        if key in self._arch_cache:
            return self._arch_cache[key]
        view_id = self._view_id(key)
        if view_id is None:
            raise WebsiteApiError(f"Odoo view {key!r} was not found")
        rendered = self._call(
            "ir.ui.view",
            "get_combined_arch",
            [[view_id]],
            {"context": {"website_id": self._website_id()}},
        )
        if not isinstance(rendered, str) or not rendered.strip():
            raise WebsiteApiError(f"Odoo returned an empty architecture for {key!r}")
        self._arch_cache[key] = rendered
        return rendered

    def _website_id(self) -> int:
        if hasattr(self, "_selected_website_id"):
            return self._selected_website_id
        records = self._call(
            "website",
            "search_read",
            [[]],
            {"fields": ["id"], "limit": 1, "order": "id"},
        )
        if not records:
            raise WebsiteApiError("the database has no website")
        self._selected_website_id = int(records[0]["id"])
        return self._selected_website_id

    def render_snippet_catalog(self, website_id: int) -> etree._Element:
        """Build Odoo editor metadata from combined public QWeb views."""
        self._selected_website_id = website_id
        snippet_view = parse_view_arch(self._combined_arch("website.snippets"))
        options_view = parse_view_arch(self._combined_arch("website.snippet_options"))

        root = etree.Element("root")
        for entry in snippet_view.xpath('.//*[@t-snippet]'):
            template_key = str(entry.get("t-snippet") or "")
            if not template_key:
                continue
            wrapper = etree.SubElement(root, "div")
            wrapper.set("data-oe-type", "snippet")
            wrapper.set("name", entry.get("string") or template_key)
            wrapper.set("data-template-key", template_key)
            wrapper.set(
                "data-oe-keywords",
                " ".join(" ".join(entry.itertext()).split()),
            )
            if entry.get("t-thumbnail"):
                wrapper.set("data-oe-thumbnail", entry.get("t-thumbnail") or "")
            if entry.get("t-image-preview"):
                wrapper.set("data-o-image-preview", entry.get("t-image-preview") or "")
            if entry.get("group"):
                wrapper.set("data-o-group", entry.get("group") or "")
            if entry.get("snippet-group"):
                wrapper.set("data-o-snippet-group", entry.get("snippet-group") or "")
            key = template_key.split(".", 1)[-1]
            body = etree.SubElement(wrapper, "section")
            body.set("data-snippet", key)
            if entry.get("t-install"):
                wrapper.set("data-module", entry.get("t-install") or "")

        options = etree.SubElement(root, "div", id="snippet_options")
        for child in options_view:
            options.append(copy.deepcopy(child))
        return root

    def list_snippets(
        self, website_id: int, search: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        catalog = self.render_snippet_catalog(website_id)
        result: list[dict[str, Any]] = []
        seen: set[tuple[str, int | None]] = set()
        for wrapper in catalog.xpath('.//*[@data-oe-type="snippet"]'):
            body = wrapper.xpath('./*[@data-snippet][1]')
            key = body[0].get("data-snippet") if body else None
            group = wrapper.get("data-o-group")
            snippet_group = wrapper.get("data-o-snippet-group")
            module_name = wrapper.get("data-module")
            if snippet_group:
                item = {
                    "name": wrapper.get("name") or snippet_group,
                    "key": None,
                    "group": snippet_group,
                    "kind": "group",
                }
                dedupe = ("group:" + snippet_group, None)
            elif module_name and not key:
                item = {
                    "name": wrapper.get("name") or module_name,
                    "key": None,
                    "group": group,
                    "kind": "module",
                    "module": module_name,
                    "installed": False,
                    "enabled": False,
                }
                dedupe = ("module:" + module_name, None)
            elif key:
                item = {
                    "name": wrapper.get("name") or key,
                    "key": key,
                    "group": group,
                    "kind": "snippet",
                    "installed": True,
                    "enabled": True,
                }
                dedupe = (key, None)
            else:
                continue
            if dedupe in seen:
                continue
            seen.add(dedupe)
            if search:
                needle = search.casefold()
                if not any(
                    needle in str(item.get(field, "")).casefold()
                    for field in ("name", "key", "group", "module")
                ):
                    continue
            result.append(item)
            if len(result) >= max(0, limit):
                break
        return result

    def snippet_source_from_catalog(
        self, catalog: etree._Element, snippet: str
    ) -> etree._Element:
        wrappers = catalog.xpath(
            './/*[@data-oe-type="snippet"]/*[@data-snippet=$snippet]/parent::*',
            snippet=snippet,
        )
        if not wrappers:
            raise WebsiteApiError(f"snippet {snippet!r} is not available in the Odoo editor")
        template_key = wrappers[0].get("data-template-key")
        if not template_key:
            raise WebsiteApiError(f"snippet {snippet!r} has no Odoo template key")
        template = parse_view_arch(self._combined_arch(template_key))
        if template.tag == "t" and len(template) == 1:
            source = copy.deepcopy(template[0])
        else:
            matches = template.xpath('.//*[@data-snippet=$snippet]', snippet=snippet)
            source = copy.deepcopy(matches[0]) if matches else copy.deepcopy(template)
        source.set("data-snippet", snippet)
        _remove_editor_only_content(source)
        return source

    def snippet_source(self, website_id: int, snippet: str) -> etree._Element:
        return self.snippet_source_from_catalog(
            self.render_snippet_catalog(website_id), snippet
        )

def parse_view_arch(arch: str) -> etree._Element:
    if not isinstance(arch, str) or not arch.strip():
        raise WebsiteApiError("the selected website view has no architecture")
    try:
        return etree.fromstring(arch.encode("utf-8"), parser=etree.XMLParser(remove_comments=False))
    except etree.XMLSyntaxError as exc:
        raise WebsiteApiError("the selected website view architecture is not valid XML") from exc


def serialize_view(value: etree._Element) -> str:
    return html.tostring(value, encoding="unicode", method="html", with_tail=False)


def page_wrap(root: etree._Element) -> etree._Element:
    matches = root.xpath('.//*[@id="wrap"]')
    if root.get("id") == "wrap":
        matches.insert(0, root)
    if not matches:
        raise WebsiteApiError("the selected page has no editable #wrap structure")
    return matches[0]


def _classes(element: etree._Element) -> set[str]:
    return set(str(element.get("class") or "").split())


def _hidden(element: etree._Element) -> bool:
    current: etree._Element | None = element
    while current is not None:
        if _classes(current) & _HIDDEN_CLASSES or current.get("hidden") is not None:
            return True
        current = current.getparent()
    return False


def _element_text(element: etree._Element) -> str:
    return "".join(element.itertext())


def _style_value(style: str | None, name: str) -> str | None:
    if not style:
        return None
    for declaration in style.split(";"):
        key, separator, value = declaration.partition(":")
        if separator and key.strip().casefold() == name:
            return value.strip() or None
    return None


def _background_image_url(element: etree._Element) -> str:
    value = _style_value(element.get("style"), "background-image") or ""
    match = re.search(
        r"url\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^)]*))\s*\)",
        value,
        re.IGNORECASE,
    )
    if not match:
        return ""
    return next((part.strip() for part in match.groups() if part is not None), "")


def _background_image_nodes(snippet: etree._Element) -> list[etree._Element]:
    return [
        node
        for node in snippet.iter()
        if isinstance(node.tag, str)
        and not _hidden(node)
        and (
            "oe_img_bg" in _classes(node)
            or _style_value(node.get("style"), "background-image") is not None
        )
    ]


def snippet_descriptions(root: etree._Element) -> list[dict[str, Any]]:
    wrap = page_wrap(root)
    occurrences: dict[str, int] = {}
    result: list[dict[str, Any]] = []
    snippets = wrap.xpath(".//*[@data-snippet]")
    for page_index, snippet in enumerate(snippets):
        key = str(snippet.get("data-snippet"))
        occurrence = occurrences.get(key, 0)
        occurrences[key] = occurrence + 1
        text_fields: list[dict[str, Any]] = []
        text_nodes = [
            node
            for node in snippet.iter()
            if isinstance(node.tag, str) and node.tag.casefold() in _TEXT_TAGS and not _hidden(node)
        ]
        for field_index, element in enumerate(text_nodes):
            value = serialize_inner_html(element)
            if not value.strip():
                continue
            text_fields.append(
                {
                    "id": f"text_{len(text_fields)}",
                    "dom_index": field_index,
                    "tag": element.tag.casefold(),
                    "value": value,
                }
            )

        links = []
        for dom_index, link in enumerate(snippet.xpath(".//a[@href]")):
            if _hidden(link):
                continue
            links.append(
                {
                    "id": f"link_{len(links)}",
                    "dom_index": dom_index,
                    "label": _element_text(link).strip() or link.get("aria-label") or "",
                    "value": link.get("href") or "",
                    "item_id": None,
                }
            )

        images = []
        for dom_index, image in enumerate(snippet.xpath(".//img")):
            if _hidden(image):
                continue
            images.append(
                {
                    "id": f"image_{len(images)}",
                    "dom_index": dom_index,
                    "value": image.get("src") or "",
                    "alt": image.get("alt") or "",
                    "item_id": None,
                }
            )

        background_images = []
        for dom_index, element in enumerate(_background_image_nodes(snippet)):
            background_images.append(
                {
                    "id": f"background_image_{dom_index}",
                    "dom_index": dom_index,
                    "value": _background_image_url(element),
                }
            )

        named: dict[tuple[int, str], list[etree._Element]] = {}
        for element in snippet.xpath(".//*[@data-name]"):
            parent = element.getparent()
            if parent is None:
                continue
            key_pair = (id(parent), str(element.get("data-name")))
            named.setdefault(key_pair, []).append(element)
        repeatable: list[dict[str, Any]] = []
        all_named = snippet.xpath(".//*[@data-name]")
        for siblings in named.values():
            if len(siblings) < 2:
                continue
            for element in siblings:
                repeatable.append(
                    {
                        "id": f"item_{len(repeatable)}",
                        "name": element.get("data-name"),
                        "dom_index": all_named.index(element),
                    }
                )

        repeatable.sort(key=lambda item: item["dom_index"])
        for index, item in enumerate(repeatable):
            item["id"] = f"item_{index}"

        result.append(
            {
                "key": key,
                "name": snippet.get("data-name") or key,
                "occurrence": occurrence,
                "page_index": page_index,
                "region": "page",
                "top_level": snippet.getparent() is wrap,
                "text_fields": text_fields,
                "links": links,
                "images": images,
                "background_images": background_images,
                "repeatable_items": repeatable,
            }
        )
    return result


def find_snippet(root: etree._Element, snippet: str, occurrence: int) -> etree._Element:
    if occurrence < 0:
        raise WebsiteApiError("snippet occurrence must not be negative")
    wrap = page_wrap(root)
    matches = wrap.xpath('.//*[@data-snippet=$snippet]', snippet=snippet)
    if occurrence >= len(matches):
        raise WebsiteApiError(
            f"snippet {snippet!r} occurrence {occurrence} was not found on the page"
        )
    return matches[occurrence]


def _selector_matches(root: etree._Element, target: etree._Element, selector: str) -> bool:
    if not selector:
        return True
    try:
        return target in CSSSelector(selector)(target.getroottree())
    except Exception:
        # Odoo supports jQuery/Sizzle-only selectors in several legacy options.
        # Those are not safe to guess; leave them unmatched rather than selecting
        # the wrong element.
        return False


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
        target = None
        if selected is not None:
            candidates = [selected, *selected.iterdescendants()]
            target = next(
                (candidate for candidate in candidates if _selector_matches(catalog, candidate, selector)),
                None,
            )
            if target is None:
                continue
        controls = [
            control
            for control in container.iterdescendants()
            if str(control.tag).casefold() in _OPTION_TAGS
            and (
                control.getparent() is None
                or str(control.getparent().tag).casefold() not in {"we-select", "we-button-group"}
            )
        ]
        for control in controls:
            label = (
                control.get("string")
                or control.get("title")
                or control.get("aria-label")
                or control.get("data-name")
                or control.get("data-variable")
                or " ".join(" ".join(control.itertext()).split())
            )
            label = " ".join(str(label).split()).strip() or container.get("data-js") or "option"
            base = control.get("data-name") or control.get("data-variable")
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
                        "label": " ".join(choice_label) or choice.get("title") or "",
                        "attributes": dict(choice.attrib),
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
                    "section": container.get("data-js") or container.get("id") or "Customize",
                    "kind": kind,
                    "value": current_value,
                    "choices": choices,
                    "attributes": dict(control.attrib),
                    "selector": selector,
                    "target_tag": target.tag if target is not None else None,
                    "target_class": target.get("class") if target is not None else None,
                }
            )
    return definitions


def _choice_value(element: etree._Element) -> str:
    for name in (
        "data-select-class",
        "data-toggle-class",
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
    css_property = control.get("data-css-property")
    if css_property:
        return _style_value(target.get("style"), css_property)
    return None


def _option_kind(control: etree._Element, choices: list[dict[str, Any]]) -> str:
    tag = str(control.tag).casefold()
    if tag == "we-colorpicker":
        return "color"
    if tag in {"we-input", "we-range", "we-urlpicker", "we-gpspicker", "we-datetimepicker", "we-datepicker"}:
        return "input"
    if tag == "we-checkbox" or "data-toggle-class" in control.attrib:
        return "boolean"
    if tag in {"we-select", "we-button-group"} or choices:
        return "select"
    return "action"


def apply_local_customize_options(
    catalog: etree._Element,
    selected: etree._Element,
    options: dict[str, Any],
) -> dict[str, Any]:
    definitions = customize_option_definitions(catalog, selected)
    applied: dict[str, Any] = {}
    for option_id, requested in options.items():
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
        target = next(
            (
                candidate
                for candidate in [selected, *selected.iterdescendants()]
                if _selector_matches(catalog, candidate, definition["selector"])
            ),
            selected,
        )
        attrs = definition["attributes"]
        choice = None
        if definition["choices"]:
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
            _apply_choice(target, definition["choices"], choice, attrs)
        elif definition["kind"] == "boolean":
            desired = _as_bool(requested)
            token = attrs.get("data-toggle-class") or ""
            _set_classes(target, token.split(), desired)
        else:
            _apply_control_value(target, attrs, str(requested))
        applied[definition["id"]] = requested
    return applied


def _apply_choice(
    target: etree._Element,
    choices: list[dict[str, Any]],
    choice: dict[str, Any],
    control_attrs: dict[str, Any] | None = None,
) -> None:
    attrs = {**(control_attrs or {}), **choice["attributes"]}
    if "data-select-class" in attrs:
        all_classes = {
            token
            for item in choices
            for token in str(item["attributes"].get("data-select-class") or "").split()
        }
        _set_classes(target, list(all_classes), False)
        _set_classes(target, str(attrs.get("data-select-class") or "").split(), True)
    if "data-toggle-class" in attrs:
        _set_classes(target, str(attrs.get("data-toggle-class") or "").split(), True)
    _apply_control_value(target, attrs, choice["value"])


def _apply_control_value(target: etree._Element, attrs: dict[str, Any], value: str) -> None:
    property_name = attrs.get("data-css-property")
    style_attr = attrs.get("data-select-style")
    if property_name and (style_attr is not None or attrs.get("data-unit") is not None):
        _set_style(target, property_name, value)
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


def _set_classes(target: etree._Element, tokens: list[str], enabled: bool) -> None:
    classes = set(str(target.get("class") or "").split())
    if enabled:
        classes.update(token for token in tokens if token)
    else:
        classes.difference_update(tokens)
    if classes:
        target.set("class", " ".join(sorted(classes)))
    else:
        target.attrib.pop("class", None)


def set_device_visibility(element: etree._Element, visibility: str) -> str:
    """Set Odoo's editor device visibility classes on a snippet or region."""
    if visibility not in {"all", "desktop", "mobile"}:
        raise WebsiteApiError("device_visibility must be 'all', 'desktop', or 'mobile'")
    classes = _classes(element)
    mobile_marker = "o_snippet_mobile_invisible" in classes
    desktop_marker = "o_snippet_desktop_invisible" in classes
    if mobile_marker:
        classes.difference_update({"d-none", "d-lg-block"})
    if desktop_marker:
        classes.discard("d-lg-none")
    classes.difference_update(
        {
            "o_snippet_mobile_invisible",
            "o_snippet_desktop_invisible",
            "o_snippet_override_invisible",
        }
    )
    if visibility == "desktop":
        classes.update({"d-none", "d-lg-block", "o_snippet_mobile_invisible"})
    elif visibility == "mobile":
        classes.update({"d-lg-none", "o_snippet_desktop_invisible"})
    if classes:
        element.set("class", " ".join(sorted(classes)))
    else:
        element.attrib.pop("class", None)
    return visibility


def _set_style(target: etree._Element, property_name: str, value: str) -> None:
    styles: dict[str, str] = {}
    for declaration in str(target.get("style") or "").split(";"):
        key, separator, raw = declaration.partition(":")
        if separator and key.strip():
            styles[key.strip()] = raw.strip()
    if value:
        styles[str(property_name).strip()] = value
    else:
        styles.pop(str(property_name).strip(), None)
    if styles:
        target.set("style", "; ".join(f"{key}: {raw}" for key, raw in styles.items()))
    else:
        target.attrib.pop("style", None)


def set_snippet_spacing(element: etree._Element, spacing: dict[str, int]) -> dict[str, int]:
    """Set bounded vertical padding on a selected snippet using semantic edges."""
    if not spacing:
        raise WebsiteApiError("spacing must not be empty")
    invalid_edges = set(spacing) - {"top", "bottom"}
    if invalid_edges:
        raise WebsiteApiError(f"unknown spacing edge(s): {sorted(invalid_edges)}")
    for edge, value in spacing.items():
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 256:
            raise WebsiteApiError("spacing values must be integer pixels between 0 and 256")
        _set_style(element, f"padding-{edge}", f"{value}px !important")
    return dict(spacing)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() in {"1", "true", "yes", "on"}


def _remove_editor_only_content(element: etree._Element) -> None:
    classes = _classes(element)
    classes.discard("oe_snippet_body")
    classes.discard("o_editable")
    classes.discard("o_is_inline_editable")
    classes.discard("o_default_snippet_text")
    if classes:
        element.set("class", " ".join(sorted(classes)))
    else:
        element.attrib.pop("class", None)
    for attribute in tuple(element.attrib):
        if attribute.startswith("data-oe-") or attribute in {"contenteditable"}:
            element.attrib.pop(attribute, None)
    for child in element:
        if isinstance(child.tag, str):
            _remove_editor_only_content(child)


def insert_snippet_element(
    root: etree._Element,
    source: etree._Element,
    placement: str,
    target_snippet: str | None,
    target_occurrence: int,
    position: int | None,
    catalog: etree._Element | None = None,
) -> tuple[etree._Element, int]:
    wrap = page_wrap(root)
    snippet = str(source.get("data-snippet") or "")
    if placement == "append":
        children = [child for child in wrap if isinstance(child.tag, str)]
        index = len(children) if position is None else position
        if position is not None and (position < 0 or position > len(children)):
            raise WebsiteApiError(f"position must be between 0 and {len(children)}")
        wrap.insert(index, source)
    else:
        if not target_snippet:
            raise WebsiteApiError("target_snippet is required for this placement")
        target = find_snippet(root, target_snippet, target_occurrence)
        parent = target.getparent()
        if parent is None:
            raise WebsiteApiError("the selected target snippet has no parent")
        if placement == "before":
            parent.insert(parent.index(target), source)
        elif placement == "after":
            parent.insert(parent.index(target) + 1, source)
        elif placement == "inside":
            allowed = "nav" == str(target.tag).casefold() or "oe_structure" in _classes(target)
            if catalog is not None:
                allowed = any(
                    _selector_matches(catalog, source, str(option.get("data-selector") or ""))
                    and _selector_matches(catalog, target, str(option.get("data-drop-in") or ""))
                    for option in catalog.xpath('.//*[@id="snippet_options"]//*[@data-drop-in]')
                )
            if not allowed and target.get("data-oe-type") != "html":
                raise WebsiteApiError(
                    f"Odoo does not expose a legal inside insertion zone for {target_snippet!r}"
                )
            target.append(source)
        else:
            raise WebsiteApiError(f"unknown placement {placement!r}")
    matches = wrap.xpath('.//*[@data-snippet=$snippet]', snippet=snippet)
    return source, matches.index(source)


def _replace_contents(element: etree._Element, fragment: etree._Element) -> None:
    for child in list(element):
        element.remove(child)
    element.text = fragment.text
    for child in list(fragment):
        fragment.remove(child)
        element.append(child)


def _safe_web_url(value: Any) -> str:
    url = str(value).strip()
    if not url or re.search(r"[\x00-\x1f\x7f]", url):
        raise WebsiteApiError("URLs must be non-empty and must not contain control characters")
    try:
        scheme = urlsplit(url).scheme.casefold()
    except ValueError as exc:
        raise WebsiteApiError("URL is malformed") from exc
    if scheme in {"javascript", "data", "file", "vbscript"}:
        raise WebsiteApiError("URLs must not use executable or local-resource schemes")
    return url


def _safe_inline_html_url(value: str) -> str:
    url = _safe_web_url(value)
    scheme = urlsplit(url).scheme.casefold()
    if scheme and scheme not in {"http", "https", "mailto", "tel"}:
        raise WebsiteApiError("Inline HTML links must use HTTP(S), mailto, tel, or a relative URL")
    return url


def edit_snippet_elements(
    snippet: etree._Element,
    texts: dict[str, str] | None,
    links: dict[str, str] | None,
    images: dict[str, str] | None,
    duplicate_items: list[str] | None,
    remove_items: list[str] | None,
    background_images: dict[str, str] | None = None,
) -> dict[str, Any]:
    description = snippet_descriptions_from_element(snippet)
    text_nodes = [
        node
        for node in snippet.iter()
        if isinstance(node.tag, str) and node.tag.casefold() in _TEXT_TAGS and not _hidden(node)
    ]
    text_elements = {
        entry["id"]: text_nodes[entry["dom_index"]]
        for entry in description["text_fields"]
        if entry["dom_index"] < len(text_nodes)
    }
    unknown_text = set(texts or {}) - set(text_elements)
    if unknown_text:
        raise WebsiteApiError(f"unknown text field(s): {sorted(unknown_text)}")
    for field_id, value in (texts or {}).items():
        fragment = parse_inline_html(value, _safe_inline_html_url)
        _replace_contents(text_elements[field_id], fragment)

    link_nodes = snippet.xpath(".//a[@href]")
    current_links = {
        entry["id"]: link_nodes[entry["dom_index"]]
        for entry in description["links"]
        if entry["dom_index"] < len(link_nodes)
    }
    unknown_links = set(links or {}) - set(current_links)
    if unknown_links:
        raise WebsiteApiError(f"unknown link field(s): {sorted(unknown_links)}")
    for field_id, value in (links or {}).items():
        current_links[field_id].set("href", _safe_web_url(value))

    image_nodes = snippet.xpath(".//img")
    current_images = {
        entry["id"]: image_nodes[entry["dom_index"]]
        for entry in description["images"]
        if entry["dom_index"] < len(image_nodes)
    }
    unknown_images = set(images or {}) - set(current_images)
    if unknown_images:
        raise WebsiteApiError(f"unknown image field(s): {sorted(unknown_images)}")
    for field_id, value in (images or {}).items():
        url = str(value).strip()
        if not url or re.match(r"(?i)^(javascript|data|file):", url):
            raise WebsiteApiError("image URLs must be non-empty HTTP(S) or relative Odoo URLs")
        current_images[field_id].set("src", url)

    background_nodes = _background_image_nodes(snippet)
    current_background_images = {
        entry["id"]: background_nodes[entry["dom_index"]]
        for entry in description["background_images"]
        if entry["dom_index"] < len(background_nodes)
    }
    unknown_backgrounds = set(background_images or {}) - set(current_background_images)
    if unknown_backgrounds:
        raise WebsiteApiError(
            f"unknown background image field(s): {sorted(unknown_backgrounds)}"
        )
    for field_id, value in (background_images or {}).items():
        url = str(value).strip()
        if not url or re.search(r"[\x00-\x1f\x7f]", url):
            raise WebsiteApiError(
                "background image URLs must be non-empty HTTP(S) or relative URLs"
            )
        try:
            parsed = urlsplit(url)
        except ValueError as exc:
            raise WebsiteApiError("background image URL is malformed") from exc
        if parsed.scheme.casefold() in {"http", "https"}:
            if not parsed.netloc or parsed.username or parsed.password:
                raise WebsiteApiError("background image URL must be a valid HTTP(S) URL")
        elif parsed.scheme or url.startswith("//"):
            raise WebsiteApiError(
                "background image URLs must use HTTP(S) or a relative URL"
            )
        css_url = url.replace("\\", "\\\\").replace('"', '\\"')
        _set_style(
            current_background_images[field_id],
            "background-image",
            f'url("{css_url}")',
        )

    named_elements = snippet.xpath(".//*[@data-name]")
    item_map = {
        item["id"]: named_elements[item["dom_index"]]
        for item in description["repeatable_items"]
        if item["dom_index"] < len(named_elements)
    }
    unknown_items = (set(duplicate_items or []) | set(remove_items or [])) - set(item_map)
    if unknown_items:
        raise WebsiteApiError(f"unknown repeatable item(s): {sorted(unknown_items)}")
    for item_id in reversed(remove_items or []):
        element = item_map[item_id]
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)
    for item_id in sorted(
        duplicate_items or [], key=lambda value: item_map[value].getparent().index(item_map[value]), reverse=True
    ):
        element = item_map[item_id]
        parent = element.getparent()
        if parent is not None:
            parent.insert(parent.index(element) + 1, copy.deepcopy(element))

    return {
        "texts": sorted((texts or {}).keys()),
        "options": {},
        "background_images": sorted((background_images or {}).keys()),
    }


def snippet_descriptions_from_element(snippet: etree._Element) -> dict[str, Any]:
    wrapper = etree.Element("root")
    wrap = etree.SubElement(wrapper, "div", id="wrap")
    copy_snippet = copy.deepcopy(snippet)
    if copy_snippet.get("data-snippet") is None:
        copy_snippet.set("data-snippet", "__region__")
    wrap.append(copy_snippet)
    descriptions = snippet_descriptions(wrapper)
    if not descriptions:
        raise WebsiteApiError("the selected snippet could not be inspected")
    return descriptions[0]
