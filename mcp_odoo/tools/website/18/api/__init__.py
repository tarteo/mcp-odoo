"""RPC and DOM helpers for Odoo 18 website editing from combined QWeb views.

Snippet catalogues and options come from public ``ir.ui.view.get_combined_arch``
calls. Persistence still goes through Odoo's public ``ir.ui.view.save`` editor
contract rather than a raw ``arch_db`` write.
"""

from . import customize, dom, editing, website_api
from .website_api import WebsiteApi, clear_catalog_cache
from .customize import apply_local_customize_options, customize_option_definitions
from .dom import (
    WebsiteApiError,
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
    "WebsiteApi",
    "WebsiteApiError",
    "apply_local_customize_options",
    "clear_catalog_cache",
    "customize",
    "customize_option_definitions",
    "dom",
    "edit_snippet_elements",
    "editing",
    "find_repeatable_item",
    "find_snippet",
    "insert_snippet_element",
    "page_wrap",
    "parse_view_arch",
    "serialize_view",
    "set_device_visibility",
    "set_link_classes",
    "set_snippet_spacing",
    "set_text_alignment",
    "set_text_styles",
    "set_text_tags",
    "snippet_descriptions",
    "snippet_descriptions_from_element",
    "website_api",
]
