// Offline regression: HTTP, WebSocket and chip BLE are simulated; no hardware I/O.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const site = 'http://127.0.0.1:8000';
const gainValues = [.5, 2 / 3, .8, 1, 4 / 3, 2, 8 / 3, 4, .25, 1 / 3, .4, .5, 2 / 3, 1, 4 / 3, 2];
function summary(code) {
  const signal = { meanVolts: 2.5, acRmsVolts: .003 + code * .00001,
    withinBlockAcRmsVolts: .002, betweenBlockMeanRmsVolts: .001, rawVppVolts: .02, constant: false };
  return { measurementMode: 'vout', inputCondition: 'periodic-input', blockCount: 1,
    timing: { observationDurationSeconds: .0099999, recordDurationSeconds: .01, blockCount: 1 },
    signals: Object.fromEntries(['vp', 'vn', 'differential', 'commonMode', 'vout'].map(key => [key, { ...signal }])),
    resolution: { pulseDetectionApplicable: false }, scopeModeNormal: true,
    voutRepeatability: { status: 'available', withinPhaseRmsVolts: .001, completeCycles: 9,
      scopeModeNormal: true, measurementQualified: true } };
}
async function fixture(browser, options = {}) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
  const errors = [], commands = [], results = [], commandWaiters = [];
  const channel = options.channel ?? 1;
  let socket, lastGain = null, activeBlocks = 0, heldCapture = null;
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    return url.origin === site ? route.fulfill({ path: path.join(root, url.pathname.slice(1) || 'index.html') }) : route.abort();
  });
  await page.addInitScript(() => localStorage.setItem('sivy-asc-console-language', 'zh'));
  const batchState = () => ({ completedGains: results.length, totalGains: 16,
    currentGainCode: lastGain, results, restoration: { status: 'pending' }, status: 'running' });
  const reply = (state, extra = {}) => socket.send(JSON.stringify({ type: 'quiet-noise', state,
    savedPath: 'E:\runs\pga_noise_test', runName: 'pga_noise_test', completed: 0, total: activeBlocks,
    quietNoiseSmallSignalSupported: true, quietNoisePeriodicInputSupported: true, quietNoiseAutoMonitorSupported: !options.legacy, quietNoiseExplicitTimebaseSupported: !options.legacy, quietNoiseVoutSupported: true,
    quietNoisePgaSweepSupported: !options.legacy, pgaSweep: batchState(), ...extra }));
  await page.routeWebSocket('**/*', route => {
    if (new URL(route.url()).pathname !== '/quiet-noise') { errors.push('Unexpected instrument endpoint: ' + new URL(route.url()).pathname); route.close(); return; }
    socket = route;
    route.onMessage(async payload => {
      const command = JSON.parse(String(payload));
      commands.push(command);
      try {
        if (command.type === 'capabilities') { reply('capabilities'); }
        else if (command.type === 'start') { activeBlocks = command.settings.blocks; reply('ready'); }
        else if (command.type === 'gain-start') { lastGain = command.gainCode; reply('gain-ready'); }
        else if (command.type === 'capture') {
          if (options.holdCapture && lastGain === 0 && command.index === 1) {
            heldCapture = command;
            for (const waiter of commandWaiters.splice(0)) waiter();
            return;
          }
          if (options.captureError && lastGain === 0) {
            await page.evaluate(() => { window.pgaRestoreStage = true; });
            reply('error', { message: 'simulated acquisition failure' });
          } else reply('block-saved', { index: command.index, completed: command.index, summary: summary(lastGain) });
        } else if (command.type === 'gain-finish') {
          const result = { gainCode: lastGain, nominalGain: gainValues[lastGain], status: 'complete',
            folder: 'gain_' + lastGain, completedBlocks: activeBlocks, summary: summary(lastGain),
            blockResults: Array.from({ length: activeBlocks }, (_, i) => ({ index: i + 1, meanVolts: 2.5, acRmsVolts: .003, rawVppVolts: .02,
              preview: { source: 'real-RAW-minmax-decimation', maxPoints: 240, points: [
                { timeSeconds: -.005, volts: 2.5 + i * .001 },
                { timeSeconds: 0, volts: 2.51 + i * .001 },
                { timeSeconds: .0049999, volts: 2.49 + i * .001 }] } })) };
          if (options.unavailableRepeatability && lastGain === 0) {
            result.summary.voutRepeatability = { status: 'unavailable', withinPhaseRmsVolts: null,
              scopeModeNormal: false, measurementQualified: false };
            result.summary.scopeModeNormal = false;
            result.withinPhaseRmsVolts = null;
            result.scopeModeNormal = false;
          }
          results.push(result);
          if (lastGain === 15) await page.evaluate(() => { window.pgaRestoreStage = true; });
          reply('gain-complete', { completed: activeBlocks });
        } else if (command.type === 'finish') {
          reply('complete', { pgaSweep: { ...batchState(), status: 'complete', restoration: command.restoration } });
        } else if (command.type === 'abort') {
          reply('aborted', { pgaSweep: { ...batchState(), status: 'aborted', restoration: command.restoration } });
        } else throw new Error('Unexpected protocol command ' + command.type);
      } catch (error) { errors.push(error.message); }
    });
  });
  await page.goto(site);
  await page.evaluate(({ channel, options }) => {
    state.server = { connected: true }; state.chars.regReq = {};
    window.pgaWrites = []; window.pgaReads = []; window.pgaRestoreStage = false;
    window.pgaRegisters = new Map([[0x0e, 0x01cd], [0x16, 0x04cd], [0x1e, 0x02cd], [0x26, 0x03cd],
      [0x00, options.monitorReady ? ((4 + channel) << 13) | 0x100c : 0x100c], [0x02, options.monitorReady ? 0x4805 : 0xf205], [0x38, 0x36db]]);
    window.pgaOriginal = Array.from(window.pgaRegisters.entries());
    sendRegReq = async command => {
      if (command.op === REG.READ) { window.pgaReads.push(command); return { status: REG.OK, value: window.pgaRegisters.get(command.addr) }; }
      window.pgaWrites.push(command);
      if (command.op !== REG.UPDATE_BITS || !((command.mask === 0x003c && command.addr === [0x0e,0x16,0x1e,0x26][channel]) || (command.mask === 0xba00 && command.addr === 2) || (command.mask === 0xe000 && command.addr === 0))) throw new Error('Unexpected unmasked chip write');
      const monitor = command.addr === 0 || command.addr === 2;
      if (monitor && options.holdMonitor && !window.pgaMonitorHeld) { window.pgaMonitorHeld = true; await new Promise(resolve => { window.pgaMonitorRelease = resolve; }); }
      if (monitor && options.monitorWriteError && !window.pgaMonitorFailed) { window.pgaMonitorFailed = true; throw new Error('simulated monitor write failure'); }
      if (monitor && options.monitorMismatch && !window.pgaMonitorFailed) { window.pgaMonitorFailed = true; return { status: REG.OK, value: window.pgaRegisters.get(command.addr) }; }
      if (!monitor && window.pgaRestoreStage && options.holdRestore) {
        window.pgaRestoreWaiting = true; await new Promise(resolve => { window.pgaRestoreRelease = resolve; });
      }
      if (!monitor && window.pgaRestoreStage && options.restoreError) throw new Error('simulated restore rejection');
      const code = (command.value >> 2) & 15;
      if (!(options.mismatchGain && !monitor && code === 2 && !window.pgaRestoreStage)) {
        const before = window.pgaRegisters.get(command.addr);
        window.pgaRegisters.set(command.addr, (before & ~command.mask) | (command.value & command.mask));
      }
      return { status: REG.OK, value: window.pgaRegisters.get(command.addr) };
    };
    setConnected(true);
  }, { channel, options });
  await page.locator('#quietNoiseChipChannel').selectOption(String(channel));
  await page.locator('#quietNoiseNav').click();
  return { page, errors, commands, results, reply,
    async start(blocks = 1) {
      if (blocks !== null) await page.locator('#quietNoisePgaBlocks').fill(String(blocks));
      await page.locator('#quietNoisePgaSettle').fill('0');
      await page.locator('#quietNoiseInputConfirmed').check();
      await page.locator('#quietNoisePgaStart').click();
      await page.waitForFunction(() => window.quietNoiseControls.running() || document.getElementById('quietNoiseStatus').classList.contains('fail'));
      if (commands.length === 0 && !await page.evaluate(() => window.quietNoiseControls.running())) {
        throw new Error('Batch did not start: ' + await page.locator('#quietNoiseStatus').textContent());
      }
    },
    async done() { await page.waitForFunction(() => !window.quietNoiseControls.running(), null, { timeout: 15000 }); },
    async captureWaiting() {
      if (heldCapture) return;
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('No held RAW capture arrived')), 10000);
        commandWaiters.push(() => { clearTimeout(timer); resolve(); });
      });
    },
    async releaseCapture() {
      assert.ok(heldCapture, 'A record should be waiting for the stop test');
      await page.evaluate(() => { window.pgaRestoreStage = true; });
      reply('block-saved', { index: heldCapture.index, completed: heldCapture.index, summary: summary(lastGain) });
      heldCapture = null;
    },
    async close() { await page.close(); } };
}
async function assertRestored(t, expectedWrites = undefined) {
  const outcome = await t.page.evaluate(() => ({ original: window.pgaOriginal,
    current: Array.from(window.pgaRegisters.entries()), writes: window.pgaWrites }));
  const original = new Map(outcome.original);
  const channel = t.commands.find(command => command.type === 'start')?.chipChannel ?? 1;
  original.set(0, (original.get(0) & ~0xe000) | ((4 + channel) << 13));
  original.set(2, (original.get(2) & ~0xba00) | 0x0800);
  assert.deepEqual(outcome.current, [...original], 'Original gain and unrelated registers restored; verified monitor remains enabled');
  outcome.gainWrites = outcome.writes.filter(command => command.mask === 0x003c);
  if (expectedWrites !== undefined) assert.equal(outcome.gainWrites.length, expectedWrites);
  assert.deepEqual(t.errors, []);
  return outcome;
}
async function discoverableAndAllGains(browser) {
  const t = await fixture(browser);
  try {
    const { page } = t;
    assert.equal(await page.locator('#quietNoisePgaStart').isVisible(), true);
    assert.equal(await page.locator('#quietNoisePgaBlocks').inputValue(), '3');
    assert.equal(await page.locator('#quietNoiseInputAmplitude').inputValue(), '1');
    assert.equal(await page.locator('#quietNoiseInputConditionField').isVisible(), true);
    assert.equal(await page.locator('#quietNoiseInputCondition').inputValue(), 'periodic-input');
    assert.match(await page.locator('#quietNoiseInputCondition option[value="periodic-input"]').textContent(), /正常信号输入.*1 Vpp.*1 kHz/);
    assert.equal(await page.locator('#quietNoiseInputCondition').isEnabled(), true);
    assert.equal(await page.locator('#quietNoiseInputCondition option[value="quiet"]').evaluate(option => option.disabled), true);
    assert.doesNotMatch(await page.locator('#quietNoiseConfirmText').textContent(), /小信号|小输入|小三角|P\/N处于相同|2.7/);
    assert.match(await page.locator('#quietNoiseMode option[value="vout"]').textContent(), /VDIFF/);
    assert.doesNotMatch(await page.locator('#quietNoiseIntro').textContent(), /小信号|小三角|小周期|零输入/);
    assert.doesNotMatch(await page.locator('#quietNoisePgaControls').textContent(), /小信号|小三角|小周期|每档 10|每档10/);
    assert.equal(await page.locator('#quietNoisePgaSettle').inputValue(), '1');
    assert.equal(await page.locator('#quietNoisePgaStart').isDisabled(), true);
    await page.locator('#quietNoiseMode').selectOption('events');
    assert.equal(await page.locator('#quietNoisePgaStart').isVisible(), false);
    await page.locator('#quietNoiseMode').selectOption('vout');
    await page.locator('#quietNoiseScopeSettings > summary').click();
    await page.locator('#quietNoiseTimebaseMs').fill('.123');
    await t.start(null); await t.done();
    const start = t.commands.find(command => command.type === 'start');
    assert.deepEqual(start.pgaSweep, { gainCodes: Array.from({ length: 16 }, (_, i) => i), settleSeconds: 0 });
    assert.equal(start.settings.blocks, 3); assert.equal(start.settings.measurementMode, 'vout');
    assert.equal(start.scope.timebaseSeconds,.000123,'All 16 gains use the exact selected timebase');
    assert.ok(Math.abs(start.settings.windowSeconds-.00123)<1e-15);
    assert.equal(t.commands[0].type, 'capabilities');
    assert.equal(start.settings.voutSamplePd, 1);
    assert.equal(start.monitorPreparation.status, 'verified');
    assert.equal(start.monitorPreparation.autoConfigured, true);
    assert.equal(start.monitorPreparation.restorePolicy, 'keep-monitor-enabled');
    assert.equal(start.monitorPreparation.initialChip.glbCtrl1, 0xf205);
    assert.equal(start.monitorPreparation.preparedChip.glbCtrl1, 0x4805);
    assert.deepEqual(start.chip, start.monitorPreparation.preparedChip);
    assert.equal(start.settings.inputCondition, 'periodic-input');
    assert.equal(start.settings.inputAmplitudeVpp, 1); assert.equal(start.settings.inputFrequencyHz, 1000);
    assert.deepEqual(t.commands.filter(c => c.type === 'gain-start').map(c => c.gainCode), Array.from({ length: 16 }, (_, i) => i));
    assert.equal(t.commands.filter(c => c.type === 'capture').length, 48);
    assert.equal(t.commands.filter(c => c.type === 'gain-finish').length, 16);
    const finish = t.commands.find(c => c.type === 'finish');
    assert.equal(finish.restoration.status, 'restored');
    assert.equal(finish.restoration.chip.ch1Ctrl, 0x04cd);
    const outcome = await assertRestored(t, 17);
    assert.ok(outcome.gainWrites.every(c => c.addr === 0x16 && c.mask === 0x003c));
    assert.deepEqual(outcome.writes.slice(0, 2).map(c => ({ addr:c.addr,mask:c.mask,value:c.value })), [{addr:2,mask:0xba00,value:0x0800},{addr:0,mask:0xe000,value:5 << 13}]);
    assert.deepEqual(outcome.gainWrites.slice(0, 16).map(c => c.value >> 2), Array.from({ length: 16 }, (_, i) => i));
    assert.equal(await page.locator('#quietNoisePgaResults tbody tr').count(), 16);
    assert.equal(await page.locator('#quietNoisePgaWaveforms svg').count(), 16);
    assert.equal(await page.locator('#quietNoisePgaWaveforms svg path[data-record-index]').count(), 48);
    assert.match(await page.locator('#quietNoisePgaWaveforms').textContent(), /VDIFF/);
    if (process.env.VDIFF_REVIEW_SCREENSHOT) {
      await page.locator('#quietNoisePgaWaveforms').scrollIntoViewIfNeeded();
      await page.screenshot({ path: process.env.VDIFF_REVIEW_SCREENSHOT, fullPage: false });
    }
    assert.match(await page.locator('#quietNoisePgaRestoration').textContent(), /恢复/);
  } finally { await t.close(); }
}
async function quietVdiffHasNoPgaSweep(browser) {
  const t = await fixture(browser);
  try {
    const { page } = t;
    await page.locator('#quietNoiseMode').selectOption('quiet-vout');
    assert.equal(await page.locator('#quietNoisePgaControls').isVisible(), false);
    assert.equal(await page.locator('#quietNoisePgaStart').isVisible(), false);
    assert.equal(await page.locator('#quietNoisePgaStart').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseBlocks').inputValue(), '1');
    assert.equal(await page.locator('#quietNoiseBlocks').isDisabled(), true);
    await page.locator('#quietNoiseQuietCommonMode').fill('2.45');
    await page.locator('#quietNoiseInputConfirmed').check();
    assert.equal(await page.locator('#quietNoisePgaStart').isDisabled(), true, 'Quiet mode never enables the PGA sweep after confirmation');
    assert.deepEqual(t.commands, []);
    assert.deepEqual(await page.evaluate(() => window.pgaWrites), []);
    await page.locator('#quietNoiseMode').selectOption('vout');
    assert.equal(await page.locator('#quietNoisePgaControls').isVisible(), true);
    assert.equal(await page.locator('#quietNoisePgaStart').isVisible(), true);
    assert.equal(await page.locator('#quietNoisePgaBlocks').inputValue(), '3');
    assert.equal(await page.locator('#quietNoiseBlocks').isEnabled(), true);
    assert.deepEqual(t.errors, []);
  } finally { await t.close(); }
}
async function optionalAmplitudeAndExternalSource(browser) {
  const t = await fixture(browser);
  try {
    await t.page.locator('#quietNoiseInputAmplitude').fill('');
    await t.page.locator('#quietNoiseCommonMode').fill('1.2');
    await t.start(); await t.done(); await assertRestored(t, 17);
    const start = t.commands.find(command => command.type === 'start');
    assert.equal(Object.hasOwn(start.settings, 'inputAmplitudeVpp'), false, 'Blank declared amplitude must remain unspecified');
    assert.equal(start.settings.inputCondition, 'periodic-input');
    assert.equal(start.operatorConfirmation.triggerLevelVolts, 1.2, 'Scope trigger is not an imposed P/N common mode');
    assert.equal(start.scope.trigger.levelVolts, 1.2);
    assert.equal(start.operatorConfirmation.quietInputConfirmed, false);
    assert.ok(t.commands.every(command => !['generator', 'set-generator', 'apply-generator'].includes(command.type)));
  } finally { await t.close(); }
}
async function selectedChannelIsolation(browser) {
  const t = await fixture(browser, { channel: 2 });
  try {
    await t.start(); await t.done();
    assert.equal(t.commands.find(command => command.type === 'start').chipChannel, 2);
    const outcome = await assertRestored(t, 17);
    assert.ok(outcome.gainWrites.every(c => c.addr === 0x1e), 'Only selected ASC CH2 gain bits may be written');
    assert.equal(t.commands.find(c => c.type === 'finish').restoration.chip.ch1Ctrl, 0x02cd);
  } finally { await t.close(); }
}
async function oldBridgeNoWrites(browser) {
  const t = await fixture(browser, { legacy: true });
  try {
    await t.start(); await t.done();
    assert.deepEqual(await t.page.evaluate(() => window.pgaWrites), []);
    assert.equal(t.commands.some(c => c.type === 'gain-start' || c.type === 'finish'), false);
    assert.match(await t.page.locator('#quietNoiseStatus').textContent(), /不支持|新版|重启/);
    assert.deepEqual(t.errors, []);
  } finally { await t.close(); }
}
async function gainMismatchRestores(browser) {
  const t = await fixture(browser, { mismatchGain: true });
  try {
    await t.start(); await t.done();
    assert.deepEqual(t.commands.filter(c => c.type === 'gain-start').map(c => c.gainCode), [0, 1]);
    assert.equal(t.commands.some(c => c.type === 'finish'), false);
    assert.ok(t.commands.find(c => c.type === 'abort'));
    await assertRestored(t);
    assert.match(await t.page.locator('#quietNoiseStatus').textContent(), /未完成|不一致|失败/);
  } finally { await t.close(); }
}
async function stopRestoresAndHoldsBusy(browser) {
  const t = await fixture(browser, { holdCapture: true, holdRestore: true });
  try {
    await t.start();
    await t.captureWaiting();
    assert.equal(await t.page.locator('#quietNoiseStart').isDisabled(), true);
    assert.equal(await t.page.locator('#quietNoisePgaStart').isDisabled(), true);
    await t.page.locator('#quietNoiseStop').click();
    await t.releaseCapture();
    await t.page.waitForFunction(() => window.pgaRestoreWaiting === true);
    assert.equal(await t.page.evaluate(() => state.scope.captureBusy && window.quietNoiseControls.running()), true);
    assert.equal(await t.page.locator('#quietNoiseReadScope').isDisabled(), true);
    await t.page.evaluate(() => window.pgaRestoreRelease());
    await t.done(); await assertRestored(t, 2);
    assert.equal(t.commands.some(c => c.type === 'finish'), false);
    const abort = t.commands.find(c => c.type === 'abort');
    assert.equal(abort.restoration.status, 'restored');
  } finally { await t.close(); }
}
async function acquisitionFailureRestores(browser) {
  const t = await fixture(browser, { captureError: true });
  try {
    await t.start(); await t.done(); await assertRestored(t, 2);
    assert.equal(t.commands.some(c => c.type === 'finish'), false);
    assert.match(await t.page.locator('#quietNoiseStatus').textContent(), /simulated acquisition failure/);
  } finally { await t.close(); }
}
async function failedRestoreCannotComplete(browser) {
  const t = await fixture(browser, { restoreError: true });
  try {
    await t.start(); await t.done();
    assert.equal(t.commands.some(c => c.type === 'finish'), false, 'Unrestored PGA cannot commit a complete batch');
    assert.notEqual(t.commands.find(c => c.type === 'abort')?.restoration.status, 'restored');
    const restoration = t.page.locator('#quietNoisePgaRestoration');
    assert.equal(await restoration.isVisible(), true);
    assert.match(await restoration.textContent(), /失败|未恢复|无法|拒绝/);
    assert.match(await restoration.getAttribute('class'), /fail|warn/);
    assert.deepEqual(t.errors, []);
  } finally { await t.close(); }
}
async function unavailableScatterAndNonNormal(browser) {
  const t = await fixture(browser, { unavailableRepeatability: true });
  try {
    await t.start(); await t.done(); await assertRestored(t, 17);
    const cells = t.page.locator('#quietNoisePgaResults tbody tr').first().locator('td');
    assert.equal(await cells.nth(6).textContent(), '—', 'Unavailable periodic scatter must remain unavailable, never become zero');
    assert.match(await cells.nth(8).textContent(), /非 Normal|non-Normal/);
    const nextCells = t.page.locator('#quietNoisePgaResults tbody tr').nth(1).locator('td');
    assert.equal(await nextCells.nth(6).textContent(), '1', 'Available scatter remains numeric in mV');
    assert.equal(t.commands.find(c => c.type === 'finish').restoration.status, 'restored');
  } finally { await t.close(); }
}

async function monitorFailuresRollbackAndNoCapture(browser) {
  for (const option of ['monitorWriteError', 'monitorMismatch']) {
    const t = await fixture(browser, { [option]: true });
    try {
      await t.start(); await t.done();
      assert.equal(t.commands.some(command => ['start', 'gain-start', 'capture'].includes(command.type)), false);
      const result = await t.page.evaluate(() => ({ original:window.pgaOriginal, current:[...window.pgaRegisters], writes:window.pgaWrites }));
      assert.deepEqual(result.current, result.original, 'Failed preparation must roll back both monitor masks');
      assert.equal(result.writes.some(command => command.mask === 0x003c), false);
      assert.match(await t.page.locator('#quietNoiseStatus').textContent(), /未完成|失败|不一致/);
      assert.deepEqual(t.errors, []);
    } finally { await t.close(); }
  }
}
async function monitorPreparationLocksAndSkipsCorrectState(browser) {
  const t = await fixture(browser, { holdMonitor:true });
  try {
    await t.start();
    await t.page.waitForFunction(() => typeof window.pgaMonitorRelease === 'function');
    assert.equal(await t.page.evaluate(() => state.scope.captureBusy && window.quietNoiseControls.running()), true);
    assert.equal(await t.page.locator('#quietNoiseReadScope').isDisabled(), true);
    assert.equal(t.commands.some(command => command.type === 'start'), false, 'Prepared readback must precede start');
    await t.page.evaluate(() => window.pgaMonitorRelease());
    await t.done(); await assertRestored(t, 17);
  } finally { await t.close(); }
  const ready = await fixture(browser, { monitorReady:true });
  try {
    await ready.start(); await ready.done(); const result = await assertRestored(ready,17);
    assert.equal(result.writes.some(command => command.mask !== 0x003c), false, 'Already-correct monitor requires no redundant writes');
  } finally { await ready.close(); }
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    await discoverableAndAllGains(browser); await quietVdiffHasNoPgaSweep(browser); await optionalAmplitudeAndExternalSource(browser); await selectedChannelIsolation(browser);
    await oldBridgeNoWrites(browser); await gainMismatchRestores(browser);
    await stopRestoresAndHoldsBusy(browser); await acquisitionFailureRestores(browser);
    await failedRestoreCannotComplete(browser); await unavailableScatterAndNonNormal(browser);
    await monitorFailuresRollbackAndNoCapture(browser); await monitorPreparationLocksAndSkipsCorrectState(browser);
    console.log('PASS 12 VDIFF batch UI flows including normal-input 16-gain batches and a single-record-only zero-differential interface, automatic monitor preflight, masked PD1 setup, rollback and locks (default 3 records / 48 captures and overlays): sixteen ordered gains, selected-channel masks, preserved configuration, old-bridge no writes, failure/stop restoration, restoration busy locks, honest restore failure, unavailable scatter and non-Normal status');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
