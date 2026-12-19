"""Registration metadata for version-aware MCP tools."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from ..versions import SUPPORTED_VERSIONS

ToolFunction = Callable[..., Any]


class ToolRegistryError(ValueError):
    """Raised when decorated tool definitions conflict or are invalid."""


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    function: ToolFunction
    name: str
    versions: tuple[str, ...]


def tool_name(name: str):
    """Set the MCP name exposed by a tool implementation."""
    if not isinstance(name, str) or not name.strip():
        raise ToolRegistryError("tool name must be a non-empty string")
    normalized = name.strip()

    def decorate(function: ToolFunction) -> ToolFunction:
        setattr(function, "__odoo_tool_name__", normalized)
        return function

    return decorate


def odoo_versions(*versions: str):
    """Declare the Odoo versions supported by a tool implementation."""
    if not versions:
        raise ToolRegistryError("at least one Odoo version must be declared")
    normalized: list[str] = []
    for version in versions:
        if not isinstance(version, str) or not version.strip():
            raise ToolRegistryError("Odoo versions must be non-empty strings")
        version = version.strip()
        if version not in SUPPORTED_VERSIONS:
            raise ToolRegistryError(f"unsupported Odoo version {version!r}")
        if version in normalized:
            raise ToolRegistryError(f"duplicate Odoo version {version!r}")
        normalized.append(version)

    def decorate(function: ToolFunction) -> ToolFunction:
        setattr(function, "__odoo_versions__", tuple(normalized))
        return function

    return decorate


def tool_definitions(functions: Iterable[ToolFunction]) -> tuple[ToolDefinition, ...]:
    """Build validated definitions from decorated functions."""
    definitions: list[ToolDefinition] = []
    for function in functions:
        versions = getattr(function, "__odoo_versions__", None)
        if not versions:
            raise ToolRegistryError(
                f"tool {function.__name__!r} must use @odoo_versions(...)"
            )
        name = getattr(function, "__odoo_tool_name__", function.__name__)
        definitions.append(ToolDefinition(function, name, tuple(versions)))
    return tuple(definitions)


def tools_for_version(
    functions: Iterable[ToolFunction], version: str
) -> dict[str, ToolFunction]:
    """Select tool implementations for one Odoo version by their exposed names."""
    if version not in SUPPORTED_VERSIONS:
        raise ToolRegistryError(f"unsupported Odoo version {version!r}")
    selected: dict[str, ToolFunction] = {}
    implementations: dict[tuple[str, str], ToolFunction] = {}
    for definition in tool_definitions(functions):
        for supported_version in definition.versions:
            key = (definition.name, supported_version)
            existing = implementations.get(key)
            if existing is not None:
                raise ToolRegistryError(
                    f"multiple implementations of tool {definition.name!r} for Odoo "
                    f"{supported_version}: {existing.__name__!r} and "
                    f"{definition.function.__name__!r}"
                )
            implementations[key] = definition.function
        if version in definition.versions:
            selected[definition.name] = definition.function
    return selected
