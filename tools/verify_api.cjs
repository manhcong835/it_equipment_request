// Node 22+, no packages. Uses only the dedicated local demo database.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const access = JSON.parse(fs.readFileSync(path.join(__dirname, 'demo-access.local.json'), 'utf8'));
assert.equal(access.database, 'equipment_demo');
const endpoint = 'http://localhost:8069/json/2/it.equipment.request/submit_external';
const results = [];
const payload = {
    external_ref: 'API-VERIFY-' + randomUUID(),
    requester_id: access.users.employee.id,
    product_id: access.product_ids.laptop,
    reason: 'API verification: developer onboarding',
    required_date: new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10),
};
async function post(data, key = access.api_key) {
    const response = await fetch(endpoint, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json', 'X-Odoo-Database': access.database,
            ...(key ? { Authorization: 'Bearer ' + key } : {}),
        },
        body: JSON.stringify(data),
    });
    const body = await response.text();
    let parsed;
    try { parsed = JSON.parse(body); } catch { parsed = body.slice(0, 500); }
    return { status: response.status, body: parsed };
}
async function check(name, action) {
    await action(); results.push({ name, passed: true });
}
(async () => {
    let id;
    await check('Create request', async () => {
        const result = await post(payload);
        assert.equal(result.status, 200, JSON.stringify(result));
        assert.equal(result.body.created, true);
        assert.equal(result.body.state, 'submitted');
        id = result.body.id;
    });
    await check('Replay returns same ID', async () => {
        const result = await post(payload);
        assert.equal(result.status, 200, JSON.stringify(result));
        assert.equal(result.body.created, false); assert.equal(result.body.id, id);
    });
    await check('Different payload with same reference rejected', async () => {
        assert.equal((await post({ ...payload, reason: 'Different' })).status, 422);
    });
    await check('Malformed date rejected', async () => {
        assert.equal((await post({ ...payload, external_ref: payload.external_ref + '-bad', required_date: 'bad' })).status, 422);
    });
    await check('Missing API key rejected', async () => {
        assert.equal((await post(payload, '')).status, 401);
    });
    await check('Requester cannot use integration method', async () => {
        assert.equal((await post(payload, access.requester_api_key)).status, 403);
    });
    await check('Four concurrent identical calls create one request', async () => {
        const concurrent = { ...payload, external_ref: 'CONCURRENT-' + randomUUID() };
        const responses = await Promise.all(Array.from({ length: 4 }, () => post(concurrent)));
        assert(responses.every(r => r.status === 200), JSON.stringify(responses));
        assert.equal(new Set(responses.map(r => r.body.id)).size, 1);
        assert.equal(responses.filter(r => r.body.created).length, 1);
    });
    const artifacts = path.join(__dirname, 'artifacts');
    fs.mkdirSync(artifacts, { recursive: true });
    fs.writeFileSync(path.join(artifacts, 'api-report.json'), JSON.stringify({ results }, null, 2));
    console.log(JSON.stringify({ passed: results.length, results }, null, 2));
})().catch(error => { console.error(error.message); process.exitCode = 1; });
