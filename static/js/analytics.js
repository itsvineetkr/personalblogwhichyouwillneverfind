// One report per rendered page. No cookies, persistent IDs, or permission requests.
(() => {
    const token = document.currentScript?.dataset.visitToken;
    if (!token || navigator.doNotTrack === '1' || navigator.globalPrivacyControl === true) return;
    const details = {};
    const read = (name, fn) => { try { const value = fn(); details[name] = value ?? null; } catch (_) { details[name] = null; } };
    read('language', () => navigator.language);
    read('languages', () => navigator.languages?.join(', ').slice(0, 512));
    read('timezone', () => Intl.DateTimeFormat().resolvedOptions().timeZone);
    read('platform', () => navigator.userAgentData?.platform || navigator.platform);
    read('screen_width', () => screen.width);
    read('screen_height', () => screen.height);
    read('viewport_width', () => innerWidth);
    read('viewport_height', () => innerHeight);
    read('pixel_ratio', () => devicePixelRatio);
    read('cpu_cores', () => navigator.hardwareConcurrency);
    read('ram_gb', () => navigator.deviceMemory);
    read('touch_points', () => navigator.maxTouchPoints);
    read('touch_support', () => navigator.maxTouchPoints > 0 || 'ontouchstart' in window);
    read('prefers_dark', () => matchMedia('(prefers-color-scheme: dark)').matches);
    const connection = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
    read('network_type', () => connection?.type);
    read('network_effective_type', () => connection?.effectiveType);
    read('network_downlink_mbps', () => connection?.downlink);
    read('network_rtt_ms', () => connection?.rtt);
    read('save_data', () => connection?.saveData);
    // Read only exposed WebGL metadata; do not render or hash a fingerprint.
    try {
        const canvas = document.createElement('canvas');
        const gl = canvas.getContext('webgl');
        const info = gl?.getExtension('WEBGL_debug_renderer_info');
        details.gpu_vendor = info ? gl.getParameter(info.UNMASKED_VENDOR_WEBGL) : null;
        details.gpu_renderer = info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : null;
        gl?.getExtension('WEBGL_lose_context')?.loseContext();
    } catch (_) { /* Browser may restrict GPU metadata. */ }
    let sent = false;
    function send() {
        if (sent) return;
        sent = true;
        fetch('/api/visit-details', {
            method: 'POST', credentials: 'same-origin', keepalive: true,
            headers: {'Content-Type': 'application/json', 'X-Visit-Token': token},
            body: JSON.stringify(details),
        }).catch(() => {});
    }
    const tasks = [];
    if (navigator.userAgentData?.getHighEntropyValues) {
        tasks.push(Promise.resolve().then(() => navigator.userAgentData.getHighEntropyValues(['model', 'platformVersion', 'architecture', 'fullVersionList'])).then(info => {
            if (sent) return;
            details.device_model = info.model || null;
            details.platform_version = info.platformVersion || null;
            details.architecture = info.architecture || null;
            details.browser_full_version = info.fullVersionList?.map(item => `${item.brand} ${item.version}`).join(', ').slice(0,512) || null;
        }).catch(() => {}));
    }
    if (navigator.getBattery) {
        tasks.push(Promise.resolve().then(() => navigator.getBattery()).then(battery => {
            if (sent) return;
            details.battery_percent = Math.round(battery.level * 100);
            details.battery_charging = battery.charging;
        }).catch(() => {}));
    }
    Promise.race([Promise.allSettled(tasks), new Promise(resolve => setTimeout(resolve, 800))]).then(send);
    addEventListener('pagehide', send, {once: true});
})();
