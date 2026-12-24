# mcp-odoo

> **USE AT YOUR OWN RISK**

A local [Model Context Protocol](https://modelcontextprotocol.io/) server for working with Odoo records. Connect an Odoo database, inspect models and fields, and search, read, create, update, or delete records through your MCP client. Supports Odoo 18.0, 19.0, and 20.0.

## Configuration

The server reads the config file in `MCP_ODOO_RC`, or `~/.config/mcp-odoo/config.yaml` if unset.

**Connection**

- `url` *(required)* — base URL of the Odoo server.
- `database` *(optional)* — default Odoo database name. If omitted, pass `database` on each tool call or use a database-qualified resource URI. A per-request `database` overrides this default.
- `username` *(required unless `session_id` is set)* — Odoo user account.
- `api_key` *(optional)* — API key for Odoo 19/20 JSON-2 (`/json/2`) and Odoo 18 JSON-RPC (`/jsonrpc`).
- `password` *(optional)* — Odoo login password for Webclient (`/web`) sessions via [`odooly`](https://github.com/tinyerp/odooly). Auto-renews expired sessions and supports per-request `database` selection.
- `session_id` *(optional)* — authenticated Odoo Webclient `session_id` cookie value (useful when password login is disabled, e.g. OAuth/SSO/2FA). Bound to one database and must be updated manually when the browser session expires.
- At least one of `api_key`, `password`, or `session_id` must be provided.
- `version` *(required)* — Odoo version: `18.0`, `19.0`, or `20.0` (not inferred from `url`).

**Tool access**

- `whitelist` *(required)* — list of tools to expose (may be empty). Validated against built-in tools (`read_messages`, `post_message`, `schedule_activity`, `archive_records`, `activate_language`, `search_records`, `read_record`, `create_record`, `update_record`, `delete_record`, `exec`, plus version-specific tools) and loaded registry entries (such as `sale.order.action_confirm`). Unknown or duplicate names are rejected.
- `registry` *(optional)* — list of method registry YAML file paths. Defaults to the bundled `registry/<version>.yaml`; when supplied, the listed files are merged and replace that default (include the bundled file if you want its methods too). Relative paths resolve beside the config file first, then from the application root. Absolute paths are supported.
- `config_info`, `list_models`, and `get_model_fields` are always available and do not need to be listed.
- Resource reads require the matching `search_records`, `read_record`, or `read_messages` tool in `whitelist`.

**General**

- `log_level` *(optional, default `info`)* — `debug`, `info`, `warning`, or `error`.

**Security & permissions:** Treat `api_key`, `password`, and `session_id` as secrets. Keep `config.yaml` out of version control, client registration files, and logs (`config_info` omits credentials). Use a dedicated Odoo user with minimal access rights—the whitelist controls MCP tool exposure only, and Odoo access rights and record rules apply to every operation.

### Example `config.yaml`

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

## Odoo method registry

Bundled `registry/<version>.yaml` files contain curated core Odoo methods (`addons/` and `odoo/addons/`); they are not introspected from the connected database and do not include Enterprise or custom addons. Whitelisting a `model.method` entry exposes it as a typed MCP tool named `odoo_<model>_<method>`.

To add custom methods, create a registry YAML file and reference it in `registry`:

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

Registry schema rules:

- Duplicate method keys across registry files are rejected.
- Each definition requires a non-empty `description` and a `parameters` mapping.
- Supported parameter types are `string`, `integer`, `number`, `boolean`, `object` (arbitrary JSON), and `array` (requires `items`).
- Parameters are required by default; set `required: false` to omit unset optional parameters from the Odoo call.
- A parameter may set a zero-based `position` to be sent positionally by the legacy JSON-RPC/XML-RPC adapter (for example, `portal.share.create` sets `position: 0` on `vals_list`). Positioned parameters must be required and use unique, contiguous indices starting at `0` (sent after record IDs, if any). JSON-2 calls always send parameters by name.
- Calls to methods unavailable on the target database fail in Odoo.

## Run locally

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m mcp_odoo
```

## Odoo reference source

Agents use checked-out Odoo source as reference when implementing features and debugging issues. Clone or update one or more versions with [`just`](https://github.com/casey/just):

```sh
just fetch-odoo 19.0
just fetch-odoo 18.0 19.0
```

Sources are shallow clones of `odoo/odoo` in `odoo/<version>` and `odoo/design-themes` in `design-themes/<version>` (both ignored by git). Existing checkouts are updated to the latest commit of the requested branch; dirty working trees are rejected.

## Using with Docker

Build the image once:

```sh
docker build -t mcp-odoo .
```

In the client configs below, replace `/home/<you>` with your absolute home directory (`~` is not expanded in mounts). Mount config and registry directories read-only (`:ro`), omit the `/registries` volume unless `config.yaml` lists custom files there, and keep `-i` so MCP can communicate over stdio.

### OpenCode

Register the server in `opencode.json` (project root) or `~/.config/opencode/opencode.json`:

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

Verify with `opencode mcp list`; `odoo` should show as connected.

### Oh My Pi

Register the server in `.omp/agent/mcp.json` at the project root:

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

Start or restart Oh My Pi, then verify with `/mcp list` and `/mcp test odoo`.

## Tools and resources

Generic CRUD tools operate directly on the model and field names accepted by the configured Odoo version.

- **Tools:**
  - `config_info` — show the config file path, connection details, and whitelist (omits secrets).
  - `list_models` — search models by technical name or label (`search`, case-insensitive substring). `limit` defaults to 50 (max 200); optional `database`.
  - `get_model_fields` — inspect a model's fields and metadata filtered by `search`. `limit` defaults to 50 (max 200); optional `database`.
  - `read_messages` — read chatter messages (newest first) on a `mail.thread` record. `limit` defaults to 20 (max 100); `offset` defaults to 0.
  - `post_message` — post a message or internal note (`internal_note`) on a `mail.thread` record and return the message ID.
  - `schedule_activity` — schedule an activity on `mail.activity.mixin` records with optional type, deadline, summary, note, and assigned user.
  - `archive_records` — archive records on a model with an `active` field via `action_archive`.
  - `activate_language` — activate one or more `res.lang` languages and load/update translations (optional `overwrite`, defaults to `True`).
  - `search_records` — search a model with an Odoo domain, optional `fields`, and pagination (`limit` default 20, max 100; `offset` default 0). Binary/image fields are omitted unless named in `fields`.
  - `read_record` — fetch a record by model and ID, optionally selecting `fields` (binary/image fields omitted unless requested).
  - `create_record` — create a record from a field/value mapping and return its ID.
  - `update_record` — update a record by model and ID.
  - `delete_record` — permanently delete a record by model and ID.
  - `exec` — invoke a method by model and method name with optional `ids` and named `params` (e.g. `exec("sale.order", "action_confirm", ids=[42])`). Odoo 20's JSON-2 API requires named `params`. Methods starting with `_` are rejected. Enable `exec` only for trusted clients with a narrowly scoped Odoo user, as it can perform arbitrary actions with irreversible or external side effects.
  - **Website tools** (`version: "18.0"` only) — see [Website designer](#website-designer).
  - **Registry methods** — one `odoo_<model>_<method>` tool per whitelisted registry entry.

- **Resources** *(read-only)*:
  - `odoo://models/{model}/records` — up to 20 records from the default database (`search_records`).
  - `odoo://models/{model}/records/{record_id}` — single record from the default database (`read_record`).
  - `odoo://models/{model}/records/{record_id}/messages` — latest 20 chatter messages from the default database (`read_messages`).
  - `odoo://databases/{database}/models/{model}/records` — up to 20 records from `database` (`search_records`).
  - `odoo://databases/{database}/models/{model}/records/{record_id}` — single record from `database` (`read_record`).
  - `odoo://databases/{database}/models/{model}/records/{record_id}/messages` — latest 20 chatter messages from `database` (`read_messages`).

## Website designer

Website tools are available only when `version` is `"18.0"` and require an internal Odoo user with website editor/designer rights. All discovery and edits run over HTTP/RPC via `odooly` (no headless browser).

- **Site & languages:** `edit_website`, `list_languages`, `add_language`, `remove_language`
- **Pages & SEO:** `list_pages`, `create_page`, `edit_page`, `delete_page`, `publish_page`, `unpublish_page`, `optimize_seo`
- **Menus:** `list_menus`, `add_menu`, `edit_menu`, `move_menu`, `remove_menu`
- **Snippets & layout:** `list_snippets`, `list_page_snippets`, `insert_snippet`, `edit_snippet`, `remove_snippet`, `edit_header`, `edit_footer`, `edit_mega_menu`
- **Customization & themes:** `list_customize_options`, `apply_customize_options`, `list_theme_options`, `set_theme_options`, `get_custom_scss`, `set_custom_scss`, `switch_theme`

Capabilities:

- **Semantic snippet editing:** `list_page_snippets` inspects page blocks (`region="page"`) as well as `header`, `footer`, and `mega_menu` regions, reporting semantic IDs (`text_N`, `link_N`, `image_N`, `background_image_N`, `icon_N`, `item_N`, `col_N`), spacing, and device visibility without exposing raw XML or XPath. `insert_snippet`, `edit_snippet`, `edit_footer`, and `edit_mega_menu` accept sanitized inline HTML in `texts`, typography/alignment/text & link classes (`text_classes`, `link_classes`), standalone FontAwesome/Odoo `icons`, image and background URLs, `pt*`/`pb*` spacing, device visibility (`all`, `desktop`, `mobile`), and `remove_items`.
- **Structural & live customization:** `edit_header`, `edit_footer`, and `edit_mega_menu` edit structural slots and templates directly; `list_customize_options` and `apply_customize_options` read and apply live Odoo UI options (including `o_header`, `o_footer`, and `o_mega_menu_<id>`).
- **Site, pages & themes:** `edit_website` updates name, domain, logo, favicon, and default language (`add_language` requires the language to be activated via `activate_language` first). `delete_page` guards the homepage unless `allow_homepage=True`. `set_custom_scss` replaces `user_custom_rules.scss` with trusted SCSS input; `switch_theme` may install an addon.

Typical workflow:

1. Optionally configure site settings or languages (`edit_website`, `activate_language` + `add_language`).
2. Find target pages (`list_pages`) and snippet keys (`list_snippets`).
3. Insert blocks (`insert_snippet`) and inspect semantic IDs (`list_page_snippets`).
4. Inspect and apply UI options (`list_customize_options`, `apply_customize_options`) or update block content (`edit_snippet`).
5. Customize structural regions (`edit_header`, `edit_footer`, `edit_mega_menu`).
