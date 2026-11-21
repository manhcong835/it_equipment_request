from odoo import _, fields, models
from odoo.exceptions import AccessError


class EquipmentWizard(models.TransientModel):
    _name = "it.equipment.wizard"
    _description = "Equipment operation"
    _check_company_auto = True

    request_id = fields.Many2one("it.equipment.request", required=True, readonly=True)
    operation = fields.Selection([
        ("issue", "Hand over"), ("return", "Recover"), ("reject", "Reject"),
    ], required=True, readonly=True)
    company_id = fields.Many2one(related="request_id.company_id")
    product_id = fields.Many2one(related="request_id.product_id")
    lot_id = fields.Many2one(
        "stock.lot", string="Serial number", check_company=True,
        domain="[('product_id', '=', product_id), ('company_id', '=', company_id)]",
        groups="it_equipment_request.group_officer",
    )
    source_location_id = fields.Many2one(
        "stock.location", string="Issue from", check_company=True,
        domain="[('usage', '=', 'internal'), ('is_equipment_custody', '=', False), ('is_equipment_quarantine', '=', False), ('company_id', '=', company_id)]",
        groups="it_equipment_request.group_officer",
    )
    condition = fields.Selection([
        ("good", "Good"), ("damaged", "Damaged - inspection required"),
    ], default="good")
    note = fields.Text(string="Notes / reason", required=True)

    def action_confirm(self):
        self.ensure_one()
        self.check_access("read")
        if self.create_uid != self.env.user:
            raise AccessError(_("Use your own operation wizard."))
        request = self.request_id
        if self.operation == "reject":
            request._reject(self.note)
        elif self.operation == "issue":
            request._issue(self.lot_id, self.source_location_id, self.note)
        else:
            request._return_equipment(self.note, self.condition)
        return {"type": "ir.actions.act_window_close"}
