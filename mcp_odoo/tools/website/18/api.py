"""RPC helpers for Odoo 18 website editing from combined QWeb views.

Snippet catalogues and options come from public ``ir.ui.view.get_combined_arch``
calls. Persistence still goes through Odoo's public ``ir.ui.view.save`` editor
contract rather than a raw ``arch_db`` write.
"""

from __future__ import annotations

import ast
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


_CATALOG_CACHE: dict[tuple[str, str, int, int], etree._Element] = {}


def clear_catalog_cache() -> None:
    _CATALOG_CACHE.clear()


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
        self._render_cache: dict[tuple[str, tuple[tuple[str, Any], ...]], str] = {}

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

    def render_template(
        self,
        key: str,
        values: dict[str, Any] | None = None,
        *,
        fallback_combined: bool = True,
    ) -> etree._Element:
        """Render a QWeb template via Odoo's public render_public_asset API."""
        render_values: dict[str, Any] = {
            "cta_btn_href": "/contactus",
            "cta_btn_text": False,
        }
        if values:
            render_values.update(values)
        cache_key = (
            key,
            tuple(sorted((k, repr(v)) for k, v in render_values.items())),
        )
        if cache_key in self._render_cache:
            return _parse_rendered_fragment(self._render_cache[cache_key])
        try:
            rendered = self._call(
                "ir.ui.view",
                "render_public_asset",
                [key],
                {
                    "values": render_values,
                    "context": {"website_id": self._website_id()},
                },
            )
            if isinstance(rendered, str) and rendered.strip():
                self._render_cache[cache_key] = rendered
                return _parse_rendered_fragment(rendered)
        except Exception:
            if not fallback_combined:
                raise
        arch = parse_view_arch(self._combined_arch(key))
        self._expand_option_t_calls(arch, render_values)
        return arch

    def _expand_option_t_calls(
        self,
        node: etree._Element,
        scope: dict[str, Any] | None = None,
        depth: int = 0,
    ) -> None:
        """Expand QWeb <t t-call>, <t t-if>, <t t-set>, t-att-* in snippet_options."""
        if depth > 6:
            return
        local_scope = dict(scope or {})
        children = list(node)
        for child in children:
            if not isinstance(child.tag, str):
                continue
            if "t-if" in child.attrib:
                cond_val = _eval_qweb_expr(child.get("t-if") or "", local_scope)
                if not cond_val:
                    node.remove(child)
                    continue
                child.attrib.pop("t-if", None)
            if child.tag == "t" and child.get("t-set"):
                _apply_qweb_t_set(child, local_scope)
                node.remove(child)
                continue
            for attr_name in list(child.attrib):
                if attr_name.startswith("t-att-"):
                    target_attr = attr_name.removeprefix("t-att-")
                    val = _eval_qweb_expr(child.get(attr_name) or "", local_scope)
                    if val is not None and val is not False:
                        child.set(target_attr, str(val))
                    child.attrib.pop(attr_name, None)
                elif attr_name.startswith("t-attf-"):
                    target_attr = attr_name.removeprefix("t-attf-")
                    raw = str(child.get(attr_name) or "")
                    rendered_attr = _eval_qweb_fstr(raw, local_scope)
                    child.set(target_attr, rendered_attr)
                    child.attrib.pop(attr_name, None)
            if child.get("t-out") is not None:
                val = _eval_qweb_expr(child.get("t-out") or "", local_scope)
                if val is not None and val is not False:
                    child.text = str(val)
                child.attrib.pop("t-out", None)
            if child.get("t-esc") is not None:
                val = _eval_qweb_expr(child.get("t-esc") or "", local_scope)
                if val is not None and val is not False:
                    child.text = str(val)
                child.attrib.pop("t-esc", None)
            if child.tag == "t" and child.get("t-call"):
                callee = str(child.get("t-call") or "").strip()
                call_scope = dict(local_scope)
                for sub in child:
                    if isinstance(sub.tag, str) and sub.tag == "t" and sub.get("t-set"):
                        _apply_qweb_t_set(sub, call_scope)
                try:
                    callee_arch = parse_view_arch(self._combined_arch(callee))
                except Exception:
                    continue
                self._expand_option_t_calls(callee_arch, call_scope, depth + 1)
                index = node.index(child)
                node.remove(child)
                inserted = list(callee_arch) if callee_arch.tag in {"t", "_fragment"} else [callee_arch]
                for offset, piece in enumerate(inserted):
                    node.insert(index + offset, piece)
                continue
            self._expand_option_t_calls(child, local_scope, depth + 1)
            if child.tag == "t" and not child.attrib:
                index = node.index(child)
                if child.text:
                    if index > 0:
                        node[index - 1].tail = (node[index - 1].tail or "") + child.text
                    else:
                        node.text = (node.text or "") + child.text
                pieces = list(child)
                tail = child.tail
                node.remove(child)
                for offset, piece in enumerate(pieces):
                    node.insert(index + offset, piece)
                if tail:
                    if pieces:
                        pieces[-1].tail = (pieces[-1].tail or "") + tail
                    elif index > 0:
                        node[index - 1].tail = (node[index - 1].tail or "") + tail
                    else:
                        node.text = (node.text or "") + tail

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
        cache_key = (self.instance.url, self.database, website_id, id(self._rpc))
        cached = _CATALOG_CACHE.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
        snippet_view = parse_view_arch(self._combined_arch("website.snippets"))
        options_view = parse_view_arch(self._combined_arch("website.snippet_options"))
        self._expand_option_t_calls(options_view)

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
        _CATALOG_CACHE[cache_key] = copy.deepcopy(root)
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
        template = self.render_template(template_key)
        if template.tag in {"t", "_fragment"} and len(template) == 1:
            source = copy.deepcopy(template[0])
        else:
            matches = template.xpath('.//*[@data-snippet=$snippet]', snippet=snippet)
            if matches:
                source = copy.deepcopy(matches[0])
            elif template.tag in {"t", "_fragment"}:
                first_el = next((c for c in template if isinstance(c.tag, str)), None)
                source = copy.deepcopy(first_el) if first_el is not None else copy.deepcopy(template)
            else:
                source = copy.deepcopy(template)
        source.set("data-snippet", snippet)
        _remove_editor_only_content(source)
        # Honor Odoo's ImageSnippet onBuilt metadata: replace image placeholders with <img>
        for opt in catalog.xpath('.//*[@id="snippet_options"]//*[@data-js="ImageSnippet"][@data-selector]'):
            if _selector_matches(catalog, source, str(opt.get("data-selector") or "")):
                img = etree.Element("img")
                preserved = [t for t in sorted(_classes(source)) if t == snippet]
                img.set("class", " ".join([*preserved, "img", "img-fluid"]))
                img.set("alt", "")
                img.set("src", "")
                img.set("data-snippet", snippet)
                source = img
                break
        return source

    def snippet_source(self, website_id: int, snippet: str) -> etree._Element:
        return self.snippet_source_from_catalog(
            self.render_snippet_catalog(website_id), snippet
        )


def _eval_qweb_ast(node: ast.AST, scope: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return scope.get(node.id)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _eval_qweb_ast(node.operand, scope)
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result: Any = True
            for val in node.values:
                result = _eval_qweb_ast(val, scope)
                if not result:
                    return result
            return result
        if isinstance(node.op, ast.Or):
            result = False
            for val in node.values:
                result = _eval_qweb_ast(val, scope)
                if result:
                    return result
            return result
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _eval_qweb_ast(node.left, scope)
        right = _eval_qweb_ast(node.right, scope)
        if isinstance(left, str) and isinstance(right, str):
            return left + right
        if left is None and isinstance(right, str):
            return right
        if right is None and isinstance(left, str):
            return left
        return None
    if isinstance(node, ast.IfExp):
        cond = _eval_qweb_ast(node.test, scope)
        return _eval_qweb_ast(node.body if cond else node.orelse, scope)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        left = _eval_qweb_ast(node.left, scope)
        right = _eval_qweb_ast(node.comparators[0], scope)
        op = node.ops[0]
        if isinstance(op, ast.Eq):
            return left == right
        if isinstance(op, ast.NotEq):
            return left != right
        if isinstance(op, ast.In) and isinstance(right, (str, list, tuple, set)):
            return left in right
        if isinstance(op, ast.NotIn) and isinstance(right, (str, list, tuple, set)):
            return left not in right
    return None


def _eval_qweb_expr(expr: str, scope: dict[str, Any]) -> Any:
    raw = str(expr or "").strip()
    if not raw:
        return None
    try:
        parsed = ast.parse(raw, mode="eval")
    except SyntaxError:
        return None
    return _eval_qweb_ast(parsed.body, scope)


def _eval_qweb_fstr(template: str, scope: dict[str, Any]) -> str:
    rendered = re.sub(
        r"#\{([^}]+)\}",
        lambda m: str(_eval_qweb_expr(m.group(1), scope) or ""),
        template,
    )
    rendered = re.sub(
        r"\{\{([^}]+)\}\}",
        lambda m: str(_eval_qweb_expr(m.group(1), scope) or ""),
        rendered,
    )
    return rendered


def _apply_qweb_t_set(element: etree._Element, scope: dict[str, Any]) -> None:
    name = str(element.get("t-set") or "").strip()
    if not name:
        return
    if "t-valuef" in element.attrib:
        scope[name] = _eval_qweb_fstr(str(element.get("t-valuef") or ""), scope)
        return
    if "t-value" in element.attrib:
        raw_expr = str(element.get("t-value") or "")
        val = _eval_qweb_expr(raw_expr, scope)
        if val is None and "datetime" in raw_expr:
            import time

            val = str(int(time.time() * 1000) % 1000000)
        scope[name] = val
        return
    text = "".join(element.itertext()).strip()
    if text:
        scope[name] = text


def _parse_rendered_fragment(rendered: str) -> etree._Element:
    text = rendered.strip()
    if not text:
        raise WebsiteApiError("Odoo returned an empty rendered template")
    try:
        return etree.fromstring(
            f"<_fragment>{text}</_fragment>".encode("utf-8"),
            parser=etree.XMLParser(remove_comments=False),
        )
    except etree.XMLSyntaxError:
        wrapper = html.fragment_fromstring(text, create_parent="_fragment")
        return wrapper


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
        cls = _classes(current)
        if current.get("hidden") is not None or "o_snippet_invisible" in cls:
            return True
        if "d-none" in cls and not any(_RESPONSIVE_SHOW_RE.match(token) for token in cls):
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


_COL_CLASS_RE = re.compile(r"^col(?:-(?:sm|md|lg|xl|xxl))?(?:-\d+)?$")
_COL_LG_RE = re.compile(r"^col-lg-\d+$")
_OFFSET_LG_RE = re.compile(r"^offset-lg-\d+$")
_CSS_COLOR_RE = re.compile(
    r"^(?:#[0-9a-fA-F]{3,8}|(?:rgb|rgba|hsl|hsla)\([^)]+\)|transparent)$",
    re.IGNORECASE,
)
_CSS_GRADIENT_RE = re.compile(r"^(?:linear|radial|conic)-gradient\(.+\)$", re.IGNORECASE)
_CSS_POSITION_RE = re.compile(r"^[0-9.%a-zA-Z\s-]+$")
_TEXT_ALIGN_CLASSES = {
    "left": "text-start",
    "center": "text-center",
    "right": "text-end",
    "justify": "text-justify",
}
_TEXT_STYLE_CLASSES = {
    "default": [],
    "display-1": ["display-1-fs"],
    "display-2": ["display-2-fs"],
    "display-3": ["display-3-fs"],
    "display-4": ["display-4-fs"],
    "h1": ["h1-fs"],
    "h2": ["h2-fs"],
    "h3": ["h3-fs"],
    "h4": ["h4-fs"],
    "h5": ["h5-fs"],
    "h6": ["h6-fs"],
    "lead": ["lead"],
    "small": ["small"],
}
_ALL_TEXT_STYLE_CLASSES = [
    "display-1", "display-2", "display-3", "display-4",
    "display-1-fs", "display-2-fs", "display-3-fs", "display-4-fs",
    "h1-fs", "h2-fs", "h3-fs", "h4-fs", "h5-fs", "h6-fs",
    "lead", "small",
]


def _column_elements(snippet: etree._Element) -> list[etree._Element]:
    cols: list[etree._Element] = []
    seen: set[int] = set()
    for row in snippet.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " row ")]'):
        for child in row:
            if (
                isinstance(child.tag, str)
                and id(child) not in seen
                and any(_COL_CLASS_RE.match(token) for token in _classes(child))
            ):
                seen.add(id(child))
                cols.append(child)
    return cols


def _repeatable_elements(snippet: etree._Element) -> list[tuple[etree._Element, str]]:
    """Discover repeatable siblings generically via data-name or multi-column .row children."""
    ordered_nodes = list(snippet.iter())
    order_map = {id(node): idx for idx, node in enumerate(ordered_nodes)}
    found: dict[int, tuple[etree._Element, str]] = {}

    named: dict[tuple[int, str], list[etree._Element]] = {}
    for element in snippet.xpath(".//*[@data-name]"):
        parent = element.getparent()
        if parent is None:
            continue
        key_pair = (id(parent), str(element.get("data-name")))
        named.setdefault(key_pair, []).append(element)
    for siblings in named.values():
        if len(siblings) < 2:
            continue
        for element in siblings:
            found[id(element)] = (element, str(element.get("data-name")))

    for row in snippet.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " row ")]'):
        cols = [
            child
            for child in row
            if isinstance(child.tag, str)
            and any(_COL_CLASS_RE.match(token) for token in _classes(child))
        ]
        if len(cols) < 2:
            continue
        for element in cols:
            if id(element) not in found:
                found[id(element)] = (element, str(element.get("data-name") or "Column"))

    items = list(found.values())
    items.sort(key=lambda pair: order_map.get(id(pair[0]), 0))
    return items


def find_repeatable_item(snippet: etree._Element, item_id: str) -> etree._Element:
    if item_id.startswith("col_"):
        cols = _column_elements(snippet)
        col_map = {f"col_{idx}": el for idx, el in enumerate(cols)}
        if item_id in col_map:
            return col_map[item_id]
        raise WebsiteApiError(f"unknown column item {item_id!r}")
    items = _repeatable_elements(snippet)
    mapping = {f"item_{idx}": el for idx, (el, _) in enumerate(items)}
    if item_id not in mapping:
        raise WebsiteApiError(f"unknown repeatable item {item_id!r}")
    return mapping[item_id]


def _is_text_node(node: etree._Element) -> bool:
    if not isinstance(node.tag, str) or _hidden(node):
        return False
    tag = node.tag.casefold()
    if tag in _TEXT_TAGS:
        return True
    if tag == "span":
        parent = node.getparent()
        parent_tag = parent.tag.casefold() if parent is not None and isinstance(parent.tag, str) else ""
        if parent_tag in _TEXT_TAGS:
            return False
        cls = _classes(node)
        if "fa" in cls or "oi" in cls or "visually-hidden" in cls or any(
            t.startswith(("fa-", "oi-", "carousel-")) for t in cls
        ):
            return False
        return bool(serialize_inner_html(node).strip())
    return False


def snippet_descriptions(root: etree._Element, *, region: str = "page") -> list[dict[str, Any]]:
    wrap = page_wrap(root)
    occurrences: dict[str, int] = {}
    result: list[dict[str, Any]] = []
    snippets = wrap.xpath(".//*[@data-snippet]")
    for page_index, snippet in enumerate(snippets):
        key = str(snippet.get("data-snippet"))
        occurrence = occurrences.get(key, 0)
        occurrences[key] = occurrence + 1
        text_fields: list[dict[str, Any]] = []
        text_nodes = [node for node in snippet.iter() if _is_text_node(node)]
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
        for dom_index, link in enumerate(snippet.xpath("descendant-or-self::a[@href]")):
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
        for dom_index, image in enumerate(snippet.xpath("descendant-or-self::img")):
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

        repeatable_pairs = _repeatable_elements(snippet)
        repeatable: list[dict[str, Any]] = [
            {
                "id": f"item_{index}",
                "name": name,
                "dom_index": index,
            }
            for index, (_, name) in enumerate(repeatable_pairs)
        ]
        columns: list[dict[str, Any]] = [
            {
                "id": f"col_{index}",
                "classes": col.get("class") or "",
            }
            for index, col in enumerate(_column_elements(snippet))
        ]

        result.append(
            {
                "key": key,
                "name": snippet.get("data-name") or key,
                "occurrence": occurrence,
                "page_index": page_index,
                "region": region,
                "top_level": snippet.getparent() is wrap,
                "text_fields": text_fields,
                "links": links,
                "images": images,
                "background_images": background_images,
                "repeatable_items": repeatable,
                "columns": columns,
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


def _split_selector_branches(selector: str) -> list[str]:
    """Split a comma-separated CSS selector list, respecting parentheses."""
    branches: list[str] = []
    current: list[str] = []
    depth = 0
    for ch in selector:
        if ch == "(":
            depth += 1
            current.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            current.append(ch)
        elif ch == "," and depth == 0:
            part = "".join(current).strip()
            if part:
                branches.append(part)
            current = []
        else:
            current.append(ch)
    part = "".join(current).strip()
    if part:
        branches.append(part)
    return branches


def _selector_branch_matches(target: etree._Element, branch: str) -> bool:
    tree = target.getroottree()
    try:
        return target in CSSSelector(branch)(tree)
    except Exception:
        # Handle simple CSS4 :has(> .cls) / :has(> tag) used in Odoo 18 snippet_options
        has_match = re.fullmatch(r"([a-zA-Z0-9_.*#-]*):has\(\s*>\s*([a-zA-Z0-9_.*#-]+)\s*\)", branch)
        if has_match:
            base_sel, child_sel = has_match.group(1) or "*", has_match.group(2)
            try:
                if target not in CSSSelector(base_sel)(tree):
                    return False
                child_matches = set(CSSSelector(child_sel)(tree))
                return any(c in child_matches for c in target if isinstance(c.tag, str))
            except Exception:
                return False
        return False


def _selector_matches(root: etree._Element, target: etree._Element, selector: str) -> bool:
    if not selector:
        return True
    for branch in _split_selector_branches(selector):
        if _selector_branch_matches(target, branch):
            return True
    return False


def _resolve_relative_target(element: etree._Element, relative_selector: str | None) -> etree._Element | None:
    """Resolve Odoo's data-target / data-apply-to relative selector against an element."""
    if not relative_selector or not relative_selector.strip():
        return element
    tree = element.getroottree()
    for branch in _split_selector_branches(relative_selector):
        direct_child = branch.startswith(">")
        sub = branch[1:].strip() if direct_child else branch
        candidates = (
            [c for c in element if isinstance(c.tag, str)]
            if direct_child
            else [c for c in element.iterdescendants() if isinstance(c.tag, str)]
        )
        for candidate in candidates:
            if _selector_branch_matches(candidate, sub):
                return candidate
        # Fallback for nested descendant CSS selectors without leading '>'
        if not direct_child:
            try:
                matched = set(CSSSelector(sub)(tree))
                for candidate in candidates:
                    if candidate in matched:
                        return candidate
            except Exception:
                pass
    return None


def _match_option_element(
    catalog: etree._Element,
    selected: etree._Element,
    selector: str,
    exclude: str | None,
    target_sel: str | None,
    apply_to: str | None = None,
) -> etree._Element | None:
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
        return None
    resolved = _resolve_relative_target(matched, target_sel)
    if resolved is None:
        return None
    if apply_to:
        applied_target = _resolve_relative_target(resolved, apply_to)
        if applied_target is None:
            return None
        return applied_target
    return resolved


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
                for ch in choices_list:
                    ch["active"] = ch["value"] == (current or ("0" if opt_name == "column_offset" else None))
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


def _validate_bg_image_url(value: Any) -> str:
    url = str(value).strip()
    if not url or re.search(r"[\x00-\x1f\x7f]", url):
        raise WebsiteApiError("background image URLs must be non-empty HTTP(S) or relative URLs")
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise WebsiteApiError("background image URL is malformed") from exc
    if parsed.scheme.casefold() in {"http", "https"}:
        if not parsed.netloc or parsed.username or parsed.password:
            raise WebsiteApiError("background image URL must be a valid HTTP(S) URL")
    elif parsed.scheme or url.startswith("//"):
        raise WebsiteApiError("background image URLs must use HTTP(S) or a relative URL")
    return url


def _apply_background_image(target: etree._Element, raw_value: Any) -> None:
    if raw_value is None or raw_value is False or str(raw_value).strip() == "":
        _set_classes(target, ["oe_img_bg", "o_bg_img_center", "o_bg_img_origin_border_box"], False)
        _set_style(target, "background-image", "")
        flt = next((c for c in target if isinstance(c.tag, str) and "o_we_bg_filter" in _classes(c)), None)
        if flt is not None:
            target.remove(flt)
        return
    url = _validate_bg_image_url(raw_value)
    css_url = url.replace("\\", "\\\\").replace('"', '\\"')
    _set_classes(target, ["oe_img_bg", "o_bg_img_center"], True)
    _set_style(target, "background-image", f'url("{css_url}")')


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
        target = _match_option_element(
            catalog,
            selected,
            definition["selector"],
            definition.get("exclude"),
            definition.get("target"),
            definition.get("apply_to"),
        )
        if target is None:
            target = selected
        attrs = definition["attributes"]

        if "data-column-width" in attrs:
            try:
                width = int(requested)
            except (TypeError, ValueError) as exc:
                raise WebsiteApiError(f"invalid column_width {requested!r}") from exc
            if not 1 <= width <= 12:
                raise WebsiteApiError("column_width must be between 1 and 12")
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
            old = [t for t in _classes(target) if _OFFSET_LG_RE.match(t)]
            _set_classes(target, old, False)
            if offset > 0:
                _set_classes(target, [f"offset-lg-{offset}"], True)
            applied[definition["id"]] = offset
            continue

        if definition["kind"] == "color":
            _apply_color_option(target, attrs, requested)
            applied[definition["id"]] = requested
            continue

        if definition["kind"] == "image" or "data-background" in attrs:
            _apply_background_image(target, requested)
            applied[definition["id"]] = requested
            continue

        if "data-background-position-overlay" in attrs:
            pos = str(requested or "").strip()
            if pos and not _CSS_POSITION_RE.match(pos):
                raise WebsiteApiError(f"invalid background position {requested!r}")
            _set_style(target, "background-position", pos)
            applied[definition["id"]] = requested
            continue

        if "data-toggle-bg-image" in attrs and (requested is False or str(requested).strip() == ""):
            _apply_background_image(target, "")
            applied[definition["id"]] = requested
            continue

        if definition["choices"]:
            # Allow clearing shape via "" / "none" / False even when not listed as a button
            if any("data-shape" in ch["attributes"] for ch in definition["choices"]) and (
                requested is False or str(requested).strip().casefold() in {"", "none"}
            ):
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
            _apply_choice(target, definition["choices"], choice, attrs, api=api, requested=requested)
        elif definition["kind"] == "boolean":
            desired = _as_bool(requested)
            token = attrs.get("data-toggle-class") or attrs.get("data-select-class") or ""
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
        if formatted and property_name in {"border-width", "border-radius"} and "!important" not in formatted:
            formatted = f"{formatted} !important"
        _set_style(target, property_name, formatted)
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


def _is_legal_inside_target(
    source: etree._Element,
    target: etree._Element,
    catalog: etree._Element | None,
) -> bool:
    if target.get("data-oe-type") == "html":
        return True
    if catalog is None:
        return "nav" == str(target.tag).casefold() or "oe_structure" in _classes(target)
    if any(
        _selector_matches(catalog, source, str(option.get("data-selector") or ""))
        and _selector_matches(catalog, target, str(option.get("data-drop-in") or ""))
        for option in catalog.xpath('.//*[@id="snippet_options"]//*[@data-drop-in]')
    ):
        return True
    # Odoo content snippets (s_image, s_button, s_card, s_website_form, etc.) declare
    # data-drop-near="p, h1, h2, h3, ..." allowing insertion inside containers with such children.
    children = [c for c in target if isinstance(c.tag, str)]
    for option in catalog.xpath('.//*[@id="snippet_options"]//*[@data-drop-near]'):
        if not _selector_matches(catalog, source, str(option.get("data-selector") or "")):
            continue
        drop_near = str(option.get("data-drop-near") or "")
        if any(_selector_matches(catalog, child, drop_near) for child in children):
            return True
    return False


def insert_snippet_element(
    root: etree._Element,
    source: etree._Element,
    placement: str,
    target_snippet: str | None,
    target_occurrence: int,
    position: int | None,
    catalog: etree._Element | None = None,
    target_item: str | None = None,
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
        if target_item:
            target = find_repeatable_item(target, target_item)
        parent = target.getparent()
        if parent is None:
            raise WebsiteApiError("the selected target snippet has no parent")
        if placement == "before":
            parent.insert(parent.index(target), source)
        elif placement == "after":
            parent.insert(parent.index(target) + 1, source)
        elif placement == "inside":
            if not _is_legal_inside_target(source, target, catalog):
                raise WebsiteApiError(
                    f"Odoo does not expose a legal inside insertion zone for {target_snippet!r}"
                )
            if position is not None:
                el_children = [c for c in target if isinstance(c.tag, str)]
                if position < 0 or position > len(el_children):
                    raise WebsiteApiError(f"position must be between 0 and {len(el_children)}")
                if position == len(el_children):
                    target.append(source)
                else:
                    target.insert(target.index(el_children[position]), source)
            else:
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
    text_nodes = [node for node in snippet.iter() if _is_text_node(node)]
    text_elements = {
        entry["id"]: text_nodes[entry["dom_index"]]
        for entry in description["text_fields"]
        if entry["dom_index"] < len(text_nodes)
    }
    link_nodes = snippet.xpath("descendant-or-self::a[@href]")
    current_links = {
        entry["id"]: link_nodes[entry["dom_index"]]
        for entry in description["links"]
        if entry["dom_index"] < len(link_nodes)
    }
    image_nodes = snippet.xpath("descendant-or-self::img")
    current_images = {
        entry["id"]: image_nodes[entry["dom_index"]]
        for entry in description["images"]
        if entry["dom_index"] < len(image_nodes)
    }
    background_nodes = _background_image_nodes(snippet)
    current_background_images = {
        entry["id"]: background_nodes[entry["dom_index"]]
        for entry in description["background_images"]
        if entry["dom_index"] < len(background_nodes)
    }
    repeatable_pairs = _repeatable_elements(snippet)
    item_map = {f"item_{idx}": el for idx, (el, _) in enumerate(repeatable_pairs)}

    unknown_text = set(texts or {}) - set(text_elements)
    if unknown_text:
        raise WebsiteApiError(f"unknown text field(s): {sorted(unknown_text)}")
    unknown_links = set(links or {}) - set(current_links)
    if unknown_links:
        raise WebsiteApiError(f"unknown link field(s): {sorted(unknown_links)}")
    unknown_images = set(images or {}) - set(current_images)
    if unknown_images:
        raise WebsiteApiError(f"unknown image field(s): {sorted(unknown_images)}")
    if (
        background_images
        and not current_background_images
        and "background_image_0" in background_images
        and (
            str(snippet.tag).casefold() == "section"
            or any(_COL_CLASS_RE.match(t) for t in _classes(snippet))
            or "carousel-item" in _classes(snippet)
        )
    ):
        current_background_images["background_image_0"] = snippet
    unknown_backgrounds = set(background_images or {}) - set(current_background_images)
    if unknown_backgrounds:
        raise WebsiteApiError(
            f"unknown background image field(s): {sorted(unknown_backgrounds)}"
        )
    unknown_items = (set(duplicate_items or []) | set(remove_items or [])) - set(item_map)
    if unknown_items:
        raise WebsiteApiError(f"unknown repeatable item(s): {sorted(unknown_items)}")

    for field_id, value in (texts or {}).items():
        fragment = parse_inline_html(value, _safe_inline_html_url)
        _replace_contents(text_elements[field_id], fragment)

    for field_id, value in (links or {}).items():
        current_links[field_id].set("href", _safe_web_url(value))

    for field_id, value in (images or {}).items():
        url = str(value).strip()
        if not url or re.match(r"(?i)^(javascript|data|file):", url):
            raise WebsiteApiError("image URLs must be non-empty HTTP(S) or relative Odoo URLs")
        current_images[field_id].set("src", url)

    for field_id, value in (background_images or {}).items():
        if value == "":
            _apply_background_image(current_background_images[field_id], "")
            continue
        url = _validate_bg_image_url(value)
        css_url = url.replace("\\", "\\\\").replace('"', '\\"')
        target_bg = current_background_images[field_id]
        if "oe_img_bg" not in _classes(target_bg) and _style_value(target_bg.get("style"), "background-image") is None:
            _set_classes(target_bg, ["oe_img_bg", "o_bg_img_center"], True)
        _set_style(
            target_bg,
            "background-image",
            f'url("{css_url}")',
        )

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


def set_text_alignment(
    snippet: etree._Element,
    text_align: dict[str, str],
) -> dict[str, str]:
    """Set Bootstrap text alignment classes on semantic text fields of a snippet."""
    if not text_align:
        raise WebsiteApiError("text_align must not be empty")
    description = snippet_descriptions_from_element(snippet)
    text_nodes = [node for node in snippet.iter() if _is_text_node(node)]
    text_elements = {
        entry["id"]: text_nodes[entry["dom_index"]]
        for entry in description["text_fields"]
        if entry["dom_index"] < len(text_nodes)
    }
    unknown = set(text_align) - set(text_elements)
    if unknown:
        raise WebsiteApiError(f"unknown text field(s) for text_align: {sorted(unknown)}")
    all_align = list(_TEXT_ALIGN_CLASSES.values()) + ["text-left", "text-right"]
    applied: dict[str, str] = {}
    for field_id, align in text_align.items():
        if align not in _TEXT_ALIGN_CLASSES:
            raise WebsiteApiError(
                f"invalid alignment {align!r}; choose one of {sorted(_TEXT_ALIGN_CLASSES)}"
            )
        el = text_elements[field_id]
        _set_classes(el, all_align, False)
        _set_classes(el, [_TEXT_ALIGN_CLASSES[align]], True)
        _set_style(el, "text-align", "")
        applied[field_id] = align
    return applied


def set_text_styles(
    snippet: etree._Element,
    text_styles: dict[str, str],
) -> dict[str, str]:
    """Set Odoo/Bootstrap typography utility classes on semantic text fields."""
    if not text_styles:
        raise WebsiteApiError("text_styles must not be empty")
    description = snippet_descriptions_from_element(snippet)
    text_nodes = [node for node in snippet.iter() if _is_text_node(node)]
    text_elements = {
        entry["id"]: text_nodes[entry["dom_index"]]
        for entry in description["text_fields"]
        if entry["dom_index"] < len(text_nodes)
    }
    unknown = set(text_styles) - set(text_elements)
    if unknown:
        raise WebsiteApiError(f"unknown text field(s) for text_styles: {sorted(unknown)}")
    applied: dict[str, str] = {}
    for field_id, style_name in text_styles.items():
        if style_name not in _TEXT_STYLE_CLASSES:
            raise WebsiteApiError(
                f"invalid text style {style_name!r}; choose one of {sorted(_TEXT_STYLE_CLASSES)}"
            )
        el = text_elements[field_id]
        _set_classes(el, _ALL_TEXT_STYLE_CLASSES, False)
        _set_classes(el, _TEXT_STYLE_CLASSES[style_name], True)
        applied[field_id] = style_name
    return applied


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
