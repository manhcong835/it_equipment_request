"""Execute with Odoo shell; intentionally restricted to the equipment_demo database."""
import json
import secrets
from datetime import timedelta
from pathlib import Path

from odoo import Command, fields

if env.cr.dbname != "equipment_demo":
    raise RuntimeError("This seed is only allowed on equipment_demo.")
if env["ir.module.module"].search_count([("name", "=", "techstore_base"), ("state", "=", "installed")]):
    raise RuntimeError("Use a dedicated equipment database without TechStore.")

module = "it_equipment_request"
tools = Path("/mnt/extra-addons/it_equipment_request/tools")
access_path = tools / "demo-access.local.json"
access = json.loads(access_path.read_text()) if access_path.exists() else {}
password = access.get("password") or secrets.token_urlsafe(12)
company = env.company
company.write({"name": "Equipment Desk Demo", "email": False, "phone": False, "logo": False})
env["ir.config_parameter"].set_param("web.base.url", "http://localhost:8069")
env["ir.config_parameter"].set_param("web.base.url.freeze", "True")
env["ir.config_parameter"].set_param("report.url", "http://127.0.0.1:8069")
# Only this disposable demo database is affected. No outbound delivery is configured.
env["ir.mail_server"].search([]).write({"active": False})
mail_cron = env.ref("mail.ir_cron_mail_scheduler_action", raise_if_not_found=False)
if mail_cron:
    mail_cron.active = False


def remember(name, record):
    env["ir.model.data"].create({
        "module": module, "name": name, "model": record._name,
        "res_id": record.id, "noupdate": True,
    })
    return record


def get_or_create(name, model, vals):
    return env.ref(module + "." + name, raise_if_not_found=False) or remember(
        name, env[model].with_context(no_reset_password=True, mail_create_nosubscribe=True).create(vals),
    )


users = {}
for key, name, role in [
    ("employee", "Minh Nguyen - Engineer", "group_requester"),
    ("colleague", "Lan Tran - Engineer", "group_requester"),
    ("manager", "Ha Le - Line Manager", "group_approver"),
    ("it", "An Pham - IT Officer", "group_officer"),
    ("integration", "Onboarding Integration", "group_integration"),
]:
    users[key] = get_or_create("demo_user_" + key, "res.users", {
        "name": name, "login": "equipment." + key, "password": password,
        "email": False, "notification_type": "inbox", "tz": "Asia/Ho_Chi_Minh",
        "company_id": company.id, "company_ids": [Command.set(company.ids)],
        "group_ids": [Command.set([env.ref("base.group_user").id, env.ref(module + "." + role).id])],
    })
department = get_or_create("demo_department", "hr.department", {
    "name": "Technology Operations", "company_id": company.id,
})
manager_employee = get_or_create("demo_hr_manager", "hr.employee", {
    "name": users["manager"].name, "user_id": users["manager"].id,
    "department_id": department.id, "company_id": company.id,
})
department.manager_id = manager_employee
for key in ("employee", "colleague", "it"):
    get_or_create("demo_hr_" + key, "hr.employee", {
        "name": users[key].name, "user_id": users[key].id,
        "department_id": department.id, "parent_id": manager_employee.id,
        "company_id": company.id,
    })

warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
source = warehouse.lot_stock_id
products, lots = {}, {}
for kind, label in [("laptop", "Developer Laptop 14"), ("phone", "Field Engineer Phone"), ("router", "Portable 4G Router")]:
    products[kind] = get_or_create("demo_product_" + kind, "product.product", {
        "name": label, "default_code": "EQ-" + kind.upper(),
        "type": "consu", "is_storable": True, "tracking": "serial", "is_it_equipment": True,
    })
    for index in range(1, 5):
        key = f"{kind}_{index}"
        existing = env.ref(module + ".demo_lot_" + key, raise_if_not_found=False)
        lots[key] = existing or get_or_create("demo_lot_" + key, "stock.lot", {
            "name": f"EQ-{kind.upper()}-{index:03}", "product_id": products[kind].id,
            "company_id": company.id,
        })
        if not existing:
            # Seed initial stock through ORM; subsequent handovers use real internal transfers.
            env["stock.quant"]._update_available_quantity(products[kind], source, 1, lot_id=lots[key])


def make_request(key, product="laptop", user="employee", target="draft", serial=None, overdue=False):
    existing = env.ref(module + ".demo_request_" + key, raise_if_not_found=False)
    if existing:
        return existing
    record = env["it.equipment.request"].with_user(users[user]).create({
        "product_id": products[product].id,
        "reason": {
            "laptop": "Develop and test internal enterprise applications.",
            "phone": "Support field visits and operational communication.",
            "router": "Provide connectivity during field equipment checks.",
        }[product],
        "required_date": fields.Date.today() + timedelta(days=-2 if overdue else 3),
        "priority": "1" if overdue else "0",
    })
    remember("demo_request_" + key, record)
    if target == "draft":
        return record
    record.action_submit()
    if target == "submitted":
        return record
    if target == "rejected":
        record.with_user(users["manager"])._reject("An existing device is available; please coordinate with IT.")
        return record
    if target == "cancelled":
        record.action_cancel()
        return record
    record.with_user(users["manager"]).action_approve()
    if target == "approved":
        return record
    record.with_user(users["it"])._issue(lots[serial], source, "Device and charger checked together at handover.")
    if target == "issued":
        return record
    record.action_acknowledge()
    if target == "returned":
        record.with_user(users["it"])._return_equipment("Device and charger returned in good condition.", "good")
    return record


requests = {
    "draft": make_request("draft"),
    "pending": make_request("pending", product="phone", target="submitted"),
    "overdue": make_request("overdue", product="router", target="submitted", overdue=True),
    "ready": make_request("ready", target="approved"),
    "issued": make_request("issued", product="phone", user="colleague", target="issued", serial="phone_1"),
    "in_use": make_request("in_use", target="received", serial="laptop_1"),
    "returned": make_request("returned", product="router", target="returned", serial="router_1"),
    "rejected": make_request("rejected", product="phone", target="rejected"),
    "cancelled": make_request("cancelled", product="router", target="cancelled"),
}
env["it.equipment.request"]._cron_remind_overdue()

if not access.get("api_key"):
    access["api_key"] = env["res.users.apikeys"].with_user(users["integration"]).sudo()._generate(
        scope="rpc", name="Equipment Desk local demo", expiration_date=fields.Datetime.now() + timedelta(days=30),
    )
    access["api_key_expires"] = str(fields.Datetime.now() + timedelta(days=30))
if not access.get("requester_api_key"):
    access["requester_api_key"] = env["res.users.apikeys"].with_user(users["employee"]).sudo()._generate(
        scope="rpc", name="Equipment Desk negative permission test", expiration_date=fields.Datetime.now() + timedelta(days=1),
    )
# Change the initial admin password only on the first seed of this new database.
if not access_path.exists():
    env.ref("base.user_admin").password = password
access.update({
    "database": env.cr.dbname, "password": password,
    "users": {key: {"login": user.login, "id": user.id} for key, user in users.items()},
    "product_ids": {key: product.id for key, product in products.items()},
    "requests": {key: {"id": record.id, "name": record.name} for key, record in requests.items()},
    "source_location_id": source.id,
    "lot_ids": {key: lot.id for key, lot in lots.items()},
    "action_ids": {
        env.ref(module + "." + key).with_context(lang="en_US").name: env.ref(module + "." + key).id
        for key in ("action_requests", "action_my_requests", "action_approvals", "action_operations", "action_reporting")
    },
    "url": "http://localhost:8069/web/login?db=equipment_demo",
})
env.cr.commit()
access_path.write_text(json.dumps(access, indent=2), encoding="utf-8")
environment = {
    "name": "Equipment Desk local (contains secrets - do not publish)",
    "values": [
        {"key": key, "value": value, "enabled": True, "type": "secret" if "key" in key.lower() else "default"}
        for key, value in {
            "baseUrl": "http://localhost:8069", "database": env.cr.dbname,
            "apiKey": access["api_key"], "requesterApiKey": access["requester_api_key"],
            "requesterId": users["employee"].id, "productId": products["laptop"].id,
            "requiredDate": str(fields.Date.today() + timedelta(days=7)),
        }.items()
    ],
    "_postman_variable_scope": "environment",
}
(tools / "postman-environment.local.json").write_text(json.dumps(environment, indent=2), encoding="utf-8")
print(json.dumps({"database": env.cr.dbname, "users": len(users), "requests": len(requests),
                  "products": len(products), "serials": len(lots), "access_file": str(access_path)}))
