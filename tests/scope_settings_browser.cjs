// Run with Playwright available in node_modules or NODE_PATH and Edge installed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const server = http.createServer((request, response) => {
  const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
  const file = path.resolve(root, `.${pathname === '/' ? '/index.html' : pathname}`);
  if (!file.startsWith(root + path.sep)) { response.writeHead(403).end(); return; }
  fs.readFile(file, (error, data) => {
    if (error) { response.writeHead(404).end(); return; }
    const type = { '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.html': 'text/html' }[path.extname(file)];
    response.writeHead(200, { 'Content-Type': type || 'application/octet-stream' }).end(data);
  });
});

(async () => {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.addInitScript(() => {
      localStorage.setItem('sivy-rigol-scope-settings', JSON.stringify({ acquisitionPoints: '1000000' }));
      window.scopeRequests = [];
      window.scopeSockets = [];
      window.scopeHeartbeatReply = true;
      window.scopeNextReply = '';
      window.scopeTriggerStatus = 'RUN';
      window.scopeSampleRate = 50_000_000;
      window.scopeActual = {
        timebaseSeconds: 0.001,
        channels: [1, 2, 3, 4].map((channel) => ({ channel, scaleVolts: channel / 10, offsetVolts: -channel / 100 })),
      };
      window.WebSocket = class extends EventTarget {
        static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
        constructor(url) {
          super(); this.url = String(url); this.readyState = 0;
          window.scopeSockets.push(this);
          setTimeout(() => { this.readyState = 1; this.dispatchEvent(new Event('open')); }, 0);
        }
        close() {
          if (this.deferClose) { this.readyState = 2; return; }
          this.readyState = 3;
          this.dispatchEvent(new Event('close'));
        }
        send(payload) {
          const command = JSON.parse(payload);
          window.scopeRequests.push({ url: this.url, command });
          if (new URL(this.url).pathname === '/video') {
            if (command.type === 'heartbeat' && window.scopeHeartbeatReply) {
              const data = JSON.stringify({ type: 'heartbeat', state: 'ok' });
              setTimeout(() => this.dispatchEvent(new MessageEvent('message', { data })), 1);
            }
            return;
          }
          if (new URL(this.url).pathname === '/supply') {
            const settings = { channel: command.channel, voltage: command.voltage ?? 3.3, current: command.current ?? 0.1, output: command.enabled ?? false };
            const measurement = command.type === 'read' ? {
              channel: command.channel, measuredVoltageVolts: 3.28, measuredCurrentAmps: 0.08,
              outputEnabled: settings.output, measuredAt: '2026-11-27T00:00:00+00:00',
              source: 'SPD3303X measurement query', readbackKind: 'measured-output',
            } : undefined;
            const data = JSON.stringify({ type: 'supply', state: 'ok', settings, ...(measurement ? { measurement } : {}) });
            setTimeout(() => this.dispatchEvent(new MessageEvent('message', { data })), 100);
            return;
          }
          if (command.type === 'screen-read') {
            const source = document.createElement('canvas'); source.width = 320; source.height = 200;
            const message = { type: 'scope-control', state: 'ok', screenshot: { type: 'screenshot', dataUrl: source.toDataURL('image/jpeg') } };
            setTimeout(() => this.dispatchEvent(new MessageEvent('message', { data: JSON.stringify(message) })), 1);
            return;
          }
          const mode = window.scopeNextReply;
          window.scopeNextReply = '';
          if (['acquisition-read', 'run-stop', 'single'].includes(command.type)) {
            const before = window.scopeTriggerStatus;
            const sent = command.type === 'run-stop' ? (before === 'STOP' ? ':RUN' : ':STOP') : command.type === 'single' ? ':SINGle' : null;
            if (command.type === 'run-stop') window.scopeTriggerStatus = before === 'STOP' ? 'RUN' : 'STOP';
            if (command.type === 'single') window.scopeTriggerStatus = 'WAIT';
            const started = [':RUN', ':SINGle'].includes(sent);
            const presetDepth = command.fourCycleCapture || command.exactSampleRate ? 10000 : command.memoryDepth;
            if (started && command.fourCycleCapture) {
              window.scopeActual.timebaseSeconds = 40e-6;
              window.scopeSampleRate = 10_000_000;
            } else if (started && command.exactSampleRate) {
              window.scopeSampleRate = command.exactSampleRate;
            }
            const message = mode === 'error' ? { type: 'scope-control', state: 'error', message: 'Instrument timeout' }
              : { type: 'scope-control', state: 'ok', action: command.type, acquisition: { triggerStatus: mode === 'invalid' ? 'invalid' : window.scopeTriggerStatus, triggerStatusBefore: before, command: sent, memoryDepth: mode === 'unverified-depth' ? null : started ? presetDepth ?? null : null, sampleRate: mode === 'unverified-rate' ? 25_000_000 : window.scopeSampleRate } };
            const data = JSON.stringify(message);
            setTimeout(() => this.dispatchEvent(new MessageEvent('message', { data })), 100);
            return;
          }
          if (command.type === 'apply') Object.assign(window.scopeActual.channels[command.channel - 1], { scaleVolts: command.scaleVolts, offsetVolts: command.offsetVolts });
          if (command.type === 'timebase') window.scopeActual.timebaseSeconds = command.timebaseSeconds;
          if (mode === 'warning') window.scopeActual.channels[command.channel - 1].scaleVolts = 0.02;
          let message = {
            type: 'scope-control', state: mode === 'warning' ? 'warning' : 'ok',
            settings: {
              timebaseSeconds: window.scopeActual.timebaseSeconds,
              channels: command.type === 'timebase' ? [] : command.type === 'apply'
                ? [window.scopeActual.channels[command.channel - 1]] : window.scopeActual.channels,
            },
            mismatches: mode === 'warning' ? ['scaleVolts differs'] : [],
          };
          if (mode === 'error') message = { type: 'scope-control', state: 'error', message: 'Instrument timeout' };
          if (mode === 'incomplete') message.settings.channels = message.settings.channels.slice(0, 2);
          if (mode === 'invalid') message.settings.timebaseSeconds = null;
          const data = JSON.stringify(message);
          setTimeout(() => this.dispatchEvent(new MessageEvent('message', { data })), 100);
        }
      };
    });
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    await page.waitForFunction(() => document.querySelectorAll('#scopeChannelSettings tr').length === 4);
    assert.equal(await page.locator('#scopeAcquisitionPoints').inputValue(), 'four-cycles');
    assert.deepEqual(errors, []);
    assert.equal(await page.locator('#instrumentsOffBtn').innerText(), 'Disable outputs and stop acquisition');
    assert.match(await page.locator('.instruments-off .scope-settings-note').innerText(), /does not disconnect AC power/);
    assert.match(await page.locator('.instruments-off .scope-settings-note').innerText(), /none is configured/);
    assert.equal(/[\p{Script=Han}]/u.test(await page.locator('.instruments-off').innerText()), false);
    assert.equal(await page.locator('#scopeCh1Scale').inputValue(), '100');
    assert.equal(await page.locator('#scopeCh4ApplyBtn').isEnabled(), true);
    assert.equal(await page.evaluate(() => scopeRequests.length), 0);
    // Expand in the document, retain the paused video frame, and keep wheel scrolling.
    const normalScopeBounds = await page.locator('#scopeCanvas').boundingBox();
    assert.equal(await page.locator('#scopeExpandBtn').isEnabled(), true);
    assert.equal(await page.locator('#scopeExpandBtn').innerText(), 'Enlarge view');
    await page.evaluate(() => {
      const source = document.createElement('canvas');
      source.width = 320; source.height = 200;
      const context = source.getContext('2d');
      context.fillStyle = '#ee4422'; context.fillRect(0, 0, 320, 200);
      window.pausedScopeFrame = new VideoFrame(source, { timestamp: 0 });
      state.scope.pendingVideoFrame = pausedScopeFrame;
      renderVideoFrame();
    });
    const waitForScopeLayout = () => page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const checkPausedFrame = async () => {
      assert.equal(await page.locator('#scopeEmpty').getAttribute('class'), 'scope-empty hidden');
      const pixel = await page.evaluate(() => {
        const c = document.getElementById('scopeCanvas');
        return Array.from(c.getContext('2d').getImageData(Math.floor(c.width / 2), Math.floor(c.height / 2), 1, 1).data);
      });
      assert.deepEqual(pixel, [238, 68, 34, 255], 'Resizing a paused video must keep the current frame');
    };
    await page.locator('#scopeExpandBtn').click();
    await waitForScopeLayout();
    assert.equal(await page.locator('#scopeExpandBtn').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#scopeExpandBtn').innerText(), 'Restore size');
    const expandedScopeBounds = await page.locator('#scopeCanvas').boundingBox();
    assert.ok(expandedScopeBounds.width > 1440 * 0.9);
    assert.ok(expandedScopeBounds.height > 1100 * 0.65);
    assert.equal(await page.evaluate(() => document.fullscreenElement), null);
    assert.equal(await page.evaluate(() => getComputedStyle(document.getElementById('scopeStage')).position), 'relative');
    await checkPausedFrame();
    await page.screenshot({ path: path.join(os.tmpdir(), 'asc-scope-expanded-desktop.png') });
    await page.setViewportSize({ width: 1920, height: 1080 });
    await waitForScopeLayout();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.ok((await page.locator('#scopeCanvas').boundingBox()).width > 1920 * 0.9);
    await checkPausedFrame();
    await page.setViewportSize({ width: 1440, height: 1100 });
    await waitForScopeLayout();
    const initialScroll = await page.evaluate(() => scrollY);
    await page.mouse.move(expandedScopeBounds.x + 80, expandedScopeBounds.y + 80);
    await page.mouse.wheel(0, 550);
    await page.waitForFunction((before) => scrollY > before + 100, initialScroll);
    await page.locator('#scopeCh1Scale').fill('123');
    assert.equal(await page.locator('#scopeCh1Scale').inputValue(), '123');
    await page.locator('#scopeCh1Scale').fill('100');
    await page.locator('#languageSelect').selectOption('zh');
    assert.equal(await page.locator('#scopeExpandBtn').innerText(), '恢复大小');
    await page.locator('#languageSelect').selectOption('en');
    assert.equal(await page.locator('#scopeExpandBtn').innerText(), 'Restore size');
    await page.locator('#scopeExpandBtn').click();
    await waitForScopeLayout();
    const restoredScopeBounds = await page.locator('#scopeCanvas').boundingBox();
    assert.ok(Math.abs(restoredScopeBounds.width - normalScopeBounds.width) < 1);
    assert.ok(Math.abs(restoredScopeBounds.height - normalScopeBounds.height) < 1);
    await checkPausedFrame();
    assert.equal(await page.evaluate(() => scopeRequests.length), 0, 'View changes must not send instrument commands');
    await page.locator('#scopeClearBtn').click();
    assert.equal(await page.evaluate(() => state.scope.lastVideoFrame), null);
    assert.equal(await page.evaluate(() => pausedScopeFrame.displayWidth), 0, 'Clear must release the retained VideoFrame');
    assert.deepEqual(await page.evaluate(() => {
      const source = document.createElement('canvas');
      source.width = 320; source.height = 200;
      const previous = new VideoFrame(source, { timestamp: 1 });
      state.scope.pendingVideoFrame = previous; renderVideoFrame();
      const next = new VideoFrame(source, { timestamp: 2 });
      state.scope.pendingVideoFrame = next; renderVideoFrame();
      const previousClosed = previous.displayWidth === 0;
      const currentOpen = next.displayWidth === 320;
      closeVideoDecoder();
      return { previousClosed, currentOpen, currentClosed: next.displayWidth === 0, released: state.scope.lastVideoFrame === null };
    }), { previousClosed: true, currentOpen: true, currentClosed: true, released: true });
    // Separate SPS/PPS messages and delayed decoder output must not drop deltas.
    const decodeInputs = await page.evaluate(async () => {
      const nativeDecoder = window.VideoDecoder; const nativeChunk = window.EncodedVideoChunk;
      const chunks = [];
      try {
        window.VideoDecoder = class {
          static async isConfigSupported() { return { supported: true }; }
          state = 'unconfigured';
          configure() { this.state = 'configured'; }
          decode(chunk) { chunks.push({ type: chunk.type, nals: h264NalInfo(chunk.data).map((nal) => nal.type) }); }
          close() { this.state = 'closed'; }
        };
        window.EncodedVideoChunk = class { constructor(data) { Object.assign(this, data); } };
        state.scope.videoQueue = [
          new Uint8Array([0, 0, 0, 1, 0x67, 0x42, 0xe0, 0x1e]),
          new Uint8Array([0, 0, 0, 1, 0x68, 0xce, 0x06]),
          new Uint8Array([0, 0, 0, 1, 0x65, 0x01]),
          new Uint8Array([0, 0, 0, 1, 0x41, 0x01]),
        ];
        await pumpVideoFrames();
        return chunks;
      } finally { closeVideoDecoder(); window.VideoDecoder = nativeDecoder; window.EncodedVideoChunk = nativeChunk; }
    });
    assert.deepEqual(decodeInputs, [{ type: 'key', nals: [7, 8, 5] }, { type: 'delta', nals: [1] }]);
    // Exercise native H.264 encode/decode as well as the decoder-input regression.
    const nativeVideoResult = await page.evaluate(async () => {
      const chunks = []; let encoderError = null;
      const encoder = new VideoEncoder({ output(chunk) {
        const bytes = new Uint8Array(chunk.byteLength); chunk.copyTo(bytes); chunks.push(bytes);
      }, error(error) { encoderError = error.message; } });
      try {
        encoder.configure({ codec: 'avc1.42001e', width: 64, height: 64, bitrate: 100000, framerate: 10,
          avc: { format: 'annexb' }, latencyMode: 'realtime' });
        const source = document.createElement('canvas'); source.width = 64; source.height = 64;
        const context = source.getContext('2d');
        for (let i = 0; i < 3; i++) {
          context.fillStyle = ['#00aa66', '#0066aa', '#aa6600'][i]; context.fillRect(0, 0, 64, 64);
          const frame = new VideoFrame(source, { timestamp: i * 100000 });
          encoder.encode(frame, { keyFrame: i === 0 }); frame.close();
        }
        await encoder.flush();
        if (encoderError) throw new Error(encoderError);
        for (const bytes of chunks) await handleScopeVideoMessage(bytes.buffer);
        await state.scope.videoDecoder.flush();
        if (state.scope.videoFrameRequest) cancelAnimationFrame(state.scope.videoFrameRequest);
        renderVideoFrame();
        return { encoded: chunks.length, decoded: state.scope.videoFrameCount, width: state.scope.lastVideoFrame?.displayWidth };
      } finally { encoder.close(); closeVideoDecoder(); state.scope.lastFrameAt = null; }
    });
    assert.deepEqual(nativeVideoResult, { encoded: 3, decoded: 3, width: 64 });
    const fixedDefaults = [
      { channel: 1, scale: '100', scaleUnit: '0.001', offset: '-2.7', offsetUnit: '1', scaleVolts: 0.1, offsetVolts: -2.7 },
      { channel: 2, scale: '100', scaleUnit: '0.001', offset: '-2.7', offsetUnit: '1', scaleVolts: 0.1, offsetVolts: -2.7 },
      { channel: 3, scale: '1', scaleUnit: '1', offset: '-250', offsetUnit: '0.001', scaleVolts: 1, offsetVolts: -0.25 },
      { channel: 4, scale: '1', scaleUnit: '1', offset: '-2.6', offsetUnit: '1', scaleVolts: 1, offsetVolts: -2.6 },
    ];
    const checkFixedDefaults = async () => {
      for (const { channel, scale, scaleUnit, offset, offsetUnit } of fixedDefaults) {
        assert.equal(await page.locator(`#scopeCh${channel}Scale`).inputValue(), scale);
        assert.equal(await page.locator(`#scopeCh${channel}ScaleUnit`).inputValue(), scaleUnit);
        assert.equal(await page.locator(`#scopeCh${channel}Offset`).inputValue(), offset);
        assert.equal(await page.locator(`#scopeCh${channel}OffsetUnit`).inputValue(), offsetUnit);
      }
      assert.equal(await page.locator('#scopeTimebase').inputValue(), '');
    };
    await checkFixedDefaults();
    assert.match(await page.locator('#scopeSettingsStatus').innerText(), /page defaults.*click Apply channel/);
    // Initial unit conversion must use the selected default unit.
    await page.locator('#scopeCh2OffsetUnit').selectOption('0.001');
    assert.equal(await page.locator('#scopeCh2Offset').inputValue(), '-2700');
    await page.locator('#scopeCh2OffsetUnit').selectOption('1');
    await page.locator('#scopeCh3ScaleUnit').selectOption('0.001');
    assert.equal(await page.locator('#scopeCh3Scale').inputValue(), '1000');
    await page.locator('#scopeCh3ScaleUnit').selectOption('1');
    await checkFixedDefaults();
    assert.equal(await page.evaluate(() => scopeRequests.length), 0);
    assert.equal(/[\p{Script=Han}]/u.test(await page.locator('#scopeSettings').innerText()), false);

    const readAll = async () => {
      await page.locator('#scopeSettingsReadBtn').click();
      assert.equal(await page.locator('#scopeCh1ApplyBtn').isDisabled(), true);
      await page.waitForFunction(() => !document.querySelector('#scopeSettingsReadBtn').disabled);
    };
    await page.locator('#scopeAccessKey').fill('key & value');
    await readAll();
    await page.locator('#supplyPanel summary').click();
    assert.equal(await page.locator('#supplyApplyBtn').isEnabled(), true);
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '');
    assert.equal(await page.locator('#supplyPanel button').count(), 4);
    assert.equal(/[\p{Script=Han}]/u.test(await page.locator('#supplyPanel').innerText()), false);
    const beforeSupply = await page.evaluate(() => scopeRequests.length);
    await page.locator('#supplyApplyBtn').click();
    assert.equal(await page.evaluate(() => scopeRequests.length), beforeSupply);
    await page.locator('#supplyIp').fill('192.168.110.12');
    await page.locator('#supplyReadBtn').click();
    await page.waitForFunction(() => !document.querySelector('#supplyReadBtn').disabled);
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '3.3');
    assert.equal(await page.locator('#supplyCurrent').inputValue(), '0.1');
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /OFF/);
    assert.match(await page.locator('#supplySummary').innerText(), /Measured output 3[.]280 V . 0[.]080 A/);
    await page.locator('#supplyVoltage').fill('1.8');
    await page.locator('#supplyCurrent').fill('0.05');
    await page.locator('#supplyApplyBtn').click();
    await page.waitForFunction(() => !document.querySelector('#supplyApplyBtn').disabled);
    let requests = await page.evaluate(() => scopeRequests);
    assert.equal(new URL(requests.at(-1).url).pathname, '/supply');
    assert.equal(new URL(requests.at(-1).url).searchParams.get('key'), 'key & value');
    assert.deepEqual(requests.at(-1).command, { type: 'apply', ip: '192.168.110.12', channel: 1, voltage: 1.8, current: 0.05 });
    for (const [id, value] of [['supplyVoltage', '33'], ['supplyVoltage', ''], ['supplyCurrent', '3.201'], ['supplyCurrent', '-1']]) {
      await page.locator('#supplyVoltage').fill('1.8');
      await page.locator('#supplyCurrent').fill('0.05');
      await page.locator(`#${id}`).fill(value);
      const count = await page.evaluate(() => scopeRequests.length);
      await page.locator('#supplyApplyBtn').click();
      assert.equal(await page.evaluate(() => scopeRequests.length), count);
    }
    await page.locator('#supplyChannel').selectOption('2');
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '');
    assert.equal(await page.locator('#supplyCurrent').inputValue(), '');
    await page.locator('#supplyVoltage').fill('0');
    await page.locator('#supplyCurrent').fill('0');
    await page.locator('#supplyApplyBtn').click();
    await page.waitForFunction(() => !document.querySelector('#supplyApplyBtn').disabled);
    requests = await page.evaluate(() => scopeRequests);
    assert.equal(requests.at(-1).command.channel, 2);
    assert.equal(requests.at(-1).command.voltage, 0);
    assert.equal(requests.at(-1).command.current, 0);
    await page.locator('#supplyOutputOnBtn').click();
    await page.waitForFunction(() => !document.querySelector('#supplyOutputOnBtn').disabled);
    requests = await page.evaluate(() => scopeRequests);
    assert.deepEqual(requests.at(-1).command, { type: 'output', ip: '192.168.110.12', channel: 2, enabled: true });
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /CH2 output: ON/);
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '0');
    await page.locator('#supplyOutputOffBtn').click();
    await page.waitForFunction(() => !document.querySelector('#supplyOutputOffBtn').disabled);
    requests = await page.evaluate(() => scopeRequests);
    assert.deepEqual(requests.at(-1).command, { type: 'output', ip: '192.168.110.12', channel: 2, enabled: false });
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /CH2 output: OFF/);
    assert.equal(await page.locator('#scopeCh4Scale').inputValue(), '400');
    assert.equal(await page.locator('#scopeCh3Offset').inputValue(), '-30');
    requests = await page.evaluate(() => scopeRequests);
    assert.equal(requests[0].command.type, 'read');
    assert.equal(new URL(requests[0].url).pathname, '/scope-control');
    assert.equal(new URL(requests[0].url).searchParams.get('key'), 'key & value');

    await page.locator('#scopeCh3Scale').fill('20');
    await page.locator('#scopeCh3Offset').fill('-35');
    await page.locator('#scopeCh3ScaleUnit').selectOption('1');
    assert.equal(await page.locator('#scopeCh3Scale').inputValue(), '0.02');
    await page.locator('#scopeCh3ApplyBtn').click();
    await page.waitForFunction(() => !document.querySelector('#scopeCh3ApplyBtn').disabled);
    requests = await page.evaluate(() => scopeRequests);
    assert.deepEqual(requests.at(-1).command, { type: 'apply', ip: '192.168.110.10', port: 5025, channel: 3, scaleVolts: 0.02, offsetVolts: -0.035 });
    assert.equal(await page.locator('#scopeCh2Scale').inputValue(), '200');

    await page.locator('#scopeTimebaseUnit').selectOption('1e-6');
    assert.equal(await page.locator('#scopeTimebase').inputValue(), '1000');
    await page.locator('#scopeTimebase').fill('2');
    await page.locator('#scopeTimebaseApplyBtn').click();
    await page.waitForFunction(() => !document.querySelector('#scopeTimebaseApplyBtn').disabled);
    requests = await page.evaluate(() => scopeRequests);
    assert.deepEqual(requests.at(-1).command, { type: 'timebase', ip: '192.168.110.10', port: 5025, timebaseSeconds: 0.000002 });
    assert.equal(await page.locator('#scopeCh2Scale').inputValue(), '200');

    for (const value of ['', '0', '-1']) {
      const count = await page.evaluate(() => scopeRequests.length);
      await page.locator('#scopeCh1Scale').fill(value);
      await page.locator('#scopeCh1ApplyBtn').click();
      assert.equal(await page.evaluate(() => scopeRequests.length), count);
      assert.match(await page.locator('#scopeSettingsStatus').getAttribute('class'), /fail/);
    }
    await page.locator('#scopeCh1Scale').fill('23');
    await page.evaluate(() => { scopeNextReply = 'warning'; });
    await page.locator('#scopeCh1ApplyBtn').click();
    await page.waitForFunction(() => !document.querySelector('#scopeCh1ApplyBtn').disabled);
    assert.match(await page.locator('#scopeSettingsStatus').getAttribute('class'), /warn/);
    assert.equal(await page.locator('#scopeCh1Scale').inputValue(), '20');

    for (const mode of ['error', 'incomplete', 'invalid']) {
      await page.evaluate((value) => { scopeNextReply = value; }, mode);
      await readAll();
      assert.match(await page.locator('#scopeSettingsStatus').getAttribute('class'), /fail/);
    }
    await readAll();
    await page.locator('#languageSelect').selectOption('zh');
    await page.waitForFunction(() => document.querySelector('#scopeSettingsTitle').textContent === '示波器量程与偏移');
    assert.match(await page.locator('#scopeSettingsStatus').innerText(), /已读取/);
    assert.match(await page.locator('#supplySummary').innerText(), /已回读确认 CH2 输出关闭/);
    assert.equal(await page.evaluate(() => {
      const panel = document.querySelector('.channel-control-panel');
      const workflow = document.querySelector('.workflow-panel');
      return Boolean(workflow.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING)
        && panel.nextElementSibling.matches('.grid');
    }), true);
    for (let channel = 0; channel < 4; channel++) {
      assert.equal(await page.locator(`#ch${channel}VthMv`).count(), 1);
    }
    await page.locator('#ch0VthMv').evaluate((input) => { input.closest('details').open = true; });
    await page.locator('#ch0VthMv').fill('32');
    await page.locator('#ch0VthMv').dispatchEvent('input');
    assert.match(await page.locator('#ch0PreviewRows').innerText(), /0x040D/i);
    assert.equal(await page.locator('#scopeAcquisitionPoints').inputValue(), 'four-cycles');
    for (const [button, status] of [['scopeAcquisitionReadBtn', 'RUN'], ['scopeRunStopBtn', 'STOP'], ['scopeRunStopBtn', 'RUN'], ['scopeSingleBtn', 'WAIT']]) {
      await page.locator(`#${button}`).click();
      assert.equal(await page.locator('#scopeCaptureSaveBtn').isDisabled(), true);
      assert.equal(await page.locator('#scopeCh1ApplyBtn').isDisabled(), true);
      assert.equal(await page.locator('#scopeAcquisitionPoints').isDisabled(), true);
      await page.waitForFunction((id) => !document.getElementById(id).disabled, button);
      assert.match(await page.locator('#scopeAcquisitionStatus').innerText(), new RegExp(status));
    }
    await page.locator('#languageSelect').selectOption('en');
    assert.match(await page.locator('#scopeAcquisitionStatus').innerText(), /Waiting for trigger/);
    assert.equal(/[\p{Script=Han}]/u.test(await page.locator('#scopeAcquisition').innerText()), false);
    await page.locator('#languageSelect').selectOption('zh');
    const fourCycleCommand = await page.evaluate(() => scopeRequests.filter((item) => item.command.type === 'single').at(-1).command);
    assert.equal(fourCycleCommand.fourCycleCapture, true);
    assert.equal('memoryDepth' in fourCycleCommand, false);
    assert.equal('exactSampleRate' in fourCycleCommand, false);
    assert.match(await page.locator('#scopeAcquisitionStatus').innerText(), /10.0 MSa\/s/);
    await page.locator('#scopeAcquisitionPoints').selectOption('100000');
    await page.locator('#scopeSingleBtn').click();
    await page.waitForFunction(() => !document.getElementById('scopeSingleBtn').disabled);
    assert.match(await page.locator('#scopeAcquisitionStatus').innerText(), /100000/);
    await page.evaluate(() => { scopeNextReply = 'unverified-depth'; });
    await page.locator('#scopeSingleBtn').click();
    await page.waitForFunction(() => !document.getElementById('scopeSingleBtn').disabled);
    assert.match(await page.locator('#scopeAcquisitionStatus').getAttribute('class'), /fail/);
    await page.locator('#scopeAcquisitionPoints').selectOption('preserve');
    await page.locator('#scopeSingleBtn').click();
    await page.waitForFunction(() => !document.getElementById('scopeSingleBtn').disabled);
    assert.equal(await page.evaluate(() => 'memoryDepth' in scopeRequests.filter((item) => item.command.type === 'single').at(-1).command), false);
    await page.locator('#scopeAcquisitionPoints').selectOption('sample-rate-50m');
    await page.locator('#scopeSingleBtn').click();
    await page.waitForFunction(() => !document.getElementById('scopeSingleBtn').disabled);
    const exactRateCommand = await page.evaluate(() => scopeRequests.filter((item) => item.command.type === 'single').at(-1).command);
    assert.equal(exactRateCommand.exactSampleRate, 50_000_000);
    assert.equal('memoryDepth' in exactRateCommand, false);
    assert.equal('fourCycleCapture' in exactRateCommand, false);
    assert.match(await page.locator('#scopeAcquisitionStatus').innerText(), /50.0 MSa\/s/);
    await page.evaluate(() => { scopeNextReply = 'unverified-rate'; });
    await page.locator('#scopeSingleBtn').click();
    await page.waitForFunction(() => !document.getElementById('scopeSingleBtn').disabled);
    assert.match(await page.locator('#scopeAcquisitionStatus').getAttribute('class'), /fail/);
    await page.locator('#scopeAcquisitionPoints').selectOption('10000');
    for (const mode of ['error', 'invalid']) {
      await page.evaluate((value) => { scopeNextReply = value; }, mode);
      await page.locator('#scopeAcquisitionReadBtn').click();
      await page.waitForFunction(() => !document.getElementById('scopeAcquisitionReadBtn').disabled);
      assert.match(await page.locator('#scopeAcquisitionStatus').getAttribute('class'), /fail/);
    }
    await page.locator('#scopeAcquisitionReadBtn').click();
    await page.waitForFunction(() => !document.getElementById('scopeAcquisitionReadBtn').disabled);
    await page.locator('.channel-control-panel').screenshot({ path: path.join(os.tmpdir(), 'asc-threshold-desktop.png') });
    await page.locator('#supplyPanel').screenshot({ path: path.join(os.tmpdir(), 'asc-spd3303x-desktop.png') });
    assert.equal(await page.locator('#scopeCh4ApplyBtn').isEnabled(), true);
    const screenshot = path.join(os.tmpdir(), 'asc-scope-settings-desktop.png');
    await page.locator('.live-monitor').screenshot({ path: screenshot });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    const bridgeBounds = await page.locator('.scope-bridge-row').boundingBox();
    assert.ok(bridgeBounds.height < 250, 'Mobile bridge fields should not stretch vertically');
    await page.locator('.live-monitor').screenshot({ path: path.join(os.tmpdir(), 'asc-scope-settings-mobile.png') });
    await page.locator('#supplyPanel').screenshot({ path: path.join(os.tmpdir(), 'asc-spd3303x-mobile.png') });
    await page.locator('#scopeExpandBtn').click();
    await waitForScopeLayout();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.equal(await page.evaluate(() => document.fullscreenElement), null);
    assert.ok((await page.locator('#scopeCanvas').boundingBox()).width > 300);
    await page.screenshot({ path: path.join(os.tmpdir(), 'asc-scope-expanded-mobile.png') });
    await page.locator('#scopeExpandBtn').click();
    await waitForScopeLayout();
    await page.locator('#languageSelect').selectOption('zh');
    assert.equal(await page.locator('#instrumentsOffBtn').innerText(), '一键关闭输出并暂停');
    assert.match(await page.locator('.instruments-off .scope-settings-note').innerText(), /不会切断三台仪器的交流供电/);
    assert.match(await page.locator('.instruments-off .scope-settings-note').innerText(), /当前尚未配置/);
    await page.clock.install();
    await page.clock.pauseAt(new Date(Date.now() + 1000));
    await page.evaluate(() => {
      window.scopeFakeFrames = false;
      setInterval(() => {
        if (!scopeFakeFrames || !state.scope.socket || state.scope.socket.readyState !== 1) return;
        const source = document.createElement('canvas'); source.width = 320; source.height = 200;
        state.scope.pendingVideoFrame = new VideoFrame(source, { timestamp: performance.now() * 1000 });
        renderVideoFrame();
      }, 1000);
    });
    await page.locator('#scopeConnectBtn').click();
    await page.clock.runFor(10);
    assert.match(await page.locator('#scopeConnectBtn').innerText(), /断开/);
    assert.match(await page.locator('#scopeConnectionStatus').getAttribute('class'), /running/);
    assert.doesNotMatch(await page.locator('#scopeConnectionStatus').innerText(), /在线/);
    const connectedRequests = await page.evaluate(() => scopeRequests.length);
    await page.locator('#scopeExpandBtn').click();
    await page.clock.runFor(40);
    await page.locator('#scopeExpandBtn').click();
    await page.clock.runFor(40);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').at(-1).readyState), 1);
    assert.equal(await page.evaluate(() => scopeRequests.length), connectedRequests, 'Expansion must leave the active connection untouched');
    await page.evaluate(() => { state.scope.socket.deferClose = true; });
    await page.clock.runFor(4800);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length), 1, 'Do not reconnect before 5 seconds');
    await page.clock.runFor(300);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length), 2, 'Reconnect at 5 seconds even while heartbeats arrive');
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video')[0].readyState), 2, 'The new connection must not wait for the previous close handshake');
    await page.waitForFunction(() => state.scope.previewActive);
    assert.match(await page.locator('#scopeConnectionStatus').innerText(), /截图/);
    await page.evaluate(() => { scopeFakeFrames = true; });
    await page.clock.runFor(9 * 60 * 1000);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length), 2);
    assert.match(await page.locator('#scopeConnectionStatus').getAttribute('class'), /pass/);
    await page.evaluate(() => { scopeFakeFrames = false; });
    const lastFrameAge = await page.evaluate(() => performance.now() - state.scope.lastFrameAt);
    await page.clock.runFor(4800 - lastFrameAge);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length), 2);
    await page.clock.runFor(500);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length), 3, 'A video stall must reconnect within the first watchdog tick after 5 seconds');
    await page.evaluate(() => { scopeFakeFrames = true; });
    await page.clock.runFor(1100);
    const connectionsAfterStall = await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length);
    await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').at(-1).close());
    assert.match(await page.locator('#scopeConnectBtn').innerText(), /断开/);
    await page.clock.runFor(1100);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length), connectionsAfterStall + 1);
    await page.locator('#scopeConnectBtn').click();
    await page.clock.runFor(60000);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length), connectionsAfterStall + 1);
    await page.locator('#scopeConnectBtn').click();
    await page.clock.runFor(10);
    await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').at(-1).close());
    // Disconnect during backoff must cancel the pending reconnect too.
    await page.locator('#scopeConnectBtn').click();
    await page.clock.runFor(60000);
    assert.equal(await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length), connectionsAfterStall + 2);
    await page.evaluate(() => { scopeHeartbeatReply = false; });
    await page.locator('#scopeConnectBtn').click();
    await page.clock.runFor(5300);
    assert.ok((await page.evaluate(() => scopeSockets.filter((s) => new URL(s.url).pathname === '/video').length)) >= connectionsAfterStall + 4, 'A socket that is open but no longer responds must reconnect');
    await page.locator('#scopeConnectBtn').click();
    // Verify the optional BLE shutdown with a simulated connected ASC.
    await page.evaluate(() => {
      window.bleOffWrites = [];
      state.device = { gatt: { connected: true, disconnect() { this.connected = false; } } };
      state.chars.ctrl = { async writeValueWithResponse(value) { bleOffWrites.push(Array.from(new Uint8Array(value))); } };
      state.chars.status = { async readValue() { const bytes = new Uint8Array(64); bytes[0] = 1; return new DataView(bytes.buffer); } };
    });
    await page.clock.resume();
    // Stub only the network shutdown response; BLE goes through the real code.
    await page.evaluate(() => {
      window.sendInstrumentsOffCommand = async () => ({ results: [
        { instrument: 'generator', state: 'ok' },
        { instrument: 'supply', state: 'warning', settings: { timersOff: true } },
        { instrument: 'scope', state: 'ok' },
      ] });
    });
    await page.locator('#instrumentsOffBtn').click();
    await page.waitForFunction(() => !document.querySelector('#instrumentsOffBtn').disabled);
    assert.match(await page.locator('#instrumentsOffStatus').innerText(), /ASC：已确认断电/);
    const bleWrites = await page.evaluate(() => bleOffWrites);
    assert.equal(bleWrites.length, 1);
    assert.equal(bleWrites[0][1], 0x01);
    await page.reload();
    await checkFixedDefaults();
    assert.equal(await page.evaluate(() => scopeRequests.length), 0, 'Reload must not apply the defaults');
    for (const { channel, scaleVolts, offsetVolts } of fixedDefaults) {
      await page.locator(`#scopeCh${channel}ApplyBtn`).click();
      await page.waitForFunction((ch) => !document.getElementById(`scopeCh${ch}ApplyBtn`).disabled, channel);
      const command = await page.evaluate(() => scopeRequests.at(-1).command);
      assert.equal(command.type, 'apply');
      assert.equal(command.channel, channel);
      assert.equal(command.scaleVolts, scaleVolts);
      assert.equal(command.offsetVolts, offsetVolts);
    }
    await page.reload();
    await checkFixedDefaults();
    assert.equal(await page.evaluate(() => scopeRequests.length), 0);
    await page.locator('#languageSelect').selectOption('zh');
    assert.match(await page.locator('#scopeSettingsStatus').innerText(), /尚未写入仪器.*应用通道/);
    await page.locator('#scopeSettings').screenshot({ path: path.join(os.tmpdir(), 'asc-scope-fixed-defaults.png') });
    const beforePointChoice = await page.evaluate(() => scopeRequests.length);
    await page.locator('#scopeAcquisitionPoints').selectOption('100000');
    assert.equal(await page.evaluate(() => scopeRequests.length), beforePointChoice);
    await page.reload();
    assert.equal(await page.locator('#scopeAcquisitionPoints').inputValue(), 'four-cycles');
    assert.equal(await page.evaluate(() => scopeRequests.length), 0);
    await page.locator('#scopeAcquisitionPoints').selectOption('preserve');
    await page.reload();
    assert.equal(await page.locator('#scopeAcquisitionPoints').inputValue(), 'four-cycles');
    await page.locator('#scopeAcquisitionPoints').selectOption('10000');
    await page.reload();
    assert.equal(await page.locator('#scopeAcquisitionPoints').inputValue(), 'four-cycles');
    await page.locator('#scopeAcquisition').screenshot({ path: path.join(os.tmpdir(), 'asc-scope-10k-default.png') });
    await page.locator('.instruments-off').screenshot({ path: path.join(os.tmpdir(), 'asc-output-stop-label.png') });
    // Exercise the actual automation + register packet/write/readback path with a BLE fixture.
    await page.locator('#languageSelect').selectOption('zh');
    assert.match(await page.locator('.workflow-intro').innerText(), /只配置 CH1/);
    assert.equal(await page.locator('#autoStepCh0').count(), 0);
    assert.match(await page.locator('#autoStepCh1 strong').innerText(), /CH1/);
    for (const scenario of ['pass', 'value-mismatch', 'io-error', 'incomplete', 'reference-mismatch', 'write-error', 'readback-mismatch']) {
      const original = await page.evaluate((scenario) => {
        window.automationFixture = { scenario, requests: [], powerCommands: [] };
        const fixture = window.automationFixture;
        const memory = new Map(SIVY_REGISTER_EXPECTED);
        // Preserve reserved CTRL bits and prove no other channel is changed.
        for (const registers of CHANNEL_REGISTERS) memory.set(registers[0].addr, 0x00cf);
        fixture.original = Object.fromEntries(memory);
        fixture.memory = memory;
        for (const channel of [0, 2, 3]) {
          document.getElementById(`ch${channel}PgaGain`).value = '9';
          document.getElementById(`ch${channel}VthMv`).value = '64';
          document.getElementById(`ch${channel}WriteConfirm`).checked = false;
        }
        document.getElementById('ch1PgaGain').value = '8';
        document.getElementById('ch1VthMv').value = '128';
        state.bluetoothReady = true;
        state.device = { name: 'Sivy_offline', id: 'offline-fixture', gatt: { connected: true } };
        state.chars.ctrl = { async writeValueWithResponse(buffer) { fixture.powerCommands.push(Array.from(new Uint8Array(buffer))); } };
        state.chars.status = { async readValue() { return new DataView(new Uint8Array(64).buffer); } };
        state.chars.regReq = { async writeValueWithResponse(buffer) {
          const req = new DataView(buffer);
          const op = req.getUint8(1), addr = req.getUint16(4, true), value = req.getUint16(6, true), mask = req.getUint16(8, true);
          fixture.requests.push({ op, addr, value, mask });
          let actual = memory.get(addr) ?? 0;
          const failed = scenario === 'write-error' && op === REG.UPDATE_BITS && addr === 0x18;
          if (op === REG.UPDATE_BITS && !failed) { actual = (actual & ~mask) | (value & mask); memory.set(addr, actual); }
          if (scenario === 'readback-mismatch' && op === REG.READ && addr === 0x16) actual ^= 0x0100;
          const reply = new DataView(buffer.slice(0));
          reply.setUint8(3, failed ? 4 : REG.OK);
          reply.setUint16(6, actual, true);
          queueMicrotask(() => onRegRsp(parseRegRsp(reply)));
        } };
        window.runSivySnapshot = async () => ({
          totalCount: SIVY_REGISTER_EXPECTED.size - (scenario === 'incomplete' ? 1 : 0),
          status: scenario === 'io-error' ? SIVY_TEST.IO_ERROR : scenario === 'value-mismatch' ? SIVY_TEST.MISMATCH : SIVY_TEST.PASS,
          matchCount: scenario === 'value-mismatch' ? 28 : 29, mismatchCount: scenario === 'value-mismatch' ? 1 : 0,
          ioErrorCount: scenario === 'io-error' ? 1 : 0, referenceOutOfSync: scenario === 'reference-mismatch',
        });
        syncAutomationControls();
        return fixture.original;
      }, scenario);
      await page.locator('#autoRunBtn').click();
      await page.waitForFunction(() => !state.autoTest.running);
      const result = await page.evaluate(() => ({
        requests: automationFixture.requests, memory: Object.fromEntries(automationFixture.memory),
        overall: document.getElementById('autoOverallStatus').className,
        step: document.getElementById('autoStepCh1').className, progress: document.getElementById('autoProgress').value,
        pga: document.getElementById('ch1PgaGain').value, threshold: document.getElementById('ch1VthMv').value,
        otherControls: [0, 2, 3].map((channel) => [document.getElementById(`ch${channel}PgaGain`).value, document.getElementById(`ch${channel}VthMv`).value, document.getElementById(`ch${channel}WriteConfirm`).checked]),
      }));
      for (const addr of [0x0e, 0x10, 0x12, 0x14, 0x1e, 0x20, 0x22, 0x24, 0x26, 0x28, 0x2a, 0x2c]) assert.equal(result.memory[addr], original[addr], `${scenario}: unrelated register ${addr}`);
      assert.deepEqual(result.otherControls, [['9', '64', false], ['9', '64', false], ['9', '64', false]], scenario);
      if (['io-error', 'incomplete', 'reference-mismatch'].includes(scenario)) {
        assert.deepEqual(result.requests, [], scenario);
        assert.match(result.overall, /fail/);
        assert.match(await page.locator('#autoCh1Status').getAttribute('class'), /blocked/);
      } else {
        assert.ok(result.requests.every((req) => [0x16, 0x18, 0x1a, 0x1c].includes(req.addr)), scenario);
        if (scenario === 'write-error') {
          assert.deepEqual(result.requests.map((req) => req.addr), [0x16, 0x18]);
          assert.match(result.overall, /fail/);
        } else {
          assert.deepEqual(result.requests.map((req) => req.addr), [0x16, 0x18, 0x1a, 0x1c, 0x16, 0x18, 0x1a, 0x1c]);
          assert.equal(result.requests[0].value, 0x040d);
          assert.equal(result.memory[0x16] & 0x00c2, original[0x16] & 0x00c2);
          if (scenario === 'readback-mismatch') assert.match(result.overall, /fail/);
          else {
            assert.match(result.overall, scenario === 'pass' ? /pass/ : /warn/);
            assert.match(result.step, /pass/);
            assert.equal(result.progress, 3);
            assert.equal(result.pga, '3');
            assert.equal(result.threshold, '32');
            assert.match(await page.locator('#autoOverallStatus').innerText(), /CH1 阈值 32 mV/);
          }
        }
      }
    }
    await page.locator('#languageSelect').selectOption('en');
    assert.equal(await page.locator('#autoStepCh1 strong').innerText(), 'Configure CH1 and verify readback');
    assert.match(await page.locator('.workflow-intro').innerText(), /only CH1/);
    assert.doesNotMatch(await page.locator('.workflow-intro').innerText(), /CH0/);
    assert.deepEqual(errors, []);
    console.log('PASS: CH1 automation register packets/readback, CH0/CH2/CH3 preservation, warning and failure guards; four scope channels, readback, units, validation, access key, BLE independence, localization, mobile layout, expanded view and reconnect.');
    console.log(`Desktop screenshot: ${screenshot}`);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; }).finally(() => server.close());
