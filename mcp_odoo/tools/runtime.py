"""Lazy access to server runtime services used by tool modules."""

from typing import Any


def config():
    """Return the active server configuration without creating an import cycle."""
    from .. import server

    return server._cfg()


def call(*args: Any, **kwargs: Any) -> object:
    from .. import server

    return server._call(*args, **kwargs)


def call_public(*args: Any, **kwargs: Any) -> object:
    from .. import server

    return server._call_public(*args, **kwargs)


def fetch_page_html(*args: Any, **kwargs: Any) -> str:
    from .. import server

    return server._fetch_page_html(*args, **kwargs)
