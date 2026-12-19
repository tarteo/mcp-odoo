import unittest
from importlib import import_module
from pathlib import Path
from unittest.mock import MagicMock, patch

from mcp_odoo.config import parse_config
from mcp_odoo.tools import tools_for_version
from mcp_odoo.tools.builtins import BUILTIN_TOOLS
from mcp_odoo.tools.common import config_info

website_18 = import_module("mcp_odoo.tools.website.18")
add_menu = website_18.add_menu
create_page = website_18.create_page
edit_page = website_18.edit_page
insert_snippet = website_18.insert_snippet
list_pages = website_18.list_pages
optimize_seo = website_18.optimize_seo
publish_page = website_18.publish_page
set_theme_options = website_18.set_theme_options
switch_theme = website_18.switch_theme


class WebsiteToolRegistryTests(unittest.TestCase):
    def test_website_tools_are_registered_only_for_odoo_18(self) -> None:
        expected = {
            "list_snippets",
            "list_page_snippets",
            "insert_snippet",
            "edit_snippet",
            "remove_snippet",
            "list_customize_options",
            "apply_customize_options",
            "list_menus",
            "add_menu",
            "remove_menu",
            "move_menu",
            "edit_menu",
            "list_pages",
            "create_page",
            "edit_page",
            "publish_page",
            "unpublish_page",
            "optimize_seo",
            "list_theme_options",
            "set_theme_options",
            "switch_theme",
        }
        self.assertTrue(expected <= set(tools_for_version(BUILTIN_TOOLS, "18.0")))
        self.assertTrue(expected.isdisjoint(tools_for_version(BUILTIN_TOOLS, "19.0")))
        self.assertTrue(expected.isdisjoint(tools_for_version(BUILTIN_TOOLS, "20.0")))

    def test_web_password_is_optional_and_not_public_config(self) -> None:
        config = parse_config(
            {
                "url": "https://odoo.example.com",
                "database": "main",
                "username": "editor",
                "api_key": "api-secret",
                "web_password": "browser-secret",
                "version": "18.0",
                "whitelist": [],
            },
            Path("/tmp/config.yaml"),
        )
        self.assertEqual(config.instance.web_password, "browser-secret")
        with patch("mcp_odoo.tools.common._cfg", return_value=config):
            info = config_info()
        self.assertNotIn("browser-secret", repr(info))
        self.assertNotIn("api-secret", repr(info))


class WebsitePageAndMenuToolTests(unittest.TestCase):
    def test_add_menu_uses_website_menu_save_contract(self) -> None:
        tree = {
            "fields": {"id": 7, "name": "Root", "url": "", "parent_id": False},
            "children": [
                {
                    "fields": {
                        "id": 8,
                        "name": "Home",
                        "url": "/",
                        "new_window": False,
                        "is_mega_menu": False,
                        "sequence": 0,
                        "parent_id": 7,
                    },
                    "children": [],
                    "is_homepage": True,
                }
            ],
            "is_homepage": False,
        }
        created = {
            "id": 9,
            "name": "About",
            "url": "/about",
            "parent_id": [7, "Root"],
            "sequence": 0,
        }
        with (
            patch("mcp_odoo.tools.website._website_18._resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website._website_18._menu_tree", return_value=tree),
            patch("mcp_odoo.tools.website._website_18._save_menu_tree") as save_tree,
            patch("mcp_odoo.tools.website._website_18._call", return_value=[created]),
        ):
            result = add_menu("About", "/about", position=0, website_id=1)

        self.assertEqual(result["menu"]["id"], 9)
        saved_tree = save_tree.call_args.args[1]
        self.assertEqual(saved_tree["children"][0]["fields"]["name"], "About")

    def test_create_page_uses_website_new_page_not_a_view_arch_write(self) -> None:
        page = {
            "id": 21,
            "name": "About",
            "url": "/about",
            "website_id": [1, "Main"],
            "view_id": [50, "About"],
            "website_published": False,
        }
        with (
            patch("mcp_odoo.tools.website._website_18._resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website._website_18._call_public",
                return_value={"page_id": 21, "view_id": 50, "url": "/about"},
            ) as public_call,
            patch("mcp_odoo.tools.website._website_18._read_one", return_value=page),
            patch("mcp_odoo.tools.website._website_18._call") as raw_call,
        ):
            result = create_page("About", website_id=1)

        self.assertEqual(result["page"]["id"], 21)
        public_call.assert_called_once_with(
            "website",
            "new_page",
            None,
            {
                "name": "About",
                "add_menu": False,
                "template": "website.default_page",
                "page_values": {"website_id": 1},
                "context": {"website_id": 1},
            },
            None,
        )
        self.assertFalse(raw_call.called)

    def test_edit_page_maps_public_visibility_semantically(self) -> None:
        with (
            patch(
                "mcp_odoo.tools.website._website_18._page_record",
                side_effect=[
                    {"id": 21, "url": "/old"},
                    {"id": 21, "url": "/new", "visibility": ""},
                ],
            ),
            patch("mcp_odoo.tools.website._website_18._call") as raw_call,
        ):
            edit_page(page_id=21, url="/new", visibility="public")

        raw_call.assert_called_once_with(
            "website.page",
            "write",
            [[21], {"url": "/new", "visibility": ""}],
            {},
            None,
        )

    def test_publish_page_uses_ui_publish_action(self) -> None:
        with (
            patch(
                "mcp_odoo.tools.website._website_18._page_record",
                return_value={"id": 21, "website_id": [1, "Main"], "website_published": False},
            ),
            patch("mcp_odoo.tools.website._website_18._call_public") as public_call,
            patch(
                "mcp_odoo.tools.website._website_18._read_one",
                return_value={"id": 21, "website_published": True},
            ),
        ):
            result = publish_page(page_id=21)

        self.assertTrue(result["published"])
        public_call.assert_called_once_with(
            "website.page",
            "website_publish_button",
            [21],
            {"context": {"website_id": 1}},
            None,
        )

    def test_optimize_seo_writes_only_explicit_metadata_fields(self) -> None:
        with (
            patch(
                "mcp_odoo.tools.website._website_18._page_record",
                return_value={"id": 21, "url": "/about"},
            ),
            patch("mcp_odoo.tools.website._website_18._call") as raw_call,
            patch("mcp_odoo.tools.website._website_18._read_one", return_value={"id": 21}),
        ):
            optimize_seo(page_id=21, title="About", keywords=["company", "team"], indexed=False)

        raw_call.assert_called_once_with(
            "website.page",
            "write",
            [[21], {
                "website_meta_title": "About",
                "website_meta_keywords": "company, team",
                "website_indexed": False,
            }],
            {},
            None,
        )

    def test_list_pages_uses_a_flat_odoo_domain(self) -> None:
        with (
            patch("mcp_odoo.tools.website._website_18._resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website._website_18._call", return_value=[]) as raw_call,
        ):
            list_pages(website_id=1, search="contact")
        domain = raw_call.call_args.args[2][0]
        self.assertNotIn(["|", ("website_id", "=", 1), ("website_id", "=", False)], domain)


class WebsiteSnippetAndThemeTests(unittest.TestCase):
    def test_insert_snippet_uses_browser_editor_only(self) -> None:
        fake = MagicMock()
        fake.__enter__.return_value = fake
        fake.insert_snippet.return_value = {"snippet": "s_instagram_page", "occurrence": 0, "saved": True}
        with (
            patch(
                "mcp_odoo.tools.website._website_18._editor_target",
                return_value=(1, "/about", {"id": 21}),
            ),
            patch("mcp_odoo.tools.website._website_18._browser", return_value=fake),
            patch("mcp_odoo.tools.website._website_18._call") as raw_call,
            patch("mcp_odoo.tools.website._website_18._call_public") as public_call,
        ):
            result = insert_snippet(
                "s_instagram_page",
                page_id=21,
                options={"set-instagram-page": "odoo.official"},
            )

        self.assertTrue(result["saved"])
        fake.open_editor.assert_called_once_with(1, "/about")
        fake.insert_snippet.assert_called_once()
        self.assertFalse(raw_call.called)
        self.assertFalse(public_call.called)

    def test_switch_theme_uses_the_odoo_choose_theme_action(self) -> None:
        with (
            patch("mcp_odoo.tools.website._website_18._resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website._website_18._available_themes",
                return_value=[
                    {"id": 45, "name": "theme_test", "shortdesc": "Theme Test", "state": "uninstalled"}
                ],
            ),
            patch("mcp_odoo.tools.website._website_18._call_public", return_value={"type": "ir.actions.act_window"}) as public_call,
        ):
            result = switch_theme("theme_test", website_id=1)

        self.assertEqual(result["theme"]["id"], 45)
        public_call.assert_called_once_with(
            "ir.module.module",
            "button_choose_theme",
            [45],
            {"context": {"website_id": 1}},
            None,
        )

    def test_set_theme_options_quotes_names_and_uses_ui_scss_files(self) -> None:
        with (
            patch("mcp_odoo.tools.website._website_18._resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website._website_18._call_ui_void") as ui_call,
        ):
            result = set_theme_options(
                variables={"layout": "boxed", "font-size-base": "16px"},
                colors={"o-color-1": "#123456"},
                website_id=1,
            )

        self.assertEqual(result["applied"]["variables"]["layout"], "'boxed'")
        self.assertEqual(result["applied"]["variables"]["font-size-base"], "16px")
        self.assertEqual(result["applied"]["colors"]["o-color-1"], "#123456")
        urls = [call.args[3]["url"] for call in ui_call.call_args_list]
        self.assertEqual(
            urls,
            [
                "/website/static/src/scss/options/user_values.scss",
                "/website/static/src/scss/options/colors/user_color_palette.scss",
            ],
        )


if __name__ == "__main__":
    unittest.main()
