"""Unified Odoo client powered by odooly (Webclient, JSON-2, and JSON-RPC)."""

from __future__ import annotations

import logging
import threading
from typing import Any
from urllib.parse import quote, urljoin

import odooly
from odooly.exceptions import Error as OdoolyError, ServerError as OdoolyServerError
from odooly.service import Json2 as OdoolyJson2

from .config import InstanceConfig

LOGGER = logging.getLogger(__name__)

_CLIENT_CACHE: dict[tuple[Any, ...], odooly.Client] = {}
_CLIENT_CACHE_LOCK = threading.Lock()


class OdooError(RuntimeError):
    """Raised when an Odoo request fails."""


def clear_client_cache() -> None:
    """Clear cached odooly clients (used by tests and reconfiguration)."""
    with _CLIENT_CACHE_LOCK:
        _CLIENT_CACHE.clear()
        odooly.Env._cache.clear()


class _HeadlessOdoolyClient(odooly.Client):
    """Non-interactive odooly Client that never blocks waiting for terminal input."""

    def _authenticate_web(self, **kw: Any) -> dict[str, Any]:
        return {"uid": None}


def _format_server_error(exc: Exception) -> str:
    if isinstance(exc, OdoolyServerError) and exc.args:
        payload = exc.args[0]
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict):
                detail = data.get("message") or data.get("name")
                if detail:
                    return str(detail)
            if payload.get("message"):
                return str(payload["message"])
    return str(exc)


def _is_session_expired(exc: Exception) -> bool:
    text = str(exc)
    return "SessionExpiredException" in text or "Session expired" in text


def _resolve_database(instance: InstanceConfig, database: str | None) -> str:
    selected = database if database is not None else instance.database
    if not isinstance(selected, str) or not selected.strip():
        raise OdooError(
            "database is required for this request when config.yaml does not specify one"
        )
    return selected.strip()


def _create_odooly_client(instance: InstanceConfig, database: str) -> odooly.Client:
    """Connect an odooly Client using the best transport for the configured credentials & version."""
    if instance.session_id:
        return _HeadlessOdoolyClient(
            instance.url,
            db=database,
            user=instance.username,
            session_id=instance.session_id,
        )
    if instance.password:
        return _HeadlessOdoolyClient(
            instance.url,
            db=database,
            user=instance.username,
            password=instance.password,
        )
    if instance.api_key:
        if instance.version in ("19.0", "20.0"):
            return _HeadlessOdoolyClient(
                instance.url,
                db=database,
                user=instance.username,
                api_key=instance.api_key,
            )
        # Odoo 18: try Webclient (/web) first (works when a login password is provided in api_key),
        # and fall back to JSON-RPC (/jsonrpc) for Odoo 18 API keys.
        try:
            return _HeadlessOdoolyClient(
                instance.url,
                db=database,
                user=instance.username,
                password=instance.api_key,
            )
        except (OdoolyError, OdoolyServerError) as web_exc:
            LOGGER.debug("Odoo 18 Webclient auth failed, falling back to /jsonrpc: %s", web_exc)
            return _HeadlessOdoolyClient(
                f"{instance.url}/jsonrpc",
                db=database,
                user=instance.username,
                api_key=instance.api_key,
            )
    raise OdooError("Odoo authentication credentials are missing")


class OdooClient:
    """Unified Odoo client delegating transport, sessions, and protocols to odooly."""

    def __init__(self, instance: InstanceConfig):
        self.instance = instance

    def _cache_key(self, database: str) -> tuple[Any, ...]:
        return (
            self.instance.url,
            database,
            self.instance.version,
            self.instance.username,
            self.instance.api_key,
            self.instance.password,
            self.instance.session_id,
        )

    def _get_client(self, database: str, *, force_refresh: bool = False) -> odooly.Client:
        key = self._cache_key(database)
        with _CLIENT_CACHE_LOCK:
            if not force_refresh and key in _CLIENT_CACHE:
                return _CLIENT_CACHE[key]
            try:
                client = _create_odooly_client(self.instance, database)
            except OdooError:
                raise
            except (OdoolyError, OdoolyServerError, OSError, RuntimeError, ValueError) as exc:
                LOGGER.debug("Odoo connection failed: %s", exc)
                raise OdooError(f"Odoo authentication failed: {_format_server_error(exc)}") from exc
            _CLIENT_CACHE[key] = client
            return client

    def _execute(
        self,
        client: odooly.Client,
        model: str,
        method: str,
        args: list[Any],
        kwargs: dict[str, Any],
    ) -> object:
        env = client.env
        merged_kwargs = dict(kwargs)
        if env.context:
            call_ctx = merged_kwargs.get("context")
            if isinstance(call_ctx, dict):
                merged_kwargs["context"] = {**env.context, **call_ctx}
            elif call_ctx is None:
                merged_kwargs["context"] = dict(env.context)
        result = env._execute_kw(model, method, list(args), merged_kwargs)
        if method == "create" and isinstance(result, list) and len(result) == 1:
            return result[0]
        return result

    def _execute_with_retry(
        self,
        resolved_db: str,
        client: odooly.Client,
        model: str,
        method: str,
        args: list[Any],
        kwargs: dict[str, Any],
    ) -> object:
        try:
            return self._execute(client, model, method, args, kwargs)
        except (OdoolyError, OdoolyServerError) as exc:
            if _is_session_expired(exc) and not self.instance.session_id:
                refreshed = self._get_client(resolved_db, force_refresh=True)
                try:
                    return self._execute(refreshed, model, method, args, kwargs)
                except (OdoolyError, OdoolyServerError, OSError, RuntimeError) as retry_exc:
                    raise OdooError(
                        f"Odoo call {model}.{method} failed: {_format_server_error(retry_exc)}"
                    ) from retry_exc
            raise OdooError(
                f"Odoo call {model}.{method} failed: {_format_server_error(exc)}"
            ) from exc
        except (OSError, RuntimeError) as exc:
            raise OdooError(f"Odoo call {model}.{method} failed: {exc}") from exc

    def call(
        self,
        model: str,
        method: str,
        args: list | None = None,
        kwargs: dict | None = None,
        database: str | None = None,
    ) -> object:
        """Low-level RPC call forwarding raw positional args and kwargs to odooly.

        Used for standard ORM methods with fixed signatures (search_read, read,
        create, write, unlink, etc.). Use call_public for arbitrary/registry
        model methods that need Odoo 18 positional vs. Odoo 19/20 JSON-2 named
        parameter adaptation.
        """
        resolved_db = _resolve_database(self.instance, database)
        client = self._get_client(resolved_db)
        return self._execute_with_retry(
            resolved_db, client, model, method, list(args or []), dict(kwargs or {})
        )

    def call_public(
        self,
        model: str,
        method: str,
        ids: list[int] | None = None,
        params: dict | None = None,
        database: str | None = None,
        positional_parameters: tuple[str, ...] = (),
    ) -> object:
        """Call a public Odoo model method with transport-aware ids and params.

        Adapts record IDs and positional_parameters between Odoo 18 (/web,
        /jsonrpc) and Odoo 19/20 JSON-2 (all arguments passed by name).
        """
        # Odoo's server-side get_public_method already blocks '_' methods and
        # @api.private; fail fast client-side before opening an RPC round-trip.
        if method.startswith("_"):
            raise OdooError("private Odoo methods cannot be called")
        parameters = dict(params or {})
        if "ids" in parameters:
            raise OdooError("pass record IDs using the ids argument")
        resolved_db = _resolve_database(self.instance, database)
        client = self._get_client(resolved_db)
        is_json2 = isinstance(getattr(client.env, "_execute_kw", None), OdoolyJson2)
        if is_json2:
            if ids is not None:
                parameters["ids"] = ids
            args: list[Any] = []
        else:
            args = [ids] if ids is not None else []
            for name in positional_parameters:
                if name not in parameters:
                    raise OdooError(f"missing positional parameter {name!r} for {model}.{method}")
                args.append(parameters.pop(name))
        return self._execute_with_retry(resolved_db, client, model, method, args, parameters)

    def fetch_page_html(
        self,
        path: str = "/",
        website_id: int | None = None,
        database: str | None = None,
    ) -> str:
        """Fetch rendered website HTML through the authenticated odooly Webclient session.

        Why this exists: Odoo's ir.ui.view.render_public_asset rejects private
        views such as website.layout, and header/footer slots are composed
        dynamically via QWeb <t t-call> and <t t-if> (e.g. is_view_active).
        Fetching the live page over the /web session lets Odoo evaluate the
        full layout and emit data-oe-model / data-oe-id / data-oe-xpath editor
        branding without reimplementing a QWeb evaluator in Python.

        An authenticated /web session (password or session_id) is required
        because Odoo API keys only authenticate stateless RPC (/jsonrpc or
        /json/2) and do not issue a /web session_id cookie for frontend GETs.
        """
        resolved_db = _resolve_database(self.instance, database)
        client = self._get_client(resolved_db)
        if not getattr(client, "web", None) or not getattr(client, "_session_uid", None):
            raise OdooError("fetching rendered website HTML requires an odooly Webclient (/web) session")
        normalized = "/" + str(path or "/").lstrip("/")
        if website_id is not None:
            target_path = f"/website/force/{int(website_id)}?path={quote(normalized, safe='/')}"
        else:
            target_path = normalized
        url = urljoin(f"{self.instance.url}/", target_path.lstrip("/"))
        try:
            body = client._http.request(url, method="GET")
        except (OdoolyError, OdoolyServerError, OSError, RuntimeError) as exc:
            raise OdooError(f"Odoo page fetch failed for {normalized!r}: {_format_server_error(exc)}") from exc
        if isinstance(body, bytes):
            return body.decode("utf-8", errors="replace")
        return str(body)
