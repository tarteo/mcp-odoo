import json
import logging
import xmlrpc.client
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPSConnection
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .config import InstanceConfig

LOGGER = logging.getLogger(__name__)
RPC_TIMEOUT = 30


class OdooError(RuntimeError):
    """Raised when an Odoo RPC call fails."""


class _TimeoutTransport(xmlrpc.client.Transport):
    def make_connection(self, host: str) -> HTTPConnection:
        connection = super().make_connection(host)
        connection.timeout = RPC_TIMEOUT
        return connection


class _TimeoutSafeTransport(xmlrpc.client.SafeTransport):
    def make_connection(self, host: str) -> HTTPSConnection:
        connection = super().make_connection(host)
        connection.timeout = RPC_TIMEOUT
        return connection


class LegacyRpcAdapter:
    """Odoo XML-RPC API used by Odoo 18 and 19."""

    def __init__(self, instance: InstanceConfig):
        self.instance = instance

    def call(
        self,
        model: str,
        method: str,
        args: list,
        kwargs: dict,
        database: str | None = None,
    ) -> object:
        database = _resolve_database(self.instance, database)
        common_url = f"{self.instance.url}/xmlrpc/2/common"
        object_url = f"{self.instance.url}/xmlrpc/2/object"
        transport = _TimeoutSafeTransport() if self.instance.url.startswith("https:") else _TimeoutTransport()
        try:
            with xmlrpc.client.ServerProxy(
                common_url, transport=transport, allow_none=True, use_builtin_types=True
            ) as common:
                user_id = common.authenticate(
                    database,
                    self.instance.username,
                    self.instance.api_key,
                    {},
                )
            if not user_id:
                raise OdooError("Odoo authentication failed")
            with xmlrpc.client.ServerProxy(
                object_url, transport=transport, allow_none=True, use_builtin_types=True
            ) as objects:
                result = objects.execute_kw(
                    database,
                    user_id,
                    self.instance.api_key,
                    model,
                    method,
                    args,
                    kwargs,
                )
            if method == "create" and isinstance(result, list) and len(result) == 1:
                return result[0]
            return result
        except OdooError:
            raise
        except (OSError, xmlrpc.client.Error) as exc:
            LOGGER.debug("Odoo XML-RPC call failed: %s", exc)
            raise OdooError(f"Odoo XML-RPC call failed: {exc}") from exc

    def call_public(
        self,
        model: str,
        method: str,
        ids: list[int] | None,
        params: dict,
        database: str | None = None,
        legacy_positional_parameters: tuple[str, ...] = (),
    ) -> object:
        if method.startswith("_"):
            raise OdooError("private Odoo methods cannot be called")
        parameters = dict(params)
        args = [ids] if ids is not None else []
        for name in legacy_positional_parameters:
            if name not in parameters:
                raise OdooError(f"missing positional parameter {name!r} for {model}.{method}")
            args.append(parameters.pop(name))
        return self.call(
            model,
            method,
            args,
            parameters,
            database=database,
        )


@dataclass(frozen=True, slots=True)
class _Json2Method:
    parameters: tuple[str, ...]


class Json2Adapter:
    """Odoo JSON-2 API used by Odoo 20."""

    _METHODS = {
        "search": _Json2Method(("domain", "offset", "limit", "order")),
        "search_read": _Json2Method(("domain", "fields", "offset", "limit", "order")),
        "read": _Json2Method(("ids", "fields")),
        "create": _Json2Method(("vals_list",)),
        "write": _Json2Method(("ids", "vals")),
        "unlink": _Json2Method(("ids",)),
        "message_post": _Json2Method(("ids",)),
        "fields_get": _Json2Method(("allfields", "attributes")),
    }

    def __init__(self, instance: InstanceConfig):
        self.instance = instance

    def call(
        self,
        model: str,
        method: str,
        args: list,
        kwargs: dict,
        database: str | None = None,
    ) -> object:
        parameters = dict(kwargs)
        method_spec = self._METHODS.get(method)
        if method_spec is None:
            if args:
                raise OdooError(
                    "Odoo JSON-2 requires named parameters for arbitrary methods"
                )
        else:
            for key, value in zip(method_spec.parameters, args):
                parameters.setdefault(key, value)

        return self._request(model, method, parameters, database=database)

    def call_public(
        self,
        model: str,
        method: str,
        ids: list[int] | None,
        params: dict,
        database: str | None = None,
        legacy_positional_parameters: tuple[str, ...] = (),
    ) -> object:
        if method.startswith("_"):
            raise OdooError("private Odoo methods cannot be called")
        if "ids" in params:
            raise OdooError("pass record IDs using the ids argument")
        # JSON-2 accepts named parameters, so legacy positional metadata is not applied here.
        parameters = dict(params)
        if ids is not None:
            parameters["ids"] = ids
        return self._request(model, method, parameters, database=database)

    def _request(
        self,
        model: str,
        method: str,
        parameters: dict,
        database: str | None = None,
    ) -> object:
        database = _resolve_database(self.instance, database)
        url = (
            f"{self.instance.url}/json/2/{quote(model, safe='')}/"
            f"{quote(method, safe='')}"
        )
        request = Request(
            url,
            data=json.dumps(parameters).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.instance.api_key}",
                "X-Odoo-Database": database,
                "Content-Type": "application/json",
                "User-Agent": "mcp-odoo",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=RPC_TIMEOUT) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise OdooError(f"Odoo JSON-2 request failed ({exc.code}): {detail}") from exc
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise OdooError(f"Odoo JSON-2 request failed: {exc}") from exc

        if method == "create" and isinstance(result, list) and len(result) == 1:
            return result[0]
        return result


def adapter_for(instance: InstanceConfig) -> LegacyRpcAdapter | Json2Adapter:
    if instance.version in ("18.0", "19.0"):
        return LegacyRpcAdapter(instance)
    if instance.version == "20.0":
        return Json2Adapter(instance)
    raise OdooError(f"unsupported configured Odoo version: {instance.version}")


def _resolve_database(instance: InstanceConfig, database: str | None) -> str:
    selected = database if database is not None else instance.database
    if not isinstance(selected, str) or not selected.strip():
        raise OdooError(
            "database is required for this request when config.yaml does not specify one"
        )
    return selected.strip()


class OdooClient:
    def __init__(self, instance: InstanceConfig):
        self.adapter = adapter_for(instance)

    def call(
        self,
        model: str,
        method: str,
        args: list | None = None,
        kwargs: dict | None = None,
        database: str | None = None,
    ) -> object:
        return self.adapter.call(
            model, method, args or [], kwargs or {}, database=database
        )

    def call_public(
        self,
        model: str,
        method: str,
        ids: list[int] | None = None,
        params: dict | None = None,
        database: str | None = None,
        legacy_positional_parameters: tuple[str, ...] = (),
    ) -> object:
        return self.adapter.call_public(
            model,
            method,
            ids,
            params or {},
            database=database,
            legacy_positional_parameters=legacy_positional_parameters,
        )
