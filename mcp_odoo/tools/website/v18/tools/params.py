"""Shared Pydantic parameter type aliases for Odoo 18 website MCP tools."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

WebsiteId = Annotated[
    int | None,
    Field(
        description="Odoo website ID. Defaults to the website that owns the selected page, or the first website."
    ),
]
PageId = Annotated[
    int | None,
    Field(description="website.page record ID. Use this or page_url."),
]
PageUrl = Annotated[
    str | None,
    Field(description="Website page URL, for example /about-us. Use this or page_id."),
]
SnippetOccurrence = Annotated[
    int,
    Field(description="Zero-based occurrence of the snippet key on the page."),
]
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
    "o_small",
]
TextTagName = Literal["p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"]
ItemParam = Annotated[
    str | None,
    Field(
        description="Optional sub-element ID (item_N, col_N, image_N, link_N, or text_N) inside the selected target."
    ),
]
OptionsParam = Annotated[
    dict[str, Any] | None,
    Field(description="UI option IDs and values from list_customize_options."),
]
TextsParam = Annotated[
    dict[str, str] | None,
    Field(
        description=(
            "Text field IDs from list_page_snippets. Values accept safe inline HTML: "
            "b/strong, i/em, u, s/del, code, small, mark, sub, sup, ins, abbr, cite, q, time, "
            "br, span, font, and a with href/title. "
            "Existing inline element classes on each tag are preserved, while newly added classes on "
            "span/font/i/a elements retain only allowlisted Odoo utility, link, and animation classes; "
            "animated spans/fonts (o_animated_text/o_animate) also retain validated animation-delay, "
            "animation-duration, --wanim-intensity styles and data-scroll-zone-start/end."
        ),
    ),
]
LinksParam = Annotated[
    dict[str, str] | None,
    Field(description="Semantic link field IDs and replacement URLs."),
]
LinkClassesParam = Annotated[
    dict[str, str] | None,
    Field(description="Link field IDs and allowlisted Odoo/Bootstrap button or link utility classes."),
]
IconsParam = Annotated[
    dict[str, str] | None,
    Field(
        description=(
            "Standalone icon field IDs from list_page_snippets (icon_N) and replacement "
            "FontAwesome/Odoo glyph classes such as 'fa-leaf' or 'oi-chevron-up'."
        )
    ),
]
ImagesParam = Annotated[
    dict[str, str] | None,
    Field(description="Semantic image field IDs and HTTP(S) or relative Odoo image URLs."),
]
BackgroundImagesParam = Annotated[
    dict[str, str] | None,
    Field(description="Background image field IDs and HTTP(S), relative URLs, or '' to clear."),
]
DuplicateItemsParam = Annotated[
    list[str] | None,
    Field(description="Repeatable item IDs to duplicate in the saved structure."),
]
RemoveItemsParam = Annotated[
    list[str] | None,
    Field(description="Sub-element IDs (item_N, text_N, link_N, image_N) to remove from the saved structure."),
]
DeviceVisibilityParam = Annotated[
    Literal["all", "desktop", "mobile"] | None,
    Field(description="Show the target on all devices, desktop only, or mobile only."),
]
SpacingParam = Annotated[
    dict[Literal["top", "bottom"], int] | None,
    Field(
        description=(
            "Optional top and/or bottom padding in pixels using Odoo pt*/pb* classes "
            "(0, 4, or multiples of 8 from 8 to 256) for the target."
        ),
    ),
]
TextAlignParam = Annotated[
    dict[str, Literal["left", "center", "right", "justify"]] | None,
    Field(description="Optional text field IDs and Bootstrap text alignment (left, center, right, justify)."),
]
TextClassesParam = Annotated[
    dict[str, str] | None,
    Field(description="Text field IDs and allowlisted Odoo/Bootstrap text utility classes."),
]
TextStylesParam = Annotated[
    dict[str, TextStyleName] | None,
    Field(
        description=(
            "Optional text field IDs and Odoo/Bootstrap typography styles "
            "(default, display-1..4, h1..6, lead, small, o_small)."
        )
    ),
]
TextTagsParam = Annotated[
    dict[str, TextTagName] | None,
    Field(description="Optional block text field IDs and HTML block tags (p, h1..h6, blockquote, pre)."),
]
