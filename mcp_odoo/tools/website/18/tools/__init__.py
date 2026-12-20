"""Odoo 18 website design tools.

All website designer operations use protected Odoo model/web APIs. Snippet
edits call the same ``ir.ui.view.save`` contract as Odoo's website editor.
"""

from . import context, customize, languages, layout, menus, pages, site, snippets, themes
from .context import _mega_menu_id, _save_page_view
from .customize import (
    _apply_customize_data,
    _apply_global_customize_options,
    apply_customize_options,
    list_customize_options,
)
from .languages import add_language, list_languages, remove_language
from .layout import edit_footer, edit_header, edit_mega_menu
from .menus import add_menu, edit_menu, list_menus, move_menu, remove_menu
from .pages import (
    create_page,
    delete_page,
    edit_page,
    list_pages,
    optimize_seo,
    publish_page,
    unpublish_page,
)
from .site import _MAX_WEBSITE_IMAGE_BYTES, edit_website
from .snippets import (
    edit_snippet,
    insert_snippet,
    list_page_snippets,
    list_snippets,
    remove_snippet,
)
from .themes import get_custom_scss, list_theme_options, set_custom_scss, set_theme_options, switch_theme

WEBSITE_18_TOOLS = (
    list_snippets,
    list_page_snippets,
    insert_snippet,
    edit_snippet,
    remove_snippet,
    edit_header,
    edit_footer,
    edit_mega_menu,
    list_customize_options,
    apply_customize_options,
    edit_website,
    list_languages,
    add_language,
    remove_language,
    list_menus,
    add_menu,
    remove_menu,
    move_menu,
    edit_menu,
    list_pages,
    create_page,
    edit_page,
    delete_page,
    publish_page,
    unpublish_page,
    optimize_seo,
    list_theme_options,
    set_theme_options,
    get_custom_scss,
    set_custom_scss,
    switch_theme,
)

__all__ = [
    "WEBSITE_18_TOOLS",
    "add_language",
    "add_menu",
    "apply_customize_options",
    "context",
    "create_page",
    "customize",
    "delete_page",
    "edit_footer",
    "edit_header",
    "edit_mega_menu",
    "edit_menu",
    "edit_page",
    "edit_snippet",
    "edit_website",
    "get_custom_scss",
    "insert_snippet",
    "languages",
    "layout",
    "list_customize_options",
    "list_languages",
    "list_menus",
    "list_page_snippets",
    "list_pages",
    "list_snippets",
    "list_theme_options",
    "menus",
    "move_menu",
    "optimize_seo",
    "pages",
    "publish_page",
    "remove_language",
    "remove_menu",
    "remove_snippet",
    "set_custom_scss",
    "set_theme_options",
    "site",
    "snippets",
    "switch_theme",
    "themes",
    "unpublish_page",
]
