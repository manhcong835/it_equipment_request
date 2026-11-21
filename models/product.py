from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    is_it_equipment = fields.Boolean(
        string="Available for equipment requests",
        help="Use a stock-tracked product with unique serial numbers.",
    )


class StockLocation(models.Model):
    _inherit = "stock.location"

    is_equipment_custody = fields.Boolean(
        string="Equipment in use", copy=False,
        help="Internal custody location. Equipment remains company property.",
    )
    _equipment_custody_company = models.UniqueIndex(
        "(company_id) WHERE is_equipment_custody IS TRUE"
    )
    is_equipment_quarantine = fields.Boolean(string="Equipment awaiting inspection", copy=False)
    _equipment_quarantine_company = models.UniqueIndex(
        "(company_id) WHERE is_equipment_quarantine IS TRUE"
    )
