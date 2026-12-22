"""DOM, QWeb catalog, and editing helpers for Odoo 18 website editing.

Snippet catalogues and options come from public ``ir.ui.view.render_public_asset``
calls. Persistence goes through Odoo's public ``ir.ui.view.save`` editor
contract rather than a raw ``arch_db`` write.
"""

from . import catalog, customize_apply, customize_defs, editing, inspect, media, xml
from .catalog import (
    clear_catalog_cache,
    list_snippets,
    list_snippets_from_catalog,
    render_snippet_catalog,
    render_template,
    snippet_source,
    snippet_source_from_catalog,
)
from .customize_apply import apply_local_customize_options, apply_single_local_option
from .customize_defs import (
    customize_option_definitions,
    match_option_element,
    match_option_elements,
)
from .editing import (
    edit_snippet_elements,
    insert_snippet_element,
    set_device_visibility,
    set_link_classes,
    set_snippet_icons,
    set_snippet_spacing,
    set_text_alignment,
    set_text_classes,
    set_text_styles,
    set_text_tags,
)
from .inspect import (
    extract_snippet_spacing,
    find_repeatable_item,
    find_snippet,
    snippet_descriptions,
    snippet_descriptions_from_element,
)
from .xml import WebsiteError, insert_child_at, page_wrap, parse_view_arch, serialize_view

__all__ = [
    "WebsiteError",
    "apply_local_customize_options",
    "apply_single_local_option",
    "catalog",
    "clear_catalog_cache",
    "customize_apply",
    "customize_defs",
    "customize_option_definitions",
    "edit_snippet_elements",
    "editing",
    "extract_snippet_spacing",
    "find_repeatable_item",
    "find_snippet",
    "insert_child_at",
    "insert_snippet_element",
    "inspect",
    "list_snippets",
    "list_snippets_from_catalog",
    "match_option_element",
    "match_option_elements",
    "media",
    "page_wrap",
    "parse_view_arch",
    "render_snippet_catalog",
    "render_template",
    "serialize_view",
    "set_device_visibility",
    "set_link_classes",
    "set_snippet_icons",
    "set_snippet_spacing",
    "set_text_alignment",
    "set_text_classes",
    "set_text_styles",
    "set_text_tags",
    "snippet_descriptions",
    "snippet_descriptions_from_element",
    "snippet_source",
    "snippet_source_from_catalog",
    "xml",
]
