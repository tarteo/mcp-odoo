import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from odooly.exceptions import Error as OdoolyError, ServerError as OdoolyServerError
from odooly.service import Json2 as OdoolyJson2

from mcp_odoo.config import ALWAYS_AVAILABLE_TOOLS, ConfigError, parse_config
from mcp_odoo.odoo_client import OdooClient, OdooError, clear_client_cache
from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.server import (
    activate_language,
    archive_records,
    configure,
    create_record,
    database_model_records_resource,
    exec as exec_method,
    mcp,
    record_resource,
    schedule_activity,
    search_records,
)


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_client_cache()
        self.instance = {
            "url": "https://odoo.example.com",
            "database": "main",
            "username": "mcp-user",
            "api_key": "secret",
            "version": "20.0",
            "whitelist": [],
        }

    def config(self, whitelist: list[str] | None = None, version: str | None = None):
        values = {**self.instance, "whitelist": whitelist or []}
        if version:
            values["version"] = version
        return parse_config(values, Path("/tmp/config.yaml"))

    def test_only_whitelisted_tools_and_always_available_tools_are_registered(self) -> None:
        whitelist = ["search_records", "post_message", "exec"]
        configure(self.config(whitelist))
        names = set(mcp._tool_manager._tools)
        self.assertEqual(names, ALWAYS_AVAILABLE_TOOLS | set(whitelist))
        self.assertEqual(len(mcp._resource_manager._templates), 6)

    def test_registered_method_tool_uses_registry_metadata_and_dispatches(self) -> None:
        configure(self.config(["sale.order.action_confirm"], version="18.0"))
        tool = mcp._tool_manager._tools["odoo_sale_order_action_confirm"]

        self.assertIn("Confirm selected quotations or sales orders", tool.description)
        self.assertEqual(
            tool.parameters["properties"]["ids"]["items"]["type"],
            "integer",
        )
        self.assertEqual(
            tool.parameters["properties"]["ids"]["description"],
            "IDs of the sales orders to confirm.",
        )
        self.assertIn("ids", tool.parameters["required"])
        self.assertNotIn("database", tool.parameters["required"])
        self.assertIn("database", tool.parameters["properties"])

        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call_public.return_value = True
            result = tool.fn(ids=[7, 8], database="staging")

        self.assertIs(result, True)
        client.assert_called_once_with(
            self.config(["sale.order.action_confirm"], version="18.0").instance
        )
        client.return_value.call_public.assert_called_once_with(
            "sale.order", "action_confirm", [7, 8], {}, database="staging"
        )

    def test_registered_create_tool_passes_positioned_parameters_positionally(self) -> None:
        configure(self.config(["portal.share.create"], version="18.0"))
        tool = mcp._tool_manager._tools["odoo_portal_share_create"]
        vals_list = [
            {
                "res_model": "project.task",
                "res_id": 42,
                "partner_ids": [[6, 0, [8]]],
            }
        ]
        fake_client = MagicMock()
        fake_client.env.context = {}
        fake_client.env._execute_kw.return_value = [12]

        with patch("mcp_odoo.odoo_client._HeadlessOdoolyClient", return_value=fake_client):
            result = tool.fn(vals_list=vals_list)

        self.assertEqual(result, 12)
        self.assertEqual(
            fake_client.env._execute_kw.call_args.args,
            ("portal.share", "create", [vals_list], {}),
        )

    def test_project_task_create_and_write_tools_dispatch_registry_parameters(self) -> None:
        configure(
            self.config(["project.task.create", "project.task.write"], version="18.0")
        )
        create_tool = mcp._tool_manager._tools["odoo_project_task_create"]
        write_tool = mcp._tool_manager._tools["odoo_project_task_write"]
        vals_list = [{"name": "Prepare report", "project_id": 5}]
        vals = {"priority": "1"}

        with patch("mcp_odoo.server.OdooClient") as client:
            create_tool.fn(vals_list=vals_list)
            write_tool.fn(ids=[42], vals=vals)

        calls = client.return_value.call_public.call_args_list
        self.assertEqual(
            calls[0].args,
            ("project.task", "create", None, {"vals_list": vals_list}),
        )
        self.assertEqual(
            calls[0].kwargs,
            {"database": None, "positional_parameters": ("vals_list",)},
        )
        self.assertEqual(
            calls[1].args,
            ("project.task", "write", [42], {"vals": vals}),
        )

    def test_reconfigure_removes_method_tools_not_in_the_whitelist(self) -> None:
        configure(self.config(["sale.order.action_confirm"], version="18.0"))
        configure(self.config())
        self.assertNotIn("odoo_sale_order_action_confirm", mcp._tool_manager._tools)

    def test_custom_method_spec_generates_a_tool(self) -> None:
        with TemporaryDirectory() as directory:
            registry_path = Path(directory) / "mycustom.yaml"
            registry_path.write_text(
                """sale.order.custom_operation:
  description: Run a custom operation.
  parameters:
    ids:
      type: array
      items:
        type: integer
    note:
      type: string
      required: false
""",
                encoding="utf-8",
            )
            values = {
                **self.instance,
                "whitelist": ["sale.order.custom_operation"],
                "registry": [str(registry_path)],
            }
            configure(parse_config(values, Path("/tmp/config.yaml")))
            tool = mcp._tool_manager._tools["odoo_sale_order_custom_operation"]

            self.assertNotIn("note", tool.parameters["required"])
            with patch("mcp_odoo.server.OdooClient") as client:
                client.return_value.call_public.return_value = "done"
                result = tool.fn(ids=[12], note="reviewed")
                tool.fn(ids=[12], note=None)

            self.assertEqual(result, "done")
            self.assertEqual(
                client.return_value.call_public.call_args_list[0].args,
                (
                    "sale.order",
                    "custom_operation",
                    [12],
                    {"note": "reviewed"},
                ),
            )
            self.assertEqual(
                client.return_value.call_public.call_args_list[1].args,
                (
                    "sale.order",
                    "custom_operation",
                    [12],
                    {},
                ),
            )

    def test_reconfigure_removes_tools_not_in_the_new_whitelist(self) -> None:
        configure(self.config(["create_record", "delete_record"]))
        configure(self.config(["read_record"]))
        self.assertEqual(set(mcp._tool_manager._tools), ALWAYS_AVAILABLE_TOOLS | {"read_record"})

    def test_reconfigure_selects_versioned_implementation_for_shared_tool_name(self) -> None:
        @tool_name("search_records")
        @odoo_versions("18.0")
        def search_records_18() -> str:
            return "18.0"

        @tool_name("search_records")
        @odoo_versions("20.0")
        def search_records_20() -> str:
            return "20.0"

        try:
            with patch(
                "mcp_odoo.server.BUILTIN_TOOLS",
                (search_records_18, search_records_20),
            ):
                configure(self.config(["search_records"], version="18.0"))
                self.assertIs(
                    mcp._tool_manager._tools["search_records"].fn,
                    search_records_18,
                )

                configure(self.config(["search_records"], version="20.0"))
                self.assertIs(
                    mcp._tool_manager._tools["search_records"].fn,
                    search_records_20,
                )
        finally:
            configure(self.config())

    def test_unwhitelisted_tool_is_not_registered(self) -> None:
        configure(self.config())
        self.assertNotIn("create_record", mcp._tool_manager._tools)

    def test_allowed_mutation_uses_the_single_configured_connection(self) -> None:
        configure(self.config(["create_record"]))
        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call.return_value = 7
            result = create_record("res.partner", {"name": "Example"})
        self.assertEqual(result, 7)
        client.assert_called_once_with(self.config(["create_record"]).instance)

    def test_request_database_is_used_when_no_database_is_configured(self) -> None:
        values = {**self.instance, "whitelist": []}
        values.pop("database")
        config = parse_config(values, Path("/tmp/config.yaml"))
        configure(config)

        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call.return_value = [{"name": "Example"}]
            result = search_records(
                "res.partner", fields=["name"], database="development"
            )

        self.assertEqual(result, [{"name": "Example"}])
        client.assert_called_once_with(config.instance)
        client.return_value.call.assert_called_once_with(
            "res.partner",
            "search_read",
            [[]],
            {"fields": ["name"], "limit": 20, "offset": 0},
            database="development",
        )

    def test_request_database_is_required_when_no_default_is_configured(self) -> None:
        values = dict(self.instance)
        values.pop("database")
        configure(parse_config(values, Path("/tmp/config.yaml")))

        with self.assertRaisesRegex(OdooError, "database is required"):
            search_records("res.partner", fields=["name"])

    def test_database_qualified_resource_uses_requested_database(self) -> None:
        values = {**self.instance, "whitelist": ["search_records"]}
        values.pop("database")
        configure(parse_config(values, Path("/tmp/config.yaml")))

        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call.side_effect = [[], [{"id": 7}]]
            result = database_model_records_resource("development", "res.partner")

        self.assertEqual(result, [{"id": 7}])
        self.assertEqual(len(client.return_value.call.call_args_list), 2)
        client.return_value.call.assert_called_with(
            "res.partner",
            "search_read",
            [[]],
            {"fields": None, "limit": 20, "offset": 0},
            database="development",
        )

    def test_generic_activity_tool_calls_the_mixin_method_for_the_requested_model(self) -> None:
        configure(self.config(["schedule_activity"]))
        tool = mcp._tool_manager._tools["schedule_activity"]

        self.assertIn("model", tool.parameters["required"])
        self.assertIn("ids", tool.parameters["required"])
        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call_public.return_value = [31]
            result = schedule_activity(
                "crm.lead",
                [7, 8],
                act_type_xmlid="mail.mail_activity_data_call",
                date_deadline="2026-11-10",
                summary="Call about the proposal",
                user_id=4,
            )

        self.assertEqual(result, [31])
        client.assert_called_once_with(self.config(["schedule_activity"]).instance)
        client.return_value.call_public.assert_called_once_with(
            "crm.lead",
            "activity_schedule",
            [7, 8],
            {
                "act_type_xmlid": "mail.mail_activity_data_call",
                "date_deadline": "2026-11-10",
                "summary": "Call about the proposal",
                "user_id": 4,
            },
        )

    def test_generic_activity_tool_rejects_conflicting_activity_type_selectors(self) -> None:
        configure(self.config(["schedule_activity"]))
        with self.assertRaisesRegex(ValueError, "either act_type_xmlid or activity_type_id"):
            schedule_activity(
                "project.task",
                [9],
                act_type_xmlid="mail.mail_activity_data_todo",
                activity_type_id=2,
            )

    def test_generic_archive_tool_calls_base_action_on_requested_model(self) -> None:
        configure(self.config(["archive_records"]))
        tool = mcp._tool_manager._tools["archive_records"]

        self.assertIn("model", tool.parameters["required"])
        self.assertIn("ids", tool.parameters["required"])
        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call_public.return_value = True
            result = archive_records("res.partner", [11, 12])

        self.assertIs(result, True)
        client.assert_called_once_with(self.config(["archive_records"]).instance)
        client.return_value.call_public.assert_called_once_with(
            "res.partner", "action_archive", [11, 12], {}
        )

    def test_generic_activate_language_tool_runs_base_language_install_wizard(self) -> None:
        configure(self.config(["activate_language"]))
        tool = mcp._tool_manager._tools["activate_language"]

        self.assertIn("languages", tool.parameters["required"])
        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call.side_effect = [
                [{"id": 12, "name": "French / Français", "code": "fr_FR", "url_code": "fr", "active": False}],
                [{"id": 15, "name": "Dutch / Nederlands", "code": "nl_NL", "url_code": "nl", "active": False}],
                99,
                [
                    {"id": 12, "name": "French / Français", "code": "fr_FR", "url_code": "fr", "active": True},
                    {"id": 15, "name": "Dutch / Nederlands", "code": "nl_NL", "url_code": "nl", "active": True},
                ],
            ]
            client.return_value.call_public.return_value = {"type": "ir.actions.client"}
            result = activate_language(["fr_FR", 15], overwrite=False, database="staging")

        self.assertEqual(result["wizard_id"], 99)
        self.assertFalse(result["overwrite"])
        self.assertEqual(
            [lang["code"] for lang in result["languages"]],
            ["fr_FR", "nl_NL"],
        )
        self.assertTrue(all(lang["active"] for lang in result["languages"]))
        calls = client.return_value.call.call_args_list
        self.assertEqual(
            calls[0].args,
            ("res.lang", "search_read", [[("code", "=", "fr_FR")]], {"fields": ["id", "name", "code", "url_code", "active"], "limit": 5, "context": {"active_test": False}}),
        )
        self.assertEqual(
            calls[2].args,
            ("base.language.install", "create", [[{"lang_ids": [[6, 0, [12, 15]]], "overwrite": False}]], {"context": {"active_test": False}}),
        )
        client.return_value.call_public.assert_called_once_with(
            "base.language.install",
            "lang_install",
            [99],
            {"context": {"active_test": False}},
            database="staging",
        )

    def test_generic_activate_language_tool_validates_inputs(self) -> None:
        configure(self.config(["activate_language"]))
        with self.assertRaisesRegex(ValueError, "non-empty"):
            activate_language([])
        with self.assertRaisesRegex(ValueError, "non-empty"):
            activate_language(True)
        with self.assertRaisesRegex(ValueError, "language code, name, or positive integer ID"):
            activate_language([True])
        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call.return_value = []
            with self.assertRaisesRegex(ValueError, "was not found"):
                activate_language("xx_XX")

    def test_exec_calls_public_method_with_ids_and_named_parameters(self) -> None:
        configure(self.config(["exec"]))
        with patch("mcp_odoo.server.OdooClient") as client:
            client.return_value.call_public.return_value = True
            result = exec_method("sale.order", "action_confirm", [7], {"context": {"lang": "en_US"}})

        self.assertIs(result, True)
        client.assert_called_once_with(self.config(["exec"]).instance)
        client.return_value.call_public.assert_called_once_with(
            "sale.order", "action_confirm", [7], {"context": {"lang": "en_US"}}
        )

    def test_exec_rejects_private_methods_and_reserved_ids_parameter(self) -> None:
        configure(self.config(["exec"]))
        with self.assertRaisesRegex(ValueError, "private"):
            exec_method("sale.order", "_private_method")
        with self.assertRaisesRegex(ValueError, "ids argument"):
            exec_method("sale.order", "action_confirm", params={"ids": [7]})

    def test_resources_require_the_corresponding_whitelisted_tool(self) -> None:
        configure(self.config())
        with self.assertRaisesRegex(ConfigError, "resource access requires 'read_record'"):
            record_resource("res.partner", "7")

    def test_odooly_client_uses_json2_api_key_for_odoo_19_and_20(self) -> None:
        instance = self.config(version="20.0").instance
        fake_client = MagicMock()
        fake_client.env.context = {"lang": "en_US"}
        json2_exec = MagicMock(spec=OdoolyJson2, return_value=[{"id": 7}])
        fake_client.env._execute_kw = json2_exec

        with patch("mcp_odoo.odoo_client._HeadlessOdoolyClient", return_value=fake_client) as ctor:
            result = OdooClient(instance).call(
                "res.partner",
                "search_read",
                [[]],
                {"fields": ["name"], "limit": 4},
            )

        self.assertEqual(result, [{"id": 7}])
        ctor.assert_called_once_with(
            "https://odoo.example.com",
            db="main",
            user="mcp-user",
            api_key="secret",
        )
        self.assertEqual(
            json2_exec.call_args.args,
            (
                "res.partner",
                "search_read",
                [[]],
                {"fields": ["name"], "limit": 4, "context": {"lang": "en_US"}},
            ),
        )

    def test_odooly_client_uses_request_database_when_configured_database_is_absent(self) -> None:
        values = dict(self.instance)
        values.pop("database")
        instance = parse_config(values, Path("/tmp/config.yaml")).instance
        fake_client = MagicMock()
        fake_client.env.context = {}
        fake_client.env._execute_kw.return_value = []

        with patch("mcp_odoo.odoo_client._HeadlessOdoolyClient", return_value=fake_client) as ctor:
            OdooClient(instance).call("res.partner", "search", [[]], {}, database="development")

        self.assertEqual(ctor.call_args.kwargs["db"], "development")

    def test_odooly_client_requires_database_when_config_has_no_default(self) -> None:
        values = dict(self.instance)
        values.pop("database")
        instance = parse_config(values, Path("/tmp/config.yaml")).instance

        with self.assertRaisesRegex(OdooError, "database is required"):
            OdooClient(instance).call("res.partner", "search", [[]], {})

    def test_odooly_client_json2_public_call_keeps_ids_and_params_named(self) -> None:
        instance = self.config(version="20.0").instance
        fake_client = MagicMock()
        fake_client.env.context = {}
        json2_exec = MagicMock(spec=OdoolyJson2, return_value=[12])
        fake_client.env._execute_kw = json2_exec
        vals_list = [{"res_model": "project.task", "res_id": 42, "partner_ids": [[6, 0, [8]]]}]

        with patch("mcp_odoo.odoo_client._HeadlessOdoolyClient", return_value=fake_client):
            result = OdooClient(instance).call_public(
                "portal.share",
                "create",
                None,
                {"vals_list": vals_list},
                positional_parameters=("vals_list",),
            )
            action = OdooClient(instance).call_public(
                "sale.order", "action_confirm", [7], {"context": {"lang": "en_US"}}
            )

        self.assertEqual(result, 12)
        self.assertEqual(action, [12])
        self.assertEqual(
            json2_exec.call_args_list[0].args,
            ("portal.share", "create", [], {"vals_list": vals_list}),
        )
        self.assertEqual(
            json2_exec.call_args_list[1].args,
            ("sale.order", "action_confirm", [], {"ids": [7], "context": {"lang": "en_US"}}),
        )

    def test_odooly_client_odoo_18_tries_web_then_falls_back_to_jsonrpc(self) -> None:
        instance = self.config(version="18.0").instance
        fake_client = MagicMock()
        fake_client.env.context = {}
        fake_client.env._execute_kw.return_value = [7]

        with patch(
            "mcp_odoo.odoo_client._HeadlessOdoolyClient",
            side_effect=[OdoolyError("Invalid username or password"), fake_client],
        ) as ctor:
            result = OdooClient(instance).call(
                "res.partner", "create", [[{"name": "Example"}]], {}
            )

        self.assertEqual(result, 7)
        self.assertEqual(ctor.call_count, 2)
        self.assertEqual(ctor.call_args_list[0].args, ("https://odoo.example.com",))
        self.assertEqual(ctor.call_args_list[0].kwargs["password"], "secret")
        self.assertEqual(ctor.call_args_list[1].args, ("https://odoo.example.com/jsonrpc",))
        self.assertEqual(ctor.call_args_list[1].kwargs["api_key"], "secret")

    def test_odooly_client_supports_password_and_session_id_and_retries_expired_session(self) -> None:
        pw_instance = parse_config(
            {
                "url": "https://odoo.example.com",
                "database": "main",
                "username": "admin",
                "password": "pw",
                "version": "18.0",
                "whitelist": [],
            },
            Path("/tmp/config.yaml"),
        ).instance
        stale_client = MagicMock()
        stale_client.env.context = {}
        stale_client.env._execute_kw.side_effect = OdoolyServerError(
            {"message": "Odoo Session Expired", "data": {"name": "odoo.http.SessionExpiredException"}}
        )
        fresh_client = MagicMock()
        fresh_client.env.context = {}
        fresh_client.env._execute_kw.return_value = True

        with patch(
            "mcp_odoo.odoo_client._HeadlessOdoolyClient",
            side_effect=[stale_client, fresh_client],
        ) as ctor:
            result = OdooClient(pw_instance).call_public(
                "sale.order", "action_confirm", [7, 8], {"context": {"lang": "en_US"}}
            )

        self.assertIs(result, True)
        self.assertEqual(ctor.call_count, 2)
        self.assertEqual(ctor.call_args_list[0].kwargs["password"], "pw")
        self.assertEqual(
            fresh_client.env._execute_kw.call_args.args,
            ("sale.order", "action_confirm", [[7, 8]], {"context": {"lang": "en_US"}}),
        )

        clear_client_cache()
        sid_instance = parse_config(
            {
                "url": "https://odoo.example.com",
                "database": "main",
                "session_id": "sess_xyz",
                "version": "18.0",
                "whitelist": [],
            },
            Path("/tmp/config.yaml"),
        ).instance
        with patch("mcp_odoo.odoo_client._HeadlessOdoolyClient", return_value=fresh_client) as ctor:
            OdooClient(sid_instance).call("res.partner", "search", [[]], {})
        self.assertEqual(ctor.call_args.kwargs["session_id"], "sess_xyz")

    def test_fetch_page_html_requires_authenticated_web_session(self) -> None:
        api_instance = self.config(version="18.0").instance
        jsonrpc_client = MagicMock()
        jsonrpc_client.web = MagicMock()  # odooly sets .web even on /jsonrpc HTTP clients
        jsonrpc_client._session_uid = None
        with patch("mcp_odoo.odoo_client._HeadlessOdoolyClient", return_value=jsonrpc_client):
            with self.assertRaisesRegex(OdooError, "Webclient \\(/web\\) session"):
                OdooClient(api_instance).fetch_page_html("/", website_id=1)

        clear_client_cache()
        web_client = MagicMock()
        web_client.web = MagicMock()
        web_client._session_uid = 2
        web_client._http.request.return_value = b"<html><body>ok</body></html>"
        with patch("mcp_odoo.odoo_client._HeadlessOdoolyClient", return_value=web_client):
            html = OdooClient(api_instance).fetch_page_html("/about", website_id=1)
        self.assertEqual(html, "<html><body>ok</body></html>")


if __name__ == "__main__":
    unittest.main()
