import hashlib

from psycopg2 import IntegrityError

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, UserError, ValidationError

PREFIX = "it_equipment_request."
EDITABLE = {"product_id", "reason", "required_date", "priority"}
CREATE_FIELDS = EDITABLE | {"requester_id", "company_id", "external_ref"}
ACTIVE_CUSTODY = ("issued", "received")


class EquipmentRequest(models.Model):
    _name = "it.equipment.request"
    _description = "Equipment Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(default="New", readonly=True, copy=False, index=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company,
        readonly=True, index=True,
    )
    requester_id = fields.Many2one(
        "res.users", required=True, default=lambda self: self.env.user,
        readonly=True, tracking=True, check_company=True,
    )
    department_id = fields.Many2one("hr.department", readonly=True, check_company=True)
    approver_id = fields.Many2one("res.users", readonly=True, check_company=True)
    product_id = fields.Many2one(
        "product.product", string="Equipment", required=True, tracking=True,
        check_company=True,
        domain="[('is_it_equipment', '=', True), ('tracking', '=', 'serial'), ('is_storable', '=', True)]",
    )
    reason = fields.Text(required=True, tracking=True)
    required_date = fields.Date(
        string="Needed by", required=True, default=fields.Date.context_today,
        tracking=True, index=True,
    )
    priority = fields.Selection(
        [("0", "Normal"), ("1", "Urgent")], required=True, default="0", tracking=True,
    )
    state = fields.Selection([
        ("draft", "Draft"), ("submitted", "Awaiting approval"),
        ("approved", "Ready for handover"), ("issued", "Awaiting receipt"),
        ("received", "In use"), ("returned", "Returned"),
        ("rejected", "Rejected"), ("cancelled", "Cancelled"),
    ], default="draft", required=True, readonly=True, copy=False, tracking=True, index=True)
    submitted_at = fields.Datetime(readonly=True, copy=False)
    approved_at = fields.Datetime(readonly=True, copy=False)
    approved_by = fields.Many2one("res.users", readonly=True, copy=False)
    issued_at = fields.Datetime(readonly=True, copy=False)
    issued_by = fields.Many2one("res.users", readonly=True, copy=False)
    received_at = fields.Datetime(readonly=True, copy=False)
    returned_at = fields.Datetime(readonly=True, copy=False)
    returned_by = fields.Many2one("res.users", readonly=True, copy=False)
    rejection_reason = fields.Text(readonly=True, copy=False)
    handover_note = fields.Text(readonly=True, copy=False)
    return_note = fields.Text(readonly=True, copy=False)
    return_condition = fields.Selection(
        [("good", "Good"), ("damaged", "Damaged - inspection required")],
        readonly=True, copy=False,
    )
    lot_id = fields.Many2one(
        "stock.lot", string="Serial number", readonly=True, copy=False,
        check_company=True, groups=PREFIX + "group_officer",
    )
    serial_number = fields.Char(readonly=True, copy=False)
    issue_picking_id = fields.Many2one(
        "stock.picking", readonly=True, copy=False, check_company=True,
        groups=PREFIX + "group_officer",
    )
    return_picking_id = fields.Many2one(
        "stock.picking", readonly=True, copy=False, check_company=True,
        groups=PREFIX + "group_officer",
    )
    external_ref = fields.Char(readonly=True, copy=False, index=True)
    overdue_notified = fields.Boolean(readonly=True, copy=False)
    is_overdue = fields.Boolean(compute="_compute_overdue", search="_search_overdue")
    approval_hours = fields.Float(
        string="Approval time (hours)", compute="_compute_approval_hours",
        store=True, aggregator="avg",
    )
    can_approve = fields.Boolean(compute="_compute_permissions")
    is_requester = fields.Boolean(compute="_compute_permissions")

    _external_ref_unique = models.Constraint(
        "UNIQUE(company_id, external_ref)",
        "This external request reference already exists.",
    )
    _one_active_custody = models.UniqueIndex(
        "(lot_id) WHERE state IN ('issued', 'received') AND lot_id IS NOT NULL"
    )

    @api.depends_context("uid")
    @api.depends("requester_id", "approver_id")
    def _compute_permissions(self):
        for record in self:
            record.is_requester = record.requester_id == self.env.user
            record.can_approve = (
                record.approver_id == self.env.user
                and record.requester_id != self.env.user
                and self.env.user.has_group(PREFIX + "group_approver")
            )

    @api.depends("required_date", "state")
    def _compute_overdue(self):
        today = fields.Date.context_today(self)
        for record in self:
            record.is_overdue = (
                record.state in ("submitted", "approved") and record.required_date < today
            )

    def _search_overdue(self, operator, value):
        if operator not in ("=", "!="):
            return NotImplemented
        domain = [
            ("state", "in", ("submitted", "approved")),
            ("required_date", "<", fields.Date.context_today(self)),
        ]
        return domain if bool(value) == (operator == "=") else ["!", "&"] + domain

    @api.depends("submitted_at", "approved_at")
    def _compute_approval_hours(self):
        for record in self:
            record.approval_hours = (
                (record.approved_at - record.submitted_at).total_seconds() / 3600
                if record.approved_at and record.submitted_at else 0
            )

    @api.constrains("product_id", "reason")
    def _check_request_data(self):
        for record in self:
            product = record.product_id
            if not (product.is_it_equipment and product.is_storable and product.tracking == "serial"):
                raise ValidationError(_("Choose stock-tracked IT equipment with unique serial numbers."))
            if not record.reason or not record.reason.strip():
                raise ValidationError(_("A business reason is required."))

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for original in vals_list:
            if set(original) - CREATE_FIELDS:
                raise AccessError(_("Workflow and audit fields cannot be set directly."))
            vals = dict(original)
            company = self.env["res.company"].browse(vals.get("company_id") or self.env.company.id)
            if company not in self.env.companies:
                raise AccessError(_("The company is outside your allowed companies."))
            requester = self.env["res.users"].browse(vals.get("requester_id") or self.env.uid)
            if requester != self.env.user and not self.env.user.has_group(PREFIX + "group_integration"):
                raise AccessError(_("Only the integration role may request on behalf of another user."))
            if vals.get("external_ref") and not self.env.user.has_group(PREFIX + "group_integration"):
                raise AccessError(_("External references are reserved for integrations."))
            requester_info = requester.sudo()
            if (not requester_info.active or requester_info.share
                    or company not in requester_info.company_ids
                    or not requester_info.has_group(PREFIX + "group_requester")):
                raise ValidationError(_("Choose an active Equipment Requester in this company."))
            # Read only the reporting line, without granting access to private HR records.
            employee = self.env["hr.employee"].sudo().search([
                ("user_id", "=", requester.id), ("company_id", "=", company.id),
            ], limit=1)
            approver = employee.parent_id.user_id
            if (not employee or not approver or not approver.active
                    or company not in approver.company_ids
                    or not approver.has_group(PREFIX + "group_approver")):
                raise ValidationError(_("Configure an employee and a line manager with Equipment Approver access first."))
            if approver == requester:
                raise ValidationError(_("The requester cannot be their own approver."))
            vals.update({
                "company_id": company.id,
                "requester_id": requester.id,
                "department_id": employee.department_id.id,
                "approver_id": approver.id,
                "name": self.env["ir.sequence"].with_company(company).next_by_code("it.equipment.request"),
            })
            prepared.append(vals)
        return super().create(prepared)

    def write(self, vals):
        if set(vals) - EDITABLE:
            raise AccessError(_("Use the workflow buttons to change status or audit information."))
        self.check_access("write")
        self._lock()
        for record in self:
            if record.state != "draft" or record.requester_id != self.env.user:
                raise AccessError(_("Only the requester can edit their draft."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_own_draft(self):
        for record in self:
            if record.state != "draft" or record.requester_id != self.env.user:
                raise UserError(_("Only your own draft requests may be deleted."))

    def _lock(self):
        # Access is checked before SQL; SQL only locks rows, never reads business data.
        self.check_access("read")
        if not self:
            return
        self.flush_recordset()
        self.env.cr.execute(
            "SELECT id FROM it_equipment_request WHERE id IN %s ORDER BY id FOR UPDATE",
            [tuple(self.ids)],
        )
        self.invalidate_recordset()

    def _set_workflow(self, vals):
        # Private methods cannot be called through RPC; context cannot bypass write().
        return super(EquipmentRequest, self).write(vals)

    def _require_officer(self):
        self.check_access("write")
        if not self.env.user.has_group(PREFIX + "group_officer"):
            raise AccessError(_("Equipment IT Officer access is required."))

    def _require_approver(self):
        self.check_access("write")
        if not self.env.user.has_group(PREFIX + "group_approver"):
            raise AccessError(_("Equipment Approver access is required."))
        for record in self:
            if record.requester_id == self.env.user or record.approver_id != self.env.user:
                raise AccessError(_("Only the assigned line manager may approve or reject this request."))

    def action_submit(self):
        self.check_access("write")
        self._lock()
        for record in self:
            if record.requester_id != self.env.user and not (
                self.env.user.has_group(PREFIX + "group_integration")
                and record.create_uid == self.env.user
            ):
                raise AccessError(_("Only the requester or originating integration may submit."))
            if record.state != "draft":
                raise UserError(_("Only drafts can be submitted."))
            record._set_workflow({"state": "submitted", "submitted_at": fields.Datetime.now()})
            record.activity_schedule(
                "mail.mail_activity_data_todo", user_id=record.approver_id.id,
                summary=_("Review equipment request"), date_deadline=record.required_date,
            )
        return True

    def _complete_activities(self):
        self.activity_ids.filtered(
            lambda activity: activity.activity_type_id == self.env.ref("mail.mail_activity_data_todo")
        ).action_feedback(feedback=_("Equipment workflow progressed."))

    def action_approve(self):
        self._require_approver()
        self._lock()
        for record in self:
            if record.state != "submitted":
                raise UserError(_("Only submitted requests can be approved."))
            record._set_workflow({
                "state": "approved", "approved_at": fields.Datetime.now(),
                "approved_by": self.env.uid, "overdue_notified": False,
            })
            record._complete_activities()
        return True

    def action_cancel(self):
        self.check_access("write")
        self._lock()
        for record in self:
            if record.requester_id != self.env.user or record.state not in ("draft", "submitted"):
                raise UserError(_("You may cancel only your draft or awaiting-approval request."))
            record._set_workflow({"state": "cancelled"})
            record._complete_activities()
        return True

    def action_acknowledge(self):
        self.check_access("write")
        self._lock()
        for record in self:
            if record.requester_id != self.env.user or record.state != "issued":
                raise AccessError(_("Only the requester can confirm receipt after handover."))
            record._set_workflow({"state": "received", "received_at": fields.Datetime.now()})
        return True

    def action_open_wizard(self):
        self.ensure_one()
        self.check_access("read")
        operation = self.env.context.get("equipment_operation")
        if operation == "reject":
            self._require_approver()
        elif operation in ("issue", "return"):
            self._require_officer()
        else:
            raise UserError(_("Unknown equipment operation."))
        return {
            "name": {"reject": _("Reject request"), "issue": _("Hand over equipment"), "return": _("Recover equipment")}[operation],
            "type": "ir.actions.act_window", "res_model": "it.equipment.wizard",
            "view_mode": "form", "target": "new",
            "context": {
                "default_request_id": self.id, "default_operation": operation,
                "allowed_company_ids": [self.company_id.id],
            },
        }

    def _reject(self, reason):
        self.ensure_one()
        self._require_approver()
        self._lock()
        if self.state != "submitted":
            raise UserError(_("Only submitted requests can be rejected."))
        if not reason or not reason.strip():
            raise ValidationError(_("Explain why the request was rejected."))
        self._set_workflow({"state": "rejected", "rejection_reason": reason.strip()})
        self._complete_activities()

    def _lock_serial(self, lot):
        lot.ensure_one()
        lot.check_access("read")
        lot.flush_recordset()
        self.env.cr.execute("SELECT id FROM stock_lot WHERE id = %s FOR UPDATE", [lot.id])
        lot.invalidate_recordset()

    def _custody_location(self, warehouse):
        self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", [190019, self.company_id.id])
        location = self.env["stock.location"].search([
            ("company_id", "=", self.company_id.id), ("is_equipment_custody", "=", True),
        ], limit=1)
        return location or self.env["stock.location"].create({
            "name": "Equipment in use", "usage": "internal",
            "location_id": warehouse.view_location_id.id,
            "company_id": self.company_id.id, "is_equipment_custody": True,
        })

    def _transfer(self, lot, source, destination, picking_type, original_move=False):
        quants = self.env["stock.quant"].search([
            ("product_id", "=", self.product_id.id), ("lot_id", "=", lot.id),
            ("location_id", "=", source.id), ("company_id", "=", self.company_id.id),
            ("owner_id", "=", False), ("package_id", "=", False),
        ])
        if sum(q.quantity - q.reserved_quantity for q in quants) < 1:
            raise UserError(_("The serial is unavailable or reserved at the selected source location."))
        move_vals = {
            "product_id": self.product_id.id, "product_uom_qty": 1,
            "product_uom": self.product_id.uom_id.id,
            "location_id": source.id, "location_dest_id": destination.id,
            "company_id": self.company_id.id,
            "move_line_ids": [fields.Command.create({
                "product_id": self.product_id.id, "product_uom_id": self.product_id.uom_id.id,
                "lot_id": lot.id, "quantity": 1, "picked": True,
                "location_id": source.id, "location_dest_id": destination.id,
                "company_id": self.company_id.id,
            })],
        }
        if original_move:
            move_vals["origin_returned_move_id"] = original_move.id
        picking = self.env["stock.picking"].create({
            "picking_type_id": picking_type.id, "company_id": self.company_id.id,
            "location_id": source.id, "location_dest_id": destination.id,
            "origin": self.name, "move_ids": [fields.Command.create(move_vals)],
        })
        picking.action_confirm()
        picking.button_validate()
        if picking.state != "done":
            raise UserError(_("The stock transfer needs attention; no handover has been recorded."))
        return picking

    def _issue(self, lot, source, note):
        self.ensure_one()
        self._require_officer()
        self._lock()
        if self.state != "approved":
            raise UserError(_("Only approved requests can be handed over."))
        if not lot or not source or not note or not note.strip():
            raise ValidationError(_("Choose a serial, source location and handover note."))
        lot.check_access("read")
        source.check_access("read")
        if lot.product_id != self.product_id or lot.company_id != self.company_id:
            raise ValidationError(_("Choose a serial of the requested product in the same company."))
        if (source.usage != "internal" or source.company_id != self.company_id
                or source.is_equipment_custody or source.is_equipment_quarantine):
            raise ValidationError(_("Choose an internal storage location in the request company."))
        self._lock_serial(lot)
        if self.sudo().search_count([("lot_id", "=", lot.id), ("state", "in", ACTIVE_CUSTODY)]):
            raise UserError(_("This serial is already assigned to an active handover."))
        warehouse = self.env["stock.warehouse"].search([
            ("company_id", "=", self.company_id.id),
            ("view_location_id", "parent_of", source.id),
        ], limit=1)
        if not warehouse or not warehouse.int_type_id:
            raise ValidationError(_("The source must belong to a warehouse with an internal operation type."))
        location = self._custody_location(warehouse)
        picking = self._transfer(lot, source, location, warehouse.int_type_id)
        self._set_workflow({
            "state": "issued", "lot_id": lot.id, "serial_number": lot.name,
            "issue_picking_id": picking.id, "issued_at": fields.Datetime.now(),
            "issued_by": self.env.uid, "handover_note": note.strip(),
        })
        self._complete_activities()

    def _return_equipment(self, note, condition):
        self.ensure_one()
        self._require_officer()
        self._lock()
        if self.state not in ACTIVE_CUSTODY:
            raise UserError(_("Only equipment currently handed over can be recovered."))
        if not note or not note.strip() or condition not in ("good", "damaged"):
            raise ValidationError(_("Provide the return condition and a return note."))
        self._lock_serial(self.lot_id)
        original = self.issue_picking_id
        if original.state != "done":
            raise UserError(_("The original handover transfer is not completed."))
        destination = original.location_id
        if condition == "damaged":
            self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", [190019, self.company_id.id])
            destination = self.env["stock.location"].search([
                ("company_id", "=", self.company_id.id), ("is_equipment_quarantine", "=", True),
            ], limit=1)
            if not destination:
                destination = self.env["stock.location"].create({
                    "name": "Equipment awaiting inspection", "usage": "internal",
                    "location_id": original.location_id.location_id.id,
                    "company_id": self.company_id.id, "is_equipment_quarantine": True,
                })
        picking = self._transfer(
            self.lot_id, original.location_dest_id, destination,
            original.picking_type_id, original.move_ids.ensure_one(),
        )
        self._set_workflow({
            "state": "returned", "return_picking_id": picking.id,
            "returned_at": fields.Datetime.now(), "returned_by": self.env.uid,
            "return_note": note.strip(), "return_condition": condition,
        })

    @api.model
    def _cron_remind_overdue(self):
        records = self.search([
            ("state", "in", ("submitted", "approved")), ("overdue_notified", "=", False),
            ("required_date", "<", fields.Date.context_today(self)),
        ], limit=100)
        for record in records:
            record._lock()
            if record.overdue_notified or record.state not in ("submitted", "approved"):
                continue
            responsible = record.approver_id
            if record.state == "approved":
                responsible = self.env["res.users"].search([
                    ("all_group_ids", "in", self.env.ref(PREFIX + "group_officer").ids),
                    ("company_ids", "in", record.company_id.ids),
                ], order="id", limit=1)
            if not responsible:
                continue
            record.activity_schedule(
                "mail.mail_activity_data_todo", user_id=responsible.id,
                summary=_("Overdue equipment request"),
                date_deadline=fields.Date.context_today(record),
            )
            record._set_workflow({"overdue_notified": True})
        return len(records)

    @api.model
    def submit_external(self, external_ref, requester_id, product_id, reason, required_date, priority="0"):
        """JSON-2 entry point: atomic create/submit, idempotent per company/reference."""
        if not self.env.user.has_group(PREFIX + "group_integration"):
            raise AccessError(_("Equipment Integration access is required."))
        if not isinstance(external_ref, str) or not external_ref.strip() or len(external_ref) > 128:
            raise ValidationError(_("external_ref must contain 1 to 128 characters."))
        if type(requester_id) is not int or type(product_id) is not int:
            raise ValidationError(_("requester_id and product_id must be integer IDs."))
        if not isinstance(reason, str) or not reason.strip() or priority not in ("0", "1"):
            raise ValidationError(_("Provide a reason and a valid priority."))
        try:
            needed = fields.Date.to_date(required_date)
        except (TypeError, ValueError):
            raise ValidationError(_("required_date must use YYYY-MM-DD.")) from None
        if not needed:
            raise ValidationError(_("required_date is required."))
        external_ref = external_ref.strip()
        lock_key = int.from_bytes(hashlib.sha256(
            f"{self.env.company.id}:{external_ref}".encode()
        ).digest()[:8], "big", signed=True)
        self.env.cr.execute("SELECT pg_advisory_xact_lock(%s)", [lock_key])
        existing = self.sudo().search([
            ("company_id", "=", self.env.company.id), ("external_ref", "=", external_ref),
        ], limit=1)
        if existing:
            if existing.create_uid != self.env.user:
                raise ValidationError(_("This external reference is owned by another integration."))
            existing = existing.sudo(False)
            existing.check_access("read")
            if (existing.requester_id.id, existing.product_id.id, existing.reason,
                existing.required_date, existing.priority) != (
                    requester_id, product_id, reason.strip(), needed, priority):
                raise ValidationError(_("The reference was already used with a different payload."))
            return {"id": existing.id, "name": existing.name, "state": existing.state, "created": False}
        try:
            with self.env.cr.savepoint():
                record = self.create({
                    "external_ref": external_ref, "requester_id": requester_id,
                    "product_id": product_id, "reason": reason.strip(),
                    "required_date": needed, "priority": priority,
                })
                record.action_submit()
        except IntegrityError as exc:
            if exc.diag.constraint_name == "it_equipment_request_external_ref_unique":
                # A waiting transaction can still have an older REPEATABLE READ snapshot.
                # Let Odoo retry the complete HTTP transaction with a fresh snapshot.
                raise ConcurrencyError("Concurrent external request; retry transaction") from exc
            raise
        return {"id": record.id, "name": record.name, "state": record.state, "created": True}
