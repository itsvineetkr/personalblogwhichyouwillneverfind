const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const script = fs.readFileSync('static/js/analytics.js', 'utf8');

async function run(overrides = {}) {
    const requests = [], events = {};
    const context = {
        navigator: {language: 'en-IN', languages: ['en-IN'], platform: 'Test', ...overrides},
        document: {currentScript: {dataset: {visitToken: 'test-token'}}, createElement: () => ({getContext: () => null})},
        screen: {width: 1920, height: 1080}, innerWidth: 1200, innerHeight: 800, devicePixelRatio: 2,
        matchMedia: () => ({matches: false}), window: {}, Intl,
        addEventListener: (name, handler) => { events[name] = handler; },
        fetch: async (url, options) => { requests.push({url, ...options}); },
        setTimeout: callback => { const timer = setTimeout(callback, 40); timer.unref(); return timer; },
    };
    vm.runInNewContext(script, context);
    await new Promise(resolve => setTimeout(resolve, 60));
    events.pagehide?.();
    return requests;
}

(async () => {
    const basic = await run();
    assert.equal(basic.length, 1);
    const body = JSON.parse(basic[0].body);
    assert.equal(body.screen_width, 1920);
    assert.equal(body.ram_gb, null);
    assert.equal(body.prefers_dark, false);
    assert.equal(basic[0].headers['X-Visit-Token'], 'test-token');
    assert.equal((await run({doNotTrack: '1'})).length, 0);
    assert.equal((await run({globalPrivacyControl: true})).length, 0);
    const restricted = await run({getBattery: () => { throw Error('blocked'); }, userAgentData: {getHighEntropyValues: async () => { throw Error('blocked'); }}});
    assert.equal(restricted.length, 1);
    const supported = await run({getBattery: async () => ({level: .73, charging: false}), userAgentData: {getHighEntropyValues: async () => ({model: 'Test model', platformVersion: '1', architecture: 'arm', fullVersionList: [{brand: 'Test', version: '2'}]})}});
    const details = JSON.parse(supported[0].body);
    assert.equal(details.battery_percent, 73);
    assert.equal(details.battery_charging, false);
    assert.equal(details.device_model, 'Test model');
    console.log('Browser collector checks passed: minimal APIs, opt-outs, restricted APIs, supported APIs, one report per page.');
})().catch(error => { console.error(error); process.exitCode = 1; });
