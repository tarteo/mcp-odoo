import unittest

from mcp_odoo.tools import ToolRegistryError, odoo_versions, tool_name, tools_for_version
from mcp_odoo.tools.common import COMMON_TOOLS
from mcp_odoo.versions import SUPPORTED_VERSIONS


class ToolRegistryTests(unittest.TestCase):
    def test_common_tools_are_decorated_for_every_supported_version(self) -> None:
        for version in SUPPORTED_VERSIONS:
            selected = tools_for_version(COMMON_TOOLS, version)
            self.assertEqual(
                set(selected),
                {
                    "config_info",
                    "list_models",
                    "get_model_fields",
                    "read_messages",
                    "post_message",
                    "schedule_activity",
                    "archive_records",
                    "activate_language",
                    "search_records",
                    "read_record",
                    "create_record",
                    "update_record",
                    "delete_record",
                    "exec",
                },
            )

    def test_same_exposed_name_selects_the_implementation_for_each_version(self) -> None:
        @tool_name("website_add_snippet")
        @odoo_versions("18.0")
        def website_add_snippet_18():
            return 18

        @odoo_versions("19.0", "20.0")
        @tool_name("website_add_snippet")
        def website_add_snippet_19_20():
            return 20

        functions = (website_add_snippet_18, website_add_snippet_19_20)
        selected_18 = tools_for_version(functions, "18.0")
        selected_19 = tools_for_version(functions, "19.0")

        self.assertIs(selected_18["website_add_snippet"], website_add_snippet_18)
        self.assertIs(selected_19["website_add_snippet"], website_add_snippet_19_20)

    def test_duplicate_implementation_for_same_version_is_rejected(self) -> None:
        @odoo_versions("18.0")
        @tool_name("shared")
        def first():
            pass

        @tool_name("shared")
        @odoo_versions("18.0")
        def second():
            pass

        with self.assertRaisesRegex(ToolRegistryError, "multiple implementations"):
            tools_for_version((first, second), "18.0")

    def test_unsupported_versions_are_rejected_by_decorator(self) -> None:
        with self.assertRaisesRegex(ToolRegistryError, "unsupported Odoo version"):
            odoo_versions("17.0")


if __name__ == "__main__":
    unittest.main()
