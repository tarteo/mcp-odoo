"""Built-in tools shared by every supported Odoo version."""

from typing import Annotated, Any

from pydantic import Field

from . import odoo_versions, tool_name
from .runtime import call, call_public, config

Database = Annotated[
    str | None,
    Field(
        description=(
            "Target Odoo database; required when no default is configured and "
            "overrides a configured default."
        )
    ),
]


_cfg = config
_call = call
_call_public = call_public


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


@tool_name("config_info")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("list_models")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("get_model_fields")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("search_records")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("read_record")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("create_record")
@odoo_versions("18.0", "19.0", "20.0")
def create_record(
    model: str,
    values: dict[str, Any],
    database: Database = None,
) -> int:
    """Create a record and return its new Odoo ID."""
    return _call(model, "create", [[values]], database=database)


@tool_name("update_record")
@odoo_versions("18.0", "19.0", "20.0")
def update_record(
    model: str,
    record_id: int,
    values: dict[str, Any],
    database: Database = None,
) -> bool:
    """Update a record using Odoo field names and values."""
    return _call(model, "write", [[record_id], values], database=database)


@tool_name("delete_record")
@odoo_versions("18.0", "19.0", "20.0")
def delete_record(
    model: str,
    record_id: int,
    database: Database = None,
) -> bool:
    """Permanently delete a record from Odoo."""
    return _call(model, "unlink", [[record_id]], database=database)


@tool_name("exec")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("read_messages")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("post_message")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("schedule_activity")
@odoo_versions("18.0", "19.0", "20.0")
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


@tool_name("archive_records")
@odoo_versions("18.0", "19.0", "20.0")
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




COMMON_TOOLS = (
    config_info,
    list_models,
    get_model_fields,
    read_messages,
    post_message,
    schedule_activity,
    archive_records,
    search_records,
    read_record,
    create_record,
    update_record,
    delete_record,
    exec,
)
