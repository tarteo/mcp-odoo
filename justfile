# Clone or update Odoo reference sources in odoo/<version> and design-themes/<version>.
[group('odoo')]
[doc('Clone or update Odoo reference sources in odoo/<version> and design-themes/<version> (e.g. `just fetch-odoo 19.0`).')]
fetch-odoo +versions:
    bash scripts/fetch_odoo.sh {{versions}}
