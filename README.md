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
- **Website designer tools** — manage pages, menus, themes, snippets, content, and snippet customization. Browser-backed tools drive Odoo's real website editor instead of accepting raw view XML/HTML.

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
- `username` *(required)* — Odoo user account.
- `api_key` *(required)* — API key for that Odoo user. Treat it as a secret.
- `password` *(optional; required for browser-backed website editor tools)* — interactive password for the same Odoo user. Odoo API keys cannot create a browser login session. Treat it as a secret and never use it through generic record tools.
- `version` *(required)* — Odoo version: `18.0`, `19.0`, or `20.0`.

**Tool access**

- `whitelist` *(required)* — list of tools to expose. It may be empty. Available cross-version built-in names are `read_messages`, `post_message`, `schedule_activity`, `archive_records`, `search_records`, `read_record`, `create_record`, `update_record`, `delete_record`, and `exec`. It may also contain a registered Odoo method key such as `sale.order.action_confirm`.
- `registry` *(optional)* — list of method registry YAML file paths. If omitted, the bundled `registry/<version>.yaml` is used. If supplied, the listed files are merged and replace that default; include the bundled file if you want its methods too. Relative paths are resolved beside the config file first, then from the application root. Absolute paths are supported for mounted registry files.
- `config_info`, `list_models`, and `get_model_fields` are always available and do not need to be listed.
- Resource reads are allowed only when their corresponding `read_messages`, `search_records`, or `read_record` tool is whitelisted.

**General**

- `log_level` *(optional, default `info`)* — `debug`, `info`, `warning`, or `error`.

Use a dedicated Odoo user with only the access rights the MCP server needs. Keep `config.yaml` private and out of version control; never put API keys or `password` in client registration files or logs. `config_info` deliberately omits both credentials.

## Example `config.yaml`

```yaml
# ~/.config/mcp-odoo/config.yaml
url: https://company-a.odoo.example.com
database: company_a_db
username: mcp-company-a@example.com
api_key: "replace-with-company-a-api-key"
# Needed only when enabling browser-backed website editor tools.
password: "replace-with-interactive-login-password"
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

The configured version selects a compatibility adapter. The generic CRUD contract stays consistent across supported versions; adapters isolate differences in RPC behavior, capabilities, and model metadata. Generic CRUD uses the actual model and field names accepted by that Odoo version. It does not guess that arbitrary fields in user-provided domains or value mappings should be renamed.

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

Enable only the website tools needed for the MCP client. Website screenshot, snippet, and customization tools are available only for a connection with `version: "18.0"`.

- `screenshot_page`
- `list_snippets`, `list_page_snippets`, `insert_snippet`, `edit_snippet`, and `remove_snippet`
- `list_customize_options` and `apply_customize_options` (plus inline Markdown/formatting in `insert_snippet` and `edit_snippet`)
- `list_menus`, `add_menu`, `edit_menu`, `move_menu`, and `remove_menu`
- `edit_website`
- `list_pages`, `create_page`, `edit_page`, `publish_page`, `unpublish_page`, and `optimize_seo`
- `list_theme_options`, `set_theme_options`, and `switch_theme`

Snippet tools use a headless Playwright browser and the same Odoo controls as a designer: block drag/drop, legal editor insertion zones, typing, inline toolbar commands, media and link controls, option inputs/selects, duplicate/remove controls, and the editor Save button. They never accept raw `arch`, `arch_db`, HTML, XML, XPath, or CSS selectors. `list_page_snippets` provides semantic text/link/image field IDs and reports current inline formatting ranges. In addition to normal page blocks, it returns the synthetic `o_header` region and one `o_mega_menu_<id>` region per editable mega menu, with `region`, menu ID, and menu label metadata. Use those keys with `list_customize_options`, `apply_customize_options`, and `edit_snippet`. Header selection exposes Odoo's live header template and component controls; mega-menu selection exposes the menu's layout controls and editable contents. Normal snippets use their technical key and zero-based occurrence. Header and mega-menu regions are not removable blocks; use the menu tools to remove or convert a menu.

`insert_snippet` and `edit_snippet` accept separate `content` and `content_markdown` mappings. `content` remains literal text. Restricted `content_markdown` supports partial `**bold**`, `*italic*`, `~~strikethrough~~`, and `[label](URL)` without rendering or storing user-supplied HTML. For example, `{"content_markdown":{"text_0":"Welcome to **my company**"}}` selects only `my company` and invokes Odoo's Bold control. Escaped Markdown punctuation remains literal. A field cannot be present in both mappings.

The `formatting` mapping exposes Odoo's Inline Text toolbar semantically. A value applies to the whole text field and may contain `bold`, `italic`, `underline`, `strikethrough`, `color`, `background_color`, `alignment`, `text_style`, `font_size`, `list_style`, `link`, `remove_format`, `animate`, `highlight`, or `icon`. Add `ranges` to apply partial formatting by numeric `start`/`end` offsets (relative to the field's formatting `source_text`) or by `text` plus zero-based `occurrence`.

`screenshot_page` provides visual verification without exposing a generic browser surface. It captures a page in authenticated public-preview mode, with `desktop`, `tablet`, or `mobile` viewport presets, optional custom dimensions, and `full_page` support. A semantic snippet key plus occurrence can capture just one inserted block. To capture an expanded Odoo mega menu, pass its `mega_menu_id` from `list_menus`; the viewport is captured with the menu open, including the header and page beneath it. Mega-menu captures require a desktop or tablet viewport where Odoo renders the menu panel and cannot be combined with `snippet` or `full_page`. The tool returns inline PNG image content and JSON metadata. It waits for Odoo assets, fonts, and images, and enforces limits on screenshot dimensions and encoded size. Treat screenshots as sensitive because they can include unpublished content.

`edit_website` updates the website name, domain, logo, and favicon with one direct `website.write` call. Image values may be HTTP(S) URLs, `data:image/...;base64,...` values, raw base64, or an empty string to clear the image. Downloads and decoded images are size-limited; Odoo remains responsible for domain normalization and favicon conversion. Only image-presence metadata is returned, not binary data.

For a typical edit:

1. Optionally use `edit_website` to set the website name, domain, logo, and favicon.
2. `list_pages` to obtain `page_id` and `page_url`.
3. `list_snippets` to select a snippet key; grouped snippets such as `s_instagram_page` and `s_company_team_detail` include their group.
4. `list_customize_options` for the snippet's live Odoo UI options.
5. `insert_snippet`; use `before`, `after`, or `inside` with `target_snippet` for semantic placement. `o_header` and `o_mega_menu_<id>` can be used as anchors when Odoo exposes a legal `data-drop-near` / `data-drop-in` zone there; otherwise insertion is rejected.
6. `list_page_snippets` to discover page blocks plus the `o_header` and `o_mega_menu_<id>` regions, including text, link, image, and repeatable-item IDs.
7. `list_customize_options` with `o_header` or a mega-menu region key to inspect its live Odoo controls; `apply_customize_options` or `edit_snippet` can then switch the header template, toggle header elements, adjust mega-menu layout, or edit its fields. `edit_snippet` supports literal text, Markdown, semantic formatting, links, images, and repeatable-item controls.
8. `screenshot_page` with a responsive viewport, semantic snippet target, or `mega_menu_id` to inspect the rendered result.

Menus use Odoo's `website.menu.save`; page creation uses `website.new_page`; publication uses the standard publish action; and SEO accepts only explicit Odoo SEO fields. Theme variables use `web_editor.assets.make_scss_customization`, while theme switching uses `button_choose_theme` and may install an addon.

The browser tools require `password` and an internal Odoo user with website editor/designer rights. They create a fresh isolated browser context for each operation. To select a particular Chromium binary, set `MCP_ODOO_BROWSER_EXECUTABLE` to its absolute path; otherwise the installed Playwright Chromium or a system `chromium`/`google-chrome` is used. Odoo 2FA-dependent interactive login is not automated; use a suitable dedicated editor account with the required restrictions in place.

## Run locally

Create a virtual environment and install the dependencies:

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
```

If Chromium's system dependencies are missing, use `.venv/bin/playwright install --with-deps chromium`. The Docker image installs Chromium and its dependencies during its build.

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
  - `config_info` — show the config file path, connection details, and whitelist; never return the API key or `password`.
  - `list_models` — search models by technical name or label (`search`, case-insensitive substring). `limit` defaults to 50 and is capped at 200; `database` optionally selects the target database.
  - `get_model_fields` — inspect a model's fields and metadata, filtered by `search` on field name or label. `limit` defaults to 50 and is capped at 200; `database` optionally selects the target database.
  - `read_messages` — read chatter messages (newest first) of a record on a `mail.thread` model. `limit` defaults to 20 and is capped at 100; `offset` defaults to 0.
  - `post_message` — post a message, or an internal note with `internal_note`, on a `mail.thread` record and return the message ID. Treated as a mutation.
  - `schedule_activity` — schedule an activity on records for any model that implements `mail.activity.mixin`. Accepts the model, record IDs, and optional activity type, deadline, summary, note, and assigned user. Requires `schedule_activity` in the whitelist.
  - `archive_records` — archive records on a model with an active field, using Odoo's base `action_archive` behavior and any model-specific overrides. Requires `archive_records` in the whitelist.
  - `search_records` — search a model using an Odoo domain, optional fields, and pagination. `limit` defaults to 20 and is capped at 100; `offset` defaults to 0. Binary and image fields are omitted unless named in `fields`.
  - `read_record` — fetch a record by model and record ID, optionally selecting fields. Binary and image fields are omitted unless named in `fields`.
  - `create_record` — create a record from a field/value mapping and return its new record ID.
  - `update_record` — update a record by model and record ID using a field/value mapping.
  - `delete_record` — delete a record by model and record ID. Deletion is permanent in Odoo.
  - `exec` — invoke a method by model and method name, with optional record `ids` and named `params`. For example, `exec("sale.order", "action_confirm", ids=[42])` calls the method on that order. Odoo 20's JSON-2 API accepts named method parameters; supply them in `params` rather than as positional arguments. This tool is available only when `exec` is in the whitelist and may cause arbitrary business side effects.
  - **Website tools** — `edit_website`, `screenshot_page`, `list_snippets`, `list_page_snippets`, `insert_snippet`, `edit_snippet`, `remove_snippet`, `list_customize_options`, `apply_customize_options`, `list_menus`, `add_menu`, `remove_menu`, `move_menu`, `edit_menu`, `list_pages`, `create_page`, `edit_page`, `publish_page`, `unpublish_page`, `optimize_seo`, `list_theme_options`, `set_theme_options`, and `switch_theme`. Browser-backed screenshot/snippet/customization tools require `password`; model-backed menu/page/theme/settings mutation tools still use the configured RPC account.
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
