import base64
import inspect
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from mcp_odoo.config import parse_config
from mcp_odoo.website_html import InlineHtmlError, serialize_inner_html
from mcp_odoo.tools import tools_for_version
from mcp_odoo.tools.builtins import BUILTIN_TOOLS
from mcp_odoo.tools.common import config_info
from mcp_odoo.tools.website.v18 import api as website_api
from mcp_odoo.tools.website.v18 import services as website_services
from mcp_odoo.tools.website.v18 import tools as website_18

WebsiteError = website_api.WebsiteError
apply_local_customize_options = website_api.apply_local_customize_options
customize_option_definitions = website_api.customize_option_definitions
edit_snippet_elements = website_api.edit_snippet_elements
parse_view_arch = website_api.parse_view_arch
snippet_descriptions = website_api.snippet_descriptions
set_device_visibility = website_api.set_device_visibility
set_snippet_spacing = website_api.set_snippet_spacing

add_language = website_18.add_language
add_menu = website_18.add_menu
create_page = website_18.create_page
delete_page = website_18.delete_page
edit_page = website_18.edit_page
edit_website = website_18.edit_website
insert_snippet = website_18.insert_snippet
list_languages = website_18.list_languages
list_page_snippets = website_18.list_page_snippets
list_pages = website_18.list_pages
list_snippets = website_18.list_snippets
optimize_seo = website_18.optimize_seo
publish_page = website_18.publish_page
remove_language = website_18.remove_language
get_custom_scss = website_18.get_custom_scss
set_theme_options = website_18.set_theme_options
set_custom_scss = website_18.set_custom_scss
switch_theme = website_18.switch_theme


class WebsiteToolRegistryTests(unittest.TestCase):
    def test_snippet_text_contract_exposes_only_texts_mapping(self) -> None:
        for function in (insert_snippet, website_18.edit_snippet):
            parameters = inspect.signature(function).parameters
            self.assertIn("texts", parameters)
            self.assertNotIn("content", parameters)
            self.assertNotIn("formatting", parameters)

    def test_snippet_tools_expose_semantic_background_image_mapping(self) -> None:
        for function in (insert_snippet, website_18.edit_snippet):
            self.assertIn("background_images", inspect.signature(function).parameters)
            self.assertIn("device_visibility", inspect.signature(function).parameters)
            self.assertIn("spacing", inspect.signature(function).parameters)

    def test_website_tools_are_registered_only_for_odoo_18(self) -> None:
        expected = {
            "list_snippets",
            "list_page_snippets",
            "insert_snippet",
            "edit_snippet",
            "remove_snippet",
            "list_customize_options",
            "apply_customize_options",
            "edit_website",
            "list_languages",
            "add_language",
            "remove_language",
            "list_menus",
            "add_menu",
            "remove_menu",
            "move_menu",
            "edit_menu",
            "list_pages",
            "create_page",
            "edit_page",
            "delete_page",
            "publish_page",
            "unpublish_page",
            "optimize_seo",
            "list_theme_options",
            "set_theme_options",
            "get_custom_scss",
            "set_custom_scss",
            "switch_theme",
        }
        selected = set(tools_for_version(BUILTIN_TOOLS, "18.0"))
        self.assertTrue(expected <= selected)
        self.assertNotIn("screenshot_page", selected)
        self.assertTrue(expected.isdisjoint(tools_for_version(BUILTIN_TOOLS, "19.0")))
        self.assertTrue(expected.isdisjoint(tools_for_version(BUILTIN_TOOLS, "20.0")))

    def test_api_key_is_not_public_config(self) -> None:
        config = parse_config(
            {
                "url": "https://odoo.example.com",
                "database": "main",
                "username": "editor",
                "api_key": "api-secret",
                "version": "18.0",
                "whitelist": [],
            },
            Path("/tmp/config.yaml"),
        )
        with patch("mcp_odoo.tools.common._cfg", return_value=config):
            info = config_info()
        self.assertNotIn("api-secret", repr(info))


class WebsitePageAndMenuToolTests(unittest.TestCase):
    def test_edit_website_writes_only_requested_settings_and_hides_binary_data(self) -> None:
        png = b"\x89PNG\r\n\x1a\nimage-data"
        encoded = base64.b64encode(png).decode("ascii")
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as raw_call,
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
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
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.media.urlopen", return_value=response),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as raw_call,
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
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
        with patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1):
            with self.assertRaisesRegex(ValueError, "recognized image"):
                edit_website(website_id=1, logo=base64.b64encode(b"not an image").decode())
            with patch(
                "mcp_odoo.tools.website.v18.services.media.download_website_image",
                return_value=b"x" * (website_services.media.MAX_WEBSITE_IMAGE_BYTES + 1),
            ):
                with self.assertRaisesRegex(ValueError, "exceeds"):
                    edit_website(website_id=1, logo="https://cdn.example.com/logo.png")
            with self.assertRaisesRegex(ValueError, "at least one"):
                edit_website(website_id=1)
            with self.assertRaisesRegex(ValueError, "HTTP or HTTPS"):
                edit_website(website_id=1, logo="file:///tmp/logo.png")
            with self.assertRaisesRegex(ValueError, "name"):
                edit_website(website_id=1, name="  ")

    def test_edit_website_updates_default_language_when_enabled(self) -> None:
        fr = {"id": 12, "name": "French / Français", "code": "fr_FR", "url_code": "fr", "active": True}
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", side_effect=[[fr], True]) as raw_call,
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                side_effect=[
                    {"id": 1, "language_ids": [1, 12]},
                    {"id": 1, "name": "Example", "domain": "", "default_lang_id": [12, "French / Français"]},
                ],
            ),
        ):
            result = edit_website(website_id=1, default_language="fr_FR")

        self.assertEqual(result["applied_fields"], ["default_lang_id"])
        self.assertEqual(result["website"]["default_language"]["code"], "fr_FR")
        self.assertEqual(
            raw_call.call_args_list[1].args,
            ("website", "write", [[1], {"default_lang_id": 12}], {}, None),
        )

    def test_edit_website_rejects_default_language_not_on_website(self) -> None:
        fr = {"id": 12, "name": "French / Français", "code": "fr_FR", "url_code": "fr", "active": True}
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=[fr]),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                return_value={"id": 1, "language_ids": [1]},
            ),
        ):
            with self.assertRaisesRegex(ValueError, "add_language first"):
                edit_website(website_id=1, default_language="fr_FR")

    def test_list_languages_reports_website_default_and_available_languages(self) -> None:
        en = {"id": 1, "name": "English (US)", "code": "en_US", "url_code": "en", "active": True}
        fr = {"id": 12, "name": "French / Français", "code": "fr_FR", "url_code": "fr", "active": True}
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                return_value={"id": 1, "name": "Site", "language_ids": [1], "default_lang_id": [1, "English (US)"]},
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=[en, fr]),
        ):
            result = list_languages(website_id=1)

        self.assertEqual(result["default_language"]["code"], "en_US")
        self.assertEqual([lang["code"] for lang in result["website_languages"]], ["en_US"])
        self.assertEqual(
            [(lang["code"], lang["on_website"], lang["is_default"]) for lang in result["available_languages"]],
            [("en_US", True, True), ("fr_FR", False, False)],
        )

    def test_add_language_links_active_language_and_requires_activate_language_first(self) -> None:
        en = {"id": 1, "name": "English (US)", "code": "en_US", "url_code": "en", "active": True}
        fr_active = {"id": 12, "name": "French / Français", "code": "fr_FR", "url_code": "fr", "active": True}
        fr_inactive = {**fr_active, "active": False}
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=[fr_inactive]),
        ):
            with self.assertRaisesRegex(ValueError, "activate_language"):
                add_language("fr_FR", website_id=1)

        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.call",
                side_effect=[[fr_active], True, [en, fr_active]],
            ) as raw_call,
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                side_effect=[
                    {"id": 1, "language_ids": [1], "default_lang_id": [1, "English (US)"]},
                    {"id": 1, "language_ids": [1, 12], "default_lang_id": [1, "English (US)"]},
                ],
            ),
        ):
            result = add_language("fr_FR", website_id=1)

        self.assertTrue(result["added"])
        self.assertEqual([lang["code"] for lang in result["languages"]], ["en_US", "fr_FR"])
        self.assertEqual(
            raw_call.call_args_list[1].args,
            ("website", "write", [[1], {"language_ids": [[4, 12, 0]]}], {}, None),
        )

    def test_remove_language_guards_last_and_default_languages(self) -> None:
        en = {"id": 1, "name": "English (US)", "code": "en_US", "url_code": "en", "active": True}
        fr = {"id": 12, "name": "French / Français", "code": "fr_FR", "url_code": "fr", "active": True}
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=[en]),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                return_value={"id": 1, "language_ids": [1], "default_lang_id": [1, "English (US)"]},
            ),
        ):
            with self.assertRaisesRegex(ValueError, "only remaining language"):
                remove_language("en_US", website_id=1)

        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=[en]),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                return_value={"id": 1, "language_ids": [1, 12], "default_lang_id": [1, "English (US)"]},
            ),
        ):
            with self.assertRaisesRegex(ValueError, "without providing default_language"):
                remove_language("en_US", website_id=1)

        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.call",
                side_effect=[[en], [fr], True, [fr]],
            ) as raw_call,
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                side_effect=[
                    {"id": 1, "language_ids": [1, 12], "default_lang_id": [1, "English (US)"]},
                    {"id": 1, "language_ids": [12], "default_lang_id": [12, "French / Français"]},
                ],
            ),
        ):
            result = remove_language("en_US", default_language="fr_FR", website_id=1)

        self.assertEqual(result["removed"]["code"], "en_US")
        self.assertEqual(result["default_language"]["code"], "fr_FR")
        self.assertEqual(
            raw_call.call_args_list[2].args,
            ("website", "write", [[1], {"language_ids": [[3, 1, 0]], "default_lang_id": 12}], {}, None),
        )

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
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.tools.menus.menu_tree", return_value=tree),
            patch("mcp_odoo.tools.website.v18.tools.menus.save_menu_tree") as save_tree,
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=[created]),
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
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.call_public",
                return_value={"page_id": 21, "view_id": 50, "url": "/about"},
            ) as public_call,
            patch("mcp_odoo.tools.website.v18.services.rpc.read_one", return_value=page),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as raw_call,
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

    def test_edit_page_updates_only_name_and_url(self) -> None:
        with (
            patch(
                "mcp_odoo.tools.website.v18.services.views.page_record",
                side_effect=[
                    {"id": 21, "url": "/old"},
                    {"id": 21, "url": "/new"},
                ],
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as raw_call,
        ):
            edit_page(page_id=21, url="/new")

        raw_call.assert_called_once_with(
            "website.page",
            "write",
            [[21], {"url": "/new"}],
            {},
            None,
        )

    def test_publish_page_uses_ui_publish_action(self) -> None:
        with (
            patch(
                "mcp_odoo.tools.website.v18.services.views.page_record",
                return_value={"id": 21, "website_id": [1, "Main"], "website_published": False},
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call_public") as public_call,
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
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
                "mcp_odoo.tools.website.v18.services.views.page_record",
                return_value={"id": 21, "url": "/about"},
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as raw_call,
            patch("mcp_odoo.tools.website.v18.services.rpc.read_one", return_value={"id": 21}),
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
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=[]) as raw_call,
        ):
            list_pages(website_id=1, search="contact")
        domain = raw_call.call_args.args[2][0]
        self.assertNotIn(["|", ("website_id", "=", 1), ("website_id", "=", False)], domain)

    def test_delete_page_uses_unlink_with_website_context(self) -> None:
        page = {"id": 21, "name": "About", "url": "/about", "website_id": False}
        with (
            patch("mcp_odoo.tools.website.v18.services.views.page_record", return_value=page),
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=2),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                return_value={"id": 2, "homepage_url": "/"},
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=True) as raw_call,
        ):
            result = delete_page(page_url="/about", website_id=2)

        raw_call.assert_called_once_with(
            "website.page",
            "unlink",
            [[21]],
            {"context": {"website_id": 2}},
            None,
        )
        self.assertEqual(
            result,
            {
                "deleted": True,
                "website_id": 2,
                "page": {
                    "id": 21,
                    "name": "About",
                    "url": "/about",
                    "website_id": False,
                },
            },
        )

    def test_delete_page_rejects_mismatched_website_id(self) -> None:
        page = {"id": 21, "name": "About", "url": "/about", "website_id": [1, "Main"]}
        with (
            patch("mcp_odoo.tools.website.v18.services.views.page_record", return_value=page),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as raw_call,
        ):
            with self.assertRaisesRegex(ValueError, "different website"):
                delete_page(page_id=21, website_id=2)
        self.assertFalse(raw_call.called)

    def test_delete_page_protects_homepage_unless_allowed(self) -> None:
        page = {"id": 10, "name": "Home", "url": "/home", "website_id": [1, "Main"]}
        with (
            patch("mcp_odoo.tools.website.v18.services.views.page_record", return_value=page),
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                return_value={"id": 1, "homepage_url": "/home/"},
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=True) as raw_call,
        ):
            with self.assertRaisesRegex(ValueError, "allow_homepage=True"):
                delete_page(page_id=10)
            self.assertFalse(raw_call.called)

            result = delete_page(page_id=10, allow_homepage=True)

        self.assertTrue(result["deleted"])
        raw_call.assert_called_once_with(
            "website.page",
            "unlink",
            [[10]],
            {"context": {"website_id": 1}},
            None,
        )


class WebsiteSnippetAndThemeTests(unittest.TestCase):
    def test_texts_accept_safe_inline_html(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><p>Welcome</p><p>Second</p></section>'
        )
        result = edit_snippet_elements(
            snippet,
            {
                "text_0": "Welcome to <strong>my company</strong>",
                "text_1": 'Visit <a href="https://example.com">our <code>site</code></a>',
            },
            None,
            None,
            None,
            None,
        )
        self.assertEqual(result["texts"], ["text_0", "text_1"])
        self.assertEqual("".join(snippet.itertext()), "Welcome to my companyVisit our site")
        self.assertTrue(snippet.xpath('.//strong[text()="my company"]'))
        self.assertTrue(snippet.xpath('.//a[@href="https://example.com"]'))
        self.assertTrue(snippet.xpath('.//code[text()="site"]'))
        self.assertEqual(
            serialize_inner_html(snippet.xpath(".//p")[1]),
            'Visit <a href="https://example.com">our <code>site</code></a>',
        )

    def test_inline_html_strips_unsupported_attributes_and_rejects_unsupported_tags(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><p>Replace me</p></section>'
        )
        edit_snippet_elements(
            snippet,
            {
                "text_0": (
                    '<strong onclick="alert(1)">safe</strong>'
                    '<code class="custom">print(1)</code>'
                    '<span class="text-o-color-1 fw-bold fs-5 position-fixed" style="color:red">brand</span>'
                    '<font class="text-o-color-2 fw-bold position-fixed" style="color:red">accent</font>'
                    '<a href="/about" target="_blank" title="About">link</a>'
                )
            },
            None,
            None,
            None,
            None,
        )

        paragraph = snippet.xpath(".//p")[0]
        self.assertEqual(
            serialize_inner_html(paragraph),
            '<strong>safe</strong><code>print(1)</code><span class="text-o-color-1 fw-bold fs-5">brand</span>'
            '<font class="text-o-color-2 fw-bold">accent</font>'
            '<a href="/about" title="About">link</a>',
        )
        self.assertFalse(snippet.xpath(".//*[@onclick] | .//*[@style]"))

        for bad_html in (
            "<script>alert(2)</script>",
            '<img src="x" onerror="alert(3)">',
            '<div style="font-size: 10.75rem;"><font class="text-gradient">87%</font></div>',
            "<p>nested paragraph</p>",
        ):
            with self.subTest(bad_html=bad_html), self.assertRaisesRegex(
                InlineHtmlError, "unsupported HTML tag"
            ):
                edit_snippet_elements(
                    snippet,
                    {"text_0": bad_html},
                    None,
                    None,
                    None,
                    None,
                )

    def test_inline_html_allows_text_animation_markup_and_validates_styles(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><h1>Replace me</h1></section>'
        )
        edit_snippet_elements(
            snippet,
            {
                "text_0": (
                    '<span class="o_animated_text o_animate o_animate_on_scroll o_animate_both_scroll '
                    'o_anim_slide_in o_anim_from_left bogus_cls" '
                    'style="color: red; animation-delay: 0.5S; animation-duration: 1.2s; '
                    '--wanim-intensity: 75; position: fixed" '
                    'data-scroll-zone-start="10" data-scroll-zone-end="90%" data-evil="1">'
                    'Animated</span>'
                    '<span class="text-o-color-1" style="animation-duration: 1s" data-scroll-zone-start="10">'
                    'Static</span>'
                    '<span class="o_animated_text o_animate o_anim_fade_in" '
                    'style="animation-delay: -1s; --wanim-intensity: 150" '
                    'data-scroll-zone-start="150">Clamped</span>'
                )
            },
            None,
            None,
            None,
            None,
        )

        heading = snippet.xpath(".//h1")[0]
        self.assertEqual(
            serialize_inner_html(heading),
            '<span class="o_animated_text o_animate o_animate_on_scroll o_animate_both_scroll '
            'o_anim_slide_in o_anim_from_left" '
            'style="animation-delay: 0.5s; animation-duration: 1.2s; --wanim-intensity: 75" '
            'data-scroll-zone-start="10" data-scroll-zone-end="90%">Animated</span>'
            '<span class="text-o-color-1">Static</span>'
            '<span class="o_animated_text o_animate o_anim_fade_in">Clamped</span>',
        )

    def test_inline_html_allows_extended_span_utility_classes(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><p>Replace me</p></section>'
        )
        edit_snippet_elements(
            snippet,
            {
                "text_0": (
                    '<span class="display-5 o_small base-fs fw-medium fst-normal text-reset '
                    'text-nowrap text-break text-decoration-none text-warning bg-primary text-bg-dark '
                    'text-o-color-1 bg-200 text-muted mt-3 rounded-circle shadow '
                    'text-opacity-75 opacity-50 o_animate o_animate_on_hover text-gradient position-fixed">styled</span>'
                    '<i class="fa fa-check text-o-color-1 bg-o-color-4 me-2 rounded-circle shadow-sm '
                    'text-warning o_animated_text display-1-fs"></i>'
                    '<a href="/about" class="btn btn-primary rounded-pill text-o-color-4 mt-3 '
                    'text-warning text-bg-dark o_animated_text">go</a>'
                )
            },
            None,
            None,
            None,
            None,
        )

        paragraph = snippet.xpath(".//p")[0]
        self.assertEqual(
            serialize_inner_html(paragraph),
            '<span class="o_small base-fs fw-medium text-o-color-1 bg-200 text-muted '
            'text-opacity-75 opacity-50 o_animate o_animate_on_hover">styled</span>'
            '<i class="fa fa-check text-o-color-1 bg-o-color-4 me-2 rounded-circle shadow-sm"></i>'
            '<a href="/about" class="btn btn-primary rounded-pill text-o-color-4">go</a>',
        )

    def test_inline_html_preserves_existing_classes_while_filtering_new_ones(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_banner">'
            '<h1 class="display-3 o_default_snippet_text">Unleash your '
            '<strong class="o_default_snippet_text">'
            '<span class="o_text_highlight o_translate_inline o_text_highlight_circle_2 o_text_highlight_fill">potential</span>.'
            '</strong></h1>'
            '<p><font class="text-gradient">87%</font></p>'
            '</section>'
        )
        edit_snippet_elements(
            snippet,
            {
                "text_0": (
                    'Grow your <strong class="o_default_snippet_text new-bad">'
                    '<span class="o_text_highlight o_translate_inline o_text_highlight_circle_2 '
                    'o_text_highlight_fill position-fixed">business</span>.</strong>'
                ),
                "text_1": '<font class="text-gradient position-fixed">99%</font>',
            },
            None,
            None,
            None,
            None,
        )
        self.assertEqual(
            serialize_inner_html(snippet.xpath(".//h1")[0]),
            'Grow your <strong class="o_default_snippet_text">'
            '<span class="o_text_highlight o_translate_inline o_text_highlight_circle_2 '
            'o_text_highlight_fill">business</span>.</strong>',
        )
        self.assertEqual(
            serialize_inner_html(snippet.xpath(".//p")[0]),
            '<font class="text-gradient">99%</font>',
        )

    def test_inline_html_allows_safe_phrasing_tags(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><p><small class="text-muted">old</small></p></section>'
        )
        edit_snippet_elements(
            snippet,
            {
                "text_0": (
                    '<small class="text-muted new-bad">note</small> '
                    '<mark>key</mark> '
                    'H<sub>2</sub>O x<sup>2</sup> '
                    '<ins>added</ins> <abbr>HTML</abbr> <cite>Ref</cite> '
                    '<q>quote</q> <time>2026</time>'
                )
            },
            None,
            None,
            None,
            None,
        )
        self.assertEqual(
            serialize_inner_html(snippet.xpath(".//p")[0]),
            '<small class="text-muted">note</small> '
            '<mark>key</mark> '
            'H<sub>2</sub>O x<sup>2</sup> '
            '<ins>added</ins> <abbr>HTML</abbr> <cite>Ref</cite> '
            '<q>quote</q> <time>2026</time>',
        )
        with self.assertRaisesRegex(InlineHtmlError, "unsupported HTML tag <label>"):
            edit_snippet_elements(
                snippet,
                {"text_0": "<label>Name</label>"},
                None,
                None,
                None,
                None,
            )

    def test_inline_html_rejects_unsafe_link_schemes(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><p>Replace me</p></section>'
        )
        with self.assertRaises(WebsiteError):
            edit_snippet_elements(
                snippet,
                {"text_0": '<a href="javascript:alert(1)">unsafe</a>'},
                None,
                None,
                None,
                None,
            )

    def test_non_html_markup_is_preserved_as_plain_text(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><p>Replace me</p></section>'
        )
        edit_snippet_elements(
            snippet,
            {"text_0": "**not bold** and [not a link](https://example.com)"},
            None,
            None,
            None,
            None,
        )
        self.assertEqual(
            serialize_inner_html(snippet.xpath(".//p")[0]),
            "**not bold** and [not a link](https://example.com)",
        )

    def test_snippet_options_are_derived_from_odoo_catalog(self) -> None:
        catalog = parse_view_arch(
            """<root><div id="snippet_options">
            <div data-js="Layout" data-selector="section">
              <we-select data-name="width" string="Width">
                <we-button data-select-class="w-50">Half</we-button>
                <we-button data-select-class="w-100">Full</we-button>
              </we-select>
            </div></div></root>"""
        )
        snippet = parse_view_arch(
            '<section class="s_text_block w-50" data-snippet="s_text_block"><p>Hello</p></section>'
        )
        definitions = customize_option_definitions(catalog, snippet)
        self.assertEqual(definitions[0]["id"], "width")
        applied = apply_local_customize_options(catalog, snippet, {"width": "Full"})
        self.assertEqual(applied, {"width": "Full"})
        self.assertIn("w-100", snippet.get("class"))
        self.assertNotIn("w-50", snippet.get("class"))

    def test_global_options_use_scss_and_theme_protected_apis(self) -> None:
        catalog = parse_view_arch(
            """<root><div id="snippet_options"><div data-js="Header" data-selector="header">
            <we-select data-name="header-template" data-variable="header-template" string="Template">
              <we-button data-customize-website-variable="'default'" data-customize-website-views="website.template_header_default">Default</we-button>
              <we-button data-customize-website-variable="'boxed'" data-customize-website-views="website.template_header_boxed">Boxed</we-button>
            </we-select></div></div></root>"""
        )
        with (
            patch("mcp_odoo.tools.website.v18.services.rpc.call_ui_void") as scss,
            patch("mcp_odoo.tools.website.v18.services.customize.apply_customize_data") as customize,
        ):
            applied = website_services.customize.apply_global_customize_options(
                catalog, {"header-template": "Boxed"}, 1, "main"
            )

        scss.assert_called_once_with(
            "web_editor.assets",
            "make_scss_customization",
            None,
            {
                "url": "/website/static/src/scss/options/user_values.scss",
                "values": {"header-template": "'boxed'"},
                "context": {"website_id": 1},
            },
            "main",
        )
        customize.assert_called_once_with(
            True,
            ["website.template_header_boxed"],
            ["website.template_header_default"],
            False,
            1,
            "main",
        )
        self.assertEqual(applied, {"header-template": "Boxed"})

    def test_false_disables_a_single_choice_website_view_toggle(self) -> None:
        catalog = parse_view_arch(
            """<root><div id="snippet_options"><div data-js="Header" data-selector="header">
            <we-button title="Show/hide text element"
                        data-customize-website-views="website.header_text_element"/>
            </div></div></root>"""
        )
        with patch("mcp_odoo.tools.website.v18.services.customize.apply_customize_data") as customize:
            applied = website_services.customize.apply_global_customize_options(
                catalog, {"show-hide-text-element": False}, 1, "main"
            )

        self.assertEqual(applied, {"show-hide-text-element": False})
        customize.assert_called_once_with(
            True,
            [],
            ["website.header_text_element"],
            False,
            1,
            "main",
        )

    def test_customize_data_uses_void_tolerant_calls_for_view_mutations(self) -> None:
        records = [{"id": 12, "key": "website.option", "active": True, "website_id": False}]
        with (
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=records) as rpc,
            patch("mcp_odoo.tools.website.v18.services.rpc.call_ui_void") as ui_call,
        ):
            website_services.customize.apply_customize_data(
                True, [], ["website.option"], True, 1, "main"
            )

        rpc.assert_any_call(
            "ir.ui.view",
            "search_read",
            [[("key", "in", ["website.option"]), "|", ("website_id", "=", 1), ("website_id", "=", False)]],
            {"fields": ["id", "key", "active", "website_id"], "context": {"active_test": False, "website_id": 1}},
            "main",
        )
        rpc.assert_any_call(
            "ir.ui.view",
            "write",
            [[12], {"active": False}],
            {"context": {"website_id": 1}},
            "main",
        )
        ui_call.assert_called_once_with(
            "ir.ui.view",
            "reset_arch",
            [12],
            {"mode": "hard", "context": {"website_id": 1}},
            "main",
        )

    def test_customize_data_disables_before_enabling_and_deduplicates_website_views(self) -> None:
        records = [
            {"id": 10, "key": "website.template_header_default", "active": False, "website_id": False},
            {"id": 11, "key": "website.template_header_default", "active": True, "website_id": [1, "Site 1"]},
            {"id": 20, "key": "website.template_header_sidebar", "active": False, "website_id": False},
            {"id": 21, "key": "website.no_autohide_menu", "active": True, "website_id": False},
            {"id": 99, "key": "website.template_header_sidebar", "active": False, "website_id": [2, "Site 2"]},
        ]
        with patch("mcp_odoo.tools.website.v18.services.rpc.call") as rpc:
            rpc.side_effect = [records, True, True]
            website_services.customize.apply_customize_data(
                True,
                ["website.template_header_sidebar", "website.no_autohide_menu"],
                ["website.template_header_default"],
                False,
                1,
                "main",
            )

        write_calls = [call for call in rpc.call_args_list if call.args[1] == "write"]
        self.assertEqual(
            write_calls,
            [
                call(
                    "ir.ui.view",
                    "write",
                    [[11], {"active": False}],
                    {"context": {"website_id": 1}},
                    "main",
                ),
                call(
                    "ir.ui.view",
                    "write",
                    [[20], {"active": True}],
                    {"context": {"website_id": 1}},
                    "main",
                ),
            ],
        )

    def test_global_options_apply_default_variables_unless_overridden(self) -> None:
        catalog = parse_view_arch(
            """<root><div id="snippet_options"><div data-js="Header" data-selector="header">
            <we-select data-name="header-template" data-variable="header-template"
                       data-default-variables="header-links-style: default" string="Template">
              <we-button data-customize-website-variable="'default'" data-customize-website-views="website.template_header_default">Default</we-button>
              <we-button data-customize-website-variable="'boxed'" data-customize-website-views="website.template_header_boxed"
                         data-customize-website-variables="header-links-style: pills">Boxed</we-button>
              <we-button data-customize-website-variable="'sidebar'" data-customize-website-views="website.template_header_sidebar, website.no_autohide_menu">Sidebar</we-button>
            </we-select></div></div></root>"""
        )
        with (
            patch("mcp_odoo.tools.website.v18.services.rpc.call_ui_void") as scss,
            patch("mcp_odoo.tools.website.v18.services.customize.apply_customize_data") as customize,
        ):
            website_services.customize.apply_global_customize_options(
                catalog, {"header-template": "'sidebar'"}, 1, "main"
            )

        scss.assert_called_once_with(
            "web_editor.assets",
            "make_scss_customization",
            None,
            {
                "url": "/website/static/src/scss/options/user_values.scss",
                "values": {"header-links-style": "'default'", "header-template": "'sidebar'"},
                "context": {"website_id": 1},
            },
            "main",
        )
        customize.assert_called_once_with(
            True,
            ["website.template_header_sidebar", "website.no_autohide_menu"],
            ["website.template_header_default", "website.template_header_boxed"],
            False,
            1,
            "main",
        )

    def test_mega_menu_region_keys_are_validated(self) -> None:
        self.assertEqual(website_services.regions.mega_menu_id("o_mega_menu_42"), 42)
        with self.assertRaisesRegex(ValueError, "invalid mega-menu"):
            website_services.regions.mega_menu_id("o_mega_menu_not-an-id")

    def test_page_view_save_uses_odoo_editor_contract(self) -> None:
        root = parse_view_arch(
            '<t><div id="wrap" class="oe_structure"><section data-snippet="s_text_block"><p>Hello</p></section></div></t>'
        )
        with patch("mcp_odoo.tools.website.v18.services.rpc.call_ui_void") as save:
            website_services.views.save_page_view(50, root, 1, "test-odoo-mcp")

        save.assert_called_once_with(
            "ir.ui.view",
            "save",
            [50],
            {
                "value": '<div id="wrap" class="oe_structure"><section data-snippet="s_text_block"><p>Hello</p></section></div>',
                "xpath": "//*[@id='wrap']",
                "context": {"website_id": 1, "delay_translations": False},
            },
            "test-odoo-mcp",
        )

    def test_list_snippets_uses_odoo_web_api_without_a_browser(self) -> None:
        listed = [{"name": "Team", "key": "s_company_team_detail", "kind": "snippet"}]
        with (
            patch(
                "mcp_odoo.tools.website.v18.services.views.editor_target",
                return_value=(1, "/", None),
            ),
            patch(
                "mcp_odoo.tools.website.v18.services.catalog.list_snippets",
                return_value=listed,
            ) as mock_list,
        ):
            result = list_snippets(search="team", limit=25)

        mock_list.assert_called_once_with(1, None, search="team", limit=25)
        self.assertEqual(result["snippets"][0]["key"], "s_company_team_detail")

    def test_insert_snippet_uses_ir_ui_view_save_without_a_browser(self) -> None:
        page = {"id": 21, "view_id": [50, "About"]}
        root = parse_view_arch(
            '<t t-name="website.about"><div id="wrap" class="oe_structure oe_empty"/></t>'
        )
        source = parse_view_arch(
            '<section class="s_text_block" data-snippet="s_text_block"><p>Default</p><p>Second</p></section>'
        )
        catalog = MagicMock()
        with (
            patch(
                "mcp_odoo.tools.website.v18.services.views.editor_target",
                return_value=(1, "/about", page),
            ),
            patch(
                "mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog",
                return_value=catalog,
            ) as mock_render_catalog,
            patch(
                "mcp_odoo.tools.website.v18.services.catalog.snippet_source_from_catalog",
                return_value=source,
            ) as mock_source,
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch("mcp_odoo.tools.website.v18.services.views.page_view_arch", return_value=(50, root)),
            patch("mcp_odoo.tools.website.v18.services.views.save_page_view") as save_view,
        ):
            result = insert_snippet(
                "s_text_block",
                page_id=21,
                texts={"text_0": "Welcome", "text_1": "Read <strong>more</strong>"},
            )

        mock_render_catalog.assert_called_once_with(1, None)
        mock_source.assert_called_once_with(catalog, "s_text_block", 1, None)
        save_view.assert_called_once_with(50, root, 1, None)
        self.assertTrue(result["saved"])
        rendered = snippet_descriptions(root)[0]
        self.assertEqual(rendered["text_fields"][0]["value"], "Welcome")
        self.assertEqual(rendered["text_fields"][1]["value"], "Read <strong>more</strong>")
        self.assertNotIn("formatting", rendered["text_fields"][1])

    def test_page_snippet_inspection_reads_regular_blocks_from_view_arch(self) -> None:
        page = {"id": 21, "view_id": [50, "About"]}
        root = parse_view_arch(
            """<t><div id="wrap" class="oe_structure">
            <section class="s_text_block pt144 pb160" data-snippet="s_text_block" data-name="Text">
                <h2 class="display-3 text-center">Title</h2>
                <p style="text-align: right;">Hello <strong>team</strong></p>
                <a href="/about" class="btn btn-secondary btn-lg">More</a>
                <img src="/image" alt="Team"/>
            </section>
            </div></t>"""
        )
        with (
            patch(
                "mcp_odoo.tools.website.v18.services.views.editor_target",
                return_value=(1, "/about", page),
            ),
            patch("mcp_odoo.tools.website.v18.services.views.page_view_arch", return_value=(50, root)),
        ):
            result = list_page_snippets(page_id=21)

        snippet = result["snippets"][0]
        self.assertEqual(snippet["key"], "s_text_block")
        self.assertEqual(snippet["spacing"], {"top": 144, "bottom": 160})
        self.assertEqual(snippet["device_visibility"], "all")
        self.assertEqual(
            [field["id"] for field in snippet["text_fields"]],
            ["text_0", "text_1", "text_2"],
        )
        self.assertEqual(snippet["text_fields"][0]["align"], "center")
        self.assertEqual(snippet["text_fields"][0]["style"], "display-3")
        self.assertEqual(snippet["text_fields"][1]["value"], "Hello <strong>team</strong>")
        self.assertEqual(snippet["text_fields"][1]["align"], "right")
        self.assertNotIn("style", snippet["text_fields"][1])
        self.assertNotIn("formatting", snippet["text_fields"][1])
        self.assertNotIn("ranges", snippet["text_fields"][1])
        self.assertEqual(snippet["links"][0]["value"], "/about")
        self.assertEqual(snippet["links"][0]["classes"], "btn btn-secondary btn-lg")
        self.assertEqual(snippet["images"][0]["alt"], "Team")

    def test_snippet_descriptions_report_spacing_device_visibility_and_sparse_formatting(self) -> None:
        page = parse_view_arch(
            """<t><div id="wrap">
            <section class="s_cover pt96 o_snippet_mobile_invisible d-none d-lg-block"
                     style="padding-top: 24px !important" data-snippet="s_cover">
                <h1 class="h2-fs">Heading</h1>
                <p>Plain paragraph</p>
                <a href="/go">Go</a>
            </section>
            <section class="s_cta pb32 o_snippet_desktop_invisible d-lg-none" data-snippet="s_cta">
                <span class="lead text-start">Callout</span>
            </section>
            </div></t>"""
        )
        first, second = snippet_descriptions(page)
        self.assertEqual(first["spacing"], {"top": 96})
        self.assertEqual(first["device_visibility"], "desktop")
        self.assertEqual(first["text_fields"][0]["style"], "h2")
        self.assertNotIn("align", first["text_fields"][0])
        self.assertNotIn("align", first["text_fields"][1])
        self.assertNotIn("style", first["text_fields"][1])
        self.assertEqual(first["links"][0]["classes"], "")

        self.assertEqual(second["spacing"], {"bottom": 32})
        self.assertEqual(second["device_visibility"], "mobile")
        self.assertEqual(second["text_fields"][0]["align"], "left")
        self.assertEqual(second["text_fields"][0]["style"], "lead")

    def test_snippet_descriptions_populate_item_col_ownership_and_subelement_spacing(self) -> None:
        page = parse_view_arch(
            """<t><div id="wrap">
            <section class="s_key_benefits pt48 pb48" data-snippet="s_key_benefits">
                <div class="container">
                    <div class="row">
                        <div class="col-lg-12 pb16">
                            <h2>Main heading</h2>
                        </div>
                        <div class="col-lg-4 pt48 pb24" data-name="Benefit">
                            <img src="/a.png" alt="A"/>
                            <h3>One</h3>
                            <a href="/one" class="btn btn-primary">Read</a>
                        </div>
                        <div class="col-lg-4 pt48 pb24 d-none d-lg-block o_snippet_mobile_invisible" data-name="Benefit">
                            <img src="/b.png" alt="B"/>
                            <h3>Two</h3>
                            <a href="/two" class="btn btn-secondary">Read</a>
                        </div>
                    </div>
                </div>
            </section>
            </div></t>"""
        )
        desc = snippet_descriptions(page)[0]
        # Heading in col_0 (col-lg-12, not a named Benefit repeatable item -> item_id=item_0 because multi-col row)
        self.assertEqual(desc["text_fields"][0]["col_id"], "col_0")
        self.assertEqual(desc["text_fields"][0]["item_id"], "item_0")
        self.assertEqual(desc["text_fields"][1]["col_id"], "col_1")
        self.assertEqual(desc["text_fields"][1]["item_id"], "item_1")
        self.assertEqual(desc["links"][0]["col_id"], "col_1")
        self.assertEqual(desc["links"][0]["item_id"], "item_1")
        self.assertEqual(desc["images"][1]["col_id"], "col_2")
        self.assertEqual(desc["images"][1]["item_id"], "item_2")

        self.assertEqual(desc["columns"][0]["spacing"], {"bottom": 16})
        self.assertNotIn("device_visibility", desc["columns"][0])
        self.assertEqual(desc["columns"][1]["spacing"], {"top": 48, "bottom": 24})
        self.assertEqual(desc["columns"][2]["device_visibility"], "desktop")

        self.assertEqual(desc["repeatable_items"][1]["spacing"], {"top": 48, "bottom": 24})
        self.assertNotIn("device_visibility", desc["repeatable_items"][1])
        self.assertEqual(desc["repeatable_items"][2]["device_visibility"], "desktop")

    def test_snippet_descriptions_distinguish_nested_item_from_enclosing_column(self) -> None:
        page = parse_view_arch(
            """<t><div id="wrap">
            <section class="s_custom pt32 pb32" data-snippet="s_custom">
                <div class="container">
                    <div class="row">
                        <div class="col-lg-12 pt16 pb16">
                            <div data-name="Card" class="pt8 pb8"><p>Card A</p><a href="/a">A</a><img src="/a.png"/></div>
                            <div data-name="Card" class="pb8 d-lg-none o_snippet_desktop_invisible"><p>Card B</p></div>
                        </div>
                    </div>
                </div>
            </section>
            </div></t>"""
        )
        desc = snippet_descriptions(page)[0]
        self.assertEqual(desc["text_fields"][0]["item_id"], "item_0")
        self.assertEqual(desc["text_fields"][0]["col_id"], "col_0")
        self.assertEqual(desc["text_fields"][2]["item_id"], "item_1")
        self.assertEqual(desc["text_fields"][2]["col_id"], "col_0")
        self.assertEqual(desc["links"][0]["item_id"], "item_0")
        self.assertEqual(desc["links"][0]["col_id"], "col_0")
        self.assertEqual(desc["images"][0]["item_id"], "item_0")
        self.assertEqual(desc["images"][0]["col_id"], "col_0")
        self.assertEqual(desc["repeatable_items"][0]["spacing"], {"top": 8, "bottom": 8})
        self.assertEqual(desc["repeatable_items"][1]["spacing"], {"bottom": 8})
        self.assertEqual(desc["repeatable_items"][1]["device_visibility"], "mobile")

    def test_background_images_are_discovered_and_updated_without_changing_other_styles(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_carousel"><div class="carousel-item oe_img_bg" '
            'style="background-image: url(\'/web/image/old.jpg\'); background-position: 50% 70%;">'
            "<h2>Welcome</h2></div></section>"
        )
        page = parse_view_arch(
            '<t><div id="wrap"><section data-snippet="s_carousel"><div '
            'class="carousel-item oe_img_bg" style="background-image: url(\'/web/image/old.jpg\'); '
            'background-position: 50% 70%;"><h2>Welcome</h2></div></section></div></t>'
        )
        description = snippet_descriptions(page)[0]
        self.assertEqual(
            description["background_images"],
            [{"id": "background_image_0", "dom_index": 0, "value": "/web/image/old.jpg"}],
        )

        result = edit_snippet_elements(
            snippet,
            None,
            None,
            None,
            None,
            None,
            {"background_image_0": 'https://cdn.example.com/hero"quoted.jpg'},
        )

        style = snippet.xpath(".//div")[0].get("style")
        self.assertIn('background-image: url("https://cdn.example.com/hero\\"quoted.jpg")', style)
        self.assertIn("background-position: 50% 70%", style)
        self.assertEqual(result["background_images"], ["background_image_0"])

    def test_background_image_urls_reject_unsafe_schemes_and_unknown_fields(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_cover"><div class="oe_img_bg" '
            'style="background-image: url(/web/image/original.jpg)"></div></section>'
        )
        unsafe_values = (
            "javascript:alert(1)",
            "data:image/png;base64,abc",
            "//cdn.example.com/image.jpg",
        )
        for value in unsafe_values:
            with self.subTest(value=value), self.assertRaises(WebsiteError):
                edit_snippet_elements(
                    snippet, None, None, None, None, None, {"background_image_0": value}
                )
        with self.assertRaisesRegex(WebsiteError, "unknown background image"):
            edit_snippet_elements(
                snippet,
                None,
                None,
                None,
                None,
                None,
                {"background_image_1": "/web/image/x.jpg"},
            )

    def test_device_visibility_uses_odoo_responsive_classes_and_can_be_cleared(self) -> None:
        snippet = parse_view_arch(
            '<section class="s_text_block" data-snippet="s_text_block"><p>Welcome</p></section>'
        )

        self.assertEqual(set_device_visibility(snippet, "desktop"), "desktop")
        self.assertTrue(
            {"d-none", "d-lg-block", "o_snippet_mobile_invisible"}
            <= set(snippet.get("class").split())
        )
        set_device_visibility(snippet, "mobile")
        self.assertTrue(
            {"d-lg-none", "o_snippet_desktop_invisible"}
            <= set(snippet.get("class").split())
        )
        self.assertNotIn("d-none", snippet.get("class").split())
        set_device_visibility(snippet, "all")
        self.assertEqual(snippet.get("class"), "s_text_block")
        with self.assertRaisesRegex(WebsiteError, "device_visibility"):
            set_device_visibility(snippet, "tablet")

    def test_snippet_spacing_updates_only_requested_edges_with_bounded_pixels(self) -> None:
        snippet = parse_view_arch(
            '<section class="pt80 pt-3 pb80 pb-4" '
            'style="color: red; padding-top: 99px !important; padding-bottom: 50px" '
            'data-snippet="s_image_text"><p>Text</p></section>'
        )

        # Updating only top replaces pt* / pt-* and clears padding-top inline style, leaving bottom untouched.
        result_top = set_snippet_spacing(snippet, {"top": 144})
        self.assertEqual(result_top, {"top": 144})
        classes = set(snippet.get("class").split())
        self.assertIn("pt144", classes)
        self.assertNotIn("pt80", classes)
        self.assertNotIn("pt-3", classes)
        self.assertIn("pb80", classes)
        self.assertIn("pb-4", classes)
        self.assertEqual(snippet.get("style"), "color: red; padding-bottom: 50px")

        # Updating both edges replaces both with Odoo pt*/pb* classes (including pt0/pb0) and clears inline padding.
        result = set_snippet_spacing(snippet, {"top": 24, "bottom": 0})
        self.assertEqual(result, {"top": 24, "bottom": 0})
        self.assertEqual(snippet.get("style"), "color: red")
        classes = set(snippet.get("class").split())
        self.assertIn("pt24", classes)
        self.assertIn("pb0", classes)
        self.assertNotIn("pt144", classes)
        self.assertNotIn("pb80", classes)
        self.assertNotIn("pb-4", classes)

        # Non-grid values, out-of-range values, bools, and unknown edges are rejected.
        for invalid in (
            {},
            {"left": 24},
            {"top": -1},
            {"bottom": 257},
            {"top": 10},
            {"bottom": 20},
            {"top": True},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(WebsiteError):
                set_snippet_spacing(snippet, invalid)

    def test_switch_theme_uses_the_odoo_choose_theme_action(self) -> None:
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website.v18.tools.themes.available_themes",
                return_value=[
                    {"id": 45, "name": "theme_test", "shortdesc": "Theme Test", "state": "uninstalled"}
                ],
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call_public", return_value={"type": "ir.actions.act_window"}) as public_call,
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
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call_ui_void") as ui_call,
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

    def test_get_custom_scss_returns_decoded_attachment_for_selected_website(self) -> None:
        scss = "footer { border-top: 1px solid red; }"
        encoded = base64.b64encode(scss.encode("utf-8")).decode("ascii")
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=7),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.call",
                return_value=[{"id": 99, "datas": encoded}],
            ) as call_mock,
        ):
            result = get_custom_scss(website_id=7, database="main")

        asset_url = "/website/static/src/scss/user_custom_rules.scss"
        self.assertEqual(
            result,
            {
                "website_id": 7,
                "asset": asset_url,
                "customized": True,
                "scss": scss,
            },
        )
        call_mock.assert_called_once_with(
            "ir.attachment",
            "search_read",
            [[
                ("url", "=", f"/_custom/web.assets_frontend{asset_url}"),
                ("website_id", "=", 7),
            ]],
            {"fields": ["id", "datas"], "limit": 1, "order": "id desc"},
            "main",
        )

    def test_get_custom_scss_returns_empty_string_when_uncustomized(self) -> None:
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=3),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=[]),
        ):
            result = get_custom_scss(database="main")

        self.assertEqual(
            result,
            {
                "website_id": 3,
                "asset": "/website/static/src/scss/user_custom_rules.scss",
                "customized": False,
                "scss": "",
            },
        )

    def test_set_custom_scss_replaces_fixed_asset_for_selected_website(self) -> None:
        scss = "footer { border-top: 1px solid red; }"
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=7),
            patch("mcp_odoo.tools.website.v18.services.rpc.call_ui_void") as ui_call,
        ):
            result = set_custom_scss(scss, website_id=7, database="main")

        asset_url = "/website/static/src/scss/user_custom_rules.scss"
        self.assertEqual(
            result,
            {"website_id": 7, "asset": asset_url, "replaced": True},
        )
        ui_call.assert_called_once_with(
            "web_editor.assets",
            "save_asset",
            None,
            {
                "url": asset_url,
                "bundle": "web.assets_frontend",
                "content": scss,
                "file_type": "scss",
                "context": {"website_id": 7},
            },
            "main",
            ("url", "bundle", "content", "file_type"),
        )

    def test_set_theme_options_serializes_scss_lists_such_as_google_fonts(self) -> None:
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch("mcp_odoo.tools.website.v18.services.rpc.call_ui_void") as ui_call,
        ):
            result = set_theme_options(
                variables={"google-fonts": ["Inter", "Inter Tight"], "font": "Inter"},
                website_id=1,
            )

        self.assertEqual(result["applied"]["variables"]["google-fonts"], "('Inter', 'Inter Tight')")
        self.assertEqual(result["applied"]["variables"]["font"], "'Inter'")
        ui_call.assert_called_once()

    def test_desktop_only_snippets_remain_inspectable_while_hidden_nodes_stay_excluded(self) -> None:
        page = parse_view_arch(
            """<t><div id="wrap">
            <section class="s_text_block d-none d-lg-block o_snippet_mobile_invisible" data-snippet="s_text_block">
                <p>Desktop text</p>
                <p class="d-none">Truly hidden</p>
                <a href="/go">Go</a>
            </section>
            </div></t>"""
        )
        desc = snippet_descriptions(page)[0]
        self.assertEqual([f["value"] for f in desc["text_fields"]], ["Desktop text", "Go"])
        self.assertEqual([l["value"] for l in desc["links"]], ["/go"])

    def test_standalone_non_icon_spans_are_discovered_as_text_fields(self) -> None:
        page = parse_view_arch(
            """<t><div id="wrap">
            <section data-snippet="s_custom">
                <div class="d-flex">
                    <span class="fa fa-shield"></span>
                    <div><h4>Title</h4><span class="small">Subtitle text</span></div>
                </div>
                <p>Inline <span class="fw-bold">word</span></p>
            </section>
            </div></t>"""
        )
        desc = snippet_descriptions(page)[0]
        values = [f["value"] for f in desc["text_fields"]]
        self.assertEqual(values, ["Title", "Subtitle text", 'Inline <span class="fw-bold">word</span>'])

    def test_inline_html_allows_button_and_icon_classes_while_stripping_unsafe_markup(self) -> None:
        snippet = parse_view_arch('<section data-snippet="s_text_block"><p>Old</p></section>')
        edit_snippet_elements(
            snippet,
            {
                "text_0": (
                    '<i class="fa fa-phone fa-fw me-2 position-fixed"></i>'
                    '<a href="/join" class="btn btn-primary flat text-uppercase position-absolute">Join</a>'
                )
            },
            None,
            None,
            None,
            None,
        )
        self.assertEqual(
            serialize_inner_html(snippet.xpath(".//p")[0]),
            '<i class="fa fa-phone fa-fw me-2"></i>'
            '<a href="/join" class="btn btn-primary flat text-uppercase">Join</a>',
        )

    def test_edit_snippet_elements_resolves_links_before_clearing_earlier_text_fields(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_text_block">'
            '<ul><li><a href="/a">A</a></li><li><a href="/b">B</a></li></ul>'
            "</section>"
        )
        edit_snippet_elements(
            snippet,
            {"text_0": "", "text_3": "Updated B"},
            {"link_1": "/new-b"},
            None,
            None,
            None,
        )
        links = snippet.xpath(".//a[@href]")
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].get("href"), "/new-b")
        self.assertEqual(links[0].text, "Updated B")

    def test_local_customize_options_handle_target_exclude_colors_filter_shape_columns_and_shadow(self) -> None:
        catalog = parse_view_arch(
            """<root><div id="snippet_options">
            <div data-js="ContainerWidth" data-selector="section" data-target="> .container, > .o_container_small">
              <we-button-group string="Content Width">
                <we-button data-select-class="o_container_small" title="Small"/>
                <we-button data-select-class="container" title="Regular"/>
              </we-button-group>
            </div>
            <div data-js="layout_column" data-selector="section" data-target="> .s_allow_columns">
              <we-select data-name="column_count_opt">
                <we-button data-select-count="2">2</we-button>
                <we-button data-select-count="3">3</we-button>
              </we-select>
            </div>
            <div data-js="ColoredLevelBackground" data-selector="section">
              <we-colorpicker data-name="bg_color_opt" data-color-prefix="bg-" data-with-combinations="selectColorCombination"/>
              <we-colorpicker data-name="bg_filter_opt" data-select-filter-color="" data-color-prefix="bg-"/>
            </div>
            <div data-js="BackgroundImage" data-selector="section">
              <we-imagepicker data-name="bg_image_opt" data-background=""/>
            </div>
            <div data-js="BackgroundShape" data-selector="section">
              <we-select-pager data-name="bg_shape_opt">
                <we-button data-shape="web_editor/Blobs/12" data-select-label="Blob 12"/>
              </we-select-pager>
            </div>
            <div data-js="Box" data-selector="section .row > div">
              <we-button-group string="Shadow" data-shadow-class="shadow">
                <we-button data-set-shadow="">None</we-button>
                <we-button data-set-shadow="outset">Outset</we-button>
              </we-button-group>
            </div>
            <div data-js="sizing_x" data-selector=".row > div"/>
            </div></root>"""
        )
        snippet = parse_view_arch(
            '<section class="s_text_block" data-snippet="s_text_block">'
            '<div class="container s_allow_columns"><p>Hello</p></div></section>'
        )
        apply_local_customize_options(
            catalog,
            snippet,
            {
                "content-width": "Small",
                "column_count_opt": "2",
                "bg_color_opt": "o_cc2",
                "bg_image_opt": "https://cdn.example.com/bg.jpg",
                "bg_filter_opt": "rgba(237, 28, 36, 0.5)",
                "bg_shape_opt": "web_editor/Blobs/12",
            },
        )
        inner = snippet.xpath("./div[contains(@class, 's_allow_columns')]")[0]
        self.assertIn("o_container_small", inner.get("class"))
        self.assertEqual(len(inner.xpath("./div[@class='row']/div")), 2)
        self.assertIn("o_cc2", snippet.get("class"))
        self.assertIn("oe_img_bg", snippet.get("class"))
        self.assertTrue(snippet.xpath("./div[contains(@class, 'o_we_bg_filter')]"))
        self.assertTrue(snippet.xpath("./div[contains(@class, 'o_web_editor_Blobs_12')]"))

        col0 = website_api.find_repeatable_item(snippet, "col_0")
        apply_local_customize_options(
            catalog,
            col0,
            {"shadow": "Outset", "column_width": 5, "column_offset": 1},
        )
        self.assertIn("shadow", col0.get("class"))
        self.assertIn("col-lg-5", col0.get("class"))
        self.assertIn("offset-lg-1", col0.get("class"))

    def test_text_alignment_and_text_styles_update_bootstrap_classes(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_title"><h2 class="display-3-fs" style="text-align: left;">Title</h2></section>'
        )
        website_api.set_text_alignment(snippet, {"text_0": "center"})
        website_api.set_text_styles(snippet, {"text_0": "default"})
        h2 = snippet.xpath(".//h2")[0]
        self.assertIn("text-center", h2.get("class"))
        self.assertNotIn("display-3-fs", h2.get("class") or "")
        self.assertIsNone(h2.get("style"))

    def test_extended_text_style_classes_are_cleared_inspected_and_preserved(self) -> None:
        from typing import get_args
        from mcp_odoo.tools.website.v18.api import xml as website_xml
        from mcp_odoo.tools.website.v18.tools import params as website_params

        self.assertEqual(set(get_args(website_params.TextStyleName)), set(website_xml.TEXT_STYLE_CLASSES))

        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><p class="o_small fw-bold">Body</p></section>'
        )
        website_api.set_text_styles(snippet, {"text_0": "o_small"})
        p = snippet.xpath(".//p")[0]
        self.assertEqual((p.get("class") or "").split(), ["fw-bold", "o_small-fs"])
        self.assertEqual(website_api.extract_text_style(p), "o_small")
        self.assertEqual(website_api.extract_text_classes(p), "fw-bold")
        website_api.set_text_classes(snippet, {"text_0": "text-muted fs-5"})
        self.assertEqual((p.get("class") or "").split(), ["o_small-fs", "text-muted", "fs-5"])
        website_api.set_text_styles(snippet, {"text_0": "default"})
        self.assertEqual((p.get("class") or "").split(), ["text-muted", "fs-5"])

        snippet = parse_view_arch(
            '<section data-snippet="s_text_block"><p class="o_small-fs o_small">Body</p></section>'
        )
        website_api.set_text_tags(snippet, {"text_0": "h4"})
        self.assertIsNone(snippet.xpath(".//h4")[0].get("class"))

    def test_global_customize_options_handle_checkbox_pipes_and_website_level_color(self) -> None:
        catalog = parse_view_arch(
            """<root><div id="snippet_options">
            <div data-js="WebsiteLevelColor" data-selector="#wrapwrap > footer">
              <we-colorpicker data-customize-website-color="" data-color="footer"
                              data-customize-website-layer2-color="" data-layer-color="footer-custom"
                              data-layer-gradient="footer-gradient"/>
              <we-checkbox data-name="footer_copyright_opt"
                           data-customize-website-views="website.footer_no_copyright|"/>
              <we-checkbox data-name="footer_scrolltop_opt"
                           data-customize-website-views="website.option_footer_scrolltop"
                           data-customize-website-variable="false|true"
                           data-variable="footer-scrolltop"/>
            </div></div></root>"""
        )
        with (
            patch("mcp_odoo.tools.website.v18.services.rpc.call_ui_void") as scss,
            patch("mcp_odoo.tools.website.v18.services.customize.apply_customize_data") as customize,
        ):
            website_services.customize.apply_global_customize_options(
                catalog,
                {
                    "footer": "rgba(0, 0, 0, 0.5)",
                    "footer_copyright_opt": True,
                    "footer_scrolltop_opt": True,
                },
                1,
                "main",
            )
        customize.assert_any_call(True, [], ["website.footer_no_copyright"], False, 1, "main")
        customize.assert_any_call(True, ["website.option_footer_scrolltop"], [], False, 1, "main")
        urls = {call.args[3]["url"]: call.args[3]["values"] for call in scss.call_args_list}
        self.assertEqual(
            urls["/website/static/src/scss/options/colors/user_color_palette.scss"]["footer-custom"],
            "rgba(0, 0, 0, 0.5)",
        )
        self.assertEqual(
            urls["/website/static/src/scss/options/user_values.scss"]["footer-scrolltop"],
            "true",
        )

    def test_header_cta_and_footer_copyright_edits_use_ir_ui_view_save(self) -> None:
        view_archs = {
            77: {
                "id": 77,
                "key": "website.header_call_to_action",
                "name": "Header Call to Action",
                "website_id": False,
                "active": True,
                "arch": '<data><xpath expr="." position="inside"><li><div class="oe_structure"><section><div class="container"><a href="/contactus" class="oe_unremovable btn btn-primary btn_cta">Contact Us</a></div></section></div></li></xpath></data>',
            },
            78: {
                "id": 78,
                "key": "website.header_text_element",
                "name": "Header Text element",
                "website_id": False,
                "active": True,
                "arch": '<data><xpath expr="." position="inside"><li><t t-if="a"><div>A</div></t><t t-else=""><div class="s_text_block"><a href="tel:+1" class="nav-link o_nav-link_secondary">+1</a></div></t></li></xpath></data>',
            },
            88: {
                "id": 88,
                "key": "website.footer_copyright_company_name",
                "name": "Copyright",
                "website_id": False,
                "active": True,
                "arch": '<data><xpath expr="//span" position="replace"><span class="o_footer_copyright_name me-2">Copyright © Company name</span></xpath></data>',
            },
        }

        def fake_call(model, method, args, kwargs, db):
            if method == "search_read":
                domain = args[0]
                keys = next((cond[2] for cond in domain if isinstance(cond, (list, tuple)) and cond[0] == "key" and cond[1] == "in"), None)
                if keys is not None:
                    return [v for v in view_archs.values() if v["key"] in keys]
                return []
            if method == "read":
                return [view_archs[i] for i in args[0]]
            return []

        catalog = parse_view_arch('<root><div id="snippet_options"/></root>')
        with (
            patch("mcp_odoo.tools.website.v18.services.views.editor_target", return_value=(1, "/", None)),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", side_effect=fake_call),
            patch("mcp_odoo.tools.website.v18.services.views.save_view_section") as save_section,
        ):
            header_slots = website_18.list_page_snippets(region="header")["snippets"]
            self.assertEqual(
                [s["key"] for s in header_slots],
                ["website.header_call_to_action", "website.header_text_element"],
            )
            website_18.edit_header(
                slot="website.header_call_to_action",
                texts={"text_0": "Join"},
                links={"link_0": "/join"},
                link_classes={"link_0": "btn btn-secondary"},
            )
            website_18.edit_header(
                slot="website.header_text_element",
                texts={"text_0": "Donate"},
                links={"link_0": "/donate"},
                link_classes={"link_0": "btn btn-custom bg-o-color-1 text-o-color-4"},
            )
            website_18.edit_footer(
                slot="website.footer_copyright_company_name",
                texts={"text_0": "Copyright © Example"},
            )
            with self.assertRaises(ValueError):
                website_18.edit_snippet("o_header", 0, texts={"text_0": "Nope"})
            with self.assertRaises(ValueError):
                website_18.edit_snippet("o_footer", 0, texts={"text_0": "Nope"})
            with self.assertRaises(ValueError):
                website_18.edit_snippet("o_mega_menu_12", 0, texts={"text_0": "Nope"})

        self.assertEqual(save_section.call_count, 3)
        self.assertEqual(save_section.call_args_list[0].args[0], 77)
        self.assertEqual(save_section.call_args_list[0].args[2], "/data/xpath/li/div")
        cta_el = save_section.call_args_list[0].args[1]
        self.assertIn("btn-secondary", cta_el.xpath(".//a")[0].get("class"))
        self.assertIn("oe_unremovable", cta_el.xpath(".//a")[0].get("class"))
        self.assertEqual(save_section.call_args_list[1].args[0], 78)
        self.assertEqual(save_section.call_args_list[1].args[2], "/data/xpath/li/t[2]/div")
        self.assertEqual(save_section.call_args_list[2].args[0], 88)
        self.assertEqual(save_section.call_args_list[2].args[2], "/data/xpath/span")

    def test_edit_footer_block_and_edit_mega_menu_persist_changes(self) -> None:
        footer_root = parse_view_arch(
            '<t><div id="footer"><section data-snippet="s_text_block"><div class="container">'
            '<div class="row"><div class="col-lg-4"><h5>Links</h5><p>Hello</p></div></div>'
            '</div></section></div></t>'
        )
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-js="sizing_x" data-selector="section .row > div"/>'
            '</div></root>'
        )
        with (
            patch("mcp_odoo.tools.website.v18.services.views.editor_target", return_value=(1, "/", None)),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch(
                "mcp_odoo.tools.website.v18.services.regions.active_footer_view",
                return_value=(91, footer_root, footer_root.xpath(".//div[@id='footer']")[0]),
            ),
            patch("mcp_odoo.tools.website.v18.services.views.save_view_section") as save_section,
        ):
            res = website_18.edit_footer(
                occurrence=0,
                item="col_0",
                options={"column_width": "3", "mobile_column_width": "12"},
                texts={"text_0": "Updated"},
            )
        self.assertTrue(res["saved"])
        self.assertEqual(save_section.call_args.args[0], 91)
        col_cls = footer_root.xpath(".//div[@id='footer']//div[contains(@class,'col-lg-3')]")[0].get("class")
        self.assertIn("col-12", col_cls)

        with (
            patch("mcp_odoo.tools.website.v18.services.views.editor_target", return_value=(1, "/", None)),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch(
                "mcp_odoo.tools.website.v18.services.rpc.read_one",
                return_value={
                    "mega_menu_content": '<section class="s_mega_menu"><h4>Title</h4><a href="#">Old</a></section>',
                    "mega_menu_classes": "",
                },
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as rpc_call,
        ):
            mm_res = website_18.edit_mega_menu(
                menu_id=24,
                texts={"text_0": "Community"},
                links={"link_0": "/community"},
            )
        self.assertTrue(mm_res["saved"])
        self.assertEqual(mm_res["menu_id"], 24)
        written = rpc_call.call_args.args[2][1]["mega_menu_content"]
        self.assertIn("Community", written)
        self.assertIn("/community", written)

    def test_text_tags_link_classes_image_targeting_and_multi_apply_to(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_demo"><div class="container"><div class="row">'
            '<div class="col-6 col-lg-4"><h2 class="display-3-fs">Title</h2><p>Body</p>'
            '<a href="/go" class="btn btn-primary">Go</a>'
            '<img src="/a.png" class="img-fluid"/><img src="/b.png" class="img-fluid"/></div>'
            '</div></div></section>'
        )
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-js="ImageTools" data-selector="img">'
            '<we-button-group string="Size" data-css-property="width">'
            '<we-button data-select-style="50%">50%</we-button>'
            '</we-button-group></div>'
            '<div data-js="gallery" data-selector="section">'
            '<we-range string="Spacing" data-select-class="o_spc-none|o_spc-small|o_spc-big"/>'
            '<we-input string="Round Corners" data-apply-to="img" data-select-style="0" data-unit="px" data-css-property="border-radius"/>'
            '</div>'
            '<div data-js="sizing_x" data-selector="section .row > div"/>'
            '</div></root>'
        )
        website_api.set_text_tags(snippet, {"text_0": "h3", "text_1": "blockquote"})
        self.assertEqual(snippet.xpath(".//h3")[0].text, "Title")
        self.assertNotIn("display-3-fs", snippet.xpath(".//h3")[0].get("class") or "")
        self.assertEqual(snippet.xpath(".//blockquote")[0].text, "Body")

        website_api.set_link_classes(snippet, {"link_0": "btn btn-outline-light text-600 evil-class"})
        link_cls = snippet.xpath(".//a")[0].get("class")
        self.assertIn("btn-outline-light", link_cls)
        self.assertIn("text-600", link_cls)
        self.assertNotIn("evil-class", link_cls)

        custom_link_snippet = parse_view_arch(
            '<section data-snippet="s_donation">'
            '<a href="/donate" class="s_donation_btn btn btn-primary">Donate</a>'
            '</section>'
        )
        applied_links = website_api.set_link_classes(
            custom_link_snippet,
            {"link_0": "btn btn-secondary evil-class"},
        )
        self.assertEqual(applied_links["link_0"], "s_donation_btn btn btn-secondary")
        self.assertEqual(
            custom_link_snippet.xpath(".//a")[0].get("class").split(),
            ["s_donation_btn", "btn", "btn-secondary"],
        )

        img1 = website_api.find_repeatable_item(snippet, "image_1")
        website_api.apply_local_customize_options(catalog, img1, {"size": "50%"})
        self.assertIn("50% !important", img1.get("style"))

        website_api.apply_local_customize_options(
            catalog,
            snippet,
            {"spacing": "o_spc-small", "round-corners": "8"},
        )
        self.assertIn("o_spc-small", snippet.get("class"))
        for img in snippet.xpath(".//img"):
            self.assertIn("8px !important", img.get("style"))

        col = website_api.find_repeatable_item(snippet, "col_0")
        website_api.apply_local_customize_options(catalog, col, {"mobile_column_width": "auto"})
        self.assertNotIn("col-6", col.get("class"))

        website_api.edit_snippet_elements(snippet, None, None, None, None, ["text_1"], None)
        self.assertEqual(snippet.xpath(".//blockquote"), [])

    def test_set_text_classes_preserves_structural_and_typography_classes(self) -> None:
        snippet = parse_view_arch(
            '<section data-snippet="s_numbers">'
            '<span class="s_number display-1-fs text-center">45%</span>'
            '<p class="lead text-muted">More leads</p>'
            '<h3>Plain heading</h3>'
            '</section>'
        )
        applied = website_api.set_text_classes(
            snippet,
            {
                "text_0": "bg-o-color-1 text-o-color-4 rounded-pill display-3-fs text-warning text-bg-primary evil-class",
                "text_1": "",
                "text_2": "fw-bold",
            },
        )
        self.assertEqual(
            applied["text_0"],
            "s_number display-1-fs text-center bg-o-color-1 text-o-color-4 rounded-pill",
        )
        self.assertEqual(applied["text_1"], "lead")
        self.assertEqual(applied["text_2"], "fw-bold")
        span_cls = snippet.xpath(".//span")[0].get("class").split()
        self.assertEqual(
            span_cls,
            ["s_number", "display-1-fs", "text-center", "bg-o-color-1", "text-o-color-4", "rounded-pill"],
        )
        self.assertEqual(snippet.xpath(".//p")[0].get("class"), "lead")
        self.assertEqual(snippet.xpath(".//h3")[0].get("class"), "fw-bold")
        website_api.set_text_classes(snippet, {"text_2": ""})
        self.assertIsNone(snippet.xpath(".//h3")[0].get("class"))

        with self.assertRaisesRegex(WebsiteError, "text_classes must not be empty"):
            website_api.set_text_classes(snippet, {})
        with self.assertRaisesRegex(WebsiteError, "unknown text field"):
            website_api.set_text_classes(snippet, {"text_9": "bg-o-color-1"})

        page = parse_view_arch(
            '<t><div id="wrap">'
            '<section data-snippet="s_numbers">'
            '<span class="s_number display-1-fs">45%</span>'
            '</section>'
            '</div></t>'
        )
        initial_field = snippet_descriptions(page)[0]["text_fields"][0]
        self.assertEqual(initial_field["style"], "display-1")
        self.assertNotIn("classes", initial_field)
        catalog = parse_view_arch('<root><div id="snippet_options"/></root>')
        with (
            patch(
                "mcp_odoo.tools.website.v18.services.views.editor_target",
                return_value=(1, "/about", {"id": 21, "view_id": [50, "About"]}),
            ),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch("mcp_odoo.tools.website.v18.services.views.page_view_arch", return_value=(50, page)),
            patch("mcp_odoo.tools.website.v18.services.views.save_page_view"),
        ):
            res = website_18.edit_snippet(
                "s_numbers",
                0,
                page_id=21,
                texts={"text_0": "99%"},
                text_classes={"text_0": "bg-o-color-1 fw-bold"},
                text_styles={"text_0": "display-2"},
            )
        self.assertEqual(
            res["text_classes"],
            {"text_0": "s_number display-1-fs bg-o-color-1 fw-bold"},
        )
        self.assertEqual(res["text_styles"], {"text_0": "display-2"})
        updated_cls = page.xpath(".//span")[0].get("class").split()
        self.assertEqual(updated_cls, ["bg-o-color-1", "display-2-fs", "fw-bold", "s_number"])
        updated_field = snippet_descriptions(page)[0]["text_fields"][0]
        self.assertEqual(updated_field["style"], "display-2")
        self.assertEqual(updated_field["classes"], "fw-bold bg-o-color-1")

    def test_page_record_single_website_cow_prefers_website_specific_copy(self) -> None:
        cow_records = [
            {"id": 4, "url": "/", "website_id": [1, "Site A"]},
            {"id": 2, "url": "/", "website_id": False},
        ]
        with patch("mcp_odoo.tools.website.v18.services.rpc.call", return_value=cow_records):
            chosen = website_services.views.page_record(None, "/", None, None)
        self.assertEqual(chosen["id"], 4)

    def test_structural_slots_resolve_hardcoded_and_explicit_custom_views_via_rpc(self) -> None:
        view_archs = {
            50: {
                "id": 50,
                "key": "website.template_header_hamburger",
                "name": "Template Header Hamburger",
                "website_id": False,
                "active": True,
                "arch": '<data><t t-call="website.placeholder_header_text_element"><t t-set="_txt_elt_content" t-valuef="phone_mail"/></t></data>',
            },
            78: {
                "id": 78,
                "key": "website.header_text_element",
                "name": "Header Text element",
                "website_id": False,
                "active": True,
                "arch": (
                    '<data><xpath expr="." position="inside"><li>'
                    '<t t-if="_txt_elt_content == \'sentence\'"><div class="s_text_block"><small>Sentence</small></div></t>'
                    '<t t-elif="_txt_elt_content == \'phone_mail\'"><div class="s_text_block"><a href="tel:+1">+1</a></div></t>'
                    '<t t-else=""><div class="s_text_block"><a href="tel:+2">+2</a></div></t>'
                    '</li></xpath></data>'
                ),
            },
            201: {
                "id": 201,
                "key": "my_theme.header_announcement",
                "name": "Header Announcement",
                "website_id": False,
                "active": True,
                "arch": '<data><xpath expr="//header" position="inside"><div class="custom_announcement"><p>Announcement</p></div></xpath></data>',
            },
            101: {
                "id": 101,
                "key": "website.header_social_links",
                "name": "Header Social Links",
                "website_id": [1, "Site A"],
                "active": True,
                "arch": '<data><xpath expr="." position="inside"><div class="s_social_media"><a href="/website/social/facebook"><i class="fa fa-facebook"/></a><a href="/website/social/twitter"><i class="fa fa-twitter"/></a></div></xpath></data>',
            },
            102: {
                "id": 102,
                "key": "website.header_social_links",
                "name": "Header Social Links",
                "website_id": False,
                "active": False,
                "arch": '<data/>',
            },
            104: {
                "id": 104,
                "key": "website.option_footer_scrolltop",
                "name": "Scroll to Top",
                "website_id": False,
                "active": True,
                "arch": '<data><xpath expr="//div[@id=\'footer\']" position="after"><div id="o_footer_scrolltop_wrapper"><a id="o_footer_scrolltop" href="#top" class="btn btn-primary rounded-circle"><span class="oi oi-chevron-up"/></a></div></xpath></data>',
            },
            105: {
                "id": 105,
                "key": "website.footer_no_copyright",
                "name": "No Copyright",
                "website_id": False,
                "active": True,
                "arch": '<data/>',
            },
            106: {
                "id": 106,
                "key": "website.footer_copyright_company_name",
                "name": "Copyright",
                "website_id": False,
                "active": True,
                "arch": '<data><xpath expr="//span" position="replace"><span class="o_footer_copyright_name me-2">Copyright © Company name</span></xpath></data>',
            },
            91: {
                "id": 91,
                "key": "website.footer_custom",
                "name": "Default",
                "website_id": False,
                "active": True,
                "arch": '<data><xpath expr="//div[@id=\'footer\']" position="replace"><div id="footer"/></xpath></data>',
            },
        }

        def fake_call(model, method, args, kwargs, db):
            if method == "search_read":
                domain = args[0]
                keys = next((cond[2] for cond in domain if isinstance(cond, (list, tuple)) and cond[0] == "key" and cond[1] == "in"), None)
                if keys is not None:
                    return [v for v in view_archs.values() if v["key"] in keys]
                arch_needle = next((cond[2] for cond in domain if isinstance(cond, (list, tuple)) and cond[0] == "arch_db"), None)
                if arch_needle == "placeholder_header_text_element":
                    return [view_archs[50]]
                if arch_needle is not None:
                    return [view_archs[91]]
                return []
            if method == "read":
                return [view_archs[i] for i in args[0]]
            return []

        catalog = parse_view_arch('<root><div id="snippet_options"/></root>')
        with (
            patch("mcp_odoo.tools.website.v18.services.views.editor_target", return_value=(1, "/", None)),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", side_effect=fake_call),
            patch("mcp_odoo.tools.website.v18.services.views.save_view_section") as save_section,
        ):
            header_slots = website_18.list_page_snippets(region="header")["snippets"]
            self.assertEqual(
                [s["key"] for s in header_slots],
                ["website.header_text_element", "website.header_social_links"],
            )
            self.assertEqual(header_slots[0]["links"][0]["value"], "tel:+1")
            footer_slots = website_18.list_page_snippets(region="footer")["snippets"]
            self.assertEqual([s["key"] for s in footer_slots], ["website.option_footer_scrolltop"])
            website_18.edit_header(slot="my_theme.header_announcement", texts={"text_0": "New release!"})
            website_18.edit_header(slot="website.header_social_links", remove_items=["link_1"])
            website_18.edit_footer(
                slot="website.option_footer_scrolltop",
                link_classes={"link_0": "btn btn-secondary rounded-circle"},
            )

        self.assertEqual(save_section.call_count, 3)
        self.assertEqual(save_section.call_args_list[0].args[0], 201)
        self.assertEqual(save_section.call_args_list[1].args[0], 101)
        self.assertEqual(len(save_section.call_args_list[1].args[1].xpath(".//a")), 1)
        self.assertEqual(save_section.call_args_list[2].args[0], 104)
        self.assertIn("btn-secondary", save_section.call_args_list[2].args[1].xpath(".//a")[0].get("class"))

    def test_image_snippet_on_built_metadata_replaces_placeholder_with_img(self) -> None:
        catalog = parse_view_arch(
            """<root>
            <div data-oe-type="snippet" data-template-key="website.s_image"><section data-snippet="s_image"/></div>
            <div id="snippet_options"><div data-js="ImageSnippet" data-selector=".s_image"/></div>
            </root>"""
        )
        source = website_api.snippet_source_from_catalog(
            catalog,
            "s_image",
            render_template_fn=lambda _key: parse_view_arch('<div class="s_image"><svg/></div>'),
        )
        self.assertEqual(source.tag, "img")
        self.assertIn("img-fluid", source.get("class"))
        desc = website_api.snippet_descriptions_from_element(source)
        self.assertEqual(len(desc["images"]), 1)

    def test_region_local_customize_options_discovered_and_saved_generically(self) -> None:
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-selector="#wrapwrap > footer">'
            '<we-checkbox data-name="footer_scrolltop_opt" data-customize-website-views="website.option_footer_scrolltop"/>'
            '<we-select data-name="scrolltop_align" data-apply-to="#o_footer_scrolltop_wrapper">'
            '<we-button string="Left" data-select-class="justify-content-start"/>'
            '<we-button string="Right" data-select-class="justify-content-end"/>'
            '</we-select>'
            '</div>'
            '</div></root>'
        )
        view_archs = {
            91: {
                "id": 91,
                "key": "website.footer_custom",
                "name": "Default",
                "website_id": False,
                "active": True,
                "arch": '<data><xpath expr="//div[@id=\'footer\']" position="replace"><div id="footer"><section data-snippet="s_text_block"><p>Footer</p></section></div></xpath></data>',
            },
            305: {
                "id": 305,
                "key": "website.option_footer_scrolltop",
                "name": "Scroll to Top",
                "website_id": False,
                "active": True,
                "arch": (
                    '<data><xpath expr="//div[@id=\'footer\']" position="after">'
                    '<div id="o_footer_scrolltop_wrapper" class="d-flex justify-content-center"><a href="#top">Top</a></div>'
                    '</xpath></data>'
                ),
            },
        }

        def fake_call(model, method, args, kwargs, db):
            if method == "search_read":
                domain = args[0]
                keys = next((cond[2] for cond in domain if isinstance(cond, (list, tuple)) and cond[0] == "key" and cond[1] == "in"), None)
                if keys is not None:
                    return [v for v in view_archs.values() if v["key"] in keys]
                if any(isinstance(cond, (list, tuple)) and cond[0] == "arch_db" for cond in domain):
                    return [view_archs[91]]
                return []
            if method == "read":
                return [view_archs[i] for i in args[0]]
            return []

        with (
            patch("mcp_odoo.tools.website.v18.services.views.editor_target", return_value=(1, "/", None)),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch("mcp_odoo.tools.website.v18.services.rpc.call", side_effect=fake_call),
            patch("mcp_odoo.tools.website.v18.services.views.save_view_section") as save_section,
        ):
            listed = website_18.list_customize_options(snippet="o_footer")["options"]
            self.assertEqual([opt["id"] for opt in listed], ["footer_scrolltop_opt", "scrolltop_align"])
            res = website_18.edit_footer(options={"scrolltop_align": "Right"})
        self.assertTrue(res["saved"])
        self.assertEqual(save_section.call_args.args[0], 305)
        self.assertEqual(save_section.call_args.args[2], "/data/xpath/div")
        self.assertIn("justify-content-end", save_section.call_args.args[1].get("class"))

    def test_active_footer_view_resolves_custom_theme_footer_via_orm_fallback(self) -> None:
        footer_arch = (
            '<data><xpath expr="//div[@id=\'footer\']" position="replace">'
            '<div id="footer"><section data-snippet="s_text_block"><p>Custom Theme Footer</p></section></div>'
            '</xpath></data>'
        )

        def fake_call(model, method, args, kwargs, db):
            domain = args[0]
            if any(isinstance(cond, (list, tuple)) and cond == ("key", "=", "website.layout") for cond in domain):
                return [{"id": 10}]
            if any(isinstance(cond, (list, tuple)) and cond[0] == "inherit_id" and cond[1] == "in" for cond in domain):
                return []
            return [
                {"id": 411, "key": "theme.footer", "website_id": False, "active": True, "arch": footer_arch},
                {"id": 412, "key": "theme.footer", "website_id": [1, "Site A"], "active": True, "arch": footer_arch},
            ]

        with patch("mcp_odoo.tools.website.v18.services.rpc.call", side_effect=fake_call):
            view_id, _, footer_el = website_services.regions.active_footer_view(1, None)
        self.assertEqual(view_id, 412)
        self.assertEqual(footer_el.get("id"), "footer")

    def test_render_snippet_catalog_uses_render_public_asset_and_clones_rendered_body(self) -> None:
        website_api.clear_catalog_cache()
        config = parse_config(
            {
                "url": "https://odoo.example.com",
                "database": "main",
                "username": "editor",
                "password": "secret",
                "version": "18.0",
                "whitelist": [],
            },
            Path("/tmp/config.yaml"),
        )
        rendered_catalog = (
            '<snippets>'
            '<div name="Intro" data-oe-type="snippet" data-o-snippet-group="intro"><section data-snippet="s_snippet_group"/></div>'
            '<div name="Cover" data-oe-type="snippet" data-o-group="intro">'
            '<section class="s_cover oe_snippet_body" data-snippet="s_cover"><h1>Hello</h1></section>'
            '</div>'
            '<div name="Newsletter" data-oe-type="snippet" data-module-id="99" data-module-display-name="website_mass_mailing" data-o-group="contact_and_forms"><section/></div>'
            '</snippets>'
            '<div id="snippet_options">'
            '<div data-selector="section"><we-button data-select-class="ok">Visible</we-button></div>'
            '</div>'
        )
        rpc = MagicMock(return_value=rendered_catalog)
        items = website_api.list_snippets(rpc, config.instance.url, "main", 1)
        self.assertEqual([i["kind"] for i in items], ["group", "snippet", "module"])
        self.assertEqual(items[1]["key"], "s_cover")
        self.assertEqual(items[2]["module"], "website_mass_mailing")

        source = website_api.snippet_source(rpc, config.instance.url, "main", 1, "s_cover")
        self.assertEqual(source.get("data-snippet"), "s_cover")
        self.assertNotIn("oe_snippet_body", source.get("class") or "")
        self.assertEqual(source.xpath(".//h1")[0].text, "Hello")
        # Both list_snippets and snippet_source reused the single render_public_asset call
        rpc.assert_called_once_with(
            "ir.ui.view",
            "render_public_asset",
            ["website.snippets", {}],
            {"context": {"website_id": 1, "rendering_bundle": True}},
            "main",
        )

    def test_edit_mega_menu_routes_spacing_to_inner_section_and_clears_wrapper_spacing(self) -> None:
        catalog = parse_view_arch('<root><div id="snippet_options"/></root>')
        stored = {
            "id": 24,
            "name": "Produce",
            "mega_menu_content": '<section class="s_mega_menu pt16 pb16 o_cc o_cc1"><h4>Title</h4></section>',
            "mega_menu_classes": "pt24 pb24 o_mega_menu_container_size",
        }
        with (
            patch("mcp_odoo.tools.website.v18.services.views.editor_target", return_value=(1, "/", None)),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch("mcp_odoo.tools.website.v18.services.rpc.read_one", return_value=stored),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as rpc_call,
        ):
            res = website_18.edit_mega_menu(
                menu_id=24,
                spacing={"top": 32, "bottom": 8},
            )
            listed = website_18.list_page_snippets(region="mega_menu", menu_id=24)["snippets"][0]

        self.assertEqual(res["spacing"], {"top": 32, "bottom": 8})
        write_vals = rpc_call.call_args.args[2][1]
        self.assertIn("pt32", write_vals["mega_menu_content"])
        self.assertIn("pb8", write_vals["mega_menu_content"])
        self.assertNotIn("pt24", write_vals.get("mega_menu_classes", ""))
        self.assertNotIn("pb24", write_vals.get("mega_menu_classes", ""))
        self.assertIn("o_mega_menu_container_size", write_vals["mega_menu_classes"])
        self.assertEqual(listed["spacing"], {"top": 16, "bottom": 16})

    def test_unknown_customize_option_includes_suggestions_and_available_ids(self) -> None:
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-js="ColoredLevelBackground" data-selector="section">'
            '<we-colorpicker data-name="bg_color_opt" data-color-prefix="bg-" data-with-combinations="1"/>'
            '</div>'
            '<div data-js="Header" data-selector="header">'
            '<we-select data-name="header-template" data-variable="header-template">'
            '<we-button data-customize-website-variable="\'default\'">Default</we-button>'
            '</we-select>'
            '</div>'
            '</div></root>'
        )
        snippet = parse_view_arch('<section data-snippet="s_text_block"><p>Hi</p></section>')
        with self.assertRaisesRegex(WebsiteError, "bg_color_opt"):
            apply_local_customize_options(catalog, snippet, {"bg_color": "o_cc2"})
        with self.assertRaisesRegex(ValueError, "header-template"):
            website_services.customize.apply_global_customize_options(
                catalog, {"header_tmplate": "'default'"}, 1, "main"
            )

    def test_section_level_descendant_option_requires_item_and_animation_reset_clears_anim_classes(self) -> None:
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-js="WebsiteAnimate" data-selector=".o_animable, section .row > div">'
            '<we-select data-is-animation-type-selection="true" string="Animation">'
            '<we-button data-select-class="">None</we-button>'
            '<we-button data-select-class="o_animate">On Appearance</we-button>'
            '</we-select>'
            '<we-select data-name="animation_effect_opt" string="Effect">'
            '<we-button data-select-class="">None</we-button>'
            '<we-button data-select-class="o_anim_fade_in">Fade</we-button>'
            '</we-select>'
            '</div></div></root>'
        )
        snippet = parse_view_arch(
            '<section data-snippet="s_three_columns"><div class="container"><div class="row">'
            '<div class="col-lg-4"><p>One</p></div>'
            '<div class="col-lg-4"><p>Two</p></div>'
            '</div></div></section>'
        )
        with self.assertRaisesRegex(WebsiteError, "pass item='col_0'"):
            apply_local_customize_options(catalog, snippet, {"animation": "o_animate"})

        col0 = website_api.find_repeatable_item(snippet, "col_0")
        apply_local_customize_options(
            catalog,
            col0,
            {"animation": "o_animate", "animation_effect_opt": "o_anim_fade_in"},
        )
        self.assertIn("o_animate", col0.get("class"))
        self.assertIn("o_anim_fade_in", col0.get("class"))

        apply_local_customize_options(catalog, col0, {"animation": ""})
        cls = col0.get("class") or ""
        self.assertNotIn("o_animate", cls)
        self.assertNotIn("o_anim_fade_in", cls)

    def test_select_data_attribute_maps_camelcase_dataset_names_to_kebab_data_attrs(self) -> None:
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-js="WebsiteAnimate" data-selector=".o_animable, section .row > div">'
            '<we-select data-is-animation-type-selection="true" string="Animation">'
            '<we-button data-select-class="">None</we-button>'
            '<we-button data-select-class="o_animate">On Appearance</we-button>'
            '<we-button data-select-class="o_animate o_animate_on_scroll">On Scroll</we-button>'
            '</we-select>'
            '<we-row string="Scroll Zone">'
            '<we-input data-unit="%" data-step="1" data-select-data-attribute="" '
            'data-attribute-name="scrollZoneStart"/>'
            '<we-input data-unit="%" data-step="1" data-select-data-attribute="" '
            'data-attribute-name="scrollZoneEnd"/>'
            '</we-row>'
            '</div>'
            '<div data-js="Map" data-selector="section">'
            '<we-input string="Address" data-select-data-attribute="" data-attribute-name="mapAddress"/>'
            '<we-select string="Type" data-attribute-name="mapType">'
            '<we-button data-select-data-attribute="m">Road</we-button>'
            '<we-button data-select-data-attribute="k">Satellite</we-button>'
            '</we-select>'
            '</div>'
            '</div></root>'
        )
        snippet = parse_view_arch(
            '<section data-snippet="s_three_columns"><div class="container"><div class="row">'
            '<div class="col-lg-4" data-scrollzonestart="5" data-scrollzoneend="95"><p>One</p></div>'
            '</div></div></section>'
        )
        apply_local_customize_options(
            catalog,
            snippet,
            {"address": "4180 Meadow Creek Rd", "type": "k"},
        )
        self.assertEqual(snippet.get("data-map-address"), "4180 Meadow Creek Rd")
        self.assertEqual(snippet.get("data-map-type"), "k")
        sec_defs = {d["id"]: d for d in customize_option_definitions(catalog, snippet)}
        self.assertEqual(sec_defs["address"]["value"], "4180 Meadow Creek Rd")
        self.assertEqual(sec_defs["type"]["value"], "k")
        self.assertTrue(
            next(c for c in sec_defs["type"]["choices"] if c["value"] == "k")["active"]
        )

        col0 = website_api.find_repeatable_item(snippet, "col_0")
        apply_local_customize_options(
            catalog,
            col0,
            {
                "animation": "o_animate o_animate_on_scroll",
                "scroll-zone": "10%",
                "scroll-zone_1": 90,
            },
        )
        self.assertEqual(col0.get("data-scroll-zone-start"), "10")
        self.assertEqual(col0.get("data-scroll-zone-end"), "90")
        self.assertIsNone(col0.get("data-scrollzonestart"))
        self.assertIsNone(col0.get("data-scrollzoneend"))

        col_defs = {d["id"]: d for d in customize_option_definitions(catalog, col0)}
        self.assertEqual(col_defs["scroll-zone"]["value"], "10")
        self.assertEqual(col_defs["scroll-zone_1"]["value"], "90")

        # Switching away from On Scroll clears scroll zone attributes; selecting On Scroll initializes defaults.
        apply_local_customize_options(catalog, col0, {"animation": "o_animate"})
        self.assertIsNone(col0.get("data-scroll-zone-start"))
        self.assertIsNone(col0.get("data-scroll-zone-end"))
        apply_local_customize_options(catalog, col0, {"animation": "o_animate o_animate_on_scroll"})
        self.assertEqual(col0.get("data-scroll-zone-start"), "0")
        self.assertEqual(col0.get("data-scroll-zone-end"), "100")

    def test_customize_defs_generate_readable_ids_from_row_or_css_property(self) -> None:
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-js="Box" data-selector="section">'
            '<we-row string="Box">'
            '<we-colorpicker data-css-property="border-color" data-color-prefix="border-"/>'
            '<we-input data-css-property="border-width" data-unit="px"/>'
            '</we-row>'
            '</div></div></root>'
        )
        snippet = parse_view_arch('<section data-snippet="s_text_block"><p>Hi</p></section>')
        defs = customize_option_definitions(catalog, snippet)
        self.assertEqual([d["id"] for d in defs], ["box-border-color", "box-border-width"])

    def test_insert_snippet_refreshes_cow_page_id_after_save(self) -> None:
        generic_page = {"id": 3, "url": "/contactus", "website_id": False, "view_id": [50, "Contact"]}
        forked_page = {"id": 12, "url": "/contactus", "website_id": [1, "Site A"], "view_id": [99, "Contact"]}
        root = parse_view_arch('<t><div id="wrap" class="oe_structure"/></t>')
        source = parse_view_arch('<section data-snippet="s_text_block"><p>Hi</p></section>')
        with (
            patch("mcp_odoo.tools.website.v18.services.views.editor_target", return_value=(1, "/contactus", generic_page)),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=parse_view_arch('<root><div id="snippet_options"/></root>')),
            patch("mcp_odoo.tools.website.v18.services.catalog.snippet_source_from_catalog", return_value=source),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch("mcp_odoo.tools.website.v18.services.views.page_view_arch", return_value=(50, root)),
            patch("mcp_odoo.tools.website.v18.services.views.save_page_view"),
            patch("mcp_odoo.tools.website.v18.services.views.page_record", return_value=forked_page) as refresh,
        ):
            res = insert_snippet("s_text_block", page_id=3, website_id=1)

        refresh.assert_called_once_with(None, "/contactus", 1, None)
        self.assertEqual(res["page_id"], 12)

    def test_switch_theme_clears_catalog_cache_and_returns_refreshed_state(self) -> None:
        with (
            patch("mcp_odoo.tools.website.v18.services.views.resolve_website_id", return_value=1),
            patch(
                "mcp_odoo.tools.website.v18.tools.themes.available_themes",
                side_effect=[
                    [{"id": 45, "name": "theme_test", "shortdesc": "Theme Test", "state": "uninstalled"}],
                    [{"id": 45, "name": "theme_test", "shortdesc": "Theme Test", "state": "installed"}],
                ],
            ),
            patch("mcp_odoo.tools.website.v18.services.rpc.call_public", return_value={}),
            patch("mcp_odoo.tools.website.v18.services.catalog.clear_catalog_cache") as clear_cache,
        ):
            result = switch_theme("theme_test", website_id=1)

        clear_cache.assert_called_once_with(1)
        self.assertEqual(result["theme"]["state"], "installed")

    def test_standalone_icon_discovery_and_editing_and_semantic_leaf_spans(self) -> None:
        page = parse_view_arch(
            '<t><div id="wrap">'
            '<section class="s_cover" data-snippet="s_cover">'
            '<i class="bg-o-color-4 d-block fa fa-2x fa-bug mx-auto rounded-circle text-o-color-1"></i>'
            '<h1>Hero</h1>'
            '<p class="s_pricelist_boxed_item_title">'
            '<span class="s_pricelist_boxed_item_name">Carrots</span>'
            '<span class="ms-auto s_pricelist_boxed_item_price">$3.00</span>'
            '</p>'
            '</section>'
            '</div></t>'
        )
        desc = snippet_descriptions(page)[0]
        self.assertEqual(len(desc["icons"]), 1)
        self.assertEqual(desc["icons"][0]["value"], "fa-bug")
        self.assertTrue(desc["text_fields"][1].get("composite"))
        self.assertEqual(desc["text_fields"][2]["value"], "Carrots")
        self.assertEqual(desc["text_fields"][3]["value"], "$3.00")

        section = page.xpath(".//section")[0]
        applied = website_api.set_snippet_icons(section, {"icon_0": "fa-leaf"})
        self.assertEqual(applied, {"icon_0": "fa-leaf"})
        cls = section.xpath(".//i")[0].get("class").split()
        self.assertIn("fa-leaf", cls)
        self.assertIn("fa-2x", cls)
        self.assertIn("bg-o-color-4", cls)
        self.assertNotIn("fa-bug", cls)

        edit_snippet_elements(section, {"text_3": "£2.20"}, None, None, None, None)
        self.assertEqual(section.xpath('.//span[contains(@class, "s_pricelist_boxed_item_price")]')[0].text, "£2.20")

    def test_generic_structured_leaf_spans_without_snippet_specific_classes(self) -> None:
        page = parse_view_arch(
            '<t><div id="wrap">'
            '<section data-snippet="s_custom_menu">'
            '<p class="custom_title d-flex">'
            '<span class="d-flex flex-grow-1">'
            '<span class="custom_item_name">Espresso</span>'
            '<span class="custom_item_line border-top"/>'
            '</span>'
            '<span class="custom_item_price ms-auto">$4.10</span>'
            '</p>'
            '<p class="lead">'
            '<span class="custom_metric display-1-fs">12k</span><br/>'
            '<span class="h5-fs">Useful options</span>'
            '</p>'
            '<h1 class="display-1"><span class="display-4-fs">Embark on your</span><br/>Next Adventure</h1>'
            '<blockquote>'
            '<div class="author"><span class="o_small"><strong>Paul</strong><br/><span class="text-muted">CEO</span></span></div>'
            '</blockquote>'
            '</section>'
            '</div></t>'
        )
        desc = snippet_descriptions(page)[0]
        values = [field["value"] for field in desc["text_fields"]]
        self.assertEqual(
            values,
            [
                '<span class="d-flex flex-grow-1"><span class="custom_item_name">Espresso</span><span class="custom_item_line border-top"></span></span><span class="custom_item_price ms-auto">$4.10</span>',
                "Espresso",
                "$4.10",
                '<span class="custom_metric display-1-fs">12k</span><br><span class="h5-fs">Useful options</span>',
                "12k",
                "Useful options",
                '<span class="display-4-fs">Embark on your</span><br>Next Adventure',
                '<div class="author"><span class="o_small"><strong>Paul</strong><br><span class="text-muted">CEO</span></span></div>',
                '<strong>Paul</strong><br><span class="text-muted">CEO</span>',
            ],
        )
        self.assertTrue(desc["text_fields"][0].get("composite"))
        self.assertTrue(desc["text_fields"][3].get("composite"))
        self.assertNotIn("composite", desc["text_fields"][6])

        section = page.xpath(".//section")[0]
        edit_snippet_elements(
            section,
            {"text_1": "Latte", "text_2": "$4.50", "text_5": "Happy clients"},
            None,
            None,
            None,
            None,
        )
        self.assertEqual(section.xpath('.//span[contains(@class, "custom_item_name")]')[0].text, "Latte")
        self.assertEqual(section.xpath('.//span[contains(@class, "custom_item_price")]')[0].text, "$4.50")
        self.assertEqual(section.xpath('.//span[contains(@class, "h5-fs")]')[0].text, "Happy clients")

    def test_standalone_inline_text_tags_in_structural_containers(self) -> None:
        page = parse_view_arch(
            '<t><div id="wrap">'
            '<section data-snippet="s_comparisons">'
            '<div class="my-2"><strong class="h2-fs">$ 15.00</strong><small class="text-muted">/ month</small></div>'
            '<div class="card-footer"><small class="text-center">Instant setup</small></div>'
            '<div class="row"><label><span class="label_text">Your Name</span><span class="mark"> *</span></label></div>'
            '<div class="prose">Click on <b>"Edit"</b> to replace</div>'
            '<h2><div style="font-size: 10.75rem;"><font class="text-gradient">87%</font></div></h2>'
            '<div class="greeting"><span>hello <font>friend</font></span></div>'
            '<p>Hi <font><span class="fw-bold">world</span></font></p>'
            '</section>'
            '</div></t>'
        )
        desc = snippet_descriptions(page)[0]
        values = [field["value"] for field in desc["text_fields"]]
        self.assertEqual(
            values,
            [
                "$ 15.00",
                "/ month",
                "Instant setup",
                "Your Name",
                " *",
                '<div style="font-size: 10.75rem;"><font class="text-gradient">87%</font></div>',
                "87%",
                "hello <font>friend</font>",
                'Hi <font><span class="fw-bold">world</span></font>',
            ],
        )
        self.assertTrue(desc["text_fields"][5].get("composite"))

        section = page.xpath(".//section")[0]
        edit_snippet_elements(
            section,
            {"text_0": "$ 29.00", "text_1": "/ year", "text_3": "Full Name", "text_6": "95%"},
            None,
            None,
            None,
            None,
        )
        self.assertEqual(section.xpath('.//strong[contains(@class, "h2-fs")]')[0].text, "$ 29.00")
        self.assertEqual(section.xpath('.//small[contains(@class, "text-muted")]')[0].text, "/ year")
        self.assertEqual(section.xpath('.//span[contains(@class, "label_text")]')[0].text, "Full Name")
        self.assertEqual(section.xpath('.//font[contains(@class, "text-gradient")]')[0].text, "95%")

        with self.assertRaisesRegex(InlineHtmlError, "unsupported HTML tag <div>"):
            edit_snippet_elements(
                section,
                {"text_5": '<div style="font-size: 10.75rem;"><font class="text-gradient">99%</font></div>'},
                None,
                None,
                None,
                None,
            )
        self.assertEqual(section.xpath('.//font[contains(@class, "text-gradient")]')[0].text, "95%")

    def test_edit_rejects_inline_html_that_shifts_or_removes_text_field(self) -> None:
        page = parse_view_arch(
            '<t><div id="wrap">'
            '<section data-snippet="s_custom">'
            '<div><span><span><span>Field</span></span></span></div>'
            '<div><span><span><span>Second</span></span></span></div>'
            '</section>'
            '</div></t>'
        )
        desc = snippet_descriptions(page)[0]
        self.assertEqual([field["value"] for field in desc["text_fields"]], ["Field", "Second"])

        section = page.xpath(".//section")[0]
        for bad_value in (
            "<span>hello</span>",
            '<span class="fw-bold">hello</span>',
            "<span>a</span><br/><span>b</span>",
            "<br>",
            "<span></span>",
        ):
            with self.subTest(bad_value=bad_value), self.assertRaises(WebsiteError):
                edit_snippet_elements(
                    section,
                    {"text_0": "Valid", "text_1": bad_value},
                    None,
                    None,
                    None,
                    None,
                )
            # Atomic validation: neither text_0 nor text_1 was mutated on error
            self.assertEqual(
                [field["value"] for field in snippet_descriptions(page)[0]["text_fields"]],
                ["Field", "Second"],
            )

        catalog = parse_view_arch('<root><div id="snippet_options"/></root>')
        with (
            patch(
                "mcp_odoo.tools.website.v18.services.views.editor_target",
                return_value=(1, "/about", {"id": 21, "view_id": [50, "About"]}),
            ),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer"),
            patch("mcp_odoo.tools.website.v18.services.views.page_view_arch", return_value=(50, page)),
            patch("mcp_odoo.tools.website.v18.services.views.save_page_view") as save_view,
        ):
            with self.assertRaises(WebsiteError):
                website_18.edit_snippet(
                    "s_custom",
                    0,
                    page_id=21,
                    texts={"text_0": "<span>hello</span>"},
                )
        save_view.assert_not_called()

        # Non-shifting inline edits and empty clearing remain allowed on the innermost span
        edit_snippet_elements(
            section,
            {"text_0": "hello <span>world</span>", "text_1": "<strong>bold</strong>"},
            None,
            None,
            None,
            None,
        )
        self.assertEqual(
            [field["value"] for field in snippet_descriptions(page)[0]["text_fields"]],
            ["hello <span>world</span>", "<strong>bold</strong>"],
        )
        edit_snippet_elements(section, {"text_0": ""}, None, None, None, None)
        self.assertEqual(
            [field["value"] for field in snippet_descriptions(page)[0]["text_fields"]],
            ["<strong>bold</strong>"],
        )

    def test_mega_menu_root_option_ids_isolated_from_descendants_and_template_swap(self) -> None:
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-js="FontAwesome" data-selector=".fa">'
            '<we-select string="Size"><we-button data-select-class="fa-2x">2x</we-button></we-select>'
            '</div>'
            '<div data-js="ImageTools" data-selector="img">'
            '<we-button-group string="Size" data-css-property="width">'
            '<we-button data-select-style="50%">50%</we-button>'
            '</we-button-group></div>'
            '<div data-js="MegaMenuLayout" data-selector=".o_mega_menu">'
            '<we-select string="Template" data-name="mega_menu_template_opt">'
            '<we-button data-select-template="website.s_mega_menu_images_subtitles">Images Subtitles</we-button>'
            '</we-select>'
            '<we-select string="Size">'
            '<we-button data-select-class="">Full-Width</we-button>'
            '<we-button data-select-class="o_mega_menu_container_size">Narrow</we-button>'
            '</we-select>'
            '</div>'
            '</div></root>'
        )
        old_menu = website_services.regions.mega_menu_root(
            '<section class="s_mega_menu_icons"><i class="fa fa-star"></i><img src="/a.png"/></section>',
            "",
        )
        defs = customize_option_definitions(catalog, old_menu)
        by_section = {d["section"]: d for d in defs if d["label"] == "Size"}
        self.assertEqual(by_section["MegaMenuLayout"]["id"], "size")
        self.assertNotIn("scope", by_section["MegaMenuLayout"])
        self.assertEqual(by_section["FontAwesome"]["id"], "size_1")
        self.assertEqual(by_section["FontAwesome"]["scope"], "descendant")
        self.assertEqual(by_section["ImageTools"]["id"], "size_2")
        self.assertEqual(by_section["ImageTools"]["scope"], "descendant")

        new_template = parse_view_arch(
            '<section class="s_mega_menu_images_subtitles"><img src="/b.png"/><h4>Team</h4></section>'
        )
        stored = {
            "id": 11,
            "name": "Mega",
            "mega_menu_content": '<section class="s_mega_menu_icons"><i class="fa fa-star"></i><img src="/a.png"/></section>',
            "mega_menu_classes": "",
        }
        with (
            patch("mcp_odoo.tools.website.v18.services.views.editor_target", return_value=(1, "/", None)),
            patch("mcp_odoo.tools.website.v18.services.catalog.render_snippet_catalog", return_value=catalog),
            patch("mcp_odoo.tools.website.v18.services.catalog.template_renderer", return_value=lambda _k: new_template),
            patch("mcp_odoo.tools.website.v18.services.rpc.read_one", return_value=stored),
            patch("mcp_odoo.tools.website.v18.services.rpc.call") as rpc_call,
        ):
            res = website_18.edit_mega_menu(
                menu_id=11,
                website_id=1,
                options={
                    "mega_menu_template_opt": "website.s_mega_menu_images_subtitles",
                    "size": "o_mega_menu_container_size",
                },
            )
        self.assertTrue(res["saved"])
        self.assertEqual(res["options"]["size"], "o_mega_menu_container_size")
        write_vals = rpc_call.call_args.args[2][1]
        self.assertIn("s_mega_menu_images_subtitles", write_vals["mega_menu_content"])
        self.assertIn("o_mega_menu_container_size", write_vals["mega_menu_classes"])

    def test_apply_local_customize_options_remaps_shifted_root_ids_and_exposes_new_options(self) -> None:
        catalog = parse_view_arch(
            '<root><div id="snippet_options">'
            '<div data-js="OldSection" data-selector="section.s_old">'
            '<we-select string="Size"><we-button data-select-class="old-sm">Small</we-button></we-select>'
            '</div>'
            '<div data-js="MegaMenuLayout" data-selector=".o_mega_menu">'
            '<we-select string="Template" data-name="mega_menu_template_opt">'
            '<we-button data-select-template="website.s_new">New</we-button>'
            '</we-select>'
            '<we-select string="Size">'
            '<we-button data-select-class="">Full-Width</we-button>'
            '<we-button data-select-class="o_mega_menu_container_size">Narrow</we-button>'
            '</we-select>'
            '</div>'
            '<div data-js="NewSection" data-selector="section.s_new">'
            '<we-select string="Tone" data-name="tone_opt">'
            '<we-button data-select-class="tone-warm">Warm</we-button>'
            '</we-select>'
            '</div>'
            '</div></root>'
        )
        selected = website_services.regions.mega_menu_root('<section class="s_old"><p>Old</p></section>', "")
        # Before template swap, OldSection Size is `size` and MegaMenuLayout Size is `size_1`.
        applied = apply_local_customize_options(
            catalog,
            selected,
            {
                "mega_menu_template_opt": "website.s_new",
                "size_1": "o_mega_menu_container_size",
                "tone_opt": "tone-warm",
            },
            render_template_fn=lambda _k: parse_view_arch('<section class="s_new"><p>New</p></section>'),
        )
        self.assertIn("o_mega_menu_container_size", selected.get("class"))
        self.assertIn("tone-warm", selected.xpath("./section")[0].get("class"))
        self.assertEqual(applied["size"], "o_mega_menu_container_size")
        self.assertEqual(applied["tone_opt"], "tone-warm")

        # If an option from the old template disappears and another option shifts into its old ID,
        # passing the old ID must still fail rather than silently mutating the shifted control.
        selected2 = website_services.regions.mega_menu_root('<section class="s_old"><p>Old</p></section>', "")
        with self.assertRaisesRegex(WebsiteError, "unknown customize option 'size'"):
            apply_local_customize_options(
                catalog,
                selected2,
                {"mega_menu_template_opt": "website.s_new", "size": "old-sm"},
                render_template_fn=lambda _k: parse_view_arch('<section class="s_new"><p>New</p></section>'),
            )

    def test_pre_tag_inspection_editing_and_text_tags(self) -> None:
        from typing import get_args
        from mcp_odoo.tools.website.v18.tools.params import TextTagName

        self.assertIn("pre", get_args(TextTagName))

        page = parse_view_arch(
            '<t><div id="wrap">'
            '<section data-snippet="s_text_block">'
            '<p>Intro</p>'
            '<pre><code>line 1\n  line 2</code></pre>'
            '</section>'
            '</div></t>'
        )
        desc = snippet_descriptions(page)[0]
        self.assertEqual(
            [(f["id"], f["tag"], f["value"]) for f in desc["text_fields"]],
            [
                ("text_0", "p", "Intro"),
                ("text_1", "pre", "<code>line 1\n  line 2</code>"),
            ],
        )

        snippet = page.xpath(".//section")[0]
        edit_snippet_elements(
            snippet,
            {"text_1": "<code>def f():\n    return 1</code>"},
            None,
            None,
            None,
            None,
        )
        self.assertEqual(
            snippet.xpath(".//pre")[0].xpath("string(.)"),
            "def f():\n    return 1",
        )

        website_api.set_text_tags(snippet, {"text_0": "pre", "text_1": "p"})
        self.assertEqual(snippet.xpath(".//pre")[0].text, "Intro")
        self.assertEqual(snippet.xpath(".//p/code")[0].text, "def f():\n    return 1")


if __name__ == "__main__":
    unittest.main()
