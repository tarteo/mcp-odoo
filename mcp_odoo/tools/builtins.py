"""Built-in decorated tool implementations loaded by the server."""

from .common import COMMON_TOOLS

# Add future version-specific tool modules to this aggregate. Implementations may
# share an exposed MCP name when their @odoo_versions declarations do not overlap.
BUILTIN_TOOLS = COMMON_TOOLS
