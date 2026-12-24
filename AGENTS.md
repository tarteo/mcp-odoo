# Project Instructions

- Never assume, always ask questions to clarify requirements and context.

## Technology and dependencies

- Use Python 3.12 or newer.
- Declare project dependencies in `requirements.txt`. Do not create a `pyproject.toml`.
- Use the repository's `.venv/` for all Python commands and dependency installation; do not use the system Python environment.
- Add other third-party dependencies only when needed, and record them in `requirements.txt`.

## Project context

- This is a local MCP Odoo server.
- Keep Odoo credentials out of version control.
- Whenever the specification changes, update the README.md accordingly.
- Use the Odoo source in `odoo/18.0`, `odoo/17.0`, `odoo/16.0` for reference when implementing features or debugging issues.
- Use `just fetch-odoo <version>` to clone or update Odoo reference sources in `odoo/<version>` and `design-themes/<version>`.

## Website MCP Tools

- When making changes to the Website MCP Tools, never write code that is specific for a single snippet.
- Ensure that all changes are reusable and maintainable across different snippets and modules.
- Avoid hardcoding values that are specific to a single snippet or module; use configuration or context where possible.