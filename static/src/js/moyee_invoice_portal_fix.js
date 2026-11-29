/** @odoo-module **/

import publicWidget from "@web/legacy/js/public/public_widget";

function patchCountersWidget(WidgetClass) {
    if (WidgetClass && WidgetClass.include && !WidgetClass.prototype._moyee_patched) {
        WidgetClass.prototype._moyee_patched = true;
        WidgetClass.include({
            _updateCounters: function (counters) {
                const data = counters || {};

                // 1) Let Odoo's default logic run safely (removes spinners on default portal)
                try {
                    if (typeof this._super === "function") {
                        this._super(data);
                    }
                } catch (_e) {
                    // Default portal counter DOM nodes may not exist on custom Moyee /my/home
                }

                // 2) Update custom Moyee counter nodes
                if (counters) {
                    Object.entries(counters).forEach(([key, count]) => {
                        const safeKey = window.CSS && CSS.escape ? CSS.escape(key) : key;
                        const els = document.querySelectorAll(
                            `.o_portal_my_home_counter[data-count-key="${safeKey}"], [data-count-key="${safeKey}"]`
                        );
                        els.forEach((el) => {
                            if (el) {
                                el.textContent = count;
                            }
                        });
                    });
                }

                // 3) Clear any unresolved counter spinners
                document
                    .querySelectorAll('.o_portal_my_home_counter [class*="spinner"], .o_portal_my_home_counter .fa-spin')
                    .forEach((spinner) => {
                        const parent = spinner.closest(".o_portal_my_home_counter");
                        spinner.remove();
                        if (parent && !parent.textContent.trim()) {
                            parent.textContent = "0";
                        }
                    });
            },
        });
    }
}

if (publicWidget && publicWidget.registry) {
    if (publicWidget.registry.PortalHomeCounters) {
        patchCountersWidget(publicWidget.registry.PortalHomeCounters);
    }
    if (publicWidget.registry.portalHomeCounters) {
        patchCountersWidget(publicWidget.registry.portalHomeCounters);
    }
}

// Remove 'post' option from invoice_sending_method dropdown (exact value match only)
(function () {
    const removePostOption = () => {
        const select = document.querySelector('select[name="invoice_sending_method"]');
        if (select && select.options) {
            Array.from(select.options).forEach((opt) => {
                if (opt && opt.value === "post") {
                    opt.remove();
                }
            });
        }
    };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", removePostOption);
    } else {
        removePostOption();
    }
})();

// Guard against legacy inline website theme script expecting .arrow.right/.arrow.left
(function () {
    const ensureDummyArrows = () => {
        if (document.body && !document.querySelector(".arrow.right") && !document.querySelector(".arrow.left")) {
            const wrap = document.createElement("div");
            wrap.style.display = "none";
            wrap.setAttribute("aria-hidden", "true");
            wrap.className = "moyee-dummy-theme-nodes";
            wrap.innerHTML =
                '<div class="timeline moyee-dummy-node"></div>' +
                '<div class="arrow right moyee-dummy-node"></div>' +
                '<div class="arrow left moyee-dummy-node"></div>';
            document.body.appendChild(wrap);
        }
    };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", ensureDummyArrows);
    } else {
        ensureDummyArrows();
    }
})();
