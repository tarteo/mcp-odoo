"""Odoo 18 website snippet catalog, inspection, insertion, editing, and removal tools."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.tools.common import Database
from mcp_odoo.website_html import parse_inline_html, serialize_inner_html

from ..api import (
    _replace_contents,
    _safe_inline_html_url,
    _safe_web_url,
    apply_local_customize_options,
    edit_snippet_elements,
    find_repeatable_item,
    find_snippet,
    insert_snippet_element,
    serialize_view,
    set_device_visibility,
    set_snippet_spacing,
    set_text_alignment,
    set_text_styles,
    snippet_descriptions,
    snippet_descriptions_from_element,
)
from . import context, customize
from .context import PageId, PageUrl, SnippetOccurrence, WebsiteId

TextStyleName = Literal[
    "default",
    "display-1",
    "display-2",
    "display-3",
    "display-4",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "lead",
    "small",
]


@tool_name("list_snippets")
@odoo_versions("18.0")
def list_snippets(
    search: Annotated[str | None, Field(description="Filter by snippet title, technical key, or group.")] = None,
    limit: Annotated[int, Field(description="Maximum snippets to return.")] = 500,
    website_id: WebsiteId = None,
    page_id: PageId = None,
    page_url: PageUrl = None,
    database: Database = None,
) -> dict:
    """List the blocks currently exposed by the Odoo 18 website editor, including grouped blocks and installable categories."""
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    snippets = context._website_api(database).list_snippets(website, search=search, limit=limit)
    return {
        "website_id": website,
        "page_url": url,
        "page_id": page and page["id"],
        "snippets": snippets,
    }


@tool_name("list_page_snippets")
@odoo_versions("18.0")
def list_page_snippets(
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    region: Annotated[
        Literal["page", "header", "footer", "mega_menu"],
        Field(description="Region to inspect: regular page blocks (default), header CTA, footer blocks/copyright, or a mega menu."),
    ] = "page",
    menu_id: Annotated[
        int | None,
        Field(description="website.menu record ID when region is 'mega_menu'."),
    ] = None,
    database: Database = None,
) -> dict:
    """List page or structural region blocks with semantic IDs and raw inline HTML text values."""
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    if region == "header":
        _, _, cta_section = context._header_cta_view(website, database)
        desc = snippet_descriptions_from_element(cta_section)
        desc["key"] = "o_header"
        desc["region"] = "header"
        desc["occurrence"] = 0
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "header",
            "snippets": [desc],
        }
    if region == "footer":
        _, _, footer_el = context._active_footer_view(website, database)
        blocks: list[dict[str, Any]] = []
        for idx, block in enumerate(context._footer_snippets(footer_el)):
            desc = snippet_descriptions_from_element(block)
            desc["snippet_key"] = block.get("data-snippet")
            desc["key"] = "o_footer"
            desc["occurrence"] = idx
            desc["page_index"] = idx
            desc["region"] = "footer"
            blocks.append(desc)
        try:
            _, _, cp_span = context._copyright_view(website, database)
            blocks.append(
                {
                    "key": "o_footer_copyright",
                    "name": "Copyright",
                    "occurrence": 0,
                    "page_index": len(blocks),
                    "region": "footer",
                    "top_level": True,
                    "text_fields": [
                        {
                            "id": "text_0",
                            "dom_index": 0,
                            "tag": "span",
                            "value": serialize_inner_html(cp_span),
                        }
                    ],
                    "links": [
                        {
                            "id": f"link_{i}",
                            "dom_index": i,
                            "label": "".join(a.itertext()).strip(),
                            "value": a.get("href") or "",
                            "item_id": None,
                        }
                        for i, a in enumerate(cp_span.xpath(".//a[@href]"))
                    ],
                    "images": [],
                    "background_images": [],
                    "repeatable_items": [],
                }
            )
        except ValueError:
            pass
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "footer",
            "snippets": blocks,
        }
    if region == "mega_menu":
        if menu_id is None or menu_id < 1:
            raise ValueError("menu_id is required when region is 'mega_menu'")
        record = context._read_one("website.menu", menu_id, ["id", "name", "mega_menu_content", "mega_menu_classes"], database)
        selected = context._mega_menu_root(
            record.get("mega_menu_content") or "",
            record.get("mega_menu_classes") or "",
        )
        desc = snippet_descriptions_from_element(selected)
        desc["key"] = f"o_mega_menu_{menu_id}"
        desc["name"] = record.get("name") or f"o_mega_menu_{menu_id}"
        desc["region"] = "mega_menu"
        desc["occurrence"] = 0
        desc["mega_menu_classes"] = record.get("mega_menu_classes") or ""
        return {
            "website_id": website,
            "page_id": page and page["id"],
            "page_url": url,
            "region": "mega_menu",
            "snippets": [desc],
        }
    if page is None:
        raise ValueError("page_id or page_url is required")
    _, root = context._page_view_arch(page, database)
    return {
        "website_id": website,
        "page_id": page["id"],
        "page_url": url,
        "snippets": snippet_descriptions(root),
    }


def _validate_placement(
    placement: str,
    target_snippet: str | None,
    position: int | None,
) -> None:
    if placement == "append":
        if target_snippet is not None:
            raise ValueError("target_snippet is used with before, after, or inside, not append")
        return
    if target_snippet is None:
        if position is not None:
            raise ValueError("position can be used without target_snippet")
        raise ValueError("target_snippet is required for before, after, or inside placement")
    if position is not None and placement != "inside":
        raise ValueError("provide either target_snippet or position, not both")


@tool_name("insert_snippet")
@odoo_versions("18.0")
def insert_snippet(
    snippet: Annotated[str, Field(description="Snippet technical key from list_snippets, for example s_instagram_page.")],
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    placement: Annotated[
        Literal["append", "before", "after", "inside"],
        Field(description="Placement relative to the page or target snippet."),
    ] = "append",
    target_snippet: Annotated[
        str | None,
        Field(
            description=(
                "Existing snippet key or synthetic region key used as a semantic insertion "
                "anchor; use o_footer with placement='inside' to add blocks to the footer."
            ),
        ),
    ] = None,
    target_occurrence: SnippetOccurrence = 0,
    target_item: Annotated[
        str | None,
        Field(description="Optional repeatable item or column ID (e.g. item_0 or col_0) inside target_snippet when placement='inside'."),
    ] = None,
    position: Annotated[int | None, Field(description="Zero-based insertion position (top-level or inside target container); omitted appends.")] = None,
    options: Annotated[
        dict[str, Any] | None,
        Field(description="Option IDs and UI values from list_customize_options."),
    ] = None,
    texts: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Text field IDs from list_page_snippets. Values accept safe inline HTML: "
                "b/strong, i/em, u, s/del, code, br, and a with href/title. "
                "Span/i/a elements retain only allowlisted Odoo utility classes. "
                "Unsafe link schemes are rejected; unsupported tags and attributes are stripped."
            ),
        ),
    ] = None,
    links: Annotated[
        dict[str, str] | None,
        Field(description="Link field IDs and new URLs from list_page_snippets."),
    ] = None,
    images: Annotated[
        dict[str, str] | None,
        Field(description="Image field IDs and HTTP(S) or relative Odoo image URLs."),
    ] = None,
    background_images: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Background image field IDs from list_page_snippets. Values accept HTTP(S) "
                "or relative URLs and replace the image while preserving other inline styles."
            ),
        ),
    ] = None,
    duplicate_items: Annotated[
        list[str] | None,
        Field(description="Repeatable item IDs to duplicate in the saved snippet structure."),
    ] = None,
    remove_items: Annotated[
        list[str] | None,
        Field(description="Repeatable item IDs to remove from the saved snippet structure."),
    ] = None,
    device_visibility: Annotated[
        Literal["all", "desktop", "mobile"] | None,
        Field(
            description=(
                "Show the selected snippet on all devices, desktop only, or mobile only, "
                "using Odoo's device-visibility classes."
            ),
        ),
    ] = None,
    spacing: Annotated[
        dict[Literal["top", "bottom"], int] | None,
        Field(
            description=(
                "Optional top and/or bottom padding in pixels for the selected snippet; "
                "each value must be between 0 and 256."
            ),
        ),
    ] = None,
    text_align: Annotated[
        dict[str, Literal["left", "center", "right", "justify"]] | None,
        Field(description="Optional text field IDs and Bootstrap text alignment (left, center, right, justify)."),
    ] = None,
    text_styles: Annotated[
        dict[str, TextStyleName] | None,
        Field(description="Optional text field IDs and Odoo/Bootstrap typography styles (default, display-1..4, h1..6, lead, small)."),
    ] = None,
    database: Database = None,
) -> dict:
    """Insert an Odoo-rendered snippet at a semantic location and save it through protected APIs."""
    _validate_placement(placement, target_snippet, position)
    if target_occurrence < 0:
        raise ValueError("target_occurrence must not be negative")
    if position is not None and position < 0:
        raise ValueError("position must not be negative")
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    is_footer_insert = target_snippet == "o_footer" and placement == "inside"
    if page is None and not is_footer_insert:
        raise ValueError("page_id or page_url is required")
    with context._editor_lock(website, url, database):
        api = context._website_api(database)
        catalog = api.render_snippet_catalog(website)
        source = api.snippet_source_from_catalog(catalog, snippet)
        if is_footer_insert:
            footer_view_id, _, footer_el = context._active_footer_view(website, database)
            container = footer_el
            if target_item is not None:
                blocks = context._footer_snippets(footer_el)
                if target_occurrence >= len(blocks):
                    raise ValueError(f"footer snippet occurrence {target_occurrence} was not found")
                container = find_repeatable_item(blocks[target_occurrence], target_item)
            if position is not None:
                el_children = [c for c in container if isinstance(c.tag, str)]
                if position > len(el_children):
                    raise ValueError(f"position must be between 0 and {len(el_children)}")
                if position == len(el_children):
                    container.append(source)
                else:
                    container.insert(container.index(el_children[position]), source)
            else:
                container.append(source)
            inserted = source
            occurrence = len(context._footer_snippets(footer_el)) - 1
        else:
            view_id, root = context._page_view_arch(page, database)
            inserted, occurrence = insert_snippet_element(
                root,
                source,
                placement,
                target_snippet,
                target_occurrence,
                position,
                catalog,
                target_item=target_item,
            )
        if options:
            applied_options = apply_local_customize_options(catalog, inserted, options, api=api)
        else:
            applied_options = {}
        applied_align = set_text_alignment(inserted, text_align) if text_align is not None else None
        applied_styles = set_text_styles(inserted, text_styles) if text_styles is not None else None
        result = edit_snippet_elements(
            inserted,
            texts,
            links,
            images,
            duplicate_items,
            remove_items,
            background_images,
        )
        if applied_options:
            result["options"] = applied_options
        if device_visibility is not None:
            result["device_visibility"] = set_device_visibility(inserted, device_visibility)
        if spacing is not None:
            result["spacing"] = set_snippet_spacing(inserted, spacing)
        if applied_align is not None:
            result["text_align"] = applied_align
        if applied_styles is not None:
            result["text_styles"] = applied_styles
        if is_footer_insert:
            context._save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
            result.update({"snippet": "o_footer", "inserted_snippet": snippet, "occurrence": occurrence, "saved": True})
        else:
            context._save_page_view(view_id, root, website, database)
            result.update({"snippet": snippet, "occurrence": occurrence, "saved": True})
    return {"website_id": website, "page_id": page and page["id"], "page_url": url, **result}


@tool_name("edit_snippet")
@odoo_versions("18.0")
def edit_snippet(
    snippet: Annotated[
        str,
        Field(
            description=(
                "Technical key from list_page_snippets. Use o_header for the site header/CTA, "
                "o_footer for footer blocks, o_footer_copyright for the copyright text, or "
                "o_mega_menu_<id> for a mega-menu region."
            ),
        ),
    ],
    occurrence: SnippetOccurrence,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    item: Annotated[
        str | None,
        Field(description="Optional repeatable item ID (e.g. item_0) within the selected snippet to target for edits and customize options."),
    ] = None,
    options: Annotated[dict[str, Any] | None, Field(description="UI option IDs and values from list_customize_options.")] = None,
    texts: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Text field IDs from list_page_snippets. Values accept safe inline HTML: "
                "b/strong, i/em, u, s/del, code, br, and a with href/title. "
                "Span/i/a elements retain only allowlisted Odoo utility classes. "
                "Unsafe link schemes are rejected; unsupported tags and attributes are stripped."
            )
        ),
    ] = None,
    links: Annotated[dict[str, str] | None, Field(description="Semantic link field IDs and replacement URLs.")] = None,
    images: Annotated[dict[str, str] | None, Field(description="Semantic image field IDs and image URLs.")] = None,
    background_images: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Background image field IDs from list_page_snippets. Values accept HTTP(S) "
                "or relative URLs and replace the image while preserving other inline styles."
            ),
        ),
    ] = None,
    duplicate_items: Annotated[list[str] | None, Field(description="Repeatable item IDs to duplicate in the saved snippet structure.")] = None,
    remove_items: Annotated[list[str] | None, Field(description="Repeatable item IDs to remove from the saved snippet structure.")] = None,
    device_visibility: Annotated[
        Literal["all", "desktop", "mobile"] | None,
        Field(
            description=(
                "Show the selected snippet on all devices, desktop only, or mobile only, "
                "using Odoo's device-visibility classes."
            ),
        ),
    ] = None,
    spacing: Annotated[
        dict[Literal["top", "bottom"], int] | None,
        Field(
            description=(
                "Optional top and/or bottom padding in pixels for the selected snippet; "
                "each value must be between 0 and 256."
            ),
        ),
    ] = None,
    text_align: Annotated[
        dict[str, Literal["left", "center", "right", "justify"]] | None,
        Field(description="Optional text field IDs and Bootstrap text alignment (left, center, right, justify)."),
    ] = None,
    text_styles: Annotated[
        dict[str, TextStyleName] | None,
        Field(description="Optional text field IDs and Odoo/Bootstrap typography styles (default, display-1..4, h1..6, lead, small)."),
    ] = None,
    database: Database = None,
) -> dict:
    """Edit a page, header, footer, or mega-menu region through Odoo's protected APIs."""
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    structural = snippet in {"o_header", "o_footer", "o_footer_copyright"} or snippet.startswith("o_mega_menu_")
    if page is None and not structural:
        raise ValueError("page_id or page_url is required")
    with context._editor_lock(website, url, database):
        api = context._website_api(database)
        catalog = api.render_snippet_catalog(website)
        if snippet == "o_header":
            if any((images, background_images, duplicate_items, remove_items, device_visibility, spacing, text_align, text_styles)):
                raise ValueError("header content editing supports texts, links, and options only")
            applied_opts = (
                customize._apply_global_customize_options(api, catalog, options or {}, website, database)
                if options
                else {}
            )
            edited_texts: list[str] = []
            if texts or links:
                cta_view_id, _, cta_section = context._header_cta_view(website, database)
                cta_res = edit_snippet_elements(cta_section, texts, links, None, None, None, None)
                edited_texts = cta_res["texts"]
                context._save_view_section(cta_view_id, cta_section, "//section", website, database)
            result = {
                "options": applied_opts,
                "texts": edited_texts,
                "saved": True,
            }
        elif snippet == "o_footer_copyright":
            cp_view_id, _, cp_span = context._copyright_view(website, database)
            edited_texts = []
            if texts:
                unknown = set(texts) - {"text_0"}
                if unknown:
                    raise ValueError(f"unknown text field(s): {sorted(unknown)}")
                fragment = parse_inline_html(texts["text_0"], _safe_inline_html_url)
                _replace_contents(cp_span, fragment)
                edited_texts = ["text_0"]
            if links:
                a_nodes = cp_span.xpath(".//a[@href]")
                for key, href in links.items():
                    if not key.startswith("link_") or not key[5:].isdigit():
                        raise ValueError(f"unknown link field {key!r}")
                    idx = int(key[5:])
                    if idx >= len(a_nodes):
                        raise ValueError(f"unknown link field {key!r}")
                    a_nodes[idx].set("href", _safe_web_url(href))
            context._save_view_section(
                cp_view_id,
                cp_span,
                "//span[contains(concat(' ', normalize-space(@class), ' '), ' o_footer_copyright_name ')]",
                website,
                database,
            )
            result = {"snippet": snippet, "occurrence": 0, "texts": edited_texts, "options": {}, "saved": True}
        elif snippet == "o_footer":
            footer_view_id, _, footer_el = context._active_footer_view(website, database)
            blocks = context._footer_snippets(footer_el)
            if occurrence < 0 or occurrence >= len(blocks):
                raise ValueError(f"footer snippet occurrence {occurrence} was not found")
            selected = blocks[occurrence]
            target_el = find_repeatable_item(selected, item) if item else selected
            applied_opts = apply_local_customize_options(catalog, target_el, options, api=api) if options else {}
            applied_align = set_text_alignment(target_el, text_align) if text_align is not None else None
            applied_styles = set_text_styles(target_el, text_styles) if text_styles is not None else None
            result = edit_snippet_elements(
                target_el,
                texts,
                links,
                images,
                duplicate_items,
                remove_items,
                background_images,
            )
            if applied_opts:
                result["options"] = applied_opts
            if device_visibility is not None:
                result["device_visibility"] = set_device_visibility(target_el, device_visibility)
            if spacing is not None:
                result["spacing"] = set_snippet_spacing(target_el, spacing)
            if applied_align is not None:
                result["text_align"] = applied_align
            if applied_styles is not None:
                result["text_styles"] = applied_styles
            context._save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
            result.update({"snippet": snippet, "occurrence": occurrence, "saved": True})
        elif snippet.startswith("o_mega_menu_"):
            menu_id = context._mega_menu_id(snippet)
            record = context._read_one("website.menu", menu_id, ["mega_menu_content", "mega_menu_classes"], database)
            try:
                selected = context._mega_menu_root(
                    record.get("mega_menu_content") or "",
                    record.get("mega_menu_classes") or "",
                )
            except Exception as exc:
                raise ValueError(f"mega menu {menu_id} has invalid editable HTML") from exc
            target_el = find_repeatable_item(selected, item) if item else selected
            applied_opts = apply_local_customize_options(catalog, target_el, options, api=api) if options else {}
            applied_align = set_text_alignment(target_el, text_align) if text_align is not None else None
            applied_styles = set_text_styles(target_el, text_styles) if text_styles is not None else None
            result = edit_snippet_elements(
                target_el,
                texts,
                links,
                images,
                duplicate_items,
                remove_items,
                background_images,
            )
            if applied_opts:
                result["options"] = applied_opts
            if device_visibility is not None:
                result["device_visibility"] = set_device_visibility(target_el, device_visibility)
            if spacing is not None:
                result["spacing"] = set_snippet_spacing(target_el, spacing)
            if applied_align is not None:
                result["text_align"] = applied_align
            if applied_styles is not None:
                result["text_styles"] = applied_styles
            write_vals: dict[str, Any] = {
                "mega_menu_content": "".join(serialize_view(child) for child in selected),
            }
            new_classes = context._mega_menu_classes_from_root(selected)
            if new_classes != (record.get("mega_menu_classes") or ""):
                write_vals["mega_menu_classes"] = new_classes
            context._call(
                "website.menu",
                "write",
                [[menu_id], write_vals],
                {},
                database,
            )
            result["saved"] = True
        else:
            view_id, root = context._page_view_arch(page, database)
            selected = find_snippet(root, snippet, occurrence)
            target_el = find_repeatable_item(selected, item) if item else selected
            applied_opts = apply_local_customize_options(catalog, target_el, options, api=api) if options else {}
            applied_align = set_text_alignment(target_el, text_align) if text_align is not None else None
            applied_styles = set_text_styles(target_el, text_styles) if text_styles is not None else None
            result = edit_snippet_elements(
                target_el,
                texts,
                links,
                images,
                duplicate_items,
                remove_items,
                background_images,
            )
            if applied_opts:
                result["options"] = applied_opts
            if device_visibility is not None:
                result["device_visibility"] = set_device_visibility(target_el, device_visibility)
            if spacing is not None:
                result["spacing"] = set_snippet_spacing(target_el, spacing)
            if applied_align is not None:
                result["text_align"] = applied_align
            if applied_styles is not None:
                result["text_styles"] = applied_styles
            context._save_page_view(view_id, root, website, database)
            result.update({"snippet": snippet, "occurrence": occurrence, "saved": True})
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        **result,
    }


@tool_name("remove_snippet")
@odoo_versions("18.0")
def remove_snippet(
    snippet: str,
    occurrence: SnippetOccurrence,
    page_id: PageId = None,
    page_url: PageUrl = None,
    website_id: WebsiteId = None,
    database: Database = None,
) -> dict:
    """Remove a regular page or footer block through Odoo's editor save API."""
    website, url, page = context._editor_target(page_id, page_url, website_id, database)
    if snippet == "o_header" or snippet.startswith("o_mega_menu_"):
        raise ValueError("header and mega-menu regions are structural; use website/menu tools")
    if snippet != "o_footer" and page is None:
        raise ValueError("page_id or page_url is required")
    with context._editor_lock(website, url, database):
        if snippet == "o_footer":
            footer_view_id, _, footer_el = context._active_footer_view(website, database)
            blocks = context._footer_snippets(footer_el)
            if occurrence < 0 or occurrence >= len(blocks):
                raise ValueError(f"footer snippet occurrence {occurrence} was not found")
            selected = blocks[occurrence]
            parent = selected.getparent()
            if parent is None:
                raise ValueError("the selected footer snippet has no parent")
            parent.remove(selected)
            context._save_view_section(footer_view_id, footer_el, "//div[@id='footer']", website, database)
        else:
            view_id, root = context._page_view_arch(page, database)
            selected = find_snippet(root, snippet, occurrence)
            parent = selected.getparent()
            if parent is None:
                raise ValueError("the selected snippet has no parent")
            parent.remove(selected)
            context._save_page_view(view_id, root, website, database)
    return {
        "website_id": website,
        "page_id": page and page["id"],
        "page_url": url,
        "snippet": snippet,
        "occurrence": occurrence,
        "removed": True,
    }
