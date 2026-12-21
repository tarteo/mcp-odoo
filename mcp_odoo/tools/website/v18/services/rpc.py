"""Odoo RPC transport wrappers, record reading, and editor concurrency locks."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any

from mcp_odoo.tools.runtime import call as _runtime_call
from mcp_odoo.tools.runtime import call_public as _runtime_call_public
from mcp_odoo.tools.runtime import config as _runtime_config

from ..api import WebsiteError

_EDITOR_LOCKS: dict[tuple[int, str], threading.Lock] = {}
_EDITOR_LOCKS_GUARD = threading.Lock()


def cfg():
    return _runtime_config()


def call(*args: Any, **kwargs: Any) -> Any:
    return _runtime_call(*args, **kwargs)


def call_public(*args: Any, **kwargs: Any) -> Any:
    return _runtime_call_public(*args, **kwargs)


def call_ui_void(*args: Any, **kwargs: Any) -> None:
    """Call a void Odoo UI method, ignoring legacy None-marshalling transport errors."""
    try:
        call_public(*args, **kwargs)
    except RuntimeError as exc:
        if "cannot marshal None" not in str(exc):
            raise


def resolved_database(database: str | None) -> str:
    resolved = database or cfg().instance.database
    if not resolved:
        raise WebsiteError("database is required for website API operations")
    return resolved


def m2o_id(value: object) -> int | None:
    if isinstance(value, (list, tuple)) and value:
        return int(value[0])
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def read_one(model: str, record_id: int, fields: list[str], database: str | None) -> dict:
    records = call(model, "read", [[record_id]], {"fields": fields}, database)
    if not isinstance(records, list) or not records:
        raise ValueError(f"{model} record {record_id} was not found")
    return records[0]


@contextmanager
def editor_lock(website_id: int, page_url: str, _database: str | None):
    """Serialize editor work, including equivalent database argument forms."""
    key = (website_id, page_url)
    with _EDITOR_LOCKS_GUARD:
        lock = _EDITOR_LOCKS.setdefault(key, threading.Lock())
    with lock:
        yield
