"""QWeb catalog loading and snippet source extraction via Odoo 18's render_public_asset."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from lxml import etree, html

from .dom import (
    WebsiteError,
    _classes,
    _remove_editor_only_content,
    _selector_matches,
)

_CATALOG_CACHE: dict[tuple[str, str, int, int], etree._Element] = {}


def clear_catalog_cache() -> None:
    _CATALOG_CACHE.clear()


def render_template(
    rpc: Callable[..., Any],
    database: str,
    website_id: int,
    key: str,
    values: dict[str, Any] | None = None,
    *,
    rendering_bundle: bool = False,
) -> etree._Element:
    """Render a QWeb template via Odoo's public ir.ui.view.render_public_asset API."""
    if not database:
        raise WebsiteError("database is required for website API operations")
    if rpc is None:
        raise WebsiteError("an authenticated Odoo RPC callback is required")
    render_values: dict[str, Any] = dict(values or {})
    ctx: dict[str, Any] = {"website_id": website_id}
    if rendering_bundle:
        ctx["rendering_bundle"] = True
    rendered = rpc(
        "ir.ui.view",
        "render_public_asset",
        [key, render_values],
        {"context": ctx},
        database,
    )
    if not isinstance(rendered, str) or not rendered.strip():
        raise WebsiteError(f"Odoo returned an empty rendered template for {key!r}")
    return _parse_rendered_fragment(rendered)


def render_snippet_catalog(
    rpc: Callable[..., Any],
    instance_url: str,
    database: str,
    website_id: int,
) -> etree._Element:
    """Render Odoo's snippets and #snippet_options via render_public_asset('website.snippets')."""
    if not database:
        raise WebsiteError("database is required for website API operations")
    if rpc is None:
        raise WebsiteError("an authenticated Odoo RPC callback is required")
    cache_key = (instance_url, database, website_id, id(rpc))
    cached = _CATALOG_CACHE.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached)
    root = render_template(
        rpc,
        database,
        website_id,
        "website.snippets",
        rendering_bundle=True,
    )
    _CATALOG_CACHE[cache_key] = copy.deepcopy(root)
    return root


def list_snippets_from_catalog(
    catalog: etree._Element,
    search: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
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


def list_snippets(
    rpc: Callable[..., Any],
    instance_url: str,
    database: str,
    website_id: int,
    search: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    catalog = render_snippet_catalog(rpc, instance_url, database, website_id)
    return list_snippets_from_catalog(catalog, search=search, limit=limit)


def snippet_source_from_catalog(
    catalog: etree._Element,
    snippet: str,
    *,
    render_template_fn: Callable[[str], etree._Element] | None = None,
) -> etree._Element:
    wrappers = catalog.xpath(
        './/*[@data-oe-type="snippet"]/*[@data-snippet=$snippet]/parent::*',
        snippet=snippet,
    )
    if not wrappers:
        raise WebsiteError(f"snippet {snippet!r} is not available in the Odoo editor")
    wrapper = wrappers[0]
    bodies = wrapper.xpath('./*[@data-snippet=$snippet]', snippet=snippet)
    template_key = wrapper.get("data-template-key")
    if bodies and (len(bodies[0]) > 0 or (bodies[0].text or "").strip() or not template_key):
        source = copy.deepcopy(bodies[0])
    elif template_key:
        if render_template_fn is None:
            raise WebsiteError("render_template_fn is required to render snippet templates")
        template = render_template_fn(template_key)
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
        raise WebsiteError(f"snippet {snippet!r} has no rendered body in the Odoo catalog")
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


def snippet_source(
    rpc: Callable[..., Any],
    instance_url: str,
    database: str,
    website_id: int,
    snippet: str,
) -> etree._Element:
    catalog = render_snippet_catalog(rpc, instance_url, database, website_id)
    return snippet_source_from_catalog(
        catalog,
        snippet,
        render_template_fn=lambda key: render_template(rpc, database, website_id, key),
    )


def _parse_rendered_fragment(rendered: str) -> etree._Element:
    text = rendered.strip()
    if not text:
        raise WebsiteError("Odoo returned an empty rendered template")
    try:
        return etree.fromstring(
            f"<_fragment>{text}</_fragment>".encode("utf-8"),
            parser=etree.XMLParser(remove_comments=False),
        )
    except etree.XMLSyntaxError:
        return html.fragment_fromstring(text, create_parent="_fragment")
