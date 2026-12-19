"""Version-specific Odoo website tool implementations."""

from importlib import import_module

# Python identifiers cannot start with a digit, so the version module is loaded
# by importlib while retaining the requested on-disk filename ``18.py``.
_website_18 = import_module(".18", __name__)
WEBSITE_18_TOOLS = _website_18.WEBSITE_18_TOOLS
