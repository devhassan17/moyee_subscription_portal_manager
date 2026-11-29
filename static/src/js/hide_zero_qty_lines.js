/** @odoo-module **/

const HIDE_CLASS = "moyee_hide_line";

function hideRemovedRows(root = document) {
    // Only act inside forms that actually expose the Moyee Subscription Manager tab
    const form = root.querySelector('.o_form_view [name="moyee_subscription_manager"]');
    if (!form) {
        return;
    }
    const orderLinesField = root.querySelector('.o_form_view .o_field_widget[name="order_line"]');
    if (!orderLinesField || !orderLinesField.querySelector('td[name="x_moyee_is_removed"]')) {
        return;
    }
    const rows = orderLinesField.querySelectorAll("tr.o_data_row");
    for (const tr of rows) {
        let shouldHide = false;
        const removedTd = tr.querySelector('td[name="x_moyee_is_removed"]');
        if (removedTd) {
            const checkbox = removedTd.querySelector('input[type="checkbox"]');
            const isChecked = checkbox ? checkbox.checked : false;
            const valText = (removedTd.textContent || "").trim().toLowerCase();
            if (isChecked || valText === "true" || valText === "1" || valText === "yes") {
                shouldHide = true;
            }
        }
        tr.classList.toggle(HIDE_CLASS, shouldHide);
    }
}

function debounce(func, wait) {
    let timeout;
    return function (...args) {
        clearTimeout(timeout);
        timeout = setTimeout(() => func.apply(this, args), wait);
    };
}

function start() {
    hideRemovedRows(document);
    const debouncedHide = debounce(() => hideRemovedRows(document), 250);
    const target = document.querySelector(".o_action_manager") || document.body;
    if (target) {
        const obs = new MutationObserver(debouncedHide);
        obs.observe(target, { childList: true, subtree: true });
    }
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
} else {
    start();
}
