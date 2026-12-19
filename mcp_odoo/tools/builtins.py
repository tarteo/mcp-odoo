"""Built-in decorated tool implementations loaded by the server."""

from .common import COMMON_TOOLS
from .website import WEBSITE_18_TOOLS

# Implementations may share an exposed MCP name when their @odoo_versions
# declarations do not overlap.
BUILTIN_TOOLS = COMMON_TOOLS + WEBSITE_18_TOOLS
