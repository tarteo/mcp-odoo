import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from mcp_odoo.config import ALWAYS_AVAILABLE_TOOLS, ConfigError, parse_config
from mcp_odoo.odoo_client import Json2Adapter, LegacyRpcAdapter, OdooError, adapter_for
from mcp_odoo.tools import odoo_versions, tool_name
from mcp_odoo.server import (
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
        common = MagicMock()
        common.__enter__.return_value.authenticate.return_value = 1
        objects = MagicMock()
        objects.__enter__.return_value.execute_kw.return_value = [12]

        with patch(
            "mcp_odoo.odoo_client.xmlrpc.client.ServerProxy",
            side_effect=[common, objects],
        ):
            result = tool.fn(vals_list=vals_list)

        self.assertEqual(result, 12)
        self.assertEqual(
            objects.__enter__.return_value.execute_kw.call_args.args[4:],
            ("create", [vals_list], {}),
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

    def test_json2_maps_rpc_arguments_to_http_request(self) -> None:
        instance = self.config().instance
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"[{\"id\": 7}]"

        with patch("mcp_odoo.odoo_client.urlopen", return_value=response) as open_url:
            result = Json2Adapter(instance).call(
                "res.partner",
                "search_read",
                [[]],
                {"fields": ["name"], "limit": 4},
            )

        request = open_url.call_args.args[0]
        self.assertEqual(result, [{"id": 7}])
        self.assertEqual(
            request.full_url,
            "https://odoo.example.com/json/2/res.partner/search_read",
        )
        self.assertEqual(
            json.loads(request.data),
            {"domain": [], "fields": ["name"], "limit": 4},
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertEqual(request.get_header("X-odoo-database"), "main")

    def test_json2_uses_request_database_when_configured_database_is_absent(self) -> None:
        values = dict(self.instance)
        values.pop("database")
        instance = parse_config(values, Path("/tmp/config.yaml")).instance
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"[]"

        with patch("mcp_odoo.odoo_client.urlopen", return_value=response) as open_url:
            Json2Adapter(instance).call(
                "res.partner", "search", [[]], {}, database="development"
            )

        request = open_url.call_args.args[0]
        self.assertEqual(request.get_header("X-odoo-database"), "development")

    def test_json2_requires_database_when_config_has_no_default(self) -> None:
        values = dict(self.instance)
        values.pop("database")
        instance = parse_config(values, Path("/tmp/config.yaml")).instance

        with self.assertRaisesRegex(OdooError, "database is required"):
            Json2Adapter(instance).call("res.partner", "search", [[]], {})

    def test_json2_exec_posts_ids_and_named_parameters_for_arbitrary_method(self) -> None:
        instance = self.config().instance
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"true"

        with patch("mcp_odoo.odoo_client.urlopen", return_value=response) as open_url:
            result = Json2Adapter(instance).call_public(
                "sale.order", "action_confirm", [7], {"context": {"lang": "en_US"}}
            )

        request = open_url.call_args.args[0]
        self.assertIs(result, True)
        self.assertEqual(json.loads(request.data), {"ids": [7], "context": {"lang": "en_US"}})
        self.assertTrue(request.full_url.endswith("/json/2/sale.order/action_confirm"))

    def test_json2_arbitrary_calls_require_named_parameters(self) -> None:
        with self.assertRaisesRegex(OdooError, "requires named parameters"):
            Json2Adapter(self.config().instance).call("sale.order", "custom_method", [[7]], {})

    def test_legacy_create_unwraps_single_record_id(self) -> None:
        instance = self.config(version="18.0").instance
        common = MagicMock()
        common.__enter__.return_value.authenticate.return_value = 1
        objects = MagicMock()
        objects.__enter__.return_value.execute_kw.return_value = [7]

        with patch("mcp_odoo.odoo_client.xmlrpc.client.ServerProxy", side_effect=[common, objects]):
            result = LegacyRpcAdapter(instance).call("res.partner", "create", [[{"name": "Example"}]], {})

        self.assertEqual(result, 7)

    def test_legacy_public_create_passes_declared_values_positionally(self) -> None:
        instance = self.config(version="18.0").instance
        common = MagicMock()
        common.__enter__.return_value.authenticate.return_value = 1
        objects = MagicMock()
        objects.__enter__.return_value.execute_kw.return_value = [12]
        vals_list = [{"res_model": "project.task", "res_id": 42, "partner_ids": [[6, 0, [8]]]}]

        with patch("mcp_odoo.odoo_client.xmlrpc.client.ServerProxy", side_effect=[common, objects]):
            result = LegacyRpcAdapter(instance).call_public(
                "portal.share",
                "create",
                None,
                {"vals_list": vals_list},
                positional_parameters=("vals_list",),
            )

        self.assertEqual(result, 12)
        execute_kw = objects.__enter__.return_value.execute_kw
        self.assertEqual(
            execute_kw.call_args.args[4:],
            ("create", [vals_list], {}),
        )

    def test_json2_public_create_keeps_values_named(self) -> None:
        instance = self.config().instance
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"[12]"
        vals_list = [{"res_model": "project.task", "res_id": 42, "partner_ids": [[6, 0, [8]]]}]

        with patch("mcp_odoo.odoo_client.urlopen", return_value=response) as open_url:
            result = Json2Adapter(instance).call_public(
                "portal.share",
                "create",
                None,
                {"vals_list": vals_list},
                positional_parameters=("vals_list",),
            )

        self.assertEqual(result, 12)
        request = open_url.call_args.args[0]
        self.assertEqual(json.loads(request.data), {"vals_list": vals_list})

    def test_legacy_exec_passes_record_ids_as_the_recordset(self) -> None:
        instance = self.config(version="18.0").instance
        common = MagicMock()
        common.__enter__.return_value.authenticate.return_value = 1
        objects = MagicMock()
        objects.__enter__.return_value.execute_kw.return_value = True

        with patch("mcp_odoo.odoo_client.xmlrpc.client.ServerProxy", side_effect=[common, objects]):
            result = LegacyRpcAdapter(instance).call_public(
                "sale.order", "action_confirm", [7, 8], {"context": {"lang": "en_US"}}
            )

        self.assertIs(result, True)
        execute_kw = objects.__enter__.return_value.execute_kw
        self.assertEqual(
            execute_kw.call_args.args[4:],
            ("action_confirm", [[7, 8]], {"context": {"lang": "en_US"}}),
        )

    def test_legacy_rpc_uses_request_database_for_authentication_and_calls(self) -> None:
        instance = self.config(version="18.0").instance
        common = MagicMock()
        common.__enter__.return_value.authenticate.return_value = 1
        objects = MagicMock()
        objects.__enter__.return_value.execute_kw.return_value = True

        with patch("mcp_odoo.odoo_client.xmlrpc.client.ServerProxy", side_effect=[common, objects]):
            result = LegacyRpcAdapter(instance).call(
                "res.partner", "search", [[]], {}, database="development"
            )

        self.assertIs(result, True)
        self.assertEqual(
            common.__enter__.return_value.authenticate.call_args.args[0],
            "development",
        )
        self.assertEqual(
            objects.__enter__.return_value.execute_kw.call_args.args[0],
            "development",
        )

    def test_adapter_uses_the_configured_odoo_version(self) -> None:
        self.assertIsInstance(adapter_for(self.config().instance), Json2Adapter)
        self.assertIsInstance(adapter_for(self.config(version="18.0").instance), LegacyRpcAdapter)


if __name__ == "__main__":
    unittest.main()
