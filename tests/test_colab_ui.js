const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('web/index.html', 'utf8');
const code = html.slice(
    html.indexOf('let colabUsageBusy=false'),
    html.indexOf('async function refresh(){')
);

class Elem {
    constructor(tag = 'div') {
        this.tag = tag;
        this.children = [];
        this.textContent = '';
        this.className = '';
        this.type = '';
        this.disabled = false;
        this.hidden = false;
        this.checked = true;
    }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; }
}

const ids = {};
for (const name of [
    'colabBalance', 'colabRate', 'colabAssignCount', 'colabUsageTime',
    'colabUsageHint', 'colabSessions', 'colabRefreshUsage',
    'colabPhase', 'colabAttempts', 'colabMessage', 'colabResult',
    'colabKeepAliveMsg', 'colabStopKeepAlive',
]) {
    ids[name] = new Elem();
}

const calls = [];
const ctx = vm.createContext({
    $: id => ids[id] || (ids[id] = new Elem()),
    document: { createElement: tag => new Elem(tag) },
    action: fn => fn(),
    toast: () => {},
    confirm: () => true,
    refresh: async () => {},
    api: async (path, body) => {
        calls.push([path, body]);
        if (path === 'colab-usage') {
            return {
                balance: 761.53,
                rate_hourly: 12.32,
                assignments_count: 1,
                updated_at: 1700000000,
                sessions: [{
                    session: 'gpu-monitor-a100-1',
                    endpoint: 'ep-a100',
                    hardware: 'A100',
                    shape: 'Standard',
                    variant: 'GPU',
                }],
            };
        }
        return { ok: true, usage: { balance: 760, rate_hourly: 0, assignments_count: 0, updated_at: 1700000010, sessions: [] } };
    },
});

vm.runInContext(code, ctx);

(async () => {
    await vm.runInContext('refreshColabUsage(false)', ctx);
    assert.equal(ids.colabBalance.textContent, '761.53 CU');
    assert.equal(ids.colabRate.textContent, '12.32/hr');
    assert.equal(ids.colabAssignCount.textContent, '1');
    assert.equal(ids.colabSessions.children.length, 1);

    const row = ids.colabSessions.children[0];
    const btns = row.children[1].children;
    assert.equal(btns[0].textContent, '开启保活');
    assert.equal(btns[1].textContent, '停止释放');

    await btns[0].onclick();
    assert.equal(calls[1][0], 'colab-keepalive/start');
    assert.equal(calls[1][1].session, 'gpu-monitor-a100-1');

    ctx.task = {
        phase: 'success',
        attempts: 3,
        message: 'ok',
        result: { gpu_model: 'A100', session: 'gpu-monitor-a100-1' },
        keepalive: { active: true, session: 'gpu-monitor-a100-1', message: '后台 while 1 保活运行中', last_ping_at: 1700000005 },
        usage: null,
    };
    vm.runInContext('renderColabStatus(task)', ctx);
    assert.equal(ids.colabStopKeepAlive.disabled, false);
    assert.match(ids.colabKeepAliveMsg.textContent, /后台 while 1 保活运行中/);
    assert.equal(ids.colabSessions.children[0].children[1].children[0].textContent, '保活中');

    await btns[1].onclick();
    assert.equal(calls[3][0], 'colab-stop-session');
    assert.equal(ids.colabSessions.children.length, 0);
    console.log('Colab usage, sessions, keep-alive UI rendering and actions: OK');
})().catch(err => {
    console.error(err);
    process.exitCode = 1;
});
