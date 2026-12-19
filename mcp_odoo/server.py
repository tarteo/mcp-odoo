import inspect
import logging
import sys
from typing import Annotated, Any

from pydantic import Field

from mcp.server.fastmcp import FastMCP

from .config import ALWAYS_AVAILABLE_TOOLS, WHITELISTABLE_TOOLS, Config, ConfigError, load_config
from .odoo_client import OdooClient, clear_client_cache
from .registry import MethodSpec
from .tools import tools_for_version
from .tools.builtins import BUILTIN_TOOLS
from .tools.common import (
    _messages,
    _readable_fields,
    archive_records,
    config_info,
    create_record,
    delete_record,
    exec,
    get_model_fields,
    list_models,
    post_message,
    read_messages,
    read_record,
    schedule_activity,
    search_records,
    update_record,
)

mcp = FastMCP("odoo")
Database = Annotated[
    str | None,
    Field(
        description=(
            "Target Odoo database; required when no default is configured and "
            "overrides a configured default."
        )
    ),
]
_config: Config | None = None
_registered_tool_names: set[str] = set()
_registered_tool_functions: dict[str, object] = {}
_registered_method_tool_names: set[str] = set()


def configure(config: Config) -> None:
    global _config
    _config = config
    clear_client_cache()
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, config.log_level.upper()),
    )

    tool_functions = tools_for_version(BUILTIN_TOOLS, config.instance.version)
    enabled_names = (
        ALWAYS_AVAILABLE_TOOLS | (config.whitelist & WHITELISTABLE_TOOLS)
    ) & set(tool_functions)
    enabled_methods = [
        spec for key, spec in config.method_registry.items() if key in config.whitelist
    ]
    dynamic_names = [spec.tool_name for spec in enabled_methods]
    if len(dynamic_names) != len(set(dynamic_names)) or set(dynamic_names) & set(tool_functions):
        raise ConfigError("method registry generated a tool name that conflicts with another tool")

    for name in _registered_tool_names - enabled_names:
        mcp.remove_tool(name)
        _registered_tool_names.remove(name)
        _registered_tool_functions.pop(name, None)
    for name in enabled_names:
        if _registered_tool_functions.get(name) is tool_functions[name]:
            continue
        if name in _registered_tool_names:
            mcp.remove_tool(name)
            _registered_tool_names.remove(name)
        mcp.add_tool(tool_functions[name], name=name)
        _registered_tool_names.add(name)
        _registered_tool_functions[name] = tool_functions[name]

    for name in _registered_method_tool_names:
        mcp.remove_tool(name)
    _registered_method_tool_names.clear()
    for spec in enabled_methods:
        mcp.add_tool(_method_tool(spec), name=spec.tool_name, description=spec.description)
        _registered_method_tool_names.add(spec.tool_name)


def _cfg() -> Config:
    global _config
    if _config is None:
        _config = load_config()
        logging.basicConfig(
            stream=sys.stderr,
            level=getattr(logging, _config.log_level.upper()),
        )
    return _config


def _require_resource_permission(tool_name: str) -> None:
    if tool_name not in _cfg().whitelist:
        raise ConfigError(f"resource access requires {tool_name!r} in the whitelist")


def _call(
    model: str,
    method: str,
    args: list | None = None,
    kwargs: dict | None = None,
    database: str | None = None,
) -> object:
    client = OdooClient(_cfg().instance)
    if database is None:
        return client.call(model, method, args, kwargs)
    return client.call(model, method, args, kwargs, database=database)


def _call_public(
    model: str,
    method: str,
    ids: list[int] | None,
    params: dict,
    database: str | None = None,
    positional_parameters: tuple[str, ...] = (),
) -> object:
    client = OdooClient(_cfg().instance)
    if positional_parameters:
        return client.call_public(
            model,
            method,
            ids,
            params,
            database=database,
            positional_parameters=positional_parameters,
        )
    if database is None:
        return client.call_public(model, method, ids, params)
    return client.call_public(model, method, ids, params, database=database)


def _fetch_page_html(
    path: str = "/",
    website_id: int | None = None,
    database: str | None = None,
) -> str:
    return OdooClient(_cfg().instance).fetch_page_html(
        path=path, website_id=website_id, database=database
    )


def _parameter_annotation(parameter: dict[str, Any]) -> Any:
    parameter_type = parameter["type"]
    annotation: Any = {
        "boolean": bool,
        "integer": int,
        "number": float,
        "object": dict[str, Any],
        "string": str,
    }.get(parameter_type)
    if parameter_type == "array":
        annotation = list[_parameter_annotation(parameter["items"])]
    description = parameter.get("description")
    return Annotated[annotation, Field(description=description)] if description else annotation


def _method_tool(spec: MethodSpec):
    def invoke(**arguments: Any) -> object:
        arguments = {name: value for name, value in arguments.items() if value is not None}
        database = arguments.pop("database", None)
        ids = arguments.pop("ids", None)
        if spec.positional_parameters:
            return _call_public(
                spec.model,
                spec.method,
                ids,
                arguments,
                database,
                spec.positional_parameters,
            )
        return _call_public(
            spec.model,
            spec.method,
            ids,
            arguments,
            database,
        )

    invoke.__name__ = spec.tool_name
    invoke.__doc__ = spec.description
    parameters = []
    for name, definition in spec.parameters.items():
        if name == "database":
            raise ConfigError(
                f"registry method {spec.model}.{spec.method} uses 'database', which is reserved "
                "for selecting the target Odoo database"
            )
        default = inspect.Parameter.empty if definition["required"] else None
        annotation = _parameter_annotation(definition)
        if default is None:
            annotation = annotation | None
        parameters.append(
            inspect.Parameter(
                name,
                inspect.Parameter.KEYWORD_ONLY,
                default=default,
                annotation=annotation,
            )
        )
    parameters.append(
        inspect.Parameter(
            "database",
            inspect.Parameter.KEYWORD_ONLY,
            default=None,
            annotation=Database,
        )
    )
    invoke.__signature__ = inspect.Signature(parameters, return_annotation=Any)
    return invoke


@mcp.resource("odoo://models/{model}/records/{record_id}/messages")
def record_messages_resource(model: str, record_id: str) -> list[dict]:
    """Latest 20 chatter messages of a record."""
    _require_resource_permission("read_messages")
    return _messages(model, int(record_id), 20, 0)


@mcp.resource("odoo://models/{model}/records")
def model_records_resource(model: str) -> list[dict]:
    """Recent records from an Odoo model."""
    _require_resource_permission("search_records")
    return _call(
        model,
        "search_read",
        [[]],
        {"fields": _readable_fields(model, None), "limit": 20, "offset": 0},
    )


@mcp.resource("odoo://models/{model}/records/{record_id}")
def record_resource(model: str, record_id: str) -> dict | None:
    """One Odoo record by ID."""
    _require_resource_permission("read_record")
    records = _call(
        model,
        "read",
        [[int(record_id)]],
        {"fields": _readable_fields(model, None)},
    )
    return records[0] if records else None


@mcp.resource("odoo://databases/{database}/models/{model}/records/{record_id}/messages")
def database_record_messages_resource(
    database: str,
    model: str,
    record_id: str,
) -> list[dict]:
    """Latest 20 chatter messages of a record in the selected database."""
    _require_resource_permission("read_messages")
    return _messages(model, int(record_id), 20, 0, database)


@mcp.resource("odoo://databases/{database}/models/{model}/records")
def database_model_records_resource(database: str, model: str) -> list[dict]:
    """Recent records from an Odoo model in the selected database."""
    _require_resource_permission("search_records")
    return _call(
        model,
        "search_read",
        [[]],
        {"fields": _readable_fields(model, None, database), "limit": 20, "offset": 0},
        database,
    )


@mcp.resource("odoo://databases/{database}/models/{model}/records/{record_id}")
def database_record_resource(
    database: str,
    model: str,
    record_id: str,
) -> dict | None:
    """One Odoo record by ID in the selected database."""
    _require_resource_permission("read_record")
    records = _call(
        model,
        "read",
        [[int(record_id)]],
        {"fields": _readable_fields(model, None, database)},
        database,
    )
    return records[0] if records else None
