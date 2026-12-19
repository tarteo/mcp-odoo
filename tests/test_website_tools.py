import base64
import threading
import unittest
from importlib import import_module
from pathlib import Path
from unittest.mock import MagicMock, patch

from mcp_odoo.config import parse_config
from mcp_odoo.website_browser import WebsiteBrowser, WebsiteBrowserError
from mcp_odoo.website_inline import parse_inline_markdown
from mcp_odoo.tools import tools_for_version
from mcp_odoo.tools.builtins import BUILTIN_TOOLS
from mcp_odoo.tools.common import config_info

website_18 = import_module("mcp_odoo.tools.website.18")
add_menu = website_18.add_menu
create_page = website_18.create_page
edit_page = website_18.edit_page
edit_website = website_18.edit_website
insert_snippet = website_18.insert_snippet
list_pages = website_18.list_pages
optimize_seo = website_18.optimize_seo
publish_page = website_18.publish_page
screenshot_page = website_18.screenshot_page
set_theme_options = website_18.set_theme_options
switch_theme = website_18.switch_theme


class WebsiteToolRegistryTests(unittest.TestCase):
    def test_website_tools_are_registered_only_for_odoo_18(self) -> None:
        expected = {
            "screenshot_page",
            "list_snippets",
            "list_page_snippets",
            "insert_snippet",
            "edit_snippet",
            "remove_snippet",
            "list_customize_options",
            "apply_customize_options",
            "edit_website",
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

    def test_password_is_optional_and_not_public_config(self) -> None:
        config = parse_config(
            {
                "url": "https://odoo.example.com",
                "database": "main",
                "username": "editor",
                "api_key": "api-secret",
                "password": "browser-secret",
                "version": "18.0",
                "whitelist": [],
            },
            Path("/tmp/config.yaml"),
        )
        self.assertEqual(config.instance.password, "browser-secret")
        with patch("mcp_odoo.tools.common._cfg", return_value=config):
            info = config_info()
        self.assertNotIn("browser-secret", repr(info))
        self.assertNotIn("api-secret", repr(info))


class WebsitePageAndMenuToolTests(unittest.TestCase):
    def test_edit_website_writes_only_requested_settings_and_hides_binary_data(self) -> None:
        png = b"\x89PNG\r\n\x1a\nimage-data"
        encoded = base64.b64encode(png).decode("ascii")
        with (
            patch("mcp_odoo.tools.website._website_18._resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website._website_18._call") as raw_call,
            patch(
                "mcp_odoo.tools.website._website_18._read_one",
                return_value={
                    "id": 1,
                    "name": "Example",
                    "domain": "https://example.com",
                    "logo": encoded,
                    "favicon": "",
                },
            ),
        ):
            result = edit_website(
                website_id=1,
                name="Example",
                domain="example.com/",
                logo=encoded,
                favicon="",
            )

        raw_call.assert_called_once_with(
            "website",
            "write",
            [[1], {
                "name": "Example",
                "domain": "example.com/",
                "logo": encoded,
                "favicon": "",
            }],
            {},
            None,
        )
        self.assertEqual(result["website"]["has_logo"], True)
        self.assertEqual(result["website"]["has_favicon"], False)
        self.assertNotIn(encoded, repr(result))

    def test_edit_website_accepts_image_data_urls_and_downloads_urls(self) -> None:
        png = b"\x89PNG\r\n\x1a\nimage-data"
        encoded = base64.b64encode(png).decode("ascii")
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = "https://cdn.example.com/favicon.png"
        response.headers = {
            "Content-Length": str(len(png)),
            "Content-Type": "image/png",
        }
        response.read.return_value = png
        with (
            patch("mcp_odoo.tools.website._website_18._resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website._website_18.urlopen", return_value=response),
            patch("mcp_odoo.tools.website._website_18._call") as raw_call,
            patch(
                "mcp_odoo.tools.website._website_18._read_one",
                return_value={"id": 1, "name": "Site", "domain": "", "logo": encoded, "favicon": encoded},
            ),
        ):
            edit_website(
                website_id=1,
                logo=f"data:image/png;base64,{encoded}",
                favicon="https://cdn.example.com/favicon.png",
            )

        self.assertEqual(raw_call.call_args.args[2][1]["logo"], encoded)
        self.assertEqual(raw_call.call_args.args[2][1]["favicon"], encoded)

    def test_edit_website_rejects_invalid_or_oversized_images(self) -> None:
        with patch("mcp_odoo.tools.website._website_18._resolve_website_id", return_value=1):
            with self.assertRaisesRegex(ValueError, "recognized image"):
                edit_website(website_id=1, logo=base64.b64encode(b"not an image").decode())
            with patch(
                "mcp_odoo.tools.website._website_18._download_website_image",
                return_value=b"x" * (website_18._MAX_WEBSITE_IMAGE_BYTES + 1),
            ):
                with self.assertRaisesRegex(ValueError, "exceeds"):
                    edit_website(website_id=1, logo="https://cdn.example.com/logo.png")
            with self.assertRaisesRegex(ValueError, "at least one"):
                edit_website(website_id=1)
            with self.assertRaisesRegex(ValueError, "HTTP or HTTPS"):
                edit_website(website_id=1, logo="file:///tmp/logo.png")
            with self.assertRaisesRegex(ValueError, "name"):
                edit_website(website_id=1, name="  ")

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

    def test_screenshot_mega_menu_must_belong_to_site_and_be_unambiguous(self) -> None:
        tree = {
            "fields": {"id": 1, "name": "Root", "is_mega_menu": False},
            "children": [
                {
                    "fields": {"id": 8, "name": "Our services", "is_mega_menu": True},
                    "children": [],
                },
                {
                    "fields": {"id": 9, "name": "Contact", "is_mega_menu": False},
                    "children": [],
                },
            ],
        }
        with patch("mcp_odoo.tools.website._website_18._menu_tree", return_value=tree):
            self.assertEqual(
                website_18._screenshot_mega_menu(1, 8, None),
                {"id": 8, "name": "Our services"},
            )
            with self.assertRaisesRegex(ValueError, "not a mega menu"):
                website_18._screenshot_mega_menu(1, 9, None)
            with self.assertRaisesRegex(ValueError, "was not found"):
                website_18._screenshot_mega_menu(1, 10, None)

        tree["children"].append(
            {
                "fields": {"id": 11, "name": "Our services", "is_mega_menu": True},
                "children": [],
            }
        )
        with patch("mcp_odoo.tools.website._website_18._menu_tree", return_value=tree):
            with self.assertRaisesRegex(ValueError, "multiple mega menus"):
                website_18._screenshot_mega_menu(1, 8, None)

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
    def test_inline_markdown_preserves_partial_bold_and_links(self) -> None:
        parsed = parse_inline_markdown(
            r"Welcome to **my company** and visit [*our site*](https://example.com). \*literal\*"
        )
        self.assertEqual(
            parsed["text"],
            "Welcome to my company and visit our site. *literal*",
        )
        self.assertEqual(
            parsed["ranges"],
            [
                {"start": 11, "end": 21, "bold": True},
                {
                    "start": 32,
                    "end": 40,
                    "italic": True,
                    "link": "https://example.com",
                },
            ],
        )

    def test_markdown_edit_uses_character_ranges_through_toolbar(self) -> None:
        browser = object.__new__(WebsiteBrowser)
        browser._replace_text_field = MagicMock(return_value=MagicMock())
        browser._select_text_range = MagicMock()
        browser._click_toolbar_command = MagicMock()
        browser._apply_inline_formatting = MagicMock()

        field = {"id": "text_0", "dom_index": 0}
        browser._edit_text_fields(
            "s_text_block",
            0,
            [field],
            None,
            {"text_0": "Welcome to **my company**"},
            None,
        )

        browser._replace_text_field.assert_called_once_with(
            "s_text_block", 0, field, "Welcome to my company"
        )
        browser._apply_inline_formatting.assert_called_once_with(
            browser._replace_text_field.return_value,
            11,
            21,
            {"bold": True},
        )

    def test_color_customization_accepts_rgb_and_rejects_transparent_rgba(self) -> None:
        self.assertEqual(WebsiteBrowser._color_input_value("rgb(255, 128, 1)"), "#FF8001")
        self.assertEqual(WebsiteBrowser._color_input_value("rgb(100%, 0%, 50%)"), "#FF0080")
        self.assertEqual(WebsiteBrowser._color_input_value("#123456"), "#123456")
        with self.assertRaisesRegex(WebsiteBrowserError, "fully opaque"):
            WebsiteBrowser._color_input_value("rgba(1, 2, 3, 0.5)")

    def test_inline_link_tools_apply_without_apply_button(self) -> None:
        browser = object.__new__(WebsiteBrowser)
        browser.page = MagicMock()
        browser.frame = MagicMock()
        root = MagicMock()
        anchor = MagicMock()
        root.locator.return_value.nth.return_value = anchor
        anchor.evaluate.side_effect = ["", ["/new-home", True]]
        browser._select_snippet = MagicMock(return_value=root)

        edit_link = browser.frame.locator.return_value
        edit_link.count.return_value = 1
        edit_link.last = MagicMock()
        url_input = browser.page.locator.return_value
        url_input.last = MagicMock()
        url_input.count.side_effect = lambda: 0
        apply_button = MagicMock()
        apply_button.count.return_value = 0

        def page_locator(selector):
            if selector == "#o_link_dialog_url_input:visible":
                return url_input
            if selector == '[role="dialog"] button':
                result = MagicMock()
                result.filter.return_value = apply_button
                return result
            result = MagicMock()
            result.count.return_value = 0
            return result

        browser.page.locator.side_effect = page_locator
        browser.page.wait_for_timeout = MagicMock()

        browser._edit_link("s_text_block", 0, {"dom_index": 0}, "/new-home")

        url_input.last.fill.assert_called_once_with("/new-home")
        url_input.last.dispatch_event.assert_called_once_with("change")
        apply_button.last.click.assert_not_called()

    def test_header_region_uses_website_header_editor_target(self) -> None:
        browser = object.__new__(WebsiteBrowser)
        browser.frame = MagicMock()
        matches = browser.frame.locator.return_value
        matches.count.return_value = 1
        root = matches.nth.return_value
        root.locator.return_value.count.return_value = 0

        self.assertIs(browser._snippet_root("o_header", 0), root)
        browser.frame.locator.assert_called_once_with(
            "#wrapwrap > header#top, #wrapwrap > header"
        )

    def test_mega_menu_region_opens_editor_panel_by_menu_id(self) -> None:
        browser = object.__new__(WebsiteBrowser)
        browser.frame = MagicMock()
        matches = browser.frame.locator.return_value
        matches.count.return_value = 1
        panel = matches.nth.return_value
        panel.is_visible.return_value = False
        toggle = panel.locator.return_value.locator.return_value.first

        self.assertIs(browser._snippet_root("o_mega_menu_8", 0), panel)
        browser.frame.locator.assert_called_once_with(
            '.o_mega_menu[data-oe-model="website.menu"][data-oe-id="8"]'
        )
        panel.locator.assert_called_once_with("xpath=parent::*")
        toggle.click.assert_called_once_with(force=True)
        panel.wait_for.assert_called_once_with(state="visible", timeout=15_000)

    def test_mega_menu_region_keys_are_stable_and_validated(self) -> None:
        self.assertEqual(WebsiteBrowser._mega_menu_id("o_mega_menu_42"), 42)
        self.assertIsNone(WebsiteBrowser._mega_menu_id("s_text_block"))
        with self.assertRaisesRegex(WebsiteBrowserError, "invalid mega-menu"):
            WebsiteBrowser._mega_menu_id("o_mega_menu_not-an-id")

    def test_structural_header_and_mega_menu_regions_cannot_be_removed(self) -> None:
        browser = object.__new__(WebsiteBrowser)
        browser._select_snippet = MagicMock()
        with self.assertRaisesRegex(WebsiteBrowserError, "cannot be removed"):
            browser.remove_snippet("o_header", 0)
        with self.assertRaisesRegex(WebsiteBrowserError, "cannot be removed"):
            browser.remove_snippet("o_mega_menu_8", 0)
        browser._select_snippet.assert_not_called()

    def test_open_mega_menu_waits_for_visible_panel(self) -> None:
        browser = object.__new__(WebsiteBrowser)
        browser.page = MagicMock()
        toggles = browser.page.locator.return_value
        matches = toggles.filter.return_value
        matches.count.return_value = 1
        toggle = matches.first
        panel = toggle.locator.return_value.locator.return_value
        panel.count.return_value = 1

        browser._open_mega_menu("Our services")

        browser.page.locator.assert_called_once_with(
            ".top_menu a.o_mega_menu_toggle:visible"
        )
        toggle.click.assert_called_once_with()
        panel.wait_for.assert_called_once_with(state="visible", timeout=15_000)

    def test_open_mega_menu_rejects_mobile_only_toggle_without_content(self) -> None:
        browser = object.__new__(WebsiteBrowser)
        browser.page = MagicMock()
        matches = browser.page.locator.return_value.filter.return_value
        matches.count.return_value = 1
        panel = matches.first.locator.return_value.locator.return_value
        panel.count.return_value = 0

        with self.assertRaisesRegex(WebsiteBrowserError, "desktop or tablet"):
            browser._open_mega_menu("Our services")

        matches.first.click.assert_not_called()

    def test_browser_bridge_runs_outside_the_fastmcp_event_loop_thread(self) -> None:
        fake = MagicMock()
        fake.__enter__.return_value = fake
        main_thread = threading.get_ident()
        with patch("mcp_odoo.tools.website._website_18._browser", return_value=fake):
            worker_thread = website_18._run_browser(
                None, lambda browser: threading.get_ident()
            )
        self.assertNotEqual(worker_thread, main_thread)

    def test_screenshot_returns_inline_png_and_metadata(self) -> None:
        fake = MagicMock()
        fake.__enter__.return_value = fake
        png = b"\x89PNG\r\n\x1a\nimage-data"
        fake.capture_page_screenshot.return_value = (
            png,
            {
                "final_url": "https://odoo.example.com/about",
                "viewport": {"width": 390, "height": 844},
                "image": {"format": "png", "width": 390, "height": 844, "bytes": len(png)},
                "full_page": False,
                "snippet": None,
                "occurrence": None,
            },
        )
        with (
            patch(
                "mcp_odoo.tools.website._website_18._editor_target",
                return_value=(1, "/about", {"id": 21, "name": "About", "website_published": True}),
            ),
            patch("mcp_odoo.tools.website._website_18._browser", return_value=fake),
        ):
            result = screenshot_page(page_id=21, viewport="mobile")

        fake.capture_page_screenshot.assert_called_once_with(
            1, "/about", 390, 844, False, None, 0, 750
        )
        self.assertEqual(result.structuredContent["page_id"], 21)
        self.assertEqual(result.content[1].type, "image")
        self.assertEqual(result.content[1].mimeType, "image/png")
        self.assertEqual(base64.b64decode(result.content[1].data), png)

    def test_screenshot_opens_selected_mega_menu_in_viewport(self) -> None:
        fake = MagicMock()
        fake.__enter__.return_value = fake
        png = b"\x89PNG\r\n\x1a\nimage-data"
        fake.capture_page_screenshot.return_value = (
            png,
            {
                "final_url": "https://odoo.example.com/about",
                "viewport": {"width": 1440, "height": 1000},
                "image": {"format": "png", "width": 1440, "height": 1000, "bytes": len(png)},
                "full_page": False,
                "snippet": None,
                "occurrence": None,
                "mega_menu": {"name": "Our services", "open": True},
            },
        )
        with (
            patch(
                "mcp_odoo.tools.website._website_18._editor_target",
                return_value=(1, "/about", {"id": 21, "name": "About"}),
            ),
            patch(
                "mcp_odoo.tools.website._website_18._screenshot_mega_menu",
                return_value={"id": 8, "name": "Our services"},
            ) as resolve_menu,
            patch("mcp_odoo.tools.website._website_18._browser", return_value=fake),
        ):
            result = screenshot_page(page_id=21, mega_menu_id=8)

        resolve_menu.assert_called_once_with(1, 8, None)
        fake.capture_page_screenshot.assert_called_once_with(
            1, "/about", 1440, 1000, False, None, 0, 750, "Our services"
        )
        self.assertEqual(
            result.structuredContent["mega_menu"],
            {"id": 8, "name": "Our services", "open": True},
        )

    def test_screenshot_rejects_partial_or_oversized_custom_viewport(self) -> None:
        with self.assertRaisesRegex(ValueError, "provided together"):
            screenshot_page(page_id=21, width=400)
        with self.assertRaisesRegex(ValueError, "between 320 and 2560"):
            screenshot_page(page_id=21, width=300, height=500)
        with self.assertRaisesRegex(ValueError, "full_page cannot"):
            screenshot_page(page_id=21, full_page=True, snippet="s_text_block")
        with self.assertRaisesRegex(ValueError, "cannot be used together"):
            screenshot_page(page_id=21, snippet="s_text_block", mega_menu_id=8)
        with self.assertRaisesRegex(ValueError, "full_page cannot"):
            screenshot_page(page_id=21, full_page=True, mega_menu_id=8)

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
                content_markdown={"text_0": "Follow **our company**"},
                formatting={"text_0": {"alignment": "center"}},
            )

        self.assertTrue(result["saved"])
        fake.open_editor.assert_called_once_with(1, "/about")
        fake.insert_snippet.assert_called_once()
        call_args = fake.insert_snippet.call_args.args
        self.assertEqual(call_args[6], None)
        self.assertEqual(call_args[7], {"text_0": "Follow **our company**"})
        self.assertEqual(call_args[8], {"text_0": {"alignment": "center"}})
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
