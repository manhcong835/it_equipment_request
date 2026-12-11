from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEquipmentRequest(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.Request = cls.env["it.equipment.request"]
        cls.manager = cls._user("manager", "group_approver")
        cls.requester = cls._user("requester", "group_requester")
        cls.other = cls._user("other", "group_requester")
        cls.officer = cls._user("officer", "group_officer")
        cls.integration = cls._user("integration", "group_integration")
        cls.stranger = cls._user("stranger", "group_approver")
        cls.department = cls.env["hr.department"].create({
            "name": "Equipment test department", "company_id": cls.company.id,
        })
        manager_employee = cls.env["hr.employee"].create({
            "name": "Test manager", "user_id": cls.manager.id,
            "company_id": cls.company.id, "department_id": cls.department.id,
        })
        for user in (cls.requester, cls.other):
            cls.env["hr.employee"].create({
                "name": user.name, "user_id": user.id, "parent_id": manager_employee.id,
                "company_id": cls.company.id, "department_id": cls.department.id,
            })
        cls.product = cls.env["product.product"].create({
            "name": "Test laptop", "type": "consu", "is_storable": True,
            "tracking": "serial", "is_it_equipment": True,
        })
        cls.lot = cls.env["stock.lot"].create({
            "name": "EQ-TEST-SERIAL", "product_id": cls.product.id,
            "company_id": cls.company.id,
        })
        cls.warehouse = cls.env["stock.warehouse"].search([
            ("company_id", "=", cls.company.id),
        ], limit=1)
        cls.source = cls.warehouse.lot_stock_id
        cls.env["stock.quant"]._update_available_quantity(cls.product, cls.source, 1, lot_id=cls.lot)

    @classmethod
    def _user(cls, suffix, group):
        return cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Equipment " + suffix, "login": "equipment_test_" + suffix,
            "company_id": cls.env.company.id,
            "company_ids": [Command.set(cls.env.company.ids)],
            "group_ids": [Command.set([
                cls.env.ref("base.group_user").id,
                cls.env.ref("it_equipment_request." + group).id,
            ])],
        })

    def _request(self, user=None, **extra):
        return self.Request.with_user(user or self.requester).create({
            "product_id": self.product.id, "reason": "Development work",
            "required_date": fields.Date.today(), **extra,
        })

    def _approved(self):
        record = self._request()
        record.action_submit()
        record.with_user(self.manager).action_approve()
        return record

    def _wizard(self, record, operation, user=None, **extra):
        return self.env["it.equipment.wizard"].with_user(user or self.officer).create({
            "request_id": record.id, "operation": operation,
            "note": "Checked device and accessories", **extra,
        })

    def _issue(self, record):
        self._wizard(record, "issue", lot_id=self.lot.id, source_location_id=self.source.id).action_confirm()

    def test_full_handover_receipt_and_return(self):
        record = self._approved()
        self._issue(record)
        officer_record = record.with_user(self.officer)
        self.assertEqual(officer_record.issue_picking_id.state, "done")
        self.assertEqual(record.state, "issued")
        self.assertEqual(record.serial_number, self.lot.name)
        record.action_acknowledge()
        self.assertEqual(record.state, "received")
        self._wizard(record, "return", condition="good").action_confirm()
        self.assertEqual(record.state, "returned")
        self.assertEqual(officer_record.return_picking_id.state, "done")
        self.assertEqual(
            officer_record.return_picking_id.move_ids.origin_returned_move_id,
            officer_record.issue_picking_id.move_ids,
        )
        available = self.env["stock.quant"]._get_available_quantity(self.product, self.source, lot_id=self.lot)
        self.assertEqual(available, 1)

    def test_requester_cannot_approve_even_if_button_called(self):
        record = self._request()
        record.action_submit()
        with self.assertRaises(AccessError):
            record.action_approve()
        self.requester.write({"group_ids": [Command.link(self.env.ref("it_equipment_request.group_approver").id)]})
        with self.assertRaises(AccessError):
            record.action_approve()

    def test_unassigned_manager_cannot_approve(self):
        record = self._request()
        record.action_submit()
        with self.assertRaises(AccessError):
            record.with_user(self.stranger).action_approve()

    def test_state_and_audit_cannot_be_written_or_created_directly(self):
        record = self._request()
        for vals in ({"state": "approved"}, {"approved_by": self.manager.id}, {"requester_id": self.other.id}):
            with self.assertRaises(AccessError):
                record.with_context(equipment_bypass=True).write(vals)
        with self.assertRaises(AccessError):
            self._request(state="approved")

    def test_requester_visibility_and_immutable_submission(self):
        record = self._request()
        self.assertNotIn(record.id, self.Request.with_user(self.other).search([]).ids)
        with self.assertRaises(AccessError):
            record.with_user(self.other).read(["reason"])
        record.action_submit()
        with self.assertRaises(AccessError):
            record.write({"reason": "Change after submission"})
        with self.assertRaises(UserError):
            record.unlink()

    def test_handover_requires_approval_and_officer(self):
        record = self._request()
        with self.assertRaises(UserError):
            self._issue(record)
        record.action_submit()
        record.with_user(self.manager).action_approve()
        with self.assertRaises(AccessError):
            record._issue(self.lot, self.source, "Unauthorized")

    def test_serial_and_double_click_cannot_create_duplicate_transfer(self):
        first = self._approved()
        second = self._approved()
        self._issue(first)
        count = self.env["stock.picking"].search_count([("origin", "=", first.name)])
        with self.assertRaises(UserError):
            self._issue(first)
        self.assertEqual(self.env["stock.picking"].search_count([("origin", "=", first.name)]), count)
        with self.assertRaises(UserError):
            self._issue(second)
        self.assertEqual(second.state, "approved")
        self.assertFalse(second.with_user(self.officer).issue_picking_id)

    def test_unavailable_and_wrong_serial_rejected(self):
        record = self._approved()
        empty_lot = self.env["stock.lot"].create({
            "name": "EMPTY-SERIAL", "product_id": self.product.id, "company_id": self.company.id,
        })
        with self.assertRaises(UserError):
            self._wizard(record, "issue", lot_id=empty_lot.id, source_location_id=self.source.id).action_confirm()
        self.assertEqual(record.state, "approved")

    def test_damaged_returns_are_quarantined(self):
        record = self._approved()
        self._issue(record)
        self._wizard(record, "return", condition="damaged", note="Cracked display").action_confirm()
        destination = record.with_user(self.officer).return_picking_id.location_dest_id
        self.assertTrue(destination.is_equipment_quarantine)
        next_request = self._approved()
        with self.assertRaises(ValidationError):
            self._wizard(next_request, "issue", lot_id=self.lot.id, source_location_id=destination.id).action_confirm()

    def test_rejection_requires_reason(self):
        record = self._request()
        record.action_submit()
        with self.assertRaises(ValidationError):
            record.with_user(self.manager)._reject(" ")
        self._wizard(record, "reject", user=self.manager, note="Existing device is sufficient").action_confirm()
        self.assertEqual(record.state, "rejected")
        self.assertTrue(record.rejection_reason)

    def test_receipt_and_recovery_require_correct_state_and_actor(self):
        record = self._approved()
        with self.assertRaises(AccessError):
            record.action_acknowledge()
        self._issue(record)
        with self.assertRaises(AccessError):
            record.with_user(self.officer).action_acknowledge()
        self._wizard(record, "return", condition="good").action_confirm()
        with self.assertRaises(UserError):
            self._wizard(record, "return", condition="good").action_confirm()

    def test_overdue_cron_is_idempotent(self):
        record = self._request(required_date=fields.Date.today() - timedelta(days=2))
        record.action_submit()
        self.Request._cron_remind_overdue()
        first_count = len(record.activity_ids)
        self.Request._cron_remind_overdue()
        self.assertEqual(len(record.activity_ids), first_count)
        self.assertTrue(record.overdue_notified)
        self.assertIn(record.id, self.Request.search([("is_overdue", "=", True)]).ids)
        self.assertNotIn(record.id, self.Request.search([("is_overdue", "=", False)]).ids)

    def test_external_api_idempotency_conflict_and_authorization(self):
        payload = {
            "external_ref": "ONBOARD-TEST-001", "requester_id": self.requester.id,
            "product_id": self.product.id, "reason": "Onboarding",
            "required_date": str(fields.Date.today()),
        }
        integration = self.Request.with_user(self.integration)
        first = integration.submit_external(**payload)
        second = integration.submit_external(**payload)
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["state"], "submitted")
        with self.assertRaises(ValidationError):
            integration.submit_external(**{**payload, "reason": "Changed payload"})
        with self.assertRaises(AccessError):
            self.Request.with_user(self.requester).submit_external(**payload)

    def test_company_boundary(self):
        other_company = self.env["res.company"].create({"name": "Equipment isolated company"})
        with self.assertRaises(AccessError):
            self._request(company_id=other_company.id)

    def test_report_contains_serial_and_requester(self):
        record = self._approved()
        self._issue(record)
        html, _ = self.env["ir.actions.report"].with_user(self.officer)._render_qweb_html(
            "it_equipment_request.report_equipment_document", record.ids,
        )
        self.assertIn(self.lot.name.encode(), html)
        self.assertIn(self.requester.name.encode(), html)
