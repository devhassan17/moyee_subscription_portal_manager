/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";

patch(ListRenderer.prototype, {
    getRowClass(record) {
        let classNames = super.getRowClass(record);
        if (
            record &&
            record.resModel === "sale.order.line" &&
            record.data &&
            record.data.x_moyee_is_removed === true
        ) {
            classNames = classNames ? `${classNames} moyee_hide_line` : "moyee_hide_line";
        }
        return classNames;
    },
});
