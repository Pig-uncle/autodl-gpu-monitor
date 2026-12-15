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
        this.classList = {
            classes: new Set(),
            toggle(name, flag) {
                if (flag) this.classes.add(name); else this.classes.delete(name);
            },
        };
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
    'colabAuthBadge', 'colabAuthStatusText', 'colabAuthLogout',
    'colabDriveOverlay', 'colabDriveDialog', 'colabDriveSessionText',
    'colabDriveStatusMsg', 'colabDriveAuthBox', 'colabDriveAuthLink',
    'colabDriveContinue', 'colabDriveCancel',
]) {
    ids[name] = new Elem();
}
ids.colabDriveDialog.show = function () { this.open = true; };
ids.colabDriveDialog.close = function () { this.open = false; };

const calls = [];
const openedUrls = [];
const ctx = vm.createContext({
    $: id => ids[id] || (ids[id] = new Elem()),
    window: { open: url => openedUrls.push(url) },
    document: { createElement: tag => new Elem(tag) },
    action: fn => fn(),
    toast: () => {},
    confirm: () => true,
    refresh: async () => {},
    api: async (path, body) => {
        calls.push([path, body]);
        if (path.startsWith('colab-auth')) {
            return { logged_in: true, email: 'user@example.com', message: '已登录 Google Colab（user@example.com）' };
        }
        if (path === 'colab-session-url') {
            return { session: body.session, url: 'https://colab.research.google.com/notebooks/empty.ipynb' };
        }
        if (path === 'colab-drivemount/start') {
            return { ok: true, drivemount: { active: true, phase: 'mounting', session: body.session, path: body.path, message: '正在挂载…' } };
        }
        if (path === 'colab-usage') {
            return {
                balance: 761.53,
                rate_hourly: 12.32,
                assignments_count: 2,
                updated_at: 1700000000,
                sessions: [{
                    session: 'gpu-monitor-a100-1',
                    endpoint: 'ep-a100',
                    hardware: 'A100',
                    shape: 'Standard',
                    variant: 'GPU',
                }, {
                    session: 'gpu-monitor-l4-2',
                    endpoint: 'ep-l4',
                    hardware: 'L4',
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
    await vm.runInContext('refreshColabAuth(false)', ctx);
    assert.equal(ids.colabAuthBadge.textContent, 'Colab: user@example.com');
    assert.equal(ids.colabAuthLogout.hidden, false);

    await vm.runInContext('refreshColabUsage(false)', ctx);
    assert.equal(ids.colabBalance.textContent, '761.53 CU');
    assert.equal(ids.colabRate.textContent, '12.32/hr');
    assert.equal(ids.colabAssignCount.textContent, '2');
    assert.equal(ids.colabSessions.children.length, 2);

    const row = ids.colabSessions.children[0];
    const btns = row.children[1].children;
    assert.equal(btns[0].textContent, '浏览器打开');
    assert.equal(btns[1].textContent, '挂载 Drive');
    assert.equal(btns[2].textContent, '开启保活');
    assert.equal(btns[3].textContent, '停止释放');

    await btns[0].onclick();
    assert.equal(openedUrls[0], 'https://colab.research.google.com/notebooks/empty.ipynb');

    await btns[1].onclick();
    assert.equal(calls.find(c => c[0] === 'colab-drivemount/start')[1].session, 'gpu-monitor-a100-1');
    assert.equal(ids.colabDriveDialog.open, true);
    assert.equal(ids.colabSessions.children[0].children[1].children[1].textContent, '挂载中…');

    await btns[2].onclick();
    assert.equal(calls.find(c => c[0] === 'colab-keepalive/start')[1].session, 'gpu-monitor-a100-1');

    ctx.task = {
        phase: 'success',
        attempts: 3,
        message: 'ok',
        result: { gpu_model: 'A100', session: 'gpu-monitor-a100-1' },
        keepalive: { active: true, count: 2, session: 'gpu-monitor-a100-1', sessions: ['gpu-monitor-a100-1', 'gpu-monitor-l4-2'], message: '已同时保活 2 台机器', last_ping_at: 1700000005 },
        keepalives: {
            'gpu-monitor-a100-1': { active: true, busy: false, session: 'gpu-monitor-a100-1', message: '后台 while 1 保活运行中' },
            'gpu-monitor-l4-2': { active: true, busy: true, session: 'gpu-monitor-l4-2', message: '内核忙碌中' },
        },
        drivemount: {
            active: true,
            phase: 'awaiting_auth',
            session: 'gpu-monitor-a100-1',
            path: '/content/drive',
            auth_url: 'https://accounts.google.com/o/oauth2/auth?drive=1',
            message: '请在浏览器同意 Drive 访问权限',
        },
        mounted_drives: {},
        usage: null,
    };
    vm.runInContext('renderColabStatus(task)', ctx);
    assert.equal(ids.colabDriveAuthBox.hidden, false);
    assert.equal(ids.colabDriveAuthLink.href, 'https://accounts.google.com/o/oauth2/auth?drive=1');
    assert.equal(openedUrls[1], 'https://accounts.google.com/o/oauth2/auth?drive=1');
    assert.equal(ids.colabSessions.children[0].children[1].children[1].textContent, '待授权 Drive');
    assert.equal(ids.colabSessions.children[0].children[1].children[1].className, 'small warn');
    const startCallsBefore = calls.filter(c => c[0] === 'colab-drivemount/start').length;
    ids.colabDriveDialog.open = false;
    await ids.colabSessions.children[0].children[1].children[1].onclick();
    assert.equal(ids.colabDriveDialog.open, true);
    assert.equal(calls.filter(c => c[0] === 'colab-drivemount/start').length, startCallsBefore);
    assert.equal(ids.colabStopKeepAlive.disabled, false);
    assert.equal(ids.colabStopKeepAlive.textContent, '停止全部保活');
    assert.match(ids.colabKeepAliveMsg.textContent, /已同时保活 2 台机器/);
    assert.equal(ids.colabSessions.children[0].children[1].children[2].textContent, '停止保活');
    assert.match(ids.colabSessions.children[0].children[0].children[1].textContent, /后台保活中/);
    assert.equal(ids.colabSessions.children[1].children[1].children[2].textContent, '停止保活');
    assert.match(ids.colabSessions.children[1].children[0].children[1].textContent, /任务运行中，结束后自动恢复/);

    ctx.task.drivemount = {
        active: false,
        phase: 'success',
        session: 'gpu-monitor-a100-1',
        path: '/content/drive',
        auth_url: null,
        message: 'Google Drive 已成功挂载到 /content/drive。',
    };
    ctx.task.mounted_drives = {
        'gpu-monitor-a100-1': { path: '/content/drive', mounted_at: 1700000008 },
    };
    vm.runInContext('renderColabStatus(task)', ctx);
    assert.equal(ids.colabSessions.children[0].children[1].children[1].textContent, '✓ 已挂载 Drive');
    assert.equal(ids.colabSessions.children[0].children[1].children[1].className, 'small mounted');
    assert.match(ids.colabSessions.children[0].children[0].children[1].textContent, /已挂载 Drive \(\/content\/drive\)/);
    assert.equal(ids.colabSessions.children[1].children[1].children[1].textContent, '挂载 Drive');
    assert.equal(ids.colabSessions.children[1].children[1].children[1].className, 'small');

    await ids.colabSessions.children[0].children[1].children[2].onclick();
    assert.equal(calls.find(c => c[0] === 'colab-keepalive/stop')[1].session, 'gpu-monitor-a100-1');

    await ids.colabSessions.children[0].children[1].children[3].onclick();
    assert.ok(calls.some(c => c[0] === 'colab-stop-session'));
    assert.equal(ids.colabSessions.children.length, 0);

    assert.match(html, /button\.mounted\{[^}]*#6ee7b7/);
    assert.match(html, /#loginOverlay,#colabLoginOverlay,#colabDriveOverlay\{[^}]*z-index:1000/);
    assert.match(html, /#loginDialog\[open\],#colabLoginDialog\[open\],#colabDriveDialog\[open\]\{[^}]*position:fixed[^}]*z-index:1001/);
    assert.match(html, /<div id="colabLoginOverlay" hidden><\/div>/);
    assert.match(html, /<div id="colabDriveOverlay" hidden><\/div>/);
    console.log('Colab usage, sessions, keep-alive UI rendering and actions: OK');
})().catch(err => {
    console.error(err);
    process.exitCode = 1;
});
