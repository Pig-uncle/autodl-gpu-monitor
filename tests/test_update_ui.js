const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('web/index.html', 'utf8');
const code = html.slice(html.indexOf('let updateInfo = null;'), html.indexOf('const keys='));

class Control {
    setAttribute(name, value) { this[name] = value; }
    removeAttribute(name) { delete this[name]; }
}

const elements = new Map();
function $(id) {
    if (!elements.has(id)) elements.set(id, new Control());
    return elements.get(id);
}

const stable = {
    status: 'available', current_version: 'v0.2.8', include_prerelease: false,
    can_check: false, new_version: 'v0.2.9', prerelease: false, show_prompt: true,
    release_url: 'https://github.com/Pig-uncle/autodl-gpu-monitor/releases/tag/v0.2.9',
};
const preview = {
    ...stable, new_version: 'v0.2.10', prerelease: true, include_prerelease: true,
    release_url: 'https://github.com/Pig-uncle/autodl-gpu-monitor/releases/tag/v0.2.10',
};
const calls = [];
const context = vm.createContext({
    $, toast: () => {},
    api: async (path, payload) => {
        calls.push([path, {...payload}]);
        if (path === 'update/channel') return {update: preview};
        if (path === 'update/later') return {update: {...preview, show_prompt: false}};
        if (path === 'update/check') return {update: {...stable, status: 'checking'}};
        throw new Error(`Unexpected request ${path}`);
    },
});
vm.runInContext(code, context);

function show(info) {
    context.info = info;
    vm.runInContext('updateInfo = info; renderUpdate()', context);
}

(async () => {
    show(stable);
    assert.equal($('appVersion').textContent, 'v0.2.8');
    assert.equal($('updatePanel').hidden, false);
    assert.equal($('updateOptions').hidden, true);
    assert.equal($('updateRelease').href, stable.release_url);

    $('updateToggle').onclick();
    assert.equal($('updateOptions').hidden, false);
    $('updatePrerelease').checked = true;
    await $('updatePrerelease').onchange();
    assert.match($('updateMessage').textContent, /v0\.2\.10（预发布版）/);
    assert.equal($('updateRelease').href, preview.release_url);
    await $('updateLater').onclick();
    assert.equal($('updatePanel').hidden, true);

    $('updateToggle').onclick();
    assert.equal($('updateRelease').href, preview.release_url);
    assert.equal($('updateLater').hidden, true);
    show({...stable, status: 'unavailable', show_prompt: false, can_check: true});
    assert.equal($('updateRelease').hidden, true);
    assert.match($('updateMessage').textContent, /暂时无法检查更新/);
    await $('updateNow').onclick();
    assert.equal($('updateNow').disabled, true);
    assert.deepEqual(calls, [
        ['update/channel', {include_prerelease: true}],
        ['update/later', {version: 'v0.2.10'}],
        ['update/check', {}],
    ]);
    console.log('Update banner, GitHub link, channel, deferral and manual retry: OK');
})().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
