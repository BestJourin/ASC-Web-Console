// Offline regression. No BLE or instrument request leaves the mocked browser.
const assert = require('node:assert/strict');
const path = require('node:path');
const { EventEmitter, on } = require('node:events');
const { chromium } = require('playwright');
const root = path.resolve(__dirname, '..');
const site = 'http://127.0.0.1:8000';

async function fixture(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const emitter = new EventEmitter();
  const inbox = on(emitter, 'command', { signal: AbortSignal.timeout(40000) });
  let socket;
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    if (url.pathname === '/') {
      return route.fulfill({ path: path.join(root, 'index.html') });
    }
    return route.fulfill({ path: path.join(root, url.pathname.slice(1)) });
  });
  await page.routeWebSocket('**/*', route => {
    if (new URL(route.url()).pathname !== '/generator-sweep') return route.close();
    socket = route;
    route.onMessage(value => emitter.emit('command', JSON.parse(String(value))));
  });
  await page.addInitScript(() => localStorage.setItem('sivy-asc-console-language', 'zh'));
  await page.goto(site);
  await page.evaluate(() => {
    state.server = { connected: true }; state.chars.regReq = {};
    window.sweepReads = []; window.sweepWrites = [];
    const registers = new Map([[0x0e, 0x080d], [0x16, 0x100d], [0x1e, 0x200d], [0x26, 0x300d], [0x00, 12], [0x02, 0], [0x38, 0x36db]]);
    sendRegReq = async ({ op, addr }) => {
      if (op !== REG.READ) { sweepWrites.push({ op, addr }); throw new Error('Unexpected chip write'); }
      sweepReads.push(addr); return { status: REG.OK, value: registers.get(addr) };
    };
    setConnected(true); window.generatorSweepControls.syncControls();
  });
  return { page, errors,
    async next(type) { const { value: [command] } = await inbox.next(); assert.equal(command.type, type); return command; },
    reply(state, extra = {}) { socket.send(JSON.stringify({ type: 'generator-sweep', state, savedPath: 'E:\runs\sweep_mock', ...extra })); },
    async close() { await inbox.return(); await page.close(); } };
}

async function amplitudeBoundary(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    assert.equal(await page.locator('#generatorSweepStart').isDisabled(), true);
    assert.match(await page.locator('#generatorSweepWiring').textContent(), /CH3.*UP.*CH4.*DP/);
    assert.match(await page.locator('#generatorSweepPlan').textContent(), /共 10 档/);
    await page.locator('#generatorSweepReady').check(); await page.locator('#generatorSweepStart').click();
    const start = await t.next('start');
    assert.equal(start.settings.axis, 'amplitude'); assert.equal(start.settings.spacing, 'linear');
    assert.equal(start.settings.start, 1); assert.equal(start.settings.end, .1); assert.equal(start.settings.step, .1);
    assert.equal(start.settings.repeats, 2); assert.equal(start.settings.failureConfirmations, 2);
    assert.deepEqual(start.scope.channels.map(ch => ch.channel), [1, 2, 3, 4]);
    assert.equal(start.chip.chipChannel, 1);
    t.reply('ready', { total: 10, plan: Array(10).fill(0) });
    const first = await t.next('step'); assert.equal(first.index, 1);
    t.reply('point-saved', { completed: 1, point: { index: 1, frequencyHz: 1000, amplitudeVpp: 1, actualDifferentialVpp: .98, upCount: 20, downCount: 20, verdict: 'normal' } });
    const second = await t.next('step'); assert.equal(second.index, 2);
    assert.deepEqual(first.chip, start.chip); assert.deepEqual(second.chip, start.chip);
    t.reply('point-saved', { completed: 2, shouldStop: true, point: { index: 2, frequencyHz: 1000, amplitudeVpp: .9, actualDifferentialVpp: .88, upCount: 0, downCount: 0, verdict: 'no-pulses', reason: 'Confirmed zero pulses' }, summary: { boundaryFound: true, boundary: { bracket: [1, .9] }, message: 'Boundary 1 to 0.9 Vpp' } });
    await t.next('finish'); t.reply('complete', { generatorRestored: true });
    await page.waitForFunction(() => !window.generatorSweepControls.running());
    assert.equal(await page.locator('#generatorSweepRows tr').count(), 2);
    assert.match(await page.locator('#generatorSweepRows').textContent(), /20 \/ 20正常.*0 \/ 0无脉冲/);
    assert.match(await page.locator('#generatorSweepStatus').textContent(), /已确认脉冲边界.*发生器已恢复/);
    assert.equal((await page.evaluate(() => sweepReads)).length, 12);
    assert.deepEqual(await page.evaluate(() => sweepWrites), []);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}

async function frequencyPercentAndStop(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#generatorSweepAxis').selectOption('frequency');
    await page.locator('#generatorSweepSpacing').selectOption('percent');
    await page.locator('#generatorSweepEndValue').fill('4000');
    await page.locator('#generatorSweepPercent').fill('100');
    assert.equal(await page.locator('#generatorSweepStart').isDisabled(), true);
    assert.match(await page.locator('#generatorSweepPlan').textContent(), /1,000.*2,000.*4,000/);
    await page.locator('#generatorSweepPercent').fill('50');
    assert.match(await page.locator('#generatorSweepPlan').textContent(), /1,000.*1,500.*2,250.*3,375.*4,000/);
    await page.locator('#generatorSweepReady').check(); await page.locator('#generatorSweepStart').click();
    const start = await t.next('start'); assert.equal(start.settings.axis, 'frequency'); assert.equal(start.settings.percent, 50);
    t.reply('ready', { total: 5 });
    await t.next('step'); await page.locator('#generatorSweepStop').click();
    t.reply('point-saved', { completed: 1, point: { index: 1, frequencyHz: 1000, amplitudeVpp: 1, actualDifferentialVpp: 1, upCount: 8, downCount: 8, verdict: 'normal' } });
    const abort = await t.next('abort'); assert.match(abort.reason, /用户停止/);
    t.reply('aborted', { generatorRestored: false, restorationError: 'mock readback mismatch' });
    await page.waitForFunction(() => !window.generatorSweepControls.running());
    assert.match(await page.locator('#generatorSweepStatus').textContent(), /已停止.*恢复失败.*mock readback mismatch/);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}

async function customSequenceAndLanguage(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#generatorSweepSpacing').selectOption('custom');
    await page.locator('#generatorSweepValues').fill('1，0.2,0.7,0.05');
    assert.match(await page.locator('#generatorSweepPlan').textContent(), /共 4 档/);
    await page.locator('#generatorSweepReady').check(); await page.locator('#generatorSweepStart').click();
    const start = await t.next('start'); assert.deepEqual(start.settings.values, [1, .2, .7, .05]);
    t.reply('ready', { total: 2 }); await t.next('step');
    t.reply('point-saved', { completed: 1, point: { index: 1, frequencyHz: 1000, amplitudeVpp: 1, verdict: 'unresolved', reason: 'Insufficient sample rate' }, summary: { scannedPoints: 1, plannedPoints: 2, unresolvedPoints: 1 } });
    const second = await t.next('step'); assert.equal(second.index, 2, 'An unresolved record must not imply a confirmed boundary');
    t.reply('point-saved', { completed: 2, point: { index: 2, frequencyHz: 1000, amplitudeVpp: .2, verdict: 'normal', upCount: 10, downCount: 10 }, summary: { scannedPoints: 2, plannedPoints: 2, unresolvedPoints: 1 } });
    await t.next('finish'); t.reply('complete', { generatorRestored: true });
    await page.waitForFunction(() => !window.generatorSweepControls.running());
    await page.locator('#languageSelect').selectOption('en');
    assert.match(await page.locator('#generatorSweepTitle').textContent(), /Pulse-output boundary/);
    assert.match(await page.locator('#generatorSweepNav').textContent(), /Pulse boundary sweep/);
    assert.match(await page.locator('#generatorSweepRows').textContent(), /Unresolved/);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}

async function firstPointFailureAndProgress(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#generatorSweepReady').check(); await page.locator('#generatorSweepStart').click();
    await t.next('start'); t.reply('ready', { total: 10, generatorSweepSupported: true });
    await t.next('step');
    t.reply('progress', { stage: 'settling', index: 1, remainingSeconds: .2 });
    await page.waitForFunction(() => document.querySelector('#generatorSweepStatus').textContent.includes('等待发生器稳定'));
    t.reply('progress', { stage: 'exporting', index: 1, channel: 3, pointsReceived: 10000 });
    await page.waitForFunction(() => document.querySelector('#generatorSweepStatus').textContent.includes('CH3') && document.querySelector('#generatorSweepStatus').textContent.includes('10,000'));
    t.reply('point-saved', { completed: 1, shouldStop: true,
      point: { index: 1, value: 1, frequencyHz: 1000, amplitudeVpp: 1, verdict: 'no-pulses', upCount: 0, downCount: 0 },
      summary: { scannedPoints: 1, plannedPoints: 10, firstFailure: { index: 1, value: 1 }, boundary: { bracket: null } } });
    await t.next('finish'); t.reply('complete', { generatorRestored: true });
    await page.waitForFunction(() => !window.generatorSweepControls.running());
    assert.match(await page.locator('#generatorSweepStatus').textContent(), /已确认脉冲异常，扫描已停止/);
    assert.doesNotMatch(await page.locator('#generatorSweepStatus').textContent(), /已确认脉冲边界/);
    assert.match(await page.locator('#generatorSweepBoundary').textContent(), /缺少相邻正常档/);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}

async function frequencyRange(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#generatorSweepFixedFrequency').fill('2000000');
    await page.locator('#generatorSweepAxis').selectOption('frequency');
    await page.locator('#generatorSweepStartValue').fill('2000000');
    await page.locator('#generatorSweepEndValue').fill('50000000');
    await page.locator('#generatorSweepStep').fill('12000000');
    assert.match(await page.locator('#generatorSweepPlan').textContent(), /共 5 档.*2,000,000.*50,000,000/);
    assert.equal(await page.locator('#generatorSweepStartValue').getAttribute('max'), '50000000');
    assert.equal(await page.locator('#generatorSweepEndValue').getAttribute('max'), '50000000');
    assert.equal(await page.locator('#generatorSweepFixedFrequency').getAttribute('max'), '50000000');
    await page.locator('#generatorSweepReady').check(); await page.locator('#generatorSweepStart').click();
    const start = await t.next('start');
    assert.equal(start.settings.fixedFrequencyHz, 2000000);
    assert.equal(start.settings.start, 2000000); assert.equal(start.settings.end, 50000000);
    t.reply('ready', { total: 1, generatorSweepSupported: true }); await t.next('step');
    t.reply('point-saved', { completed: 1, point: { index: 1, value: 2000000, frequencyHz: 2000000, amplitudeVpp: 1, verdict: 'unresolved', upCount: 0, downCount: 0 } });
    await t.next('finish'); t.reply('complete', { generatorRestored: true });
    await page.waitForFunction(() => !window.generatorSweepControls.running());
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}

async function invalidDigitalRange(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#generatorSweepCaptureSettings > summary').click();
    await page.locator('#generatorSweepCh3Scale').fill('.1');
    await page.locator('#generatorSweepCh3Offset').fill('0');
    await page.locator('#generatorSweepReady').check(); await page.locator('#generatorSweepStart').click();
    assert.match(await page.locator('#generatorSweepStatus').textContent(), /CH3.*量程未覆盖脉冲高低判据/);
    assert.equal(await page.evaluate(() => window.generatorSweepControls.running()), false);
    assert.deepEqual(await page.evaluate(() => sweepReads), [], 'A bad digital range must reject before chip reads or a start request');
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    if (process.env.SWEEP_UI_CASE === 'frequency-range') { await frequencyRange(browser); console.log('PASS sweep UI frequency range: 2 MHz start, 50 MHz endpoint and fixed frequency above 1 MHz'); }
    else if (process.env.SWEEP_UI_CASE === 'digital-range') { await invalidDigitalRange(browser); console.log('PASS sweep UI digital range: clipped threshold span rejected before start'); }
    else { await amplitudeBoundary(browser); await frequencyPercentAndStop(browser); await customSequenceAndLanguage(browser); await firstPointFailureAndProgress(browser); await frequencyRange(browser); await invalidDigitalRange(browser); console.log('PASS sweep UI: boundary and first-point failure, percent/custom plans, unresolved continuation, read-only chip checks, stop, restoration failure, progress, 50 MHz and digital range'); }
  }
  finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
