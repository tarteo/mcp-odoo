import inspect
import logging
import sys
from typing import Annotated, Any

from pydantic import Field

from mcp.server.fastmcp import FastMCP

from .config import ALWAYS_AVAILABLE_TOOLS, WHITELISTABLE_TOOLS, Config, ConfigError, load_config
from .odoo_client import OdooClient
from .registry import MethodSpec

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
_registered_method_tool_names: set[str] = set()


def configure(config: Config) -> None:
    global _config
    _config = config
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, config.log_level.upper()),
    )

    enabled_names = ALWAYS_AVAILABLE_TOOLS | (config.whitelist & WHITELISTABLE_TOOLS)
    enabled_methods = [
        spec for key, spec in config.method_registry.items() if key in config.whitelist
    ]
    dynamic_names = [spec.tool_name for spec in enabled_methods]
    if len(dynamic_names) != len(set(dynamic_names)) or set(dynamic_names) & set(_TOOL_FUNCTIONS):
        raise ConfigError("method registry generated a tool name that conflicts with another tool")

    for name in _registered_tool_names - enabled_names:
        mcp.remove_tool(name)
        _registered_tool_names.remove(name)
    for name in enabled_names - _registered_tool_names:
        mcp.add_tool(_TOOL_FUNCTIONS[name])
        _registered_tool_names.add(name)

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
    legacy_positional_parameters: tuple[str, ...] = (),
) -> object:
    client = OdooClient(_cfg().instance)
    if legacy_positional_parameters:
        return client.call_public(
            model,
            method,
            ids,
            params,
            database=database,
            legacy_positional_parameters=legacy_positional_parameters,
        )
    if database is None:
        return client.call_public(model, method, ids, params)
    return client.call_public(model, method, ids, params, database=database)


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
        if spec.legacy_positional_parameters:
            return _call_public(
                spec.model,
                spec.method,
                ids,
                arguments,
                database,
                spec.legacy_positional_parameters,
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


def _readable_fields(
    model: str,
    fields: list[str] | None,
    database: str | None = None,
) -> list[str] | None:
    """Explicit fields win; otherwise list all non-binary fields of the model."""
    if fields:
        return fields
    records = _call(
        "ir.model.fields",
        "search_read",
        [[("model", "=", model), ("ttype", "!=", "binary")]],
        {"fields": ["name"]},
        database,
    )
    return [record["name"] for record in records] or None


@mcp.tool()
def config_info() -> dict:
    """Show the config path and connection details without the API key."""
    config = _cfg()
    return {
        "path": str(config.path),
        "exists": config.path.is_file(),
        "connection": {
            "url": config.instance.url,
            "database": config.instance.database,
            "version": config.instance.version,
        },
        "whitelist": sorted(config.whitelist),
    }


@mcp.tool()
def list_models(
    search: str | None = None,
    limit: int = 50,
    database: Database = None,
) -> list[dict]:
    """Search models by technical name or label (case-insensitive substring). Omit search to list the first models."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    domain = ['|', ("model", "ilike", search), ("name", "ilike", search)] if search else []
    return _call(
        "ir.model",
        "search_read",
        [domain],
        {"fields": ["model", "name"], "limit": min(limit, 200), "order": "model"},
        database,
    )


@mcp.tool()
def get_model_fields(
    model: str,
    search: str | None = None,
    limit: int = 50,
    database: Database = None,
) -> dict:
    """Return field definitions for an Odoo model, filtered by a case-insensitive substring of the field name or label."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    domain: list[Any] = [("model", "=", model)]
    if search:
        domain += ["|", ("name", "ilike", search), ("field_description", "ilike", search)]
    records = _call(
        "ir.model.fields",
        "search_read",
        [domain],
        {
            "fields": ["name", "field_description", "ttype", "required", "readonly", "relation", "help"],
            "limit": min(limit, 200),
            "order": "name",
        },
        database,
    )
    return {
        record["name"]: {
            "string": record["field_description"],
            "type": record["ttype"],
            "required": record["required"],
            "readonly": record["readonly"],
            "relation": record["relation"] or None,
            "help": record["help"] or None,
        }
        for record in records
    }


@mcp.tool()
def search_records(
    model: str,
    domain: list[Any] | None = None,
    fields: list[str] | None = None,
    limit: int = 20,
    offset: int = 0,
    database: Database = None,
) -> list[dict]:
    """Search records using an Odoo domain with bounded pagination. Binary/image fields are omitted unless listed in fields."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if offset < 0:
        raise ValueError("offset must not be negative")
    return _call(
        model,
        "search_read",
        [domain or []],
        {
            "fields": _readable_fields(model, fields, database),
            "limit": min(limit, 100),
            "offset": offset,
        },
        database,
    )


@mcp.tool()
def read_record(
    model: str,
    record_id: int,
    fields: list[str] | None = None,
    database: Database = None,
) -> dict | None:
    """Read one record by ID. Binary/image fields are omitted unless listed in fields."""
    records = _call(
        model,
        "read",
        [[record_id]],
        {"fields": _readable_fields(model, fields, database)},
        database,
    )
    return records[0] if records else None


@mcp.tool()
def create_record(
    model: str,
    values: dict[str, Any],
    database: Database = None,
) -> int:
    """Create a record and return its new Odoo ID."""
    return _call(model, "create", [[values]], database=database)


@mcp.tool()
def update_record(
    model: str,
    record_id: int,
    values: dict[str, Any],
    database: Database = None,
) -> bool:
    """Update a record using Odoo field names and values."""
    return _call(model, "write", [[record_id], values], database=database)


@mcp.tool()
def delete_record(
    model: str,
    record_id: int,
    database: Database = None,
) -> bool:
    """Permanently delete a record from Odoo."""
    return _call(model, "unlink", [[record_id]], database=database)


@mcp.tool()
def exec(
    model: str,
    method: str,
    ids: list[int] | None = None,
    params: dict[str, Any] | None = None,
    database: Database = None,
) -> object:
    """Call a public Odoo model method with optional record IDs and named parameters."""
    if not model.strip():
        raise ValueError("model must not be empty")
    if not method.strip():
        raise ValueError("method must not be empty")
    if method.startswith("_"):
        raise ValueError("private Odoo methods cannot be called")
    if ids is not None and (
        not isinstance(ids, list)
        or any(not isinstance(record_id, int) or isinstance(record_id, bool) for record_id in ids)
    ):
        raise ValueError("ids must be a list of integers")
    if params is not None and not isinstance(params, dict):
        raise ValueError("params must be an object")
    params = params or {}
    if any(not isinstance(key, str) for key in params):
        raise ValueError("params keys must be strings")
    if "ids" in params:
        raise ValueError("pass record IDs using the ids argument")
    return _call_public(model, method, ids, params, database)


_MESSAGE_FIELDS = ["id", "date", "author_id", "message_type", "subtype_id", "subject", "body"]


def _messages(
    model: str,
    record_id: int,
    limit: int,
    offset: int,
    database: str | None = None,
) -> list[dict]:
    return _call(
        "mail.message",
        "search_read",
        [[("model", "=", model), ("res_id", "=", record_id)]],
        {"fields": _MESSAGE_FIELDS, "limit": limit, "offset": offset, "order": "date desc, id desc"},
        database,
    )


@mcp.tool()
def read_messages(
    model: str,
    record_id: int,
    limit: int = 20,
    offset: int = 0,
    database: Database = None,
) -> list[dict]:
    """Read chatter messages (newest first) of a record whose model inherits mail.thread."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if offset < 0:
        raise ValueError("offset must not be negative")
    return _messages(model, record_id, min(limit, 100), offset, database)


@mcp.tool()
def post_message(
    model: str,
    record_id: int,
    body: str,
    internal_note: bool = False,
    database: Database = None,
) -> int:
    """Post a message (or internal note) on a mail.thread record and return the message ID."""
    return _call(
        model,
        "message_post",
        [[record_id]],
        {
            "body": body,
            "message_type": "comment",
            "subtype_xmlid": "mail.mt_note" if internal_note else "mail.mt_comment",
        },
        database,
    )


@mcp.tool()
def schedule_activity(
    model: Annotated[str, Field(description="Technical name of a model that supports mail.activity.mixin.")],
    ids: Annotated[list[int], Field(description="IDs of the records on which to schedule the activity.")],
    act_type_xmlid: Annotated[
        str | None,
        Field(description="Optional external ID of the activity type."),
    ] = None,
    activity_type_id: Annotated[
        int | None,
        Field(description="Optional database ID of the activity type."),
    ] = None,
    date_deadline: Annotated[
        str | None,
        Field(description="Optional deadline as YYYY-MM-DD; defaults to today."),
    ] = None,
    summary: Annotated[str | None, Field(description="Optional short activity title.")] = None,
    note: Annotated[str | None, Field(description="Optional activity note.")] = None,
    user_id: Annotated[
        int | None,
        Field(description="Optional Odoo user ID to assign the activity to."),
    ] = None,
    database: Database = None,
) -> object:
    """Schedule an activity on records of any model that implements mail.activity.mixin."""
    if not model.strip():
        raise ValueError("model must not be empty")
    if not isinstance(ids, list) or not ids or any(
        not isinstance(record_id, int)
        or isinstance(record_id, bool)
        or record_id < 1
        for record_id in ids
    ):
        raise ValueError("ids must be a non-empty list of positive integers")
    if activity_type_id is not None and (
        not isinstance(activity_type_id, int)
        or isinstance(activity_type_id, bool)
        or activity_type_id < 1
    ):
        raise ValueError("activity_type_id must be a positive integer")
    if user_id is not None and (
        not isinstance(user_id, int) or isinstance(user_id, bool) or user_id < 1
    ):
        raise ValueError("user_id must be a positive integer")
    if act_type_xmlid and activity_type_id is not None:
        raise ValueError("provide either act_type_xmlid or activity_type_id, not both")

    params: dict[str, Any] = {}
    if act_type_xmlid:
        params["act_type_xmlid"] = act_type_xmlid
    if activity_type_id is not None:
        params["activity_type_id"] = activity_type_id
    if date_deadline is not None:
        params["date_deadline"] = date_deadline
    if summary is not None:
        params["summary"] = summary
    if note is not None:
        params["note"] = note
    if user_id is not None:
        params["user_id"] = user_id
    return _call_public(model, "activity_schedule", ids, params, database)


@mcp.tool()
def archive_records(
    model: Annotated[str, Field(description="Technical name of the Odoo model to archive records from.")],
    ids: Annotated[list[int], Field(description="IDs of the records to archive.")],
    database: Database = None,
) -> object:
    """Archive records on a model with an active field, using its Odoo action_archive behavior."""
    if not model.strip():
        raise ValueError("model must not be empty")
    if not isinstance(ids, list) or not ids or any(
        not isinstance(record_id, int)
        or isinstance(record_id, bool)
        or record_id < 1
        for record_id in ids
    ):
        raise ValueError("ids must be a non-empty list of positive integers")
    return _call_public(model, "action_archive", ids, {}, database)


_TOOL_FUNCTIONS = {
    "config_info": config_info,
    "list_models": list_models,
    "get_model_fields": get_model_fields,
    "read_messages": read_messages,
    "post_message": post_message,
    "schedule_activity": schedule_activity,
    "archive_records": archive_records,
    "search_records": search_records,
    "read_record": read_record,
    "create_record": create_record,
    "update_record": update_record,
    "delete_record": delete_record,
    "exec": exec,
}
_registered_tool_names.update(_TOOL_FUNCTIONS)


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
