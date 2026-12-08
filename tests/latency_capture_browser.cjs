const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const server = http.createServer((request, response) => {
  const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
  const file = path.resolve(root, `.${pathname === '/' ? '/index.html' : pathname}`);
  if (!file.startsWith(root + path.sep)) { response.writeHead(403).end(); return; }
  fs.readFile(file, (error, data) => {
    if (error) { response.writeHead(404).end(); return; }
    response.writeHead(200, { 'Content-Type': { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html' }[path.extname(file)] || 'application/octet-stream' }).end(data);
  });
});

(async () => {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    await page.waitForSelector('#scopeCaptureType');
    assert.equal(await page.evaluate(() => {
      const pga = document.querySelector('#scopeAnalogMonitor');
      const config = document.querySelector('.channel-control-panel');
      return Boolean(pga.compareDocumentPosition(config) & Node.DOCUMENT_POSITION_FOLLOWING);
    }), true);
    assert.equal(await page.locator('#scopeCaptureType').inputValue(), 'threshold');
    assert.equal(await page.locator('#scopeCaptureSaveBtn').isDisabled(), true);
    await page.locator('#scopeCaptureType').selectOption('demo');
    assert.equal(await page.locator('#scopeCaptureSaveBtn').isEnabled(), true);
    assert.equal(await page.locator('#scopeLatencyOptions').isHidden(), true);
    assert.equal(await page.locator('#scopeAnalogMonitor').isVisible(), true);
    assert.equal(await page.locator('#scopeAnalogApplyBtn').isDisabled(), true);
    await page.evaluate(() => { document.querySelector('#scopeToutSelect').value = '5'; document.querySelector('#scopeSamplePd').value = '1'; });
    const registers = await page.evaluate(async () => {
      state.server = { connected: true };
      state.chars.regReq = {};
      const memory = new Map([[0x00, 0x000c], [0x02, 0x0040], [0x16, 0x010d]]);
      const writes = [];
      sendRegReq = async (request) => {
        if (request.op === REG.READ) return { status: REG.OK, value: memory.get(request.addr) };
        writes.push({ addr: request.addr, mask: request.mask, value: request.value });
        memory.set(request.addr, (memory.get(request.addr) & ~request.mask) | (request.value & request.mask));
        return { status: REG.OK, value: memory.get(request.addr) };
      };
      await applyScopeAnalogMonitor();
      const enabled = [memory.get(0x00), memory.get(0x02)];
      document.querySelector('#scopePgaGainSelect').value = '5';
      await applyScopePgaGain();
      const gainReadback = memory.get(0x16);
      const pga = await readPgaCaptureSettings();
      document.querySelector('#scopeToutSelect').value = '0';
      document.querySelector('#scopeSamplePd').value = '0';
      await applyScopeAnalogMonitor();
      return { enabled, restored: [memory.get(0x00), memory.get(0x02)], gainReadback, pga, writes };
    });
    assert.deepEqual(registers.enabled, [0xa00c, 0x0840]);
    assert.deepEqual(registers.restored, [0x000c, 0x0040]);
    assert.equal(registers.gainReadback, 0x0115);
    assert.equal(registers.pga.gainCode, 5);
    assert.deepEqual(registers.writes.map(({ addr, mask }) => [addr, mask]),
      [[0, 0xe000], [2, 0xba00], [0x16, 0x003c], [0, 0xe000], [2, 0x0800]]);
    const monitorChannels = await page.evaluate(async () => {
      const results = [];
      let globals = [0x000c, 0xb240];
      const writes = [];
      sendRegReq = async request => {
        const index = request.addr === 0 ? 0 : 1;
        if (request.op !== REG.READ) {
          writes.push({ addr: request.addr, mask: request.mask });
          globals[index] = (globals[index] & ~request.mask) | (request.value & request.mask);
        }
        return { status: REG.OK, value: globals[index] };
      };
      for (const channel of [0, 1, 2, 3]) {
        document.querySelector('#scopeToutSelect').value = String(4 + channel);
        document.querySelector('#scopeSamplePd').value = String(channel % 2);
        await applyScopeAnalogMonitor();
        results.push({ channel: (globals[0] >>> 13) - 4, samplePd: (globals[1] >>> 11) & 1, globals: [...globals] });
      }
      return { results, writes };
    });
    for (const record of monitorChannels.results) {
      assert.equal(record.samplePd, record.channel % 2);
      assert.equal(record.globals[0] & 0x1fff, 0x000c);
      assert.equal(record.globals[1] & 0xb200, 0);
      assert.equal(record.globals[1] & ~0xba00, 0x0040);
    }
    assert.deepEqual(monitorChannels.results.map(item => item.channel), [0, 1, 2, 3]);
    assert.equal(monitorChannels.writes.length, 8);
    await page.locator('#scopeCaptureType').selectOption('pga');
    assert.match(await page.locator('#scopeCaptureHelp').textContent(), /pga_CH1_G3/);
    assert.equal(await page.locator('#scopeCaptureSaveBtn').isEnabled(), true);
    assert.equal(await page.locator('#scopeCaptureFolderBtn').isDisabled(), true);
    await page.locator('#scopeCaptureType').selectOption('latency');
    assert.equal(await page.locator('#scopeLatencyOptions').isVisible(), true);
    assert.equal(await page.locator('#scopeAnalogMonitor').isVisible(), true);
    assert.equal(await page.locator('#scopeCaptureFolderBtn').isDisabled(), true);
    assert.equal(await page.locator('#scopeCaptureSaveBtn').isEnabled(), true);
    assert.equal(await page.locator('#scopeLatencyFrequencyMHz').inputValue(), '2.5');
    assert.equal(await page.locator('#scopeLatencyAmplitudeVpp').inputValue(), '2');
    assert.equal(await page.locator('#scopeLatencyThresholdMv').inputValue(), '1248');
    await page.locator('#scopeLatencyThresholdMv').fill('1200');
    assert.equal(await page.locator('#scopeLatencyThresholdMv').inputValue(), '1200');
    assert.match(await page.locator('#scopeCaptureHelp').textContent(), /CH1−CH2/);
    assert.match(await page.locator('#scopeCaptureHelp').textContent(), /latency_2p5MHz_2Vpp_1248mV_1/);
    assert.equal(await page.locator('#scopeReanalyzeName').getAttribute('placeholder'), '例如 latency_2p5MHz_2Vpp_1248mV_1');
    assert.deepEqual(errors, []);
    process.stdout.write('Latency capture UI selection: OK\n');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((error) => { console.error(error); server.close(); process.exitCode = 1; });
