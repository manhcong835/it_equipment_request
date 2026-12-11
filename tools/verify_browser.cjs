// Native Odoo UI smoke test using installed Chrome and Node 22 DevTools support.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const access = JSON.parse(fs.readFileSync(path.join(__dirname, 'demo-access.local.json'), 'utf8'));
assert.equal(access.database, 'equipment_demo');
const artifacts = path.join(__dirname, 'artifacts');
fs.mkdirSync(artifacts, { recursive: true });
const profile = path.join(__dirname, '.browser-profile-' + Date.now());
const base = 'http://localhost:8069';
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
let chrome, socket, nextId = 0;
const pending = new Map(), errors = [], results = [];
async function cdp(method, params = {}) {
    const id = ++nextId;
    return new Promise((resolve, reject) => {
        const timer = setTimeout(() => { pending.delete(id); reject(new Error('CDP timeout: ' + method)); }, 30000);
        pending.set(id, { resolve, reject, timer });
        socket.send(JSON.stringify({ id, method, params }));
    });
}
async function evaluate(expression) {
    const response = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true, userGesture: true });
    if (response.exceptionDetails) throw new Error(JSON.stringify(response.exceptionDetails));
    return response.result.value;
}
async function waitFor(expression, label) {
    for (let i = 0; i < 120; i++) {
        if (await evaluate(expression)) return;
        const dialog = await evaluate('document.querySelector(".o_error_dialog")?.textContent || ""');
        if (dialog) throw new Error(dialog.slice(0, 1000));
        await sleep(250);
    }
    throw new Error('UI timeout: ' + label + '\n' + (await evaluate('document.body.innerText')).slice(-1800));
}
async function navigate(url, selector) {
    await cdp('Page.navigate', { url });
    await waitFor('document.readyState === "complete" && !!document.querySelector(' + JSON.stringify(selector) + ')', selector);
    await sleep(500);
}
async function rpc(model, method, args, kwargs = {}) {
    const params = { model, method, args, kwargs };
    const result = await evaluate(`fetch('/web/dataset/call_kw/${model}/${method}', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({jsonrpc:'2.0',method:'call',id:1,params:${JSON.stringify(params)}})}).then(r=>r.json())`);
    assert(!result.error, JSON.stringify(result.error));
    return result.result;
}
async function authenticate(role) {
    await navigate(base + '/web/login?db=equipment_demo', 'body');
    const params = { db: access.database, login: access.users[role].login, password: access.password };
    const result = await evaluate(`fetch('/web/session/authenticate', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',method:'call',id:1,params:${JSON.stringify(params)}})}).then(r=>r.json()).then(r=>({uid:r.result?.uid,error:!!r.error}))`);
    assert.equal(result.uid, access.users[role].id, 'Login failed for ' + role);
}
async function screenshot(name, width = 1440, height = 1000) {
    await cdp('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 600 });
    await sleep(700);
    const response = await cdp('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    fs.writeFileSync(path.join(artifacts, name + '.png'), Buffer.from(response.data, 'base64'));
    results.push({ name, width, height, url: await evaluate('location.pathname'), passed: true });
}
async function click(selector) {
    assert(await evaluate(`(() => { const node=document.querySelector(${JSON.stringify(selector)}); if(!node) return false; node.click(); return true; })()`), selector);
}
async function fill(selector, value) {
    await evaluate(`(() => { const node=document.querySelector(${JSON.stringify(selector)}); node.focus(); node.value=${JSON.stringify(value)}; node.dispatchEvent(new Event('input',{bubbles:true})); node.dispatchEvent(new Event('change',{bubbles:true})); node.blur(); })()`);
}
async function eventuallyFind(domain, fields) {
    for (let i = 0; i < 40; i++) {
        const records = await rpc('it.equipment.request', 'search_read', [domain], { fields });
        if (records.length) return records;
        const dialog = await evaluate('document.querySelector(".o_error_dialog")?.textContent || ""');
        if (dialog) throw new Error(dialog.slice(0, 1200));
        await sleep(200);
    }
    throw new Error('Saved request was not found');
}
(async () => {
    chrome = spawn('C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', [
        '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
        '--remote-debugging-port=9235', '--user-data-dir=' + profile, 'about:blank',
    ], { windowsHide: true, stdio: 'ignore' });
    let target;
    for (let i = 0; i < 100; i++) {
        try { target = (await (await fetch('http://127.0.0.1:9235/json/list')).json()).find(t => t.type === 'page'); if (target) break; } catch {}
        await sleep(150);
    }
    assert(target, 'Chrome DevTools did not start');
    socket = new WebSocket(target.webSocketDebuggerUrl);
    socket.addEventListener('message', event => {
        const message = JSON.parse(event.data);
        if (message.id && pending.has(message.id)) {
            const entry = pending.get(message.id); pending.delete(message.id); clearTimeout(entry.timer);
            message.error ? entry.reject(new Error(message.error.message)) : entry.resolve(message.result);
        }
        if (message.method === 'Runtime.exceptionThrown') errors.push(message.params.exceptionDetails.text);
    });
    await new Promise(resolve => socket.addEventListener('open', resolve, { once: true }));
    await cdp('Page.enable'); await cdp('Runtime.enable');
    await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
    await authenticate('it');
    const action = name => { assert(access.action_ids[name], name); return access.action_ids[name]; };
    const overview = action('Equipment requests');
    await navigate(base + '/odoo/action-' + overview, '.o_equipment_kanban');
    await screenshot('01-overview-desktop');
    assert((await evaluate('document.querySelectorAll(".o_kanban_record").length')) >= 9);
    await navigate(base + '/odoo/action-' + overview + '/' + access.requests.in_use.id, '.o_equipment_request');
    await waitFor('document.body.innerText.includes("EQ-LAPTOP-001")', 'Serial shown on form');
    await screenshot('02-request-desktop');
    assert(await evaluate('!!document.querySelector("button[name=action_open_wizard]")'), 'IT workflow button missing');
    const pdf = await evaluate(`fetch('/report/pdf/it_equipment_request.report_equipment_document/${access.requests.in_use.id}').then(async r => {
        if(!r.ok) throw new Error('Report HTTP '+r.status);
        const bytes=new Uint8Array(await r.arrayBuffer());
        return btoa(Array.from(bytes,b=>String.fromCharCode(b)).join(''));
    })`);
    assert(Buffer.from(pdf, 'base64').subarray(0, 5).toString() === '%PDF-', 'Invalid PDF response');
    fs.writeFileSync(path.join(artifacts, 'handover-sample.pdf'), Buffer.from(pdf, 'base64'));
    await screenshot('03-request-mobile', 390, 844);
    const mobile = await evaluate('({width:innerWidth,scrollWidth:document.documentElement.scrollWidth})');
    assert(mobile.scrollWidth <= mobile.width + 1, 'Mobile viewport overflow: ' + JSON.stringify(mobile));
    await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
    await navigate(base + '/odoo/action-' + action('Equipment analysis'), '.o_graph_view');
    await screenshot('04-analysis-desktop');
    await authenticate('manager');
    await navigate(base + '/odoo/action-' + action('Waiting for my approval') + '/' + access.requests.pending.id, '.o_equipment_request');
    assert(await evaluate('!!document.querySelector("button[name=action_approve]")'), 'Assigned approver cannot see Approve');
    await screenshot('05-manager-approval');
    await authenticate('employee');
    await navigate(base + '/odoo/action-' + overview + '/' + access.requests.draft.id, '.o_equipment_request');
    assert(await evaluate('!document.querySelector("button[name=action_approve]")'), 'Requester sees approver button');
    const created = await rpc('it.equipment.request', 'create', [{
        product_id: access.product_ids.laptop,
        reason: 'Browser smoke test - draft will be deleted',
        required_date: new Date().toISOString().slice(0, 10),
    }]);
    await navigate(base + '/odoo/action-' + overview + '/' + created, '.o_equipment_request');
    // Edit through the actual form to exercise web_save, not only model-level calls.
    await fill('.o_field_widget[name="reason"] textarea', 'Browser verified editable draft');
    await waitFor('!!document.querySelector(".o_form_button_save")', 'Save button');
    await click('.o_form_button_save');
    const saved = await eventuallyFind([['id', '=', created], ['reason', '=', 'Browser verified editable draft']], ['reason', 'state']);
    assert.equal(saved[0].reason, 'Browser verified editable draft');
    assert.equal(saved[0].state, 'draft');
    await screenshot('06-employee-draft');
    await rpc('it.equipment.request', 'unlink', [[created]]);
    await navigate(base + '/odoo/action-' + overview, '.o_equipment_kanban');
    await navigate(base + '/odoo/action-' + overview + '/new', '.o_equipment_request');
    await waitFor('!!document.querySelector(".o_field_widget[name=reason] textarea")', 'New request form');
    await fill('.o_field_widget[name="product_id"] input', 'Developer Laptop');
    const productOption = '.o_field_widget[name="product_id"] .o-autocomplete--dropdown-item a[role="option"]:not(.o_loading)';
    await waitFor('!!document.querySelector(' + JSON.stringify(productOption) + ')', 'Equipment choices');
    await click(productOption);
    await waitFor('document.querySelector(\'.o_field_widget[name="product_id"] input\')?.value.includes("Laptop 14")', 'Equipment selected');
    const uiReason = 'Created in browser ' + Date.now();
    await fill('.o_field_widget[name="reason"] textarea', uiReason);
    await click('.o_form_button_save');
    const uiRecords = await eventuallyFind([['reason', '=', uiReason]], ['id', 'state']);
    assert.equal(uiRecords.length, 1, 'UI did not create exactly one request');
    assert.equal(uiRecords[0].state, 'draft');
    await rpc('it.equipment.request', 'unlink', [[uiRecords[0].id]]);
    results.push({ name: 'Create and edit through native form', passed: true });
    await navigate(base + '/odoo/action-' + overview, '.o_equipment_kanban');
    assert(!await evaluate('document.querySelector(".o_error_dialog")'), 'Odoo error dialog');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    fs.writeFileSync(path.join(artifacts, 'browser-report.json'), JSON.stringify({ results, mobile, errors }, null, 2));
    console.log(JSON.stringify({ passed: results.length, mobile, errors }, null, 2));
})().catch(async error => {
    if (socket?.readyState === WebSocket.OPEN) {
        try {
            const shot = await cdp('Page.captureScreenshot', { format: 'png' });
            fs.writeFileSync(path.join(artifacts, 'browser-failure.png'), Buffer.from(shot.data, 'base64'));
        } catch {}
    }
    console.error(error.message); process.exitCode = 1;
}).finally(async () => {
    if (socket?.readyState === WebSocket.OPEN) socket.close();
    if (chrome) { chrome.kill(); await sleep(600); }
    const resolved = path.resolve(profile);
    if (resolved.startsWith(path.resolve(__dirname) + path.sep) && path.basename(resolved).startsWith('.browser-profile-')) {
        fs.rmSync(resolved, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 });
    }
});
