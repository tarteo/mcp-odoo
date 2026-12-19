"""Headless-browser bridge for Odoo 18 website editor operations.

This module deliberately drives the same controls exposed by the Odoo website
editor. It must not write an ``ir.ui.view`` architecture from Python.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .website_inline import parse_inline_markdown

if TYPE_CHECKING:  # Avoid a config -> tools -> browser -> config import cycle.
    from .config import InstanceConfig


class WebsiteBrowserError(RuntimeError):
    """Raised when an Odoo website editor operation cannot be completed."""


_TEXT_SELECTOR = "h1,h2,h3,h4,h5,h6,p,li,dt,dd,blockquote,figcaption,button,a[href]"
_HEADER_SNIPPET = "o_header"
_MEGA_MENU_SNIPPET_PREFIX = "o_mega_menu_"
_DATA_SNIPPET_SELECTOR = "#wrap [data-snippet], #wrapwrap > header [data-snippet]"
_OPTION_TAGS = (
    "we-input,we-select,we-colorpicker,we-fontfamilypicker,we-button-group,"
    "we-checkbox,we-range,we-urlpicker,we-datetimepicker,we-datepicker,we-gpspicker,"
    "we-button.o_we_checkbox_wrapper,we-button.o_we_user_value_widget[data-add-item],"
    "we-button.o_we_user_value_widget[data-remove-item]"
)


def _safe_css_attribute(value: str, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        raise WebsiteBrowserError(f"invalid {label}: {value!r}")
    return value


def _database(instance: InstanceConfig, database: str | None) -> str:
    selected = database or instance.database
    if not selected:
        raise WebsiteBrowserError("database is required for website browser operations")
    return selected


class WebsiteBrowser:
    """Run one isolated, headless Odoo 18 website editor session."""

    def __init__(self, instance: InstanceConfig, database: str | None = None):
        self.instance = instance
        self.database = _database(instance, database)
        self._playwright = None
        self._browser = None
        self.context = None
        self.page = None
        self.frame = None

    def __enter__(self) -> "WebsiteBrowser":
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover - exercised by installation failures
            raise WebsiteBrowserError(
                "Playwright is required for snippet tools; install project requirements"
            ) from exc

        if not self.instance.password:
            raise WebsiteBrowserError(
                "password is required in config.yaml for browser-based website tools"
            )

        self._playwright = sync_playwright().start()
        try:
            executable = os.environ.get("MCP_ODOO_BROWSER_EXECUTABLE")
            if not executable:
                executable = shutil.which("chromium") or shutil.which("google-chrome")
            launch: dict[str, Any] = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-dev-shm-usage"],
            }
            if executable:
                launch["executable_path"] = executable
            self._browser = self._playwright.chromium.launch(**launch)
            self.context = self._browser.new_context(
                viewport={"width": 1440, "height": 1000},
                ignore_https_errors=True,
            )
            self.page = self.context.new_page()
            self._login()
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.context is not None:
            try:
                self.context.close()
            except Exception:
                pass
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
        self.context = None
        self.page = None
        self.frame = None

    @property
    def _base_url(self) -> str:
        return self.instance.url.rstrip("/")

    def _login(self) -> None:
        login_url = f"{self._base_url}/web/login?db={quote(self.database, safe='')}"
        self.page.goto(login_url, wait_until="domcontentloaded", timeout=60_000)
        if self.page.locator('input[name="login"]').count():
            database_select = self.page.locator('select[name="db"]')
            if database_select.count():
                database_select.select_option(self.database)
            self.page.locator('input[name="login"]').fill(self.instance.username)
            self.page.locator('input[name="password"]').fill(self.instance.password)
            self.page.get_by_role("button", name="Log in", exact=True).click()
            self.page.wait_for_timeout(1500)

        if self.page.locator('input[name="login"]').count():
            alert = self.page.locator(".alert-danger")
            detail = alert.inner_text().strip() if alert.count() else ""
            raise WebsiteBrowserError(
                "Odoo website login failed"
                + (f": {detail}" if detail else "; check password and user access")
            )

    def open_page(self, website_id: int, page_url: str = "/") -> None:
        """Open an authenticated public website page without editor chrome."""
        path = page_url or "/"
        if not path.startswith("/"):
            path = "/" + path
        url = f"{self._base_url}/website/force/{website_id}?path={quote(path, safe='')}"
        self.page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        if self.page.locator('input[name="login"]').count():
            raise WebsiteBrowserError("Odoo website session expired before opening the page")
        self.frame = self.page.main_frame
        self.page.locator("body").wait_for(state="visible", timeout=30_000)
        self.page.locator("#wrap").wait_for(state="attached", timeout=30_000)

    def open_editor(self, website_id: int, page_url: str = "/") -> None:
        path = page_url or "/"
        if not path.startswith("/"):
            path = "/" + path
        internal_path = "/@/" + path.lstrip("/")
        separator = "&" if "?" in internal_path else "?"
        internal_path = f"{internal_path}{separator}enable_editor=1"
        url = (
            f"{self._base_url}/website/force/{website_id}"
            f"?path={quote(internal_path, safe='')}"
        )
        self.page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        self.page.locator("#oe_snippets.o_loaded").wait_for(timeout=60_000)
        self.frame = None
        for frame in self.page.frames:
            if frame.locator("#wrap").count():
                self.frame = frame
                break
        if self.frame is None:
            raise WebsiteBrowserError("Odoo editor opened but its editable page frame was not found")
        self.frame.locator("#wrap").wait_for(state="visible", timeout=30_000)

    def capture_page_screenshot(
        self,
        website_id: int,
        page_url: str,
        width: int,
        height: int,
        full_page: bool,
        snippet: str | None,
        occurrence: int,
        settle_ms: int,
        mega_menu_name: str | None = None,
    ) -> tuple[bytes, dict[str, Any]]:
        """Capture a stable public preview after loading Odoo website assets."""
        self.page.set_viewport_size({"width": width, "height": height})
        self.open_page(website_id, page_url)
        target = None
        if snippet is not None:
            target = self._snippet_root(snippet, occurrence)
            target.scroll_into_view_if_needed()
        elif mega_menu_name is not None:
            self._open_mega_menu(mega_menu_name)

        self.page.wait_for_timeout(settle_ms)
        if full_page and target is None:
            page_height = self.page.evaluate(
                "() => Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)"
            )
            if page_height > 16_384 or width * page_height > 24_000_000:
                raise WebsiteBrowserError(
                    f"full-page screenshot dimensions {width}x{page_height} exceed inline image limits"
                )
            position = 0
            while position < page_height:
                self.page.evaluate("y => window.scrollTo(0, y)", position)
                self.page.wait_for_timeout(120)
                position += max(height // 2, 200)
            self.page.evaluate("() => window.scrollTo(0, 0)")
            self.page.wait_for_timeout(200)

        self.page.evaluate(
            """async () => {
                if (document.fonts?.ready) await document.fonts.ready;
                const images = [...document.images].filter(img => !img.complete);
                await Promise.all(images.map(img => {
                    if (!img.decode) return Promise.resolve();
                    return img.decode().catch(() => undefined);
                }));
            }"""
        )

        screenshot_width = width
        screenshot_height = height
        if target is not None:
            box = target.bounding_box()
            if not box:
                raise WebsiteBrowserError("the selected snippet is not visible")
            screenshot_width = max(1, round(box["width"]))
            screenshot_height = max(1, round(box["height"]))
        elif full_page:
            screenshot_width = width
            screenshot_height = int(
                self.page.evaluate(
                    "() => Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)"
                )
            )

        if screenshot_width > 16_384 or screenshot_height > 16_384:
            raise WebsiteBrowserError(
                f"screenshot dimensions {screenshot_width}x{screenshot_height} exceed 16384 px"
            )
        if screenshot_width * screenshot_height > 24_000_000:
            raise WebsiteBrowserError(
                f"screenshot dimensions {screenshot_width}x{screenshot_height} exceed the 24 MP limit"
            )

        options = {"type": "png", "animations": "disabled", "caret": "hide"}
        if target is not None:
            data = target.screenshot(**options)
        else:
            data = self.page.screenshot(full_page=full_page, **options)
        if len(data) > 8 * 1024 * 1024:
            raise WebsiteBrowserError(
                f"screenshot is {len(data)} bytes, exceeding the 8 MiB inline image limit"
            )
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
            raise WebsiteBrowserError("Playwright did not return a valid PNG screenshot")
        screenshot_width, screenshot_height = struct.unpack(">II", data[16:24])
        if screenshot_width > 16_384 or screenshot_height > 16_384:
            raise WebsiteBrowserError(
                f"screenshot dimensions {screenshot_width}x{screenshot_height} exceed 16384 px"
            )
        if screenshot_width * screenshot_height > 24_000_000:
            raise WebsiteBrowserError(
                f"screenshot dimensions {screenshot_width}x{screenshot_height} exceed the 24 MP limit"
            )

        return data, {
            "final_url": self.page.url,
            "viewport": {"width": width, "height": height},
            "image": {
                "format": "png",
                "width": screenshot_width,
                "height": screenshot_height,
                "bytes": len(data),
            },
            "full_page": full_page if target is None else False,
            "snippet": snippet,
            "occurrence": occurrence if snippet is not None else None,
            "mega_menu": (
                {"name": mega_menu_name, "open": True}
                if mega_menu_name is not None
                else None
            ),
        }

    def _open_mega_menu(self, name: str) -> None:
        toggles = self.page.locator(".top_menu a.o_mega_menu_toggle:visible")
        pattern = re.compile(rf"^\s*{re.escape(name)}\s*$")
        matches = toggles.filter(has_text=pattern)
        if matches.count() != 1:
            raise WebsiteBrowserError(
                f"mega menu {name!r} is not uniquely visible at this viewport"
            )
        toggle = matches.first
        panel = toggle.locator("xpath=parent::*").locator(".o_mega_menu")
        if panel.count() == 0:
            raise WebsiteBrowserError(
                f"mega menu {name!r} content is not rendered for this viewport; "
                "use a desktop or tablet viewport"
            )
        toggle.click()
        panel.wait_for(state="visible", timeout=15_000)

    def list_snippets(self, search: str | None = None, limit: int = 500) -> list[dict]:
        panel_cards = self.page.locator("#oe_snippets .oe_snippet")
        cards = panel_cards.evaluate_all(
            """els => els.map(e => {
                const body = e.querySelector(':scope > [data-snippet]');
                return {
                    title: e.getAttribute('name') || e.querySelector('.oe_snippet_thumbnail_title')?.innerText || '',
                    key: body?.dataset.snippet || null,
                    group: e.dataset.snippetGroup || null,
                    module_id: e.dataset.moduleId ? Number(e.dataset.moduleId) : null,
                    installable: e.classList.contains('o_snippet_install'),
                    disabled: e.classList.contains('o_disabled'),
                };
            })"""
        )

        result: list[dict] = []
        for card in cards:
            if card["group"]:
                result.append(
                    {
                        "name": card["title"],
                        "key": None,
                        "group": card["group"],
                        "kind": "group",
                    }
                )
                continue
            result.append(
                {
                    "name": card["title"],
                    "key": card["key"],
                    "group": None,
                    "kind": "module" if card["installable"] else "snippet",
                    "module_id": card["module_id"],
                    "installed": not card["installable"] and bool(card["key"]),
                    "enabled": not card["disabled"],
                }
            )

        for group_card in cards:
            group = group_card["group"]
            if not group:
                continue
            locator = self.page.locator(
                f'#oe_snippets .oe_snippet[data-snippet-group="{_safe_css_attribute(group, "group")}"]'
            )
            locator.click()
            preview_frame = self.page.locator(".o_add_snippet_iframe").content_frame
            preview_frame.locator(".o_snippet_preview_wrap").first.wait_for(timeout=30_000)
            previews = preview_frame.locator(".o_snippet_preview_wrap").evaluate_all(
                """els => els.map(wrapper => {
                    const root = wrapper.querySelector('[data-snippet]');
                    const visibleText = el => el && getComputedStyle(el).display !== 'none';
                    const text = root ? [...root.querySelectorAll('h1,h2,h3,h4,h5,h6,p,li')]
                        .filter(visibleText).map(e => e.innerText.trim()).filter(Boolean).slice(0, 6) : [];
                    const repeatNames = root ? Object.entries([...root.querySelectorAll('[data-name]')]
                        .reduce((groups, el) => {
                            const parent = el.parentElement;
                            const key = `${el.dataset.name}::${[...parent.children].filter(x => x.dataset.name === el.dataset.name).length}`;
                            groups[key] = (groups[key] || 0) + 1;
                            return groups;
                        }, {})).filter(([key, count]) => Number(key.split('::')[1]) > 1).map(([key]) => key.split('::')[0]) : [];
                    return {
                        key: wrapper.dataset.snippetId,
                        snippet_key: wrapper.dataset.snippetKey ? Number(wrapper.dataset.snippetKey) : null,
                        name: root?.dataset.name || wrapper.dataset.snippetId,
                        group: wrapper.closest('body')?.dataset.group || null,
                        preview: text,
                        image_count: root ? root.querySelectorAll('img').length : 0,
                        link_count: root ? root.querySelectorAll('a[href]').length : 0,
                        repeatable_items: [...new Set(repeatNames)],
                    };
                })"""
            )
            for preview in previews:
                preview["group"] = group
                preview["installed"] = True
                preview["enabled"] = True
                preview["kind"] = "snippet"
                result.append(preview)
            self.page.locator('[role="dialog"] .btn-close').click()
            self.page.locator('[role="dialog"]').wait_for(state="detached", timeout=15_000)

        if search:
            needle = search.casefold()
            result = [
                item
                for item in result
                if needle in str(item.get("name", "")).casefold()
                or needle in str(item.get("key", "")).casefold()
                or needle in str(item.get("group", "")).casefold()
            ]
        return result[: max(0, limit)]

    def page_snippets(self) -> list[dict]:
        if self.frame is None:
            raise WebsiteBrowserError("editor is not open")
        return self.frame.evaluate(
            f"""() => {{
                const textSelector = {json.dumps(_TEXT_SELECTOR)};
                const headerKey = {json.dumps(_HEADER_SNIPPET)};
                const megaPrefix = {json.dumps(_MEGA_MENU_SNIPPET_PREFIX)};
                const header = document.querySelector('#wrapwrap > header#top') ||
                    document.querySelector('#wrapwrap > header');
                const megaRoots = [...document.querySelectorAll(
                    '#wrapwrap > header .o_mega_menu[data-oe-model="website.menu"][data-oe-id]'
                )];
                const regularRoots = [...document.querySelectorAll({json.dumps(_DATA_SNIPPET_SELECTOR)})];
                const roots = [...new Set([header, ...megaRoots, ...regularRoots].filter(Boolean))]
                    .sort((left, right) => {{
                        if (left === right) return 0;
                        const position = left.compareDocumentPosition(right);
                        if (position & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
                        if (position & Node.DOCUMENT_POSITION_PRECEDING) return 1;
                        return 0;
                    }});
                const occurrences = {{}};
                const visible = el => {{
                    if (!el || el.closest('[hidden],.d-none')) return false;
                    if (getComputedStyle(el).display === 'none') return false;
                    if (el.closest('.o_mega_menu')) return true;
                    return !!el.getClientRects().length;
                }};
                const inlineRuns = element => {{
                    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
                    const runs = [];
                    let node;
                    let offset = 0;
                    while ((node = walker.nextNode())) {{
                        if (!node.data.length || node.parentElement?.closest('svg')) continue;
                        const parent = node.parentElement;
                        if (!parent) continue;
                        const style = getComputedStyle(parent);
                        const anchor = parent.closest('a[href]');
                        const highlighted = parent.closest('.o_text_highlight');
                        const animated = parent.closest('.o_animated_text,.o_animate');
                        const key = JSON.stringify([
                            style.fontWeight, style.fontStyle, style.fontSize,
                            style.textDecorationLine, style.color, style.backgroundColor,
                            anchor?.getAttribute('href') || null,
                            highlighted?.className || null, animated ? true : false,
                        ]);
                        const value = node.data;
                        const run = {{
                            start: offset, end: offset + value.length, text: value,
                            bold: Number(style.fontWeight) >= 600 || style.fontWeight === 'bold',
                            italic: style.fontStyle === 'italic',
                            font_size: style.fontSize,
                            underline: style.textDecorationLine.includes('underline'),
                            strikethrough: style.textDecorationLine.includes('line-through'),
                            color: style.color || null,
                            background_color: style.backgroundColor || 'rgba(0, 0, 0, 0)',
                            link: anchor?.getAttribute('href') || null,
                            highlight: highlighted?.className.match(/o_text_highlight_([a-z0-9_]+)/)?.[1] || null,
                            animate: !!animated,
                        }};
                        const previous = runs[runs.length - 1];
                        if (previous && previous._key === key) {{
                            previous.end = run.end;
                            previous.text += run.text;
                        }} else {{
                            runs.push({{...run, _key: key}});
                        }}
                        offset += value.length;
                    }}
                    return runs.map(({{_key, ...run}}) => run);
                }};
                return roots.map((root, pageIndex) => {{
                    const isHeader = root === header;
                    const isMegaMenu = root.classList.contains('o_mega_menu');
                    const megaMenu = isMegaMenu ? root : root.closest('.o_mega_menu');
                    const megaMenuId = Number(megaMenu?.dataset.oeId) || null;
                    const key = isHeader ? headerKey : (isMegaMenu ?
                        `${{megaPrefix}}${{megaMenuId}}` : root.dataset.snippet);
                    const occurrence = occurrences[key] || 0;
                    occurrences[key] = occurrence + 1;
                    const belongsToRegion = el => !isHeader || !el.closest('.o_mega_menu');
                    const visibleInRegion = el => belongsToRegion(el) && visible(el);
                    const groups = new Map();
                    for (const el of root.querySelectorAll('[data-name]')) {{
                        if (!visibleInRegion(el)) continue;
                        const parent = el.parentElement;
                        const siblings = [...parent.children].filter(
                            x => x.dataset.name === el.dataset.name && visibleInRegion(x)
                        );
                        if (siblings.length > 1) {{
                            const current = groups.get(parent) || new Map();
                            current.set(el.dataset.name, siblings);
                            groups.set(parent, current);
                        }}
                    }}
                    const items = [];
                    const allNamed = [...root.querySelectorAll('[data-name]')];
                    let itemIndex = 0;
                    for (const names of groups.values()) {{
                        for (const siblings of names.values()) {{
                            for (const el of siblings) {{
                                items.push({{
                                    id: `item_${{itemIndex++}}`, name: el.dataset.name,
                                    dom_index: allNamed.indexOf(el), node: el,
                                }});
                            }}
                        }}
                    }}
                    const itemFor = node => items.find(
                        item => item.node === node || item.node.contains(node)
                    )?.id || null;
                    const allText = [...root.querySelectorAll(textSelector)];
                    let textIndex = 0;
                    const text = [];
                    for (let domIndex = 0; domIndex < allText.length; domIndex++) {{
                        const el = allText[domIndex];
                        if (!visibleInRegion(el) || !el.innerText.trim()) continue;
                        if (el.closest('.o_not_editable') && !el.isContentEditable) continue;
                        const computed = getComputedStyle(el);
                        text.push({{
                            id: `text_${{textIndex++}}`, dom_index: domIndex,
                            tag: el.tagName.toLowerCase(), value: el.innerText.trim(),
                            item_id: itemFor(el),
                            formatting: {{
                                source_text: el.innerText,
                                alignment: computed.textAlign,
                                animated: !!el.closest('.o_animated_text,.o_animate'),
                                highlight: el.closest('.o_text_highlight')?.className
                                    .match(/o_text_highlight_([a-z0-9_]+)/)?.[1] || null,
                                ranges: inlineRuns(el),
                            }},
                        }});
                    }}
                    const allLinks = [...root.querySelectorAll('a[href]')];
                    const links = [];
                    let linkIndex = 0;
                    allLinks.forEach((el, domIndex) => {{
                        if (!visibleInRegion(el)) return;
                        links.push({{
                            id: `link_${{linkIndex++}}`, dom_index: domIndex,
                            label: (el.innerText || el.getAttribute('aria-label') || '').trim(),
                            value: el.getAttribute('href') || '', item_id: itemFor(el),
                        }});
                    }});
                    const allImages = [...root.querySelectorAll('img')];
                    const images = [];
                    let imageIndex = 0;
                    allImages.forEach((el, domIndex) => {{
                        if (!visibleInRegion(el)) return;
                        images.push({{
                            id: `image_${{imageIndex++}}`, dom_index: domIndex,
                            value: el.getAttribute('src') || '', alt: el.getAttribute('alt') || '',
                            item_id: itemFor(el),
                        }});
                    }});
                    const region = megaMenu ? 'mega_menu' : (header?.contains(root) ? 'header' : 'page');
                    const menuToggle = megaMenu?.parentElement?.querySelector(
                        ':scope > a.o_mega_menu_toggle'
                    );
                    return {{
                        key,
                        name: isHeader ? 'Header' : (isMegaMenu ? 'Mega Menu' : (root.dataset.name || key)),
                        occurrence, page_index: pageIndex, region,
                        mega_menu_id: megaMenuId,
                        mega_menu_name: (menuToggle?.innerText || '').trim() || null,
                        top_level: isHeader || isMegaMenu || root.parentElement?.id === 'wrap',
                        text_fields: text, links, images,
                        repeatable_items: items.map(item => ({{
                            id: item.id, name: item.name, dom_index: item.dom_index,
                        }})),
                    }};
                }});
            }}"""
        )

    @staticmethod
    def _mega_menu_id(snippet: str) -> int | None:
        if not snippet.startswith(_MEGA_MENU_SNIPPET_PREFIX):
            return None
        raw = snippet.removeprefix(_MEGA_MENU_SNIPPET_PREFIX)
        if not raw.isdigit() or int(raw) < 1:
            raise WebsiteBrowserError(f"invalid mega-menu snippet key {snippet!r}")
        return int(raw)

    def _open_editor_mega_menu(self, panel) -> None:
        if panel.is_visible():
            return
        toggle = panel.locator("xpath=parent::*").locator(
            ":scope > a.o_mega_menu_toggle"
        )
        if not toggle.count():
            raise WebsiteBrowserError("the selected mega menu has no visible menu toggle")
        toggle.first.click(force=True)
        panel.wait_for(state="visible", timeout=15_000)

    def _snippet_root(self, snippet: str, occurrence: int):
        if occurrence < 0:
            raise WebsiteBrowserError("snippet occurrence must not be negative")
        if self.frame is None:
            raise WebsiteBrowserError("editor or preview is not open")
        key = _safe_css_attribute(snippet, "snippet")
        mega_menu_id = self._mega_menu_id(snippet)
        if snippet == _HEADER_SNIPPET:
            matches = self.frame.locator("#wrapwrap > header#top, #wrapwrap > header")
        elif mega_menu_id is not None:
            matches = self.frame.locator(
                f'.o_mega_menu[data-oe-model="website.menu"][data-oe-id="{mega_menu_id}"]'
            )
        else:
            matches = self.frame.locator(
                f'#wrap [data-snippet="{key}"], '
                f'#wrapwrap > header [data-snippet="{key}"]'
            )
        if occurrence >= matches.count():
            raise WebsiteBrowserError(
                f"snippet {snippet!r} occurrence {occurrence} was not found on the page"
            )
        root = matches.nth(occurrence)
        if mega_menu_id is not None:
            self._open_editor_mega_menu(root)
        else:
            mega_panel = root.locator(
                'xpath=ancestor-or-self::*['
                'contains(concat(" ", normalize-space(@class), " "), " o_mega_menu ")'
                ']'
            )
            if mega_panel.count():
                self._open_editor_mega_menu(mega_panel.first)
        return root

    def _select_snippet(self, snippet: str, occurrence: int):
        root = self._snippet_root(snippet, occurrence)
        root.scroll_into_view_if_needed()
        height = (root.bounding_box() or {}).get("height", 100)
        width = (root.bounding_box() or {}).get("width", 100)
        root.click(
            position={
                "x": min(20, max(5, width - 5)),
                "y": min(100, max(5, height - 5)),
            },
            force=True,
        )
        self.page.wait_for_timeout(800)
        return root

    def list_customize_options(
        self,
        snippet: str | None,
        occurrence: int,
        search: str | None = None,
    ) -> list[dict]:
        if snippet is not None:
            self._select_snippet(snippet, occurrence)
        else:
            self.page.locator(".o_we_customize_theme_btn").click()
        self.page.wait_for_timeout(800)
        options = self._collect_customize_options()
        if search:
            needle = search.casefold()
            options = [
                option
                for option in options
                if needle in str(option.get("id", "")).casefold()
                or needle in str(option.get("label", "")).casefold()
                or needle in str(option.get("section", "")).casefold()
            ]
        return options

    def _collect_customize_options(self) -> list[dict]:
        return self.page.locator(".o_we_customize_panel").evaluate(
            f"""panel => {{
                const slug = value => String(value || '').toLowerCase()
                    .replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'option';
                const visible = el => !!el && !el.closest('.d-none,.o_we_invisible_entry') &&
                    el.getClientRects().length > 0 && getComputedStyle(el).display !== 'none';
                const controls = [...panel.querySelectorAll({json.dumps(_OPTION_TAGS)})]
                    .filter(el => visible(el) && !el.closest('we-selection-items,we-top-button-group') &&
                        !(el.matches('we-button') && el.closest('we-button-group')));
                const used = new Map();
                return controls.map(control => {{
                    const block = control.closest('we-customizeblock-options');
                    const section = block?.querySelector(':scope > we-title > span')?.innerText ||
                        block?.querySelector(':scope > we-title')?.innerText || '';
                    const row = control.closest('we-row,we-collapse') || control;
                    let label = control.querySelector(':scope > we-title')?.innerText ||
                        row.querySelector(':scope > we-title')?.innerText ||
                        control.getAttribute('string') || control.getAttribute('title') ||
                        control.getAttribute('aria-label') || '';
                    label = label.trim();
                    const attributes = Object.fromEntries([...control.attributes].map(a => [a.name, a.value]));
                    const special = [...control.attributes].map(a => a.name).find(name =>
                        name.startsWith('data-set-') || name.startsWith('data-customize-') ||
                        name.startsWith('data-toggle-') || name.startsWith('data-select-'));
                    let base = control.dataset.variable || control.dataset.name || control.dataset.color ||
                        control.dataset.optionName || control.dataset.attributeName;
                    const genericData = new Set([
                        'data-select-class', 'data-select-style', 'data-select-data-attribute',
                        'data-select-attribute', 'data-select-property',
                    ]);
                    if (!base && special && !genericData.has(special)) base = special.replace(/^data-/, '');
                    if (!base) base = slug(`${{section}}-${{label}}`);
                    let count = used.get(base) || 0;
                    used.set(base, count + 1);
                    const id = count ? `${{base}}_${{count}}` : base;
                    control.dataset.mcpOptionId = id;
                    const inputs = control.querySelectorAll('input,textarea');
                    let kind = 'action';
                    let value = null;
                    if (control.matches('we-checkbox,we-button.o_we_checkbox_wrapper') ||
                            (control.matches('we-button') && control.hasAttribute('data-toggle-class'))) {{
                        kind = 'boolean';
                        value = control.classList.contains('active') || !!control.querySelector('we-checkbox.active');
                    }} else if (control.tagName === 'WE-INPUT' || (inputs.length && !control.matches('we-select'))) {{
                        kind = 'input';
                        value = inputs[0]?.value || '';
                    }} else if (control.matches('we-select.o_we_so_color_palette')) {{
                        kind = 'color';
                        value = control.querySelector('.o_we_color_preview')?.style.backgroundColor || '';
                    }} else if (control.matches('we-select,we-button-group')) {{
                        kind = 'select';
                        value = control.querySelector('we-toggler')?.innerText.trim() ||
                            control.querySelector('we-button.active')?.innerText.trim() || '';
                    }} else if (control.matches('we-colorpicker')) {{
                        kind = 'color';
                        value = control.querySelector('.o_we_color_preview')?.style.backgroundColor || '';
                    }}
                    const choices = [...control.querySelectorAll('we-selection-items we-button, :scope > we-button')]
                        .map((choice, index) => {{
                            choice.dataset.mcpChoiceId = `${{id}}::${{index}}`;
                            const raw = choice.dataset.customizeWebsiteVariable ||
                                choice.dataset.customizeWebsiteViews || choice.dataset.selectClass ||
                                choice.dataset.toggleClass || choice.dataset.name || '';
                            return {{
                                value: raw || choice.innerText.trim(), label: choice.innerText.trim(),
                                active: choice.classList.contains('active'), index,
                            }};
                        }});
                    return {{id, label, section, kind, value, choices, attributes}};
                }});
            }}"""
        )

    @staticmethod
    def _normalize_choice(value: Any) -> str:
        text = str(value).strip()
        if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
            text = text[1:-1]
        return text.casefold().replace(" ", "-")

    @staticmethod
    def _color_input_value(value: Any) -> str:
        """Normalize CSS rgb()/rgba() values for Odoo's custom hex input."""
        text = str(value).strip()
        if text.startswith("#"):
            return text
        match = re.fullmatch(
            r"rgba?\(\s*([^,]+)\s*,\s*([^,]+)\s*,\s*([^,\)]+)"
            r"(?:\s*,\s*([^\)]+))?\s*\)",
            text,
            re.IGNORECASE,
        )
        if not match:
            return text

        channels: list[int] = []
        for index, raw in enumerate(match.groups()[:3]):
            component = raw.strip()
            if component.endswith("%"):
                component_value = float(component[:-1]) / 100 * 255
            else:
                component_value = float(component)
            if component_value < 0 or component_value > 255:
                raise WebsiteBrowserError(
                    f"invalid RGB color channel {index + 1}: {component!r}"
                )
            channels.append(int(component_value + 0.5))

        alpha = match.group(4)
        if alpha is not None:
            alpha_value = float(alpha.strip().removesuffix("%"))
            if alpha.strip().endswith("%"):
                alpha_value /= 100
            if alpha_value != 1:
                raise WebsiteBrowserError(
                    "Odoo's custom hex color input does not accept transparent rgb(a) colors; "
                    "use a fully opaque rgb() color or an RGB hex value"
                )
        return "#{:02X}{:02X}{:02X}".format(*channels)

    def apply_customize_options(self, options: dict[str, Any]) -> dict[str, Any]:
        applied: dict[str, Any] = {}
        for option_id, value in options.items():
            available = self._collect_customize_options()
            option = next((entry for entry in available if entry["id"] == option_id), None)
            if option is None:
                option = next(
                    (
                        entry
                        for entry in available
                        if self._normalize_choice(entry["label"]) == self._normalize_choice(option_id)
                    ),
                    None,
                )
            if option is None:
                raise WebsiteBrowserError(f"unknown customize option {option_id!r}")
            control = self.page.locator(f'[data-mcp-option-id="{option["id"]}"]')
            if option["kind"] == "input":
                fields = control.locator("input,textarea")
                if not fields.count():
                    raise WebsiteBrowserError(f"option {option_id!r} has no input")
                fields.first.fill(str(value))
                fields.first.press("Enter")
            elif option["kind"] == "color":
                control.click(force=True)
                custom_input = self.page.locator(".o_hex_input:visible")
                if not custom_input.count():
                    custom_tab = self.page.locator(
                        '.o_we_colorpicker_switch_pane_btn[data-target="custom-colors"]:visible'
                    )
                    if custom_tab.count():
                        custom_tab.last.click()
                custom_input.last.wait_for(timeout=10_000)
                color_value = self._color_input_value(value)
                if color_value.startswith("#"):
                    custom_input.last.fill(color_value)
                    custom_input.last.press("Enter")
                else:
                    palette_buttons = self.page.locator("button[data-color]:visible")
                    color_index = palette_buttons.evaluate_all(
                        "(buttons, value) => buttons.findIndex(el => el.dataset.color === value)",
                        color_value,
                    )
                    if color_index < 0:
                        raise WebsiteBrowserError(
                            f"invalid color {value!r} for option {option_id!r}; use a hex color or a visible preset"
                        )
                    palette_buttons.nth(color_index).click()
            elif option["kind"] == "select":
                wanted = self._normalize_choice(value)
                choice = next(
                    (
                        entry
                        for entry in option["choices"]
                        if wanted
                        in {
                            self._normalize_choice(entry["label"]),
                            self._normalize_choice(entry["value"]),
                        }
                    ),
                    None,
                )
                if choice is None:
                    raise WebsiteBrowserError(
                        f"invalid value {value!r} for option {option_id!r}; "
                        f"choose one of {[entry['label'] for entry in option['choices']]}"
                    )
                control.locator("we-toggler").click()
                self.page.locator(
                    f'[data-mcp-choice-id="{option["id"]}::{choice["index"]}"]'
                ).click()
            elif option["kind"] == "boolean":
                desired = value if isinstance(value, bool) else str(value).casefold() in ("1", "true", "yes", "on")
                if bool(option["value"]) != desired:
                    control.click()
            else:
                desired = value if isinstance(value, bool) else str(value).casefold() not in ("0", "false", "no", "off")
                if desired:
                    control.click(force=True)
            self.page.wait_for_timeout(500)
            applied[option["id"]] = value
        return applied

    def _locate_drop_zone(self, target_snippet: str | None, target_occurrence: int, placement: str, position: int | None):
        if target_snippet is None:
            zones = self.frame.locator("#wrap > .oe_drop_zone:not(.oe_drop_zone_danger)")
            if not zones.count():
                raise WebsiteBrowserError("Odoo did not expose a legal page insertion zone")
            if position is not None:
                if position < 0 or position >= zones.count():
                    raise WebsiteBrowserError(
                        f"position must be between 0 and {zones.count() - 1} for this snippet"
                    )
                return zones.nth(position)
            return zones.last

        _safe_css_attribute(target_snippet, "target snippet")
        if target_occurrence < 0:
            raise WebsiteBrowserError("target snippet occurrence must not be negative")
        target = self._snippet_root(target_snippet, target_occurrence)
        handle = target.element_handle()
        zone_index = self.frame.evaluate(
            """({handle, placement}) => {
                const zones = [...document.querySelectorAll('.oe_drop_zone:not(.oe_drop_zone_danger)')];
                return zones.findIndex(zone => {
                    if (placement === 'before') return zone.nextElementSibling === handle;
                    if (placement === 'after') return zone.previousElementSibling === handle;
                    if (placement === 'inside') return zone.parentElement === handle;
                    return false;
                });
            }""",
            {"handle": handle, "placement": placement},
        )
        if zone_index < 0:
            raise WebsiteBrowserError(
                f"the Odoo UI has no legal {placement} drop zone for {target_snippet!r}"
            )
        return self.frame.locator(".oe_drop_zone:not(.oe_drop_zone_danger)").nth(zone_index), target, handle

    def _drag_to_zone(self, source, target_snippet: str | None, target_occurrence: int, placement: str, position: int | None):
        if target_snippet is not None:
            # Mega menus and offscreen header regions must be opened before the
            # pointer begins dragging; clicking a toggle mid-drag cancels Odoo's
            # drag session.
            self._snippet_root(target_snippet, target_occurrence)
        source.scroll_into_view_if_needed()
        source_box = source.bounding_box()
        if not source_box:
            raise WebsiteBrowserError("snippet source is not visible in the Odoo block panel")
        self.page.mouse.move(source_box["x"] + 20, source_box["y"] + 20)
        self.page.mouse.down()
        self.page.mouse.move(source_box["x"] + 50, source_box["y"] + 50, steps=5)
        self.frame.locator(".oe_drop_zone").first.wait_for(timeout=10_000)
        located = self._locate_drop_zone(
            target_snippet, target_occurrence, placement, position
        )
        zone = located[0] if isinstance(located, tuple) else located
        zone.scroll_into_view_if_needed()
        box = zone.bounding_box()
        if not box:
            self.page.mouse.up()
            raise WebsiteBrowserError("selected Odoo insertion zone is not visible")
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=30)
        self.page.wait_for_timeout(400)
        self.page.mouse.up()
        self.page.wait_for_timeout(900)
        return located

    def _find_catalog_source(self, snippet: str):
        key = _safe_css_attribute(snippet, "snippet")
        direct = self.page.locator(
            f'#oe_snippets .oe_snippet:has(> [data-snippet="{key}"]) .oe_snippet_thumbnail'
        )
        if direct.count():
            return direct, None

        groups = self.page.locator("#oe_snippets .oe_snippet[data-snippet-group]")
        for index in range(groups.count()):
            group = groups.nth(index)
            group.click()
            preview_frame = self.page.locator(".o_add_snippet_iframe").content_frame
            preview_frame.locator(".o_snippet_preview_wrap").first.wait_for(timeout=30_000)
            preview = preview_frame.locator(f'[data-snippet-id="{key}"]')
            if preview.count():
                return preview, group
            self.page.locator('[role="dialog"] .btn-close').click()
            self.page.locator('[role="dialog"]').wait_for(state="detached")
        raise WebsiteBrowserError(f"snippet {snippet!r} is not available in the Odoo editor")

    def insert_snippet(
        self,
        snippet: str,
        target_snippet: str | None,
        target_occurrence: int,
        placement: str,
        position: int | None,
        options: dict[str, Any] | None,
        content: dict[str, str] | None,
        content_markdown: dict[str, str] | None,
        formatting: dict[str, dict[str, Any]] | None,
        links: dict[str, str] | None,
        images: dict[str, str] | None,
        duplicate_items: list[str] | None,
        remove_items: list[str] | None,
    ) -> dict[str, Any]:
        before_count = self._snippet_count(snippet)
        insertion_target = None
        direct = self.page.locator(
            f'#oe_snippets .oe_snippet:has(> [data-snippet="{_safe_css_attribute(snippet, "snippet")}"]) .oe_snippet_thumbnail'
        )
        if direct.count():
            insertion_target = self._drag_to_zone(
                direct, target_snippet, target_occurrence, placement, position
            )
        else:
            source, group = self._find_catalog_source(snippet)
            if group is None:
                raise WebsiteBrowserError(f"snippet {snippet!r} has no insertion source")
            # _find_catalog_source already opened the group dialog. Positioning a
            # group block requires dragging its group card first; otherwise a
            # preview click uses Odoo's normal default drop zone.
            if target_snippet is not None or position is not None:
                self.page.locator('[role="dialog"] .btn-close').click()
                self.page.locator('[role="dialog"]').wait_for(state="detached")
                insertion_target = self._drag_to_zone(
                    group.locator(":scope .oe_snippet_thumbnail"),
                    target_snippet,
                    target_occurrence,
                    placement,
                    position,
                )
                source = self.page.locator(".o_add_snippet_iframe").content_frame.locator(
                    f'[data-snippet-id="{snippet}"]'
                )
            source.wait_for(state="visible", timeout=30_000)
            source.click()
            self.page.wait_for_timeout(1200)

        after_count = self._snippet_count(snippet)
        if after_count <= before_count:
            raise WebsiteBrowserError("Odoo did not finish inserting the selected snippet")
        occurrence = after_count - 1
        if isinstance(insertion_target, tuple) and len(insertion_target) == 3:
            _, _, target_handle = insertion_target
            inserted_occurrence = self.frame.evaluate(
                """({handle, placement, snippet}) => {
                    let inserted = null;
                    if (placement === 'before') inserted = handle.previousElementSibling;
                    if (placement === 'after') inserted = handle.nextElementSibling;
                    if (placement === 'inside') inserted = handle.lastElementChild;
                    if (!inserted) return -1;
                    const roots = [...document.querySelectorAll(
                        '#wrap [data-snippet], #wrapwrap > header [data-snippet]'
                    )].filter(el => el.dataset.snippet === snippet);
                    return roots.indexOf(inserted);
                }""",
                {"handle": target_handle, "placement": placement, "snippet": snippet},
            )
            if isinstance(inserted_occurrence, int) and inserted_occurrence >= 0:
                occurrence = inserted_occurrence
        elif position is not None:
            inserted_occurrence = self.frame.evaluate(
                """({position, snippet}) => {
                    const children = [...document.querySelectorAll('#wrap > [data-snippet]')];
                    const inserted = children[position];
                    if (!inserted) return -1;
                    return children.filter(el => el.dataset.snippet === snippet).indexOf(inserted);
                }""",
                {"position": position, "snippet": snippet},
            )
            if isinstance(inserted_occurrence, int) and inserted_occurrence >= 0:
                occurrence = inserted_occurrence
        if (
            options
            or content
            or content_markdown
            or formatting
            or links
            or images
            or duplicate_items
            or remove_items
        ):
            self._edit_current(
                snippet,
                occurrence,
                options,
                content,
                content_markdown,
                formatting,
                links,
                images,
                duplicate_items,
                remove_items,
            )
        self.save()
        return {"snippet": snippet, "occurrence": occurrence, "saved": True}

    def _snippet_count(self, snippet: str) -> int:
        key = _safe_css_attribute(snippet, "snippet")
        return self.frame.locator(
            f'#wrap [data-snippet="{key}"], '
            f'#wrapwrap > header [data-snippet="{key}"]'
        ).count()

    def _edit_current(
        self,
        snippet: str,
        occurrence: int,
        options: dict[str, Any] | None,
        content: dict[str, str] | None,
        content_markdown: dict[str, str] | None,
        formatting: dict[str, dict[str, Any]] | None,
        links: dict[str, str] | None,
        images: dict[str, str] | None,
        duplicate_items: list[str] | None,
        remove_items: list[str] | None,
    ) -> dict[str, Any]:
        root = self._select_snippet(snippet, occurrence)
        applied_options = {}
        if options:
            applied_options = self.apply_customize_options(options)

        current = next(
            entry
            for entry in self.page_snippets()
            if entry["key"] == snippet and entry["occurrence"] == occurrence
        )
        item_map = {entry["id"]: entry for entry in current["repeatable_items"]}
        if remove_items:
            unknown = set(remove_items) - set(item_map)
            if unknown:
                raise WebsiteBrowserError(f"unknown repeatable item(s): {sorted(unknown)}")
            for item_id in sorted(remove_items, key=lambda value: item_map[value]["dom_index"], reverse=True):
                root = self._select_snippet(snippet, occurrence)
                root.locator("[data-name]").nth(item_map[item_id]["dom_index"]).click(
                    position={"x": 5, "y": 5}, force=True
                )
                self.page.wait_for_timeout(500)
                remove_buttons = self.page.locator("we-button.oe_snippet_remove:visible")
                if not remove_buttons.count():
                    raise WebsiteBrowserError(
                        f"Odoo does not allow removing repeatable item {item_id!r}"
                    )
                remove_buttons.last.click()
                self.page.wait_for_timeout(500)
            # Re-evaluate because node indices changed.
            current = next(
                entry
                for entry in self.page_snippets()
                if entry["key"] == snippet and entry["occurrence"] == occurrence
            )
            item_map = {entry["id"]: entry for entry in current["repeatable_items"]}
        if duplicate_items:
            unknown = set(duplicate_items) - set(item_map)
            if unknown:
                raise WebsiteBrowserError(f"unknown repeatable item(s): {sorted(unknown)}")
            # Clone from the end so each insertion does not shift the DOM index of
            # a later requested source item.
            for item_id in sorted(duplicate_items, key=lambda value: item_map[value]["dom_index"], reverse=True):
                root = self._select_snippet(snippet, occurrence)
                item = item_map[item_id]
                root.locator("[data-name]").nth(item["dom_index"]).click(
                    position={"x": 5, "y": 5}, force=True
                )
                self.page.wait_for_timeout(500)
                clone_buttons = self.page.locator("we-button.oe_snippet_clone:visible")
                if not clone_buttons.count():
                    raise WebsiteBrowserError(
                        f"Odoo does not allow duplicating repeatable item {item_id!r}"
                    )
                clone_buttons.last.click()
                self.page.wait_for_timeout(500)
            current = next(
                entry
                for entry in self.page_snippets()
                if entry["key"] == snippet and entry["occurrence"] == occurrence
            )

        if content or content_markdown or formatting:
            self._edit_text_fields(
                snippet,
                occurrence,
                current["text_fields"],
                content,
                content_markdown,
                formatting,
            )

        if links:
            current_links = {entry["id"]: entry for entry in current["links"]}
            unknown = set(links) - set(current_links)
            if unknown:
                raise WebsiteBrowserError(f"unknown link field(s): {sorted(unknown)}")
            for field_id, value in links.items():
                self._edit_link(snippet, occurrence, current_links[field_id], value)

        if images:
            current_images = {entry["id"]: entry for entry in current["images"]}
            unknown = set(images) - set(current_images)
            if unknown:
                raise WebsiteBrowserError(f"unknown image field(s): {sorted(unknown)}")
            for field_id, value in images.items():
                self._edit_image(snippet, occurrence, current_images[field_id], value)

        return {
            "options": applied_options,
            "markdown_fields": sorted((content_markdown or {}).keys()),
            "formatted_fields": sorted((formatting or {}).keys()),
        }

    _TEXT_FORMAT_KEYS = {
        "bold",
        "italic",
        "underline",
        "strikethrough",
        "color",
        "background_color",
        "alignment",
        "text_style",
        "font_size",
        "list_style",
        "remove_format",
        "animate",
        "highlight",
        "icon",
        "link",
    }

    def _select_text_range(self, element, start: int, end: int) -> None:
        selected = element.evaluate(
            """(el, offsets) => {
                const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
                const nodes = [];
                let node;
                while ((node = walker.nextNode())) nodes.push(node);
                let cursor = 0;
                let startNode = null;
                let startOffset = 0;
                let endNode = null;
                let endOffset = 0;
                for (const textNode of nodes) {
                    const next = cursor + textNode.data.length;
                    if (!startNode && offsets[0] >= cursor && offsets[0] <= next) {
                        startNode = textNode;
                        startOffset = offsets[0] - cursor;
                    }
                    if (!endNode && offsets[1] >= cursor && offsets[1] <= next) {
                        endNode = textNode;
                        endOffset = offsets[1] - cursor;
                        break;
                    }
                    cursor = next;
                }
                if (!startNode || !endNode) return false;
                const range = document.createRange();
                range.setStart(startNode, startOffset);
                range.setEnd(endNode, endOffset);
                const selection = el.ownerDocument.getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
                return selection.toString().length === offsets[1] - offsets[0];
            }""",
            [start, end],
        )
        if not selected:
            raise WebsiteBrowserError(
                f"cannot select text offsets {start}:{end}; the Odoo field changed while editing"
            )
        self.page.wait_for_timeout(100)

    def _click_toolbar_command(self, command_id: str, desired: bool = True) -> None:
        button = self.page.locator(f"#{command_id}:visible")
        if not button.count():
            raise WebsiteBrowserError(f"Odoo does not expose the {command_id!r} inline control")
        active = button.last.evaluate("el => el.classList.contains('active')")
        if active != desired:
            button.last.click(force=True)
            self.page.wait_for_timeout(250)

    def _apply_toolbar_color(self, picker_id: str, value: Any) -> None:
        picker = self.page.locator(f"#{picker_id}:visible")
        if not picker.count():
            raise WebsiteBrowserError(f"Odoo does not expose the {picker_id!r} color control")
        picker.last.click(force=True)
        panel = self.page.locator('.colorpicker-menu.show:visible').last
        custom_tab = panel.locator(
            '.o_we_colorpicker_switch_pane_btn[data-target="custom-colors"]:visible'
        )
        if custom_tab.count():
            custom_tab.last.click()
        color_input = panel.locator(".o_hex_input:visible")
        if not color_input.count():
            raise WebsiteBrowserError("Odoo did not expose a custom inline color input")
        normalized = self._color_input_value(value)
        color_input.last.fill(normalized.removeprefix("#"))
        color_input.last.press("Enter")
        self.page.wait_for_timeout(300)

    def _set_font_size(self, value: Any) -> None:
        requested = str(value).strip().casefold()
        number_match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:px)?", requested)
        group = self.page.locator("#font-size:visible")
        if not group.count():
            raise WebsiteBrowserError("Odoo does not expose the inline font-size control")
        field = group.last.locator("#fontSizeCurrentValue")
        readonly = field.evaluate("el => el.readOnly") if field.count() else True
        if field.count() and not readonly and number_match:
            field.last.fill(number_match.group(1))
            field.last.dispatch_event("change")
            self.page.wait_for_timeout(250)
            return

        toggle = group.last.locator(".dropdown-toggle")
        toggle.first.click(force=True)
        choices = group.last.locator(".dropdown-item:visible")
        semantic = requested.replace(" ", "-")
        selected = choices.evaluate_all(
            """(items, wanted) => items.findIndex(item => {
                const numeric = Number.parseFloat(item.dataset.value || '');
                const requestedNumber = Number.parseFloat(wanted);
                const numberMatch = !Number.isNaN(numeric) && !Number.isNaN(requestedNumber)
                    && Math.abs(numeric - requestedNumber) < 0.01;
                const semanticMatch = (item.dataset.applyClass || '').includes(wanted)
                    || item.textContent.trim().toLowerCase().replace(/\\s+/g, '-').includes(wanted);
                return numberMatch || semanticMatch;
            })""",
            semantic,
        )
        if selected < 0:
            available = choices.evaluate_all(
                "els => els.map(el => el.textContent.trim()).filter(Boolean)"
            )
            raise WebsiteBrowserError(
                f"unknown font_size {value!r}; choose one of {available}"
            )
        choices.nth(selected).click(force=True)
        self.page.wait_for_timeout(300)

    def _apply_selection_link(self, value: str) -> None:
        button = self.page.locator("#create-link:visible")
        if not button.count():
            raise WebsiteBrowserError("Odoo did not expose the inline link control")
        button.last.click(force=True)
        url_input = self.page.locator("#o_link_dialog_url_input:visible")
        url_input.last.wait_for(timeout=10_000)
        url_input.last.fill(str(value))
        url_input.last.dispatch_event("change")
        apply_button = self.page.locator('[role="dialog"] button').filter(has_text="Apply")
        if apply_button.count():
            apply_button.last.click()
        self.page.wait_for_timeout(300)

    def _set_inline_choice(self, group_id: str, item_id: str, label: str) -> None:
        group = self.page.locator(f"#{group_id}:visible")
        if not group.count():
            raise WebsiteBrowserError(f"Odoo does not expose the {label} control")
        toggle = group.last.locator(".dropdown-toggle")
        if toggle.count():
            toggle.first.click(force=True)
        item = group.last.locator(f"#{item_id}:visible")
        if not item.count():
            item = self.page.locator(f"#{item_id}:visible")
        if not item.count():
            raise WebsiteBrowserError(f"Odoo does not expose the {label} choice {item_id!r}")
        item.last.click(force=True)
        self.page.wait_for_timeout(300)

    def _insert_icon(self, name: str) -> None:
        icon = str(name).strip()
        if not icon or not re.fullmatch(r"[A-Za-z0-9_.-]+", icon):
            raise WebsiteBrowserError(f"invalid icon name {name!r}")
        button = self.page.locator("#media-insert:visible")
        if not button.count():
            raise WebsiteBrowserError("Odoo does not expose the inline media control")
        button.last.click(force=True)
        icons_tab = self.page.get_by_role("tab", name="Icons", exact=True)
        if icons_tab.count():
            icons_tab.last.click()
        candidates = self.page.locator(
            f'.font-icons-icon[aria-label="{icon}"]:visible, '
            f'.font-icons-icon[title="{icon}"]:visible, '
            f'.font-icons-icon.{icon}:visible'
        )
        if not candidates.count():
            search = self.page.locator(
                '[role="dialog"] input[placeholder*="Search"]:visible'
            )
            if search.count():
                search.first.fill(icon)
                self.page.wait_for_timeout(300)
                candidates = self.page.locator(
                    f'.font-icons-icon.{icon}:visible, .font-icons-icon[title="{icon}"]:visible'
                )
        if not candidates.count():
            raise WebsiteBrowserError(f"Odoo icon {icon!r} was not found")
        candidates.first.click()
        self.page.wait_for_timeout(400)

    def _toggle_website_text_effect(
        self,
        control_id: str,
        value: Any,
        choice: str | None = None,
    ) -> None:
        control = self.page.locator(f"#{control_id}:visible")
        if not control.count():
            raise WebsiteBrowserError(f"Odoo does not expose the {control_id!r} text effect")
        wrapper = control.last.locator(f".o_we_{'animate_text' if control_id == 'animate' else 'text_highlight'}")
        target = wrapper.last if wrapper.count() else control.last
        active = target.evaluate("el => el.classList.contains('active')")
        desired = bool(value)
        if active != desired:
            target.click(force=True)
            self.page.wait_for_timeout(500)
        if desired and control_id == "highlight" and choice:
            safe_choice = _safe_css_attribute(choice, "highlight")
            choice_button = self.page.locator(
                f'we-select[data-name="text_highlight_opt"] '
                f'we-button[data-set-text-highlight="{safe_choice}"]:visible'
            )
            if not choice_button.count():
                raise WebsiteBrowserError(f"unknown Odoo text highlight {choice!r}")
            choice_button.last.click(force=True)
            self.page.wait_for_timeout(400)

    def _apply_inline_formatting(
        self,
        element,
        start: int,
        end: int,
        formatting: dict[str, Any],
    ) -> None:
        unknown = set(formatting) - self._TEXT_FORMAT_KEYS
        if unknown:
            raise WebsiteBrowserError(f"unknown inline formatting field(s): {sorted(unknown)}")
        self._select_text_range(element, start, end)
        if formatting.get("remove_format"):
            self._click_toolbar_command("removeFormat", True)
        for key, command_id in (
            ("bold", "bold"),
            ("italic", "italic"),
            ("underline", "underline"),
            ("strikethrough", "strikethrough"),
        ):
            if key in formatting:
                self._click_toolbar_command(command_id, bool(formatting[key]))
        if "color" in formatting:
            self._apply_toolbar_color("oe-text-color", formatting["color"])
            self._select_text_range(element, start, end)
        if "background_color" in formatting:
            self._apply_toolbar_color("oe-fore-color", formatting["background_color"])
            self._select_text_range(element, start, end)
        if "link" in formatting:
            if formatting["link"]:
                self._apply_selection_link(str(formatting["link"]))
            else:
                self._click_toolbar_command("unlink", True)
            self._select_text_range(element, start, end)
        if "alignment" in formatting:
            alignment = str(formatting["alignment"]).casefold()
            commands = {
                "left": "justifyLeft",
                "center": "justifyCenter",
                "right": "justifyRight",
                "justify": "justifyFull",
                "full": "justifyFull",
            }
            if alignment not in commands:
                raise WebsiteBrowserError("alignment must be left, center, right, or justify")
            self._set_inline_choice("justify", commands[alignment], "alignment")
        if "text_style" in formatting:
            style = str(formatting["text_style"]).strip().casefold().replace(" ", "-")
            aliases = {
                "normal": "paragraph",
                "paragraph": "paragraph",
                "header-1": "heading1",
                "heading-1": "heading1",
                "h1": "heading1",
                "header-2": "heading2",
                "heading-2": "heading2",
                "h2": "heading2",
                "header-3": "heading3",
                "heading-3": "heading3",
                "h3": "heading3",
                "header-4": "heading4",
                "heading-4": "heading4",
                "h4": "heading4",
                "header-5": "heading5",
                "heading-5": "heading5",
                "h5": "heading5",
                "header-6": "heading6",
                "heading-6": "heading6",
                "h6": "heading6",
                "display-1": "display-1",
                "display-2": "display-2",
                "display-3": "display-3",
                "display-4": "display-4",
                "light": "light",
                "small": "small",
                "code": "pre",
                "pre": "pre",
                "quote": "blockquote",
                "blockquote": "blockquote",
            }
            if style not in aliases:
                raise WebsiteBrowserError(f"unknown text_style {formatting['text_style']!r}")
            self._set_inline_choice("style", aliases[style], "text style")
        if "font_size" in formatting:
            self._set_font_size(formatting["font_size"])
        if "list_style" in formatting:
            list_style = str(formatting["list_style"]).casefold()
            list_ids = {
                "none": None,
                "unordered": "unordered",
                "bullet": "unordered",
                "ordered": "ordered",
                "numbered": "ordered",
                "checklist": "checklist",
            }
            if list_style not in list_ids:
                raise WebsiteBrowserError(
                    "list_style must be none, unordered, ordered, bullet, numbered, or checklist"
                )
            command_id = list_ids[list_style]
            if command_id:
                self._click_toolbar_command(command_id, True)
            elif self.page.locator("#unordered.active:visible,#ordered.active:visible,#checklist.active:visible").count():
                active = self.page.locator(
                    "#unordered.active:visible,#ordered.active:visible,#checklist.active:visible"
                ).last
                active.click()
        if "animate" in formatting:
            self._toggle_website_text_effect("animate", formatting["animate"])
        if "highlight" in formatting:
            highlight = formatting["highlight"]
            highlight_choice = None
            if isinstance(highlight, str):
                highlight_choice = highlight
            elif highlight:
                highlight_choice = "underline"
            self._toggle_website_text_effect(
                "highlight", bool(highlight), highlight_choice
            )
        if formatting.get("icon"):
            self._insert_icon(str(formatting["icon"]))

    def _replace_text_field(self, snippet: str, occurrence: int, field: dict, value: str):
        root = self._select_snippet(snippet, occurrence)
        element = root.locator(_TEXT_SELECTOR).nth(field["dom_index"])
        element.click(force=True)
        self._select_text_range(element, 0, len(element.inner_text()))
        if value:
            self.page.keyboard.type(value, delay=5)
        else:
            self.page.keyboard.press("Delete")
        self.page.wait_for_timeout(150)
        return element

    def _edit_text_fields(
        self,
        snippet: str,
        occurrence: int,
        fields: list[dict],
        content: dict[str, str] | None,
        content_markdown: dict[str, str] | None,
        formatting: dict[str, dict[str, Any]] | None,
    ) -> None:
        field_map = {entry["id"]: entry for entry in fields}
        requested = set(content or {}) | set(content_markdown or {}) | set(formatting or {})
        unknown = requested - set(field_map)
        if unknown:
            raise WebsiteBrowserError(f"unknown text field(s): {sorted(unknown)}")
        overlap = set(content or {}) & set(content_markdown or {})
        if overlap:
            raise WebsiteBrowserError(
                f"fields cannot be both content and content_markdown: {sorted(overlap)}"
            )

        parsed_markdown = {
            field_id: parse_inline_markdown(value)
            for field_id, value in (content_markdown or {}).items()
        }
        for field_id in requested:
            field = field_map[field_id]
            if field_id in parsed_markdown:
                parsed = parsed_markdown[field_id]
                element = self._replace_text_field(snippet, occurrence, field, parsed["text"])
                if parsed["text"]:
                    self._select_text_range(element, 0, len(parsed["text"]))
                    self._click_toolbar_command("removeFormat", True)
                for inline_range in parsed["ranges"]:
                    self._apply_inline_formatting(
                        element,
                        inline_range["start"],
                        inline_range["end"],
                        {
                            key: value
                            for key, value in inline_range.items()
                            if key not in ("start", "end")
                        },
                    )
            elif field_id in (content or {}):
                element = self._replace_text_field(
                    snippet, occurrence, field, str((content or {})[field_id])
                )
            else:
                root = self._select_snippet(snippet, occurrence)
                element = root.locator(_TEXT_SELECTOR).nth(field["dom_index"])

            semantic = (formatting or {}).get(field_id)
            if semantic:
                ranges = semantic.get("ranges")
                if ranges is not None and not isinstance(ranges, list):
                    raise WebsiteBrowserError("formatting.ranges must be a list")
                direct = {key: value for key, value in semantic.items() if key != "ranges"}
                if direct:
                    text = element.inner_text()
                    self._apply_inline_formatting(element, 0, len(text), direct)
                for semantic_range in ranges or []:
                    if not isinstance(semantic_range, dict):
                        raise WebsiteBrowserError("each formatting range must be an object")
                    if "start" in semantic_range and "end" in semantic_range:
                        start = int(semantic_range["start"])
                        end = int(semantic_range["end"])
                    elif semantic_range.get("text"):
                        needle = str(semantic_range["text"])
                        text = element.inner_text()
                        occurrence_index = int(semantic_range.get("occurrence", 0))
                        start = -1
                        offset = 0
                        for _ in range(occurrence_index + 1):
                            start = text.find(needle, offset)
                            if start < 0:
                                break
                            offset = start + len(needle)
                        end = start + len(needle)
                    else:
                        raise WebsiteBrowserError(
                            "formatting range requires start/end offsets or text"
                        )
                    if start < 0 or end < start:
                        raise WebsiteBrowserError("formatting range was not found")
                    self._apply_inline_formatting(
                        element,
                        start,
                        end,
                        {
                            key: value
                            for key, value in semantic_range.items()
                            if key not in ("start", "end", "text", "occurrence")
                        },
                    )

    def _edit_link(self, snippet: str, occurrence: int, field: dict, value: str) -> None:
        root = self._select_snippet(snippet, occurrence)
        anchor = root.locator("a[href]").nth(field["dom_index"])
        anchor.click(force=True)
        self.page.wait_for_timeout(500)
        medium = anchor.evaluate(
            "el => [...el.classList].map(x => /^s_social_media_(.+)$/.exec(x)?.[1]).find(Boolean) || ''"
        )
        if medium:
            field_input = self.page.locator(f'input[data-media="{medium}"]')
            if not field_input.count():
                raise WebsiteBrowserError(f"Odoo did not expose the {medium} social link option")
            field_input.fill(value)
            field_input.press("Enter")
            return

        edit_link = self.frame.locator(".o_we_edit_link:visible")
        if not edit_link.count():
            raise WebsiteBrowserError("Odoo did not expose its Edit Link control")
        edit_link.last.click()
        dialog_url = self.page.locator("#o_link_dialog_url_input:visible")
        dialog_url.last.wait_for(timeout=10_000)
        dialog_url.last.fill(value)
        dialog_url.last.dispatch_event("change")

        # Odoo 18 uses inline Link Tools in the Customize panel for normal links.
        # Changes apply immediately on input/change; only the legacy modal LinkDialog
        # has an Apply button.
        apply_button = self.page.locator('[role="dialog"] button').filter(has_text="Apply")
        if apply_button.count():
            apply_button.last.click()
            self.page.wait_for_timeout(300)
        else:
            self.page.wait_for_timeout(500)
        current, applied = anchor.evaluate(
            """(element, requested) => {
                const raw = element.getAttribute('href') || '';
                let expected = requested;
                try { expected = new URL(requested, document.baseURI).href; } catch (_) {}
                return [raw, raw === requested || element.href === expected];
            }""",
            str(value),
        )
        if not applied:
            raise WebsiteBrowserError(
                f"Odoo did not apply the requested link URL; current value is {current!r}"
            )

    def _edit_image(self, snippet: str, occurrence: int, field: dict, value: str) -> None:
        root = self._select_snippet(snippet, occurrence)
        image = root.locator("img").nth(field["dom_index"])
        image.dblclick(force=True)
        self.page.locator('[role="dialog"] button').filter(has_text="Add URL").click()
        url_input = self.page.locator('[role="dialog"] input[name="url"]')
        url_input.fill(value)
        self.page.locator(".o_we_url_success").wait_for(timeout=30_000)
        self.page.locator('[role="dialog"] button').filter(has_text="Add URL").click()
        self.page.locator('[role="dialog"]').wait_for(state="detached", timeout=60_000)

    def edit_snippet(
        self,
        snippet: str,
        occurrence: int,
        options: dict[str, Any] | None,
        content: dict[str, str] | None,
        content_markdown: dict[str, str] | None,
        formatting: dict[str, dict[str, Any]] | None,
        links: dict[str, str] | None,
        images: dict[str, str] | None,
        duplicate_items: list[str] | None,
        remove_items: list[str] | None,
    ) -> dict[str, Any]:
        result = self._edit_current(
            snippet,
            occurrence,
            options,
            content,
            content_markdown,
            formatting,
            links,
            images,
            duplicate_items,
            remove_items,
        )
        self.save()
        result.update({"snippet": snippet, "occurrence": occurrence, "saved": True})
        return result

    def remove_snippet(self, snippet: str, occurrence: int) -> None:
        if snippet == _HEADER_SNIPPET or self._mega_menu_id(snippet) is not None:
            raise WebsiteBrowserError(
                "header and mega-menu regions cannot be removed as snippets; edit their options "
                "or use the menu tools"
            )
        self._select_snippet(snippet, occurrence)
        remove_buttons = self.page.locator("we-button.oe_snippet_remove:visible")
        if not remove_buttons.count():
            raise WebsiteBrowserError("Odoo did not expose Remove Block for this snippet")
        remove_buttons.last.click()
        self.page.wait_for_timeout(800)
        self.save()

    def save(self) -> None:
        save_buttons = self.page.locator('button[data-action="save"]')
        if not save_buttons.count():
            raise WebsiteBrowserError("the Odoo editor Save button is not available")
        save_buttons.last.click(force=True)
        try:
            self.frame.wait_for_function(
                "() => document.querySelectorAll('.o_dirty').length === 0",
                timeout=45_000,
            )
        except Exception as exc:
            if self.page.locator('[role="dialog"] .o_error_dialog,.o_notification_error').count():
                raise WebsiteBrowserError("Odoo editor rejected the save") from exc
            raise WebsiteBrowserError("Odoo editor did not finish saving") from exc
        self.page.wait_for_timeout(800)
        if self.page.locator('[role="dialog"] .o_error_dialog,.o_notification_error').count():
            raise WebsiteBrowserError("Odoo editor reported an error while saving")
