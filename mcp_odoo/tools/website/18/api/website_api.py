"""QWeb catalog loading and snippet source extraction via Odoo 18's render_public_asset."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any, Callable

from lxml import etree, html

from .dom import (
    WebsiteApiError,
    _classes,
    _remove_editor_only_content,
    _selector_matches,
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
    """Read Odoo's editor views and public model APIs through the configured Odoo client."""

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
        self._render_cache: dict[tuple[str, tuple[tuple[str, Any], ...]], str] = {}

    def _call(
        self,
        model: str,
        method: str,
        args: list | None = None,
        kwargs: dict | None = None,
    ) -> Any:
        return self._rpc(model, method, args or [], kwargs or {}, self.database)

    def render_template(
        self,
        key: str,
        values: dict[str, Any] | None = None,
        *,
        rendering_bundle: bool = False,
    ) -> etree._Element:
        """Render a QWeb template via Odoo's public ir.ui.view.render_public_asset API."""
        render_values: dict[str, Any] = dict(values or {})
        cache_key = (
            key,
            tuple(sorted((k, repr(v)) for k, v in render_values.items())),
        )
        if cache_key in self._render_cache:
            return _parse_rendered_fragment(self._render_cache[cache_key])
        ctx: dict[str, Any] = {"website_id": self._website_id()}
        if rendering_bundle:
            ctx["rendering_bundle"] = True
        rendered = self._call(
            "ir.ui.view",
            "render_public_asset",
            [key, render_values],
            {"context": ctx},
        )
        if not isinstance(rendered, str) or not rendered.strip():
            raise WebsiteApiError(f"Odoo returned an empty rendered template for {key!r}")
        self._render_cache[cache_key] = rendered
        return _parse_rendered_fragment(rendered)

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
        """Render Odoo's snippets and #snippet_options via render_public_asset('website.snippets')."""
        self._selected_website_id = website_id
        cache_key = (self.instance.url, self.database, website_id, id(self._rpc))
        cached = _CATALOG_CACHE.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
        root = self.render_template("website.snippets", rendering_bundle=True)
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
            module_name = (
                wrapper.get("data-module")
                or wrapper.get("data-module-display-name")
                or wrapper.get("data-module-id")
            )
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
        wrapper = wrappers[0]
        bodies = wrapper.xpath('./*[@data-snippet=$snippet]', snippet=snippet)
        template_key = wrapper.get("data-template-key")
        if bodies and (len(bodies[0]) > 0 or (bodies[0].text or "").strip() or not template_key):
            source = copy.deepcopy(bodies[0])
        elif template_key:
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
        else:
            raise WebsiteApiError(f"snippet {snippet!r} has no rendered body in the Odoo catalog")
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
        return html.fragment_fromstring(text, create_parent="_fragment")
