"""Remove only this project's generated verification records, never operational data."""
from pathlib import Path
import json

if env.cr.dbname != "equipment_demo":
    raise RuntimeError("Cleanup is restricted to equipment_demo.")
root = Path("/mnt/extra-addons/it_equipment_request/tools")
access = json.loads((root / "demo-access.local.json").read_text())
Request = env["it.equipment.request"]
generated = Request.search([
    ("create_uid", "=", access["users"]["integration"]["id"]),
    "|", "|", ("external_ref", "=like", "API-VERIFY-%"),
    ("external_ref", "=like", "CONCURRENT-%"), ("external_ref", "=like", "POSTMAN-%"),
])
generated |= Request.search([
    ("create_uid", "=", access["users"]["employee"]["id"]),
    ("state", "=", "draft"), ("reason", "=like", "Browser %"),
])
for record in generated:
    if record.state not in ("draft", "submitted") or record.issue_picking_id or record.return_picking_id:
        raise RuntimeError("A verification request was used operationally; cleanup stopped.")
    if env["ir.model.data"].search_count([
        ("model", "=", record._name), ("res_id", "=", record.id),
    ]):
        raise RuntimeError("A verification record has an external ID; cleanup stopped.")
removed = len(generated)
for record in generated:
    # Administrative cleanup of synthetic, unfulfilled test requests in a disposable DB.
    # This private call is intentionally not exposed as an application or RPC operation.
    own_record = record.with_user(record.requester_id)
    own_record._set_workflow({"state": "draft"})
    own_record.unlink()
env.cr.commit()
print(json.dumps({"removed_verification_requests": removed, "remaining_requests": Request.search_count([])}))
