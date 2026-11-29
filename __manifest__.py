# File: moyee_subscription_portal_manager/__manifest__.py
{
    "name": "Moyee Subscription Portal Manager",
    "version": "18.0.2.0.118",
    "category": "Sales",
    "summary": "Soft-remove subscription sale order lines and allow secure portal self-service actions.",
    "description": """\
Portal + backend build:
- Soft remove subscription products (qty=0 + metadata)
- Hide removed lines in backend UI (server-side domains)
- Exclude removed lines from invoice creation
- Filter invoice PDF lines for safety
- Portal self-service: change address, push next date, add/remove products, pause/resume
""",
    "author": "Managemyweb.co",
    "maintainer": "ali@moyeecoffee.com",
    "license": "LGPL-3",
    "depends": [
        "sale_management",
        "sale_subscription",
        "account",
        "portal",
        "website",
    ],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "views/sale_order_views.xml",
        "views/portal_subscription_templates.xml",
        "views/portal_my_account_sub_templates.xml",
        "views/portal_my_account_templates.xml",
        "views/frontend_layout_templates.xml",
        "views/moyee_subscription_bulk_product_wizard_views.xml",
        "views/moyee_subscription_dashboard_views.xml",
        "views/res_config_settings_views.xml",
        "reports/report_invoice.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "moyee_subscription_portal_manager/static/src/js/hide_zero_qty_lines.js",
            "moyee_subscription_portal_manager/static/src/css/hide_zero_qty_lines.css",
        ],
        "web.assets_frontend": [
            "moyee_subscription_portal_manager/static/src/css/moyee_portal_subscription.css",
            "moyee_subscription_portal_manager/static/src/css/moyee_my_account.css",
            "moyee_subscription_portal_manager/static/src/js/moyee_portal_filter.js",
            "moyee_subscription_portal_manager/static/src/js/moyee_my_account.js",
            "moyee_subscription_portal_manager/static/src/js/moyee_invoice_portal_fix.js",
            "moyee_subscription_portal_manager/static/src/js/moyee_frontend_custom.js",
        ],
    },
    "installable": True,
    "application": True,
    "price": 99.99,
    "currency": "USD",
}
