"""DOM, QWeb catalog, and editing helpers for Odoo 18 website editing.

Snippet catalogues and options come from public ``ir.ui.view.render_public_asset``
calls. Persistence goes through Odoo's public ``ir.ui.view.save`` editor
contract rather than a raw ``arch_db`` write.
"""

from . import catalog, customize, dom, editing
from .catalog import (
    clear_catalog_cache,
    list_snippets,
    list_snippets_from_catalog,
    render_snippet_catalog,
    render_template,
    snippet_source,
    snippet_source_from_catalog,
)
from .customize import apply_local_customize_options, customize_option_definitions
from .dom import (
    WebsiteError,
    find_repeatable_item,
    find_snippet,
    page_wrap,
    parse_view_arch,
    serialize_view,
    snippet_descriptions,
    snippet_descriptions_from_element,
)
from .editing import (
    _insert_child_at,
    _replace_contents,
    _safe_inline_html_url,
    _safe_web_url,
    edit_snippet_elements,
    insert_snippet_element,
    set_device_visibility,
    set_link_classes,
    set_snippet_spacing,
    set_text_alignment,
    set_text_styles,
    set_text_tags,
)

__all__ = [
    "WebsiteError",
    "apply_local_customize_options",
    "catalog",
    "clear_catalog_cache",
    "customize",
    "customize_option_definitions",
    "dom",
    "edit_snippet_elements",
    "editing",
    "find_repeatable_item",
    "find_snippet",
    "insert_snippet_element",
    "list_snippets",
    "list_snippets_from_catalog",
    "page_wrap",
    "parse_view_arch",
    "render_snippet_catalog",
    "render_template",
    "serialize_view",
    "set_device_visibility",
    "set_link_classes",
    "set_snippet_spacing",
    "set_text_alignment",
    "set_text_styles",
    "set_text_tags",
    "snippet_descriptions",
    "snippet_descriptions_from_element",
    "snippet_source",
    "snippet_source_from_catalog",
]
