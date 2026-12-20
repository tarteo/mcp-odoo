import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mcp_odoo.config import ConfigError, config_path, load_config, parse_config


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.instance = {
            "url": "https://odoo.example.com",
            "database": "main",
            "username": "mcp-user",
            "api_key": "secret",
            "version": "18.0",
            "whitelist": [],
        }

    def parse(self, overrides: dict | None = None) -> object:
        return parse_config({**self.instance, **(overrides or {})}, Path("/tmp/config.yaml"))

    def test_mcp_odoo_rc_is_the_config_file_path(self) -> None:
        with TemporaryDirectory() as directory:
            config_file = Path(directory) / "odoo.yaml"
            config_file.write_text(
                """url: https://odoo.example.com
username: mcp-user
api_key: secret
version: "18.0"
whitelist: []
""",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"MCP_ODOO_RC": str(config_file)}):
                config = load_config()

        self.assertEqual(config.path, config_file)
        self.assertEqual(config.instance.url, "https://odoo.example.com")

    def test_default_config_path_when_mcp_odoo_rc_is_unset(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("mcp_odoo.config.Path.home", return_value=Path("/home/test")),
        ):
            self.assertEqual(
                config_path(),
                Path("/home/test/.config/mcp-odoo/config.yaml"),
            )

    def test_requires_supported_explicit_version(self) -> None:
        invalid = dict(self.instance)
        invalid.pop("version")
        with self.assertRaisesRegex(ConfigError, "version"):
            parse_config(invalid, Path("/tmp/config.yaml"))

        invalid = {**self.instance, "version": "17.0"}
        with self.assertRaisesRegex(ConfigError, "unsupported"):
            parse_config(invalid, Path("/tmp/config.yaml"))

    def test_config_uses_flat_connection_settings(self) -> None:
        config = self.parse()
        self.assertEqual(config.instance.url, "https://odoo.example.com")
        self.assertEqual(config.instance.database, "main")
        self.assertEqual(config.whitelist, frozenset())

    def test_database_can_be_omitted_for_per_request_selection(self) -> None:
        values = dict(self.instance)
        values.pop("database")
        self.assertIsNone(parse_config(values, Path("/tmp/config.yaml")).instance.database)

        config = self.parse({"database": None})
        self.assertIsNone(config.instance.database)

    def test_provided_database_must_be_non_empty(self) -> None:
        for value in ("", "  ", 1):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, "database"):
                self.parse({"database": value})

    def test_authentication_accepts_password_or_session_id_and_requires_credential(self) -> None:
        pw_cfg = parse_config(
            {
                "url": "https://odoo.example.com",
                "database": "main",
                "username": "admin",
                "password": "secret-password",
                "version": "18.0",
                "whitelist": [],
            },
            Path("/tmp/config.yaml"),
        )
        self.assertEqual(pw_cfg.instance.password, "secret-password")
        self.assertIsNone(pw_cfg.instance.api_key)

        sid_cfg = parse_config(
            {
                "url": "https://odoo.example.com",
                "database": "main",
                "session_id": "abc123session",
                "version": "18.0",
                "whitelist": [],
            },
            Path("/tmp/config.yaml"),
        )
        self.assertEqual(sid_cfg.instance.session_id, "abc123session")
        self.assertIsNone(sid_cfg.instance.username)

        with self.assertRaisesRegex(ConfigError, "api_key, password, or session_id"):
            parse_config(
                {
                    "url": "https://odoo.example.com",
                    "username": "admin",
                    "version": "18.0",
                    "whitelist": [],
                },
                Path("/tmp/config.yaml"),
            )

        with self.assertRaisesRegex(ConfigError, "username"):
            parse_config(
                {
                    "url": "https://odoo.example.com",
                    "password": "secret",
                    "version": "18.0",
                    "whitelist": [],
                },
                Path("/tmp/config.yaml"),
            )

    def test_exec_is_an_optional_whitelistable_tool(self) -> None:
        config = self.parse({"whitelist": ["exec"]})
        self.assertEqual(config.whitelist, frozenset({"exec"}))

    def test_schedule_activity_is_an_optional_whitelistable_tool(self) -> None:
        config = self.parse({"whitelist": ["schedule_activity"]})
        self.assertEqual(config.whitelist, frozenset({"schedule_activity"}))

    def test_archive_records_is_an_optional_whitelistable_tool(self) -> None:
        config = self.parse({"whitelist": ["archive_records"]})
        self.assertEqual(config.whitelist, frozenset({"archive_records"}))

    def test_activate_language_is_an_optional_whitelistable_tool(self) -> None:
        config = self.parse({"whitelist": ["activate_language"]})
        self.assertEqual(config.whitelist, frozenset({"activate_language"}))

    def test_core_registry_method_can_be_whitelisted(self) -> None:
        config = self.parse({"whitelist": ["sale.order.action_confirm"]})
        spec = config.method_registry["sale.order.action_confirm"]
        self.assertEqual(spec.model, "sale.order")
        self.assertEqual(spec.method, "action_confirm")
        self.assertEqual(spec.parameters["ids"]["type"], "array")
        portal_share = self.parse({"whitelist": ["portal.share.create"]}).method_registry[
            "portal.share.create"
        ]
        self.assertEqual(portal_share.model, "portal.share")
        self.assertEqual(portal_share.method, "create")
        self.assertEqual(portal_share.parameters["vals_list"]["type"], "array")
        self.assertEqual(portal_share.parameters["vals_list"]["items"]["type"], "object")
        self.assertEqual(portal_share.parameters["vals_list"]["position"], 0)
        self.assertEqual(portal_share.positional_parameters, ("vals_list",))
        task_create = self.parse({"whitelist": ["project.task.create"]}).method_registry[
            "project.task.create"
        ]
        self.assertEqual(task_create.parameters["vals_list"]["type"], "array")
        self.assertEqual(task_create.parameters["vals_list"]["items"]["type"], "object")
        self.assertEqual(task_create.positional_parameters, ("vals_list",))
        task_write = self.parse({"whitelist": ["project.task.write"]}).method_registry[
            "project.task.write"
        ]
        self.assertEqual(task_write.parameters["ids"]["type"], "array")
        self.assertEqual(task_write.parameters["vals"]["type"], "object")
        self.assertNotIn("crm.lead.activity_schedule", config.method_registry)
        self.assertNotIn("project.task.activity_schedule", config.method_registry)
        self.assertNotIn("project.task.action_archive", config.method_registry)

    def test_custom_registry_file_can_be_whitelisted(self) -> None:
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
            config = self.parse(
                {
                    "whitelist": ["sale.order.custom_operation"],
                    "registry": ["registry/18.0.yaml", str(registry_path)],
                }
            )
        self.assertIn("sale.order.custom_operation", config.method_registry)
        self.assertIn("sale.order.action_confirm", config.method_registry)
        self.assertEqual(
            config.method_registry["sale.order.custom_operation"].method,
            "custom_operation",
        )

    def test_relative_registry_path_is_resolved_beside_config(self) -> None:
        with TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.yaml"
            registry_path = Path(directory) / "mycustom.yaml"
            registry_path.write_text(
                """sale.order.custom_operation:
  description: Run a custom operation.
  parameters: {}
""",
                encoding="utf-8",
            )
            config = parse_config(
                {
                    **self.instance,
                    "registry": ["mycustom.yaml"],
                    "whitelist": ["sale.order.custom_operation"],
                },
                config_path,
            )
        self.assertIn("sale.order.custom_operation", config.method_registry)

    def test_registry_files_cannot_duplicate_method_entries(self) -> None:
        core_registry = Path(__file__).parent.parent / "registry" / "18.0.yaml"
        with TemporaryDirectory() as directory:
            duplicate_path = Path(directory) / "duplicate.yaml"
            duplicate_path.write_text(
                """sale.order.action_confirm:
  description: Replacement.
  parameters: {}
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "duplicate method entries"):
                self.parse({"registry": [str(core_registry), str(duplicate_path)]})

    def test_registry_file_parameter_schemas_are_validated(self) -> None:
        with TemporaryDirectory() as directory:
            registry_path = Path(directory) / "invalid.yaml"
            registry_path.write_text(
                """sale.order.custom_operation:
  description: Run a custom operation.
  parameters:
    value:
      type: unsupported
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "expected one of"):
                self.parse({"registry": [str(registry_path)]})

    def test_positioned_parameters_must_be_required(self) -> None:
        with TemporaryDirectory() as directory:
            registry_path = Path(directory) / "invalid.yaml"
            registry_path.write_text(
                """sale.order.custom_operation:
  description: Run a custom operation.
  parameters:
    value:
      type: string
      position: 0
      required: false
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "positional parameters must be required"):
                self.parse({"registry": [str(registry_path)]})

    def test_parameter_positions_must_be_unique_and_contiguous(self) -> None:
        invalid_registries = (
            (
                "duplicate",
                """sale.order.custom_operation:
  description: Run a custom operation.
  parameters:
    first:
      type: string
      position: 0
    second:
      type: string
      position: 0
""",
                "positional positions must be unique",
            ),
            (
                "gap",
                """sale.order.custom_operation:
  description: Run a custom operation.
  parameters:
    first:
      type: string
      position: 1
""",
                "contiguous starting at 0",
            ),
        )
        for name, contents, error in invalid_registries:
            with self.subTest(name=name), TemporaryDirectory() as directory:
                registry_path = Path(directory) / "invalid.yaml"
                registry_path.write_text(contents, encoding="utf-8")
                with self.assertRaisesRegex(ConfigError, error):
                    self.parse({"registry": [str(registry_path)]})

    def test_positional_parameters_are_ordered_by_position(self) -> None:
        with TemporaryDirectory() as directory:
            registry_path = Path(directory) / "custom.yaml"
            registry_path.write_text(
                """sale.order.custom_operation:
  description: Run a custom operation.
  parameters:
    second:
      type: string
      position: 1
    first:
      type: string
      position: 0
""",
                encoding="utf-8",
            )
            spec = self.parse(
                {
                    "whitelist": ["sale.order.custom_operation"],
                    "registry": [str(registry_path)],
                }
            ).method_registry["sale.order.custom_operation"]

        self.assertEqual(spec.positional_parameters, ("first", "second"))

    def test_ids_cannot_be_assigned_a_parameter_position(self) -> None:
        with TemporaryDirectory() as directory:
            registry_path = Path(directory) / "invalid.yaml"
            registry_path.write_text(
                """sale.order.custom_operation:
  description: Run a custom operation.
  parameters:
    ids:
      type: array
      position: 0
      items:
        type: integer
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "ids are passed separately"):
                self.parse({"registry": [str(registry_path)]})

    def test_registry_paths_must_be_a_list(self) -> None:
        with self.assertRaisesRegex(ConfigError, "registry: expected a list"):
            self.parse({"registry": "registry/18.0.yaml"})

    def test_inline_method_definitions_are_rejected(self) -> None:
        with self.assertRaisesRegex(ConfigError, "define custom methods in a registry file"):
            self.parse({"methods": {}})

    def test_whitelist_requires_known_optional_tool_names(self) -> None:
        invalid = dict(self.instance)
        invalid.pop("whitelist")
        with self.assertRaisesRegex(ConfigError, "whitelist: expected a list"):
            parse_config(invalid, Path("/tmp/config.yaml"))
        with self.assertRaisesRegex(ConfigError, "whitelist: expected a list"):
            self.parse({"whitelist": None})
        with self.assertRaisesRegex(ConfigError, "unknown or always-available"):
            self.parse({"whitelist": ["not_a_tool"]})
        with self.assertRaisesRegex(ConfigError, "always-available"):
            self.parse({"whitelist": ["config_info"]})
        with self.assertRaisesRegex(ConfigError, "duplicate"):
            self.parse({"whitelist": ["search_records", "search_records"]})

    def test_legacy_multi_instance_shape_is_not_accepted(self) -> None:
        with self.assertRaisesRegex(ConfigError, "config.url"):
            parse_config({"instances": {"company": self.instance}}, Path("/tmp/config.yaml"))


if __name__ == "__main__":
    unittest.main()
