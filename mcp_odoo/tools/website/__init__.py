"""Version-specific Odoo website tool implementations."""

from importlib import import_module

# Python identifiers cannot start with a digit, so load the versioned package
# with importlib while retaining the on-disk directory name ``18``.
_website_18 = import_module(".18.tools", __name__)
WEBSITE_18_TOOLS = _website_18.WEBSITE_18_TOOLS
