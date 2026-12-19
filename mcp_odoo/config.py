import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

import yaml

from .registry import (
    MethodSpec,
    RegistryError,
    load_method_registry,
    load_method_registry_file,
)
from .tools import tool_definitions
from .tools.builtins import BUILTIN_TOOLS
from .versions import SUPPORTED_VERSIONS

ALWAYS_AVAILABLE_TOOLS = frozenset({"config_info", "list_models", "get_model_fields"})
WHITELISTABLE_TOOLS = frozenset(
    definition.name for definition in tool_definitions(BUILTIN_TOOLS)
) - ALWAYS_AVAILABLE_TOOLS


class ConfigError(ValueError):
    """Raised when the server configuration is missing or invalid."""


@dataclass(frozen=True, slots=True)
class InstanceConfig:
    url: str
    database: str | None
    username: str | None
    api_key: str | None
    version: str
    password: str | None = None
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class Config:
    instance: InstanceConfig
    whitelist: frozenset[str]
    log_level: str
    path: Path
    method_registry: Mapping[str, MethodSpec]


def config_path() -> Path:
    configured_path = os.environ.get("MCP_ODOO_RC")
    if configured_path:
        return Path(configured_path).expanduser()
    return Path.home() / ".config" / "mcp-odoo" / "config.yaml"


def _mapping(value: object, name: str) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{name}: expected a mapping")
    return value


def _required_string(values: dict, key: str, name: str) -> str:
    value = values.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name}.{key}: expected a non-empty string")
    return value.strip()


def _optional_string(values: dict, key: str, name: str) -> str | None:
    value = values.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name}.{key}: expected a non-empty string when provided")
    return value.strip()


def _registry_path(value: str, config_file: Path) -> Path:
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    config_relative = config_file.parent / path
    if config_relative.is_file():
        return config_relative
    return Path(__file__).parent.parent / path


def parse_config(data: object, path: Path | None = None) -> Config:
    root = _mapping(data, "config")
    url = _required_string(root, "url", "config").rstrip("/")
    parsed_url = urlsplit(url)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
        raise ConfigError("url: expected an HTTP or HTTPS URL")

    version = _required_string(root, "version", "config")
    if version not in SUPPORTED_VERSIONS:
        raise ConfigError(
            f"version: unsupported value {version!r}; "
            f"expected one of {', '.join(SUPPORTED_VERSIONS)}"
        )

    username = _optional_string(root, "username", "config")
    api_key = _optional_string(root, "api_key", "config")
    password = _optional_string(root, "password", "config")
    session_id = _optional_string(root, "session_id", "config")
    if not any((api_key, password, session_id)):
        raise ConfigError("config: provide at least one of api_key, password, or session_id")
    if not session_id and not username:
        raise ConfigError("config.username: expected a non-empty string")

    instance = InstanceConfig(
        url=url,
        database=_optional_string(root, "database", "config"),
        username=username,
        api_key=api_key,
        version=version,
        password=password,
        session_id=session_id,
    )

    config_file = path or config_path()
    if "methods" in root:
        raise ConfigError("methods: define custom methods in a registry file and list it under registry")

    try:
        if "registry" not in root:
            method_registry = load_method_registry(version)
        else:
            raw_registry_paths = root["registry"]
            if not isinstance(raw_registry_paths, list):
                raise ConfigError("registry: expected a list of file paths")
            method_registry = {}
            seen_paths: set[Path] = set()
            for index, raw_registry_path in enumerate(raw_registry_paths):
                if not isinstance(raw_registry_path, str) or not raw_registry_path.strip():
                    raise ConfigError(f"registry[{index}]: expected a non-empty file path")
                registry_path = _registry_path(raw_registry_path.strip(), config_file)
                normalized_path = registry_path.resolve()
                if normalized_path in seen_paths:
                    raise ConfigError(f"registry: duplicate file path {raw_registry_path!r}")
                seen_paths.add(normalized_path)
                file_methods = load_method_registry_file(registry_path)
                duplicates = set(method_registry) & set(file_methods)
                if duplicates:
                    names = ", ".join(sorted(duplicates))
                    raise ConfigError(f"registry: duplicate method entries: {names}")
                method_registry.update(file_methods)
    except RegistryError as exc:
        raise ConfigError(str(exc)) from exc

    raw_whitelist = root.get("whitelist")
    if not isinstance(raw_whitelist, list):
        raise ConfigError("whitelist: expected a list of tool names")
    whitelist: set[str] = set()
    for tool_name in raw_whitelist:
        if not isinstance(tool_name, str) or not tool_name.strip():
            raise ConfigError("whitelist: tool names must be non-empty strings")
        tool_name = tool_name.strip()
        if tool_name not in WHITELISTABLE_TOOLS and tool_name not in method_registry:
            allowed = ", ".join(sorted(WHITELISTABLE_TOOLS))
            raise ConfigError(
                f"whitelist: unknown or always-available tool {tool_name!r}; "
                f"choose from {allowed} or a method in a loaded registry file"
            )
        if tool_name in whitelist:
            raise ConfigError(f"whitelist: duplicate tool name {tool_name!r}")
        whitelist.add(tool_name)

    log_level = root.get("log_level", "info")
    if not isinstance(log_level, str):
        raise ConfigError("log_level: expected a string")
    log_level = log_level.lower()
    if log_level not in ("debug", "info", "warning", "error"):
        raise ConfigError(f"log_level: unsupported value {log_level!r}")

    return Config(
        instance,
        frozenset(whitelist),
        log_level,
        config_file,
        method_registry,
    )


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    try:
        with path.open(encoding="utf-8") as config_file:
            data = yaml.safe_load(config_file)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in config file {path}: {exc}") from exc
    return parse_config(data, path=path)
