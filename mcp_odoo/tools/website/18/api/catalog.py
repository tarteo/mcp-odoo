"""QWeb catalog loading, snippet source rendering, and mini-evaluator for Odoo 18."""

from __future__ import annotations

import ast
import copy
import re
from typing import TYPE_CHECKING, Any, Callable

from lxml import etree, html

from .dom import (
    WebsiteApiError,
    _classes,
    _remove_editor_only_content,
    _selector_matches,
    parse_view_arch,
)

if TYPE_CHECKING:
    from mcp_odoo.config import InstanceConfig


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
            if "t-foreach" in child.attrib and child.get("t-as"):
                seq = _eval_qweb_expr(child.get("t-foreach") or "", local_scope)
                var_name = str(child.get("t-as") or "").strip()
                if isinstance(seq, (list, tuple, range)) and var_name:
                    index = node.index(child)
                    node.remove(child)
                    offset = 0
                    for item_val in seq:
                        clone = copy.deepcopy(child)
                        clone.attrib.pop("t-foreach", None)
                        clone.attrib.pop("t-as", None)
                        iter_scope = dict(local_scope)
                        iter_scope[var_name] = item_val
                        wrapper = etree.Element("_iter")
                        wrapper.append(clone)
                        self._expand_option_t_calls(wrapper, iter_scope, depth + 1)
                        for piece in list(wrapper):
                            wrapper.remove(piece)
                            node.insert(index + offset, piece)
                            offset += 1
                    continue
            if "t-foreach" in child.attrib and child.get("t-as"):
                seq = _eval_qweb_expr(child.get("t-foreach") or "", local_scope)
                var_name = str(child.get("t-as") or "").strip()
                if isinstance(seq, (list, tuple, range)) and var_name:
                    index = node.index(child)
                    node.remove(child)
                    offset = 0
                    for item_val in seq:
                        clone = copy.deepcopy(child)
                        clone.attrib.pop("t-foreach", None)
                        clone.attrib.pop("t-as", None)
                        iter_scope = dict(local_scope)
                        iter_scope[var_name] = item_val
                        wrapper = etree.Element("_iter")
                        wrapper.append(clone)
                        self._expand_option_t_calls(wrapper, iter_scope, depth + 1)
                        for piece in list(wrapper):
                            wrapper.remove(piece)
                            node.insert(index + offset, piece)
                            offset += 1
                    continue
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
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range":
        args = [_eval_qweb_ast(arg, scope) for arg in node.args]
        if args and all(isinstance(a, int) for a in args) and len(args) <= 3:
            return list(range(*args))
        return None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range":
        args = [_eval_qweb_ast(arg, scope) for arg in node.args]
        if args and all(isinstance(a, int) for a in args) and len(args) <= 3:
            return list(range(*args))
        return None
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
