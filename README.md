# mcp-odoo

> **USE AT YOUR OWN RISK**

A local [Model Context Protocol](https://modelcontextprotocol.io/) server for working with Odoo records. Connect an Odoo database, inspect models and fields, and search, read, create, update, or delete records through your MCP client. The server supports Odoo 18.0, 19.0, and 20.0.

## Example prompts

- "List customer's email addresses."
- "Create a partner named Northwind Trading with this email address."
- "Update this sales order's note."
- "What are my highest priority tasks todo today?"
- "Fill in my time sheet based on this file."
-  "What messages do I have in my inbox?"

## Features

- **Manage records** — search with Odoo domains and perform standard CRUD operations.
- **Tool whitelist** — expose only the configured tools, including selected model methods from shared registry files, with three safe discovery/configuration tools always available.
- **Version-aware tools** — select the implementation matching the configured Odoo version while keeping a stable MCP tool name.
- **Website designer tools** — manage pages, menus, themes, snippets, content, and snippet customization using HTTP/RPC calls only (no headless browser automation) through Odoo's protected model APIs via `odooly`. Snippet and option discovery uses `ir.ui.view.render_public_asset("website.snippets")`, and persistence uses `ir.ui.view.save` plus public website model methods.

## Configuration reference

The server reads the config file specified by `MCP_ODOO_RC`. If unset, it uses `~/.config/mcp-odoo/config.yaml`:

```text
$MCP_ODOO_RC
$HOME/.config/mcp-odoo/config.yaml  # when MCP_ODOO_RC is unset
```

Set `MCP_ODOO_RC` to the full path of a different config file. A configured database is used as the default. For local development, omit `database` to select a database separately on each operation; the configured username and API key are then used to authenticate against the selected database.

**Connection**

- `url` *(required)* — base URL of the Odoo server.
- `database` *(optional)* — default Odoo database name. If omitted, provide a `database` argument on every database operation and use a database-qualified resource URI. A per-request database overrides this default.
- `username` *(required unless `session_id` is set)* — Odoo user account.
- `api_key` *(optional)* — API key for that Odoo user. Used with Odoo 19/20 JSON-2 (`/json/2`) and Odoo 18 JSON-RPC (`/jsonrpc`). An API key does **not** open a Webclient (`/web`) session, so Odoo 18 website tools that fetch live page HTML (`list_page_snippets` for `header`/`footer`, `edit_header`, `edit_footer` slots/local options, and local `o_header`/`o_footer` options in `apply_customize_options`) require `password` or `session_id`. Treat it as a secret.
- `password` *(optional)* — Odoo login password for Webclient (`/web`) sessions via `odooly`. Use `password` (or `session_id`) for Odoo 18 website designer tools; it supports both model RPC calls and HTTP page fetches, auto-renews expired sessions, and supports per-request `database` selection. Treat it as a secret.
- `session_id` *(optional)* — authenticated Odoo Webclient `session_id` cookie value. Like `password`, it supports all model RPC calls and all Odoo 18 website designer tools (useful when password login is disabled, e.g. OAuth/SSO/2FA), but it is bound to one database and must be updated manually when the browser session expires. Treat it as a secret.
- At least one of `api_key`, `password`, or `session_id` must be provided.
- `version` *(required)* — Odoo version: `18.0`, `19.0`, or `20.0`.

**Tool access**

- `whitelist` *(required)* — list of tools to expose. It may be empty. Available cross-version built-in names are `read_messages`, `post_message`, `schedule_activity`, `archive_records`, `activate_language`, `search_records`, `read_record`, `create_record`, `update_record`, `delete_record`, and `exec`. It may also contain a registered Odoo method key such as `sale.order.action_confirm`.
- `registry` *(optional)* — list of method registry YAML file paths. If omitted, the bundled `registry/<version>.yaml` is used. If supplied, the listed files are merged and replace that default; include the bundled file if you want its methods too. Relative paths are resolved beside the config file first, then from the application root. Absolute paths are supported for mounted registry files.
- `config_info`, `list_models`, and `get_model_fields` are always available and do not need to be listed.
- Resource reads are allowed only when their corresponding `read_messages`, `search_records`, or `read_record` tool is whitelisted.

**General**

- `log_level` *(optional, default `info`)* — `debug`, `info`, `warning`, or `error`.

Use a dedicated Odoo user with only the access rights the MCP server needs. Keep `config.yaml` private and out of version control; never put the API key in client registration files or logs. `config_info` deliberately omits it.

## Example `config.yaml`

```yaml
# ~/.config/mcp-odoo/config.yaml
url: https://company-a.odoo.example.com
database: company_a_db
username: mcp-company-a@example.com
api_key: "replace-with-company-a-api-key"
version: "18.0"

registry:
  - registry/18.0.yaml
  - /registries/mycustom.yaml

whitelist:
  - search_records
  - read_messages
  - post_message
  - read_record
  - create_record
  - update_record
  - delete_record
  - sale.order.action_confirm
  - sale.order.custom_operation

log_level: info
```

The connection version is required. The server does not infer it from the URL. The whitelist is validated against built-in tools and the loaded registry files; unknown or duplicate names are rejected. Duplicate method entries across registry files are errors. Every method must also be listed in `whitelist` before a tool is registered.

## Odoo method registry

Core method definitions live in the bundled `registry/<version>.yaml` files and are shared by every connection using this server version. These entries are curated from the corresponding official Odoo core source tree (`addons/` and `odoo/addons/`); they are not discovered from a connected database and do not include Enterprise or custom addons. A whitelist entry registers the matching method as a typed MCP tool. For example, `sale.order.action_confirm` creates the tool `odoo_sale_order_action_confirm`, with its description and parameter schema from the registry. The registry is version-specific because Odoo method availability and signatures can differ between releases.

The Odoo 18 registry includes selected CRM, project, activity, sales, purchasing, inventory, accounting, time-off, and calendar actions, plus `portal.share.create` for creating a transient portal-sharing wizard. Creating the wizard does not send invitations. The selected actions include operations such as confirming orders, posting accounting entries, approving time off, completing activities, and emailing meeting invitations. Their descriptions call out consequential changes and external email effects. These methods are only exposed when explicitly added to `whitelist`; Odoo permissions and approval checks still apply.

To add custom methods, create another registry file and list its path in `registry`. For example, `mycustom.yaml` could contain:

```yaml
sale.order.custom_operation:
  description: Run a custom operation on selected sales orders.
  parameters:
    ids:
      type: array
      description: IDs of the sales orders to process.
      required: true
      items:
        type: integer
    note:
      type: string
      description: Optional note for the operation.
      required: false
```

Add `sale.order.custom_operation` to `whitelist` to expose the method. Each method definition requires a non-empty `description` and a `parameters` mapping. Supported parameter types are `string`, `integer`, `number`, `boolean`, `object`, and `array`; arrays require an `items` schema. Parameters are required by default; set `required: false` to make one optional. If an optional parameter is not provided, it is omitted from the Odoo call. Object parameters accept arbitrary JSON objects. A parameter may specify a zero-based `position` to be sent positionally by the legacy XML-RPC adapter; for example, `portal.share.create` declares `vals_list` with `position: 0`. Positioned parameters must be required and use unique, contiguous positions starting at `0`; they are sent after record IDs, if any. JSON-2 calls always send parameters by name. The method is called through the configured Odoo account, so Odoo access rights still apply. Registry files are curated metadata, not introspection: calls to methods that are unavailable on the target database will fail in Odoo.

## Whitelist enforcement

Only whitelisted tools (plus the three always-available tools) are registered with MCP. Resource reads independently check for the matching read tool in the whitelist.

The whitelist controls MCP tool availability, not Odoo permissions. Odoo access rights and record rules still apply, so use a dedicated Odoo user with only the permissions the configured tools need.

`exec` is intentionally broad: when enabled, it can call any method on any model available to the configured Odoo user. Methods can perform arbitrary business actions, including irreversible changes or external side effects. Odoo access rights and record rules still apply, but they do not guarantee that each method independently checks access. Enable `exec` only for trusted MCP clients and consider using a dedicated Odoo account with narrowly scoped permissions. Methods whose names start with `_` are rejected.

`config_info`, `list_models`, and `get_model_fields` are always available. All other tools are registered only when listed in the root-level `whitelist`.

## Version compatibility

`mcp-odoo` connects to Odoo through [`odooly`](https://github.com/tinyerp/odooly), which selects the appropriate transport automatically: Webclient (`/web`) when `password` or `session_id` is provided, JSON-2 (`/json/2`) on Odoo 19.0 and 20.0 with `api_key`, and JSON-RPC (`/jsonrpc`) fallback on Odoo 18.0 when only an `api_key` is provided. The generic CRUD contract stays consistent across supported versions and uses the actual model and field names accepted by that Odoo version. It does not guess that arbitrary fields in user-provided domains or value mappings should be renamed.

Version-specific domain tools should operate on semantic inputs and translate them through the selected adapter. For example, a hypothetical higher-level task that accepts a semantic priority could map that concept to a version-specific field; a field rename such as `priority` to `level` between Odoo 16.0 and 17.0 illustrates why this mapping belongs in a version adapter. This is an architectural example only: the initial supported versions are 18.0, 19.0, and 20.0, and the generic CRUD tools do not claim that mapping.

Adapters should make version selection explicit and testable. Adding support for another Odoo release requires a version adapter, compatibility tests for the shared CRUD contract, and updates to the documented support matrix.

Built-in tools are version-aware Python functions. The current cross-version tools live in `mcp_odoo/tools/common.py` and each is decorated with `@odoo_versions("18.0", "19.0", "20.0")`. Registration selects only the implementations that support the configured version.

When an MCP tool needs different code for different Odoo releases, keep one exposed name with `@tool_name` and provide distinct decorated implementations:

```python
from mcp_odoo.tools import odoo_versions, tool_name


@tool_name("website_add_snippet")
@odoo_versions("18.0")
def website_add_snippet_18(...):
    ...


@tool_name("website_add_snippet")
@odoo_versions("19.0", "20.0")
def website_add_snippet_19_20(...):
    ...
```

Decorator order does not matter. Without `@tool_name`, the Python function name is the MCP tool name. Add new decorated tool modules to `BUILTIN_TOOLS` in `mcp_odoo/tools/builtins.py`; their names then participate in whitelist validation automatically. Defining overlapping implementations of the same exposed name for the same Odoo version is rejected during registration. Version-specific tools still follow the configured whitelist and Odoo access controls.

## Website designer

> [!IMPORTANT]
> **Use `password` or `session_id` (not `api_key` alone) when enabling website tools.**
> Website tools operate via **HTTP/RPC calls only** (no headless browser automation). Both `password` and `session_id` open an Odoo Webclient (`/web`) session that supports every RPC call and HTTP rendered-HTML fetch. An `api_key` falls back to `/jsonrpc` without a `/web` session, causing tools that fetch live page HTML (`list_page_snippets` for `header`/`footer`, `edit_header`, `edit_footer` slot/local edits, and local `o_header`/`o_footer` options in `apply_customize_options`) to fail.
> Prefer `password` when password login is enabled (auto-renews on expiry and supports multiple databases); use `session_id` when password login is disabled (e.g. OAuth/SSO/2FA).

Enable only the website tools needed for the MCP client. Website snippet and customization tools are available only for a connection with `version: "18.0"`. Their version-specific implementation and API helpers live in `mcp_odoo/tools/website/18/`.

- `list_snippets`, `list_page_snippets`, `insert_snippet`, `edit_snippet`, and `remove_snippet`
- `edit_header`, `edit_footer`, and `edit_mega_menu` (dedicated structural editing tools for header options/slots, footer options/blocks/copyright, and mega menus)
- `list_customize_options` and `apply_customize_options` (plus safe inline HTML editing in `insert_snippet`, `edit_snippet`, `edit_header`, `edit_footer`, and `edit_mega_menu`)
- `list_menus`, `add_menu`, `edit_menu`, `move_menu`, and `remove_menu`
- `edit_website`, `list_languages`, `add_language`, and `remove_language`
- `list_pages`, `create_page`, `edit_page` (name and URL), `delete_page`, `publish_page`, `unpublish_page`, and `optimize_seo`
- `list_theme_options`, `set_theme_options`, `get_custom_scss`, `set_custom_scss`, and `switch_theme`

Snippet catalogue discovery renders `website.snippets` (including `#snippet_options`) natively through Odoo's public `ir.ui.view.render_public_asset("website.snippets")` via `odooly`'s Webclient session so background colors/combinations, filters, shapes, borders/shadows, column layouts, container widths, and image options are discovered directly from Odoo's QWeb engine without a custom AST evaluator. `list_page_snippets` reads regular page blocks (`region="page"`) as well as structural regions (`region="header"` and `region="footer"` dynamically discovering active `data-oe-model="ir.ui.view"` slots from Odoo's rendered HTML under their full `ir.ui.view.key` — e.g. `website.header_call_to_action`, `website.header_text_element`, `website.footer_copyright_company_name`, or custom theme/addon views — plus `#footer` snippet blocks and `region="mega_menu"` with `menu_id` for mega-menu HTML) and reports semantic text (`text_N`), link (`link_N`), image (`image_N`), background-image, repeatable-item (`item_N`), and column (`col_N`) IDs, along with snippet/column/item `spacing` (`pt*`/`pb*`), `device_visibility` (`all`, `desktop`, `mobile`; omitted on columns/items when `all`), optional `align` and `style` on `text_fields` (when set), `classes` on `links`, and enclosing `item_id` / `col_id` ownership on `text_fields`, `links`, and `images`. Each text field's `value` is its raw inner HTML, without a separate formatting/range structure. Dedicated `edit_header`, `edit_footer`, and `edit_mega_menu` tools edit header options/slots, footer options/blocks/slots, and mega menus directly without overloading `edit_snippet`, while `list_customize_options` and `apply_customize_options` can target `o_header`, `o_footer`, or `o_mega_menu_<id>`.

`insert_snippet` extracts the selected snippet body directly from the rendered `website.snippets` catalog (honoring Odoo's `ImageSnippet` metadata for image placeholders), applies semantic placement (`append`, `before`, `after`, or `inside` with optional `target_item` and `position`, including inside `o_footer` or individual columns/slides), and persists edits through `ir.ui.view.save` (or `website.menu.write` for mega menus via `edit_mega_menu`, including `mega_menu_classes`). Customize controls respect `data-exclude`, `data-target`, and multi-target `data-apply-to`, support sub-element targeting via `item` (`item_N`, `col_N`, `image_N`, `link_N`, `text_N`), and handle class/style/attribute controls (including `data-extra-class` and pipe-delimited `we-range` `data-select-class`), `we-colorpicker` (color combinations, palette colors, custom CSS colors/gradients, and `o_we_bg_filter` color filters), `BackgroundImage`/`BackgroundPosition`, `BackgroundShape`, `layout_column` column counts, `sizing_x` column width/offset and `mobile_column_width`, `Box` shadows, `MegaMenuLayout` templates, and global website view/asset/variable/color controls (including `we-checkbox` `off|on` pipe syntax and `WebsiteLevelColor` layer colors). The implementation does not expose raw `arch`, `arch_db`, XML, XPath, or CSS selectors.

`insert_snippet`, `edit_snippet`, `edit_footer`, and `edit_mega_menu` expose a `texts` mapping whose values are HTML fragments, plus optional `text_align` (`left`, `center`, `right`, `justify`), `text_styles` (`default`, `display-1`..`display-4`, `h1`..`h6`, `lead`, `small`), `text_tags` (`p`, `h1`..`h6`, `blockquote`, clearing conflicting typography size classes when switching block tags), and `link_classes` (allowlisted Odoo/Bootstrap button and link classes, also supported by `edit_header`, preserving structural link classes). Safe inline tags are `b`, `strong`, `i`, `em`, `u`, `s`, `del`, `code`, `br`, `span`, and `a`; links may have `href`, `title`, and allowlisted Odoo/Bootstrap button/text classes. `span` and `i` retain only allowlisted Odoo color (including `text-100`..`text-900` and `bg-100`..`bg-900`), typography, spacing, layout, animation (`o_animated_text`, `o_animate*`, `o_anim_*`), and FontAwesome icon (`fa`, `fa-*`) utility classes. Animated `span` elements (`o_animated_text` or `o_animate`) also retain validated `animation-delay`, `animation-duration`, and `--wanim-intensity` (`1`–`100`) inline styles plus `data-scroll-zone-start`/`data-scroll-zone-end` (`0`–`100`) attributes. Unsafe link schemes are rejected, unsupported tags and attributes (including event handlers and disallowed inline styles) are stripped, and script/embed content is discarded. Plain text is accepted and safely escaped when saved. `remove_items` accepts repeatable items as well as semantic `text_N`, `link_N`, and `image_N` IDs. `background_images` mappings address semantically discovered Odoo background-image fields (or add a background image to a section/column/slide via `background_image_0`), accept HTTP(S), relative URLs, or `""` to clear, and replace the image URL without changing other inline styles. The `images` mapping addresses `<img>` elements (including root `<img>` snippets). `device_visibility` shows an inserted or selected snippet on all devices, desktop only, or mobile only using Odoo's responsive visibility classes (while keeping desktop-only snippets inspectable and editable). `spacing` sets top/bottom padding using Odoo's `pt*`/`pb*` utility classes (`0`, `4`, or multiples of `8` from `8` to `256`), replacing existing `pt*`/`pb*`/`pt-*`/`pb-*` classes and clearing conflicting inline `padding-top`/`padding-bottom` styles so the spacing remains editable in Odoo's website editor. `set_theme_options` also accepts `list[str]` variable values serialized as Odoo SCSS lists (for example `google-fonts: ["Ubuntu"]`).

`edit_website` updates the website name, domain, logo, favicon, and `default_language` with one direct `website.write` call. Image values may be HTTP(S) URLs, `data:image/...;base64,...` values, raw base64, or an empty string to clear the image. Downloads and decoded images are size-limited; Odoo remains responsible for domain normalization and favicon conversion. Only image-presence metadata is returned, not binary data. `list_languages`, `add_language`, and `remove_language` manage a website's enabled languages (`website.language_ids`) and default language (`website.default_lang_id`); `add_language` requires the language to already be active in Odoo (`activate_language`), and `remove_language` guards the last remaining language and requires a replacement `default_language` when removing the current default.

For a typical edit:

1. Optionally use `edit_website` to set the website name, domain, logo, favicon, and default language (or `activate_language` + `add_language` / `remove_language` / `list_languages` to manage website languages).
2. `list_pages` to obtain `page_id` and `page_url`.
3. `list_snippets` to select a snippet key; grouped snippets such as `s_instagram_page` and `s_company_team_detail` include their group.
4. Optionally use `list_customize_options` to inspect a snippet's live Odoo UI options.
5. `insert_snippet`; use top-level append/position or `before` / `after` / `inside` with a semantic target. The `texts` mapping accepts safe inline HTML and allowlisted inline formatting/color classes; links, inline images, background images, device visibility, spacing, typography tags/styles, link classes, options, and repeatable items are all API-backed.
6. `list_page_snippets` to discover regular page blocks or structural regions (`header`, `footer`, `mega_menu`), including text (with inner HTML in `value`), link, image, column, and repeatable-item IDs.
7. `edit_header`, `edit_footer`, and `edit_mega_menu` (along with `list_customize_options` for `o_header`, `o_footer`, or `o_mega_menu_<id>`) to customize header/footer templates, options, slots, footer blocks, and mega menus.

Menus use Odoo's `website.menu.save`; page creation uses `website.new_page`; page deletion uses `website.page.unlink` with `website_id` in context (preserving Odoo's Copy-On-Unlink behavior for multi-website generic pages) and guards the website homepage unless `allow_homepage=True`; publication uses the standard publish action; and SEO accepts only explicit Odoo SEO fields. Theme variables use `web_editor.assets.make_scss_customization`, while `get_custom_scss` reads the customized `/website/static/src/scss/user_custom_rules.scss` attachment (returning an empty string if it has not been customized yet) and `set_custom_scss` replaces its complete contents through `web_editor.assets.save_asset`, scoped to the selected website. Its optional `website_id` defaults to the first website. Treat the SCSS as trusted input: it can change the appearance of the website, and the tool does not sanitize or validate SCSS. Theme switching uses `button_choose_theme` and may install an addon. In global customization options, a single-choice website view/asset toggle may be set to `false` to disable that customization.

Website tools use HTTP/RPC calls only (no browser automation) via the configured Webclient session (`password` or `session_id`, or `api_key` for pure-RPC tools only) and require an internal Odoo user with website editor/designer rights. Snippet metadata and options are read from Odoo's combined QWeb view architectures through protected model APIs.

Playwright MCP can be used separately to confirm the visual result.

## Run locally

Create a virtual environment and install the dependencies:

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

With `config.yaml` at the default path, start the stdio server with:

```sh
.venv/bin/python -m mcp_odoo
```

For a different config file, set `MCP_ODOO_RC` to its full path before starting the process.

## Using with OpenCode (Docker)

1. Build the image:

   ```sh
   docker build -t mcp-odoo .
   ```

2. Register the server in `opencode.json` (project root) or `~/.config/opencode/opencode.json`. Replace `/home/<you>` with the absolute path to your home directory:

   ```json
   {
     "$schema": "https://opencode.ai/config.json",
     "mcp": {
       "odoo": {
         "type": "local",
         "enabled": true,
         "command": [
            "docker", "run", "-i", "--rm",
            "-v", "/home/<you>/.config/mcp-odoo:/config:ro",
            "-v", "/home/<you>/odoo-methods:/registries:ro",
            "-e", "MCP_ODOO_RC=/config/config.yaml",
           "mcp-odoo"
         ]
       }
     }
   }
   ```

   Use absolute host paths; `~` is not expanded in mounts. The config and registry directories are mounted read-only. The second volume is only needed when `config.yaml` lists custom files under `/registries`. Keep `-i`: MCP communicates over standard input and output.

3. Verify with `opencode mcp list`; the `odoo` server should show as connected.

## Using with Oh My Pi

Build the Docker image as described in [Using with OpenCode](#using-with-opencode-docker), then register the server in `.omp/agent/mcp.json` at the project root:

```json
{
  "$schema": "https://raw.githubusercontent.com/can1357/oh-my-pi/main/packages/coding-agent/src/config/mcp-schema.json",
  "mcpServers": {
    "odoo": {
      "command": "docker",
      "args": [
        "run", "-i", "--rm",
        "-v", "/home/<you>/.config/mcp-odoo:/config:ro",
        "-v", "/home/<you>/odoo-methods:/registries:ro",
        "-e", "MCP_ODOO_RC=/config/config.yaml",
        "mcp-odoo"
      ]
    }
  }
}
```

Replace `/home/<you>` with the absolute path to your home directory; `~` is not expanded in mounts. The config and registry directories are mounted read-only. The registry volume is only needed when `config.yaml` lists custom files under `/registries`. Keep `-i`: MCP communicates over standard input and output. Start or restart Oh My Pi, then verify with `/mcp list` and `/mcp test odoo`.

## Tools and resources

The server exposes a standard MCP surface.

- **tools/** — high-level actions:
  - `config_info` — show the config file path, connection details, and whitelist; never return the API key.
  - `list_models` — search models by technical name or label (`search`, case-insensitive substring). `limit` defaults to 50 and is capped at 200; `database` optionally selects the target database.
  - `get_model_fields` — inspect a model's fields and metadata, filtered by `search` on field name or label. `limit` defaults to 50 and is capped at 200; `database` optionally selects the target database.
  - `read_messages` — read chatter messages (newest first) of a record on a `mail.thread` model. `limit` defaults to 20 and is capped at 100; `offset` defaults to 0.
  - `post_message` — post a message, or an internal note with `internal_note`, on a `mail.thread` record and return the message ID. Treated as a mutation.
  - `schedule_activity` — schedule an activity on records for any model that implements `mail.activity.mixin`. Accepts the model, record IDs, and optional activity type, deadline, summary, note, and assigned user. Requires `schedule_activity` in the whitelist.
  - `archive_records` — archive records on a model with an active field, using Odoo's base `action_archive` behavior and any model-specific overrides. Requires `archive_records` in the whitelist.
  - `activate_language` — activate one or more Odoo languages (`res.lang`) and load/update translations through Odoo's `base.language.install` wizard (`base.view_base_language_install`), with optional `overwrite` (defaults to `True`). Requires `activate_language` in the whitelist.
  - `search_records` — search a model using an Odoo domain, optional fields, and pagination. `limit` defaults to 20 and is capped at 100; `offset` defaults to 0. Binary and image fields are omitted unless named in `fields`.
  - `read_record` — fetch a record by model and record ID, optionally selecting fields. Binary and image fields are omitted unless named in `fields`.
  - `create_record` — create a record from a field/value mapping and return its new record ID.
  - `update_record` — update a record by model and record ID using a field/value mapping.
  - `delete_record` — delete a record by model and record ID. Deletion is permanent in Odoo.
  - `exec` — invoke a method by model and method name, with optional record `ids` and named `params`. For example, `exec("sale.order", "action_confirm", ids=[42])` calls the method on that order. Odoo 20's JSON-2 API accepts named method parameters; supply them in `params` rather than as positional arguments. This tool is available only when `exec` is in the whitelist and may cause arbitrary business side effects.
  - **Website tools** — `edit_website`, `list_languages`, `add_language`, `remove_language`, `list_snippets`, `list_page_snippets`, `insert_snippet`, `edit_snippet`, `remove_snippet`, `edit_header`, `edit_footer`, `edit_mega_menu`, `list_customize_options`, `apply_customize_options`, `list_menus`, `add_menu`, `remove_menu`, `move_menu`, `edit_menu`, `list_pages`, `create_page`, `edit_page`, `delete_page`, `publish_page`, `unpublish_page`, `optimize_seo`, `list_theme_options`, `set_theme_options`, `get_custom_scss`, `set_custom_scss`, and `switch_theme`. Snippet discovery and mutations run over HTTP/RPC calls only via the configured Odoo session and protected Odoo model APIs (`password` or `session_id` required for live header/footer HTML inspection).
  - Registry methods — one typed tool per whitelisted `model.method` entry, named `odoo_<model>_<method>` with dots replaced by underscores. Their descriptions and input schemas come from the versioned core registry and any additional registry files listed in `registry`.

- **resources/** — read-only record views:
  - `odoo://models/{model}/records` — up to 20 records from a model in the configured default database; reading requires `search_records` in the whitelist.
  - `odoo://models/{model}/records/{record_id}` — one record by ID in the configured default database; reading requires `read_record` in the whitelist.
  - `odoo://models/{model}/records/{record_id}/messages` — latest 20 chatter messages in the configured default database; reading requires `read_messages` in the whitelist.
  - `odoo://databases/{database}/models/{model}/records` — up to 20 records from a model in the selected database.
  - `odoo://databases/{database}/models/{model}/records/{record_id}` — one record by ID in the selected database.
  - `odoo://databases/{database}/models/{model}/records/{record_id}/messages` — latest 20 chatter messages in the selected database.

Odoo access rights and record rules still apply to every operation; the server does not grant access beyond the configured user's permissions. To work with multiple databases, omit the default `database` and select the target on each tool call or database-qualified resource read.

## Domain-specific shortcuts

Domain-specific tools are semantic shortcuts over common Odoo workflows. Document them separately from generic CRUD so callers can use concepts such as "high priority" without needing to know which model field represents that concept in each supported version. Each shortcut uses the configured connection's version adapter and should follow the same whitelist and Odoo access-control rules as generic tools.
