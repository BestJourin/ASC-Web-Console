// Offline UI regression: all HTTP/WebSocket/BLE interactions are simulated.
const assert = require('node:assert/strict');
const path = require('node:path');
const { EventEmitter, on } = require('node:events');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const site = 'http://127.0.0.1:8000';
const savedPath = 'E:\\runs\\quiet_test';
const signals = {
  vp: { meanVolts: 2.701, acRmsVolts: 0.001, rawVppVolts: 0.006, constant: false },
  vn: { meanVolts: 2.699, acRmsVolts: 0.0012, rawVppVolts: 0.007, constant: false },
  differential: { meanVolts: 0.002, acRmsVolts: 0.0015, rawVppVolts: 0.01, constant: false },
  commonMode: { meanVolts: 2.7, acRmsVolts: 0.0004, rawVppVolts: 0.002, constant: false },
};
function summary(blocks = 1, reliable = true, constant = false) {
  return { blockCount: blocks, continuousObservation: false, unknownBetweenWindows: true,
    timing: { observationDurationSeconds: 0.000999999 * blocks, recordDurationSeconds: 0.001 * blocks, blockCount: blocks },
    signals: Object.fromEntries(Object.entries(signals).map(([k, v]) => [k, { ...v, constant: constant && ['vp', 'vn', 'differential'].includes(k) }])),
    resolution: { rateReliable: reliable },
    up: { eventCount: 2 * blocks, qualifiedPulseCount: blocks, shortPulseCount: blocks, ratePerSecond: reliable ? 2 / 0.000999999 : null },
    down: { eventCount: 0, qualifiedPulseCount: 0, shortPulseCount: 0, ratePerSecond: reliable ? 0 : null } };
}
async function fixture(browser, { startDisconnected = false } = {}) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
  const errors = [], commands = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    return route.fulfill({ path: path.join(root, url.pathname.slice(1) || 'index.html') });
  });
  await page.addInitScript(() => { localStorage.setItem('sivy-asc-console-language', 'zh'); });
  const emitter = new EventEmitter();
  const inbox = on(emitter, 'command', { signal: AbortSignal.timeout(30000) });
  let socket;
  await page.routeWebSocket('**/*', route => {
    if (new URL(route.url()).pathname !== '/quiet-noise') { route.close(); return; }
    socket = route;
    route.onMessage(payload => {
      const command = JSON.parse(String(payload));
      commands.push(command);
      if (command.type === 'capabilities') {
        route.send(JSON.stringify({type:'quiet-noise',state:'capabilities',quietNoiseAutoMonitorSupported:true,quietNoisePeriodicInputSupported:true,quietNoisePgaSweepSupported:true,quietNoiseExplicitTimebaseSupported:true}));
      } else emitter.emit('command', command);
    });
  });
  await page.goto(site);
  const connectChip = () => page.evaluate(() => {
    state.server = { connected: true }; state.chars.regReq = {};
    window.quietMockReads = []; window.quietMockWrites = [];
    window.quietMockRegisters = new Map([[0x0e, 0x080d], [0x16, 0x100d], [0x1e, 0x200d], [0x26, 0x300d], [0x00, 12], [0x02, 0], [0x38, 0x36db]]);
    sendRegReq = async ({ op, addr, value, mask }) => {
      if (op !== REG.READ) {
        window.quietMockWrites.push({ op, addr, value, mask });
        if (op !== REG.UPDATE_BITS || !((addr === 2 && mask === 0xba00) || (addr === 0 && mask === 0xe000))) throw new Error('Unexpected chip write');
        window.quietMockRegisters.set(addr, (window.quietMockRegisters.get(addr) & ~mask) | (value & mask));
        return {status:REG.OK,value:window.quietMockRegisters.get(addr)};
      }
      window.quietMockReads.push(addr);
      return { status: REG.OK, value: window.quietMockRegisters.get(addr) };
    };
    setConnected(true);
  });
  if (!startDisconnected) {
    await connectChip();
    await page.locator('#quietNoiseMode').selectOption('events');
    await page.locator('#quietNoiseInputCondition').selectOption('quiet');
    await page.locator('#quietNoiseScopeSettings > summary').click();
  }
  return { page, errors, commands, connectChip,
    async next(type) { const { value: [command] } = await inbox.next(); assert.equal(command.type, type); return command; },
    reply(state, extra = {}) { socket.send(JSON.stringify({ type: 'quiet-noise', state, savedPath, runName: 'quiet_test', completed: 0, total: 2, ...extra })); },
    async close() { await inbox.return(); await page.close(); } };
}

async function discoverableWorkflow(browser) {
  const t = await fixture(browser, { startDisconnected: true }), { page } = t;
  try {
    const navigation = page.locator('#quietNoiseNav');
    const mode = page.locator('#quietNoiseMode');
    const start = page.locator('#quietNoiseStart');
    const help = page.locator('#quietNoiseStartHelp');
    const scope = page.locator('#quietNoiseScopeSettings');
    const advanced = page.locator('#scopeAnalogAdvanced');
    const monitor = page.locator('#quietNoiseMonitorLink');
    assert.equal(await navigation.isVisible(), true);
    await navigation.click();
    assert.equal(new URL(page.url()).hash, '#quietNoisePanel');
    assert.equal(await mode.inputValue(), 'vout');
    assert.equal(await page.locator('#quietNoiseInputCondition').inputValue(), 'periodic-input');
    assert.equal(await page.locator('#quietNoiseInputConditionField').isVisible(), true);
    assert.match(await page.locator('#quietNoiseInputCondition option[value="periodic-input"]').textContent(), /正常信号输入.*1 Vpp.*1 kHz/);
    assert.equal(await page.locator('#quietNoiseInputCondition').isEnabled(), true);
    assert.equal(await page.locator('#quietNoiseInputCondition option[value="quiet"]').evaluate(option => option.disabled), true);
    assert.equal(await page.locator('#quietNoiseBlocks').inputValue(), '3');
    assert.equal(await page.locator('#quietNoiseWindowMs').inputValue(), '10');
    assert.equal(await page.locator('#quietNoiseMemoryDepth').inputValue(), '100000');
    assert.equal(await page.locator('#quietNoiseQuickVout, #quietNoiseQuickWorking').count(), 0);
    assert.equal(await page.locator('#quietNoiseWiring').isVisible(), true);
    assert.match(await page.locator('#quietNoiseWiring').textContent(), /CH3.*VOUT/);
    assert.equal(await scope.evaluate(node => node.open), false);
    const voutSampling = page.locator('#quietNoiseVoutSamplePd');
    assert.equal(await voutSampling.inputValue(), '1');
    assert.equal(await voutSampling.isVisible(), false);
    assert.equal(await advanced.evaluate(node => node.open), false);
    assert.equal(await page.locator('#scopeToutSelect').isVisible(), false);
    assert.equal(await monitor.isVisible(), true);
    assert.match(await page.locator('#quietNoiseApplyMonitor').textContent(), /监控|连续/);
    assert.equal(await page.locator('#quietNoiseApplyMonitor').isDisabled(), true);
    assert.equal(await start.isDisabled(), true);
    assert.match(await help.textContent(), /连接设备/);

    await t.connectChip();
    assert.equal(await page.locator('#quietNoiseApplyMonitor').isEnabled(), true);
    assert.equal(await start.isDisabled(), true);
    assert.match(await help.textContent(), /勾选/);
    await page.locator('#quietNoiseInputConfirmed').check();
    assert.equal(await start.isEnabled(), true);
    await page.evaluate(() => { state.scope.settingsBusy = true; window.quietNoiseControls.syncControls(); });
    assert.equal(await start.isDisabled(), true);
    assert.match(await help.textContent(), /占用/);
    await page.evaluate(() => { state.scope.settingsBusy = false; window.quietNoiseControls.syncControls(); });

    await scope.locator('summary').click();
    assert.equal(await voutSampling.isVisible(), true);
    await mode.selectOption('events');
    assert.equal(await page.locator('#quietNoiseInputCondition option[value="quiet"]').evaluate(option => option.disabled), false);
    await page.locator('#quietNoiseInputCondition').selectOption('quiet');
    assert.equal(await page.locator('#quietNoiseInputCondition').inputValue(), 'quiet');
    assert.equal(await voutSampling.isVisible(), false);
    assert.equal(await monitor.isVisible(), false);
    assert.equal(await page.locator('#quietNoiseInputConfirmed').isChecked(), false);
    assert.match(await page.locator('#quietNoiseWiring').textContent(), /CH3.*UP.*CH4.*DOWN/);
    await page.evaluate(() => window.quietMockRegisters.set(0x02, 0x0800));
    await page.locator('#quietNoiseInputConfirmed').check();
    await start.click();
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.equal(await monitor.isVisible(), true);
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /T_SAMP_PD.*恢复正常采样并回读/);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    await mode.selectOption('working');
    assert.equal(await page.locator('#quietNoiseInputCondition option[value="quiet"]').evaluate(option => option.disabled), true);
    assert.equal(await voutSampling.isVisible(), false);
    assert.equal(await monitor.isVisible(), true);
    assert.equal(await page.locator('#quietNoiseApplyMonitor').textContent(), '恢复正常采样并回读');
    await page.locator('#languageSelect').selectOption('en');
    assert.match(await navigation.textContent(), /VDIFF.*working.signal/i);
    assert.match(await advanced.locator('summary').textContent(), /Manual VOUT/);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}

async function completeFlow(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    assert.equal(await page.locator('#quietNoiseStart').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseStop').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseStop').isVisible(), false);
    await page.locator('#quietNoiseChipChannel').selectOption('0');
    await page.locator('#quietNoiseChipSettings > summary').click();
    await page.locator('#quietNoiseReadChip').click();
    await page.waitForFunction(() => document.querySelector('#quietNoiseChipSnapshot').textContent.includes('ASC CH0'));
    assert.match(await page.locator('#quietNoiseChipSnapshot').textContent(), /0x08.*64.*PGA 3/);
    assert.deepEqual(await page.evaluate(() => window.quietMockReads), [0x0e, 0, 2, 0x38]);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    await page.locator('#quietNoiseBlocks').fill('2');
    await page.locator('#quietNoiseCh3Probe').selectOption('1');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start = await t.next('start');
    assert.equal(start.protocol, 1); assert.equal(start.chipChannel, 0);
    assert.equal(start.chip.ch1Ctrl, 0x080d);
    assert.equal(start.chip.chipChannel, 0);
    assert.equal(start.scope.memoryDepth, 100_000);
    assert.equal(start.scope.channels[2].probeRatio, 1);
    assert.equal(start.operatorConfirmation.quietInputConfirmed, true);
    assert.equal(start.operatorConfirmation.expectedCommonModeVolts, 2.7);
    assert.deepEqual({ ...start.settings, minimumPulseWidthSeconds: 100e-9 }, { blocks: 2, windowSeconds: 0.01, measurementMode: 'events', inputCondition: 'quiet', eventHighVolts: 2.5, eventLowVolts: 1, minimumPulseWidthSeconds: 100e-9, minimumPointsPerPulse: 8 });
    assert.ok(Math.abs(start.settings.minimumPulseWidthSeconds - 100e-9) < 1e-20);
    assert.equal('generator' in start, false); assert.equal('supply' in start, false);
    t.reply('ready', { chipChannel: 0, settings: start.settings });
    assert.equal((await t.next('capture')).index, 1);
    assert.equal(await page.locator('#t06StartBtn').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseInputConfirmed').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseStop').isEnabled(), true);
    assert.equal(await page.locator('#quietNoiseStop').isVisible(), true);
    assert.equal(await page.evaluate(async () => { window.quietManualRan = false; await run(async () => { window.quietManualRan = true; }); return window.quietManualRan; }), false);
    t.reply('block-saved', { index: 1, completed: 1, summary: summary(1), block: { index: 1 } });
    const second = await t.next('capture');
    assert.equal(second.index, 2); assert.equal(second.chip.chipChannel, 0);
    t.reply('block-saved', { index: 2, completed: 2, summary: summary(2), block: { index: 2 } });
    await t.next('finish'); t.reply('complete', { completed: 2, summary: summary(2) });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /已保存完成/);
    assert.match(await page.locator('#quietNoiseTiming').textContent(), /有效采样时间.*ms.*总耗时/);
    assert.match(await page.locator('#quietNoiseSavedPath').textContent(), /E:\\runs\\quiet_test/);
    assert.match(await page.locator('#quietNoiseEventResults').textContent(), /UP.*4/);
    assert.match(await page.locator('#quietNoiseReliability').textContent(), /窗口间的事件未知/);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    assert.equal(await page.evaluate(() => state.scope.captureBusy), false);
    await page.locator('#languageSelect').selectOption('en');
    assert.match(await page.locator('#quietNoiseTitle').textContent(), /VDIFF.*working.signal/i);
    assert.match(await page.locator('#quietNoiseTiming').textContent(), /sampled observation time/);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function stopAndUnreliable(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseBlocks').fill('3');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start = await t.next('start');
    t.reply('ready', { total: 3, settings: start.settings });
    await t.next('capture');
    await page.locator('#quietNoiseStop').click();
    assert.equal(await page.locator('#quietNoiseStop').isDisabled(), true);
    t.reply('block-saved', { total: 3, index: 1, completed: 1, summary: summary(1, false, true) });
    const abort = await t.next('abort');
    assert.match(abort.reason, /用户停止/);
    t.reply('aborted', { total: 3, completed: 1, summary: summary(1, false, true) });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /部分原始数据保留/);
    assert.match(await page.locator('#quietNoiseEventResults').textContent(), /不可可靠报告/);
    assert.match(await page.locator('#quietNoiseReliability').textContent(), /完全平线.*请核对连接、量程和仪器分辨率/);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function disconnectStops(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseBlocks').fill('2');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    await t.next('start'); t.reply('ready');
    await t.next('capture');
    await page.evaluate(() => { state.server.connected = false; setConnected(false); });
    t.reply('block-saved', { index: 1, completed: 1, summary: summary(1) });
    const abort = await t.next('abort');
    assert.match(abort.reason, /BLE/);
    t.reply('aborted', { completed: 1, summary: summary(1) });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.equal(await page.locator('#quietNoiseStart').isDisabled(), true);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function invalidAndBackendFailure(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseEventLow').fill('3');
    await page.locator('#quietNoiseStart').click();
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /重新就绪判据必须低于/);
    assert.equal(await page.evaluate(() => window.quietNoiseControls.running()), false);
    await page.locator('#quietNoiseEventLow').fill('1');
    await page.locator('#quietNoiseBlocks').fill('1');
    await page.locator('#quietNoiseStart').click();
    await t.next('start');
    t.reply('error', { message: 'Scope probe mismatch', savedPath: 'E:\\runs\\partial_noise', completed: 0 });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /未完成.*Scope probe mismatch/);
    assert.equal(await page.evaluate(() => state.scope.captureBusy), false);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function voutAnalogFlow(browser, pd = 0) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseMode').selectOption('vout');
    assert.equal(await page.locator('#quietNoiseInputConfirmed').isChecked(), false);
    assert.equal(await page.locator('#quietNoiseInputConditionField').isVisible(), true);
    assert.equal(await page.locator('#quietNoisePulseWidthNs').isVisible(), false);
    assert.doesNotMatch(await page.locator('#quietNoisePlan').textContent(), /MSa\/s/);
    assert.equal(await page.locator('#quietNoiseVoutSamplePd').inputValue(), '1');
    assert.equal(await page.locator('#quietNoiseVoutSamplePd').isDisabled(), true);
    assert.match(await page.locator('#quietNoiseCh3Label').textContent(), /VOUT/);
    assert.equal(await page.locator('#quietNoiseCh4Probe').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseCh3Scale').inputValue(), '1');
    assert.equal(await page.locator('#quietNoiseCh3Offset').inputValue(), '0');
    await page.locator('#quietNoiseCh4Scale').evaluate(node => { node.value = '0'; });
    await page.locator('#quietNoiseEventLow').evaluate(node => { node.value = '999'; });
    await page.locator('#quietNoiseChipChannel').selectOption('2');
    await page.evaluate(samplePd => {
      window.quietMockRegisters.set(0x00, (6 << 13) | 12);
      window.quietMockRegisters.set(0x02, samplePd << 11);
    }, pd);
    await page.locator('#quietNoiseBlocks').fill('1');
    await page.locator('#quietNoiseTimebaseMs').fill('.1');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start = await t.next('start');
    assert.equal(start.chipChannel, 2);
    assert.deepEqual(start.scope.channels.map(channel => channel.channel), [1, 2, 3]);
    assert.deepEqual(start.settings, { blocks: 1, windowSeconds: 0.001, measurementMode: 'vout', inputCondition: 'periodic-input', inputFrequencyHz: 1000, inputAmplitudeVpp: 1, voutSamplePd: 1 });
    const analog = { measurementMode: 'vout', monitorMode: 'continuous', blockCount: 1,
      timing: { observationDurationSeconds: 0.001, recordDurationSeconds: 0.001 },
      scopeModeNormal: false, signals: { ...signals, vout: { meanVolts: 2.6, acRmsVolts: 0.002, rawVppVolts: 0.012, constant: false } } };
    t.reply('ready', { total: 1, settings: start.settings, quietNoisePeriodicInputSupported: true });
    await t.next('capture'); t.reply('block-saved', { index: 1, completed: 1, total: 1, summary: analog });
    await t.next('finish'); t.reply('complete', { completed: 1, total: 1, summary: analog });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /已保存完成/);
    assert.match(await page.locator('#quietNoiseSignalResults').textContent(), /VDIFF.*2.6.*2.*12/);
    assert.equal(await page.locator('#quietNoiseEventTable').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseEventResults').textContent(), '');
    const warning = await page.locator('#quietNoiseReliability').textContent();
    assert.doesNotMatch(warning, /背景事件率|候选计数|误触发率|窗口间的事件未知/);
    assert.match(warning, /示波器不是 Normal 采样模式.*影响波形与统计/);
    assert.match(warning, /连续监控|连续诊断|监控模式/);
    assert.equal((await page.evaluate(() => window.quietMockWrites)).length, pd ? 0 : 1);
    assert.equal(start.chip.glbCtrl1, 0x0800);
    assert.equal(start.monitorPreparation.initialChip.glbCtrl1, pd << 11);
    assert.equal(start.monitorPreparation.preparedChip.glbCtrl1, 0x0800);
    await page.locator('#languageSelect').selectOption('en');
    assert.match(await page.locator('#quietNoiseMode option[value="vout"]').textContent(), /3 probes/);
    assert.match(await page.locator('#quietNoiseResultNote').textContent(), /VDIFF.*waveform|source.*scope/i);
    await page.locator('#quietNoiseMode').selectOption('events');
    assert.equal(await page.locator('#quietNoiseInputConfirmed').isChecked(), false);
    assert.equal(await page.locator('#quietNoiseCh3Offset').inputValue(), '-2.6');
    assert.equal(await page.locator('#quietNoiseCh4Probe').isVisible(), true);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function quietVdiffFlow(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseNav').click();
    assert.match(await page.locator('#quietNoiseMode option[value="quiet-vout"]').textContent(), /零差分下的 VDIFF 波动/);
    await page.locator('#quietNoiseMode').selectOption('quiet-vout');
    assert.equal(await page.locator('#quietNoiseInputCondition').inputValue(), 'quiet');
    assert.equal(await page.locator('#quietNoiseInputCondition').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseQuietCommonModeField').isVisible(), true);
    assert.equal(await page.locator('#quietNoiseQuietCommonMode').inputValue(), '');
    assert.equal(await page.locator('#quietNoiseAmplitudeField').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseFrequencyField').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseCh4Probe').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseVoutSamplePd').inputValue(), '1');
    assert.equal(await page.locator('#quietNoisePgaStart').isVisible(), false);
    assert.equal(await page.locator('#quietNoisePgaStart').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseBlocks').inputValue(), '1');
    assert.equal(await page.locator('#quietNoiseBlocks').isDisabled(), true);
    assert.match(await page.locator('#quietNoiseWiring').textContent(), /CH1.*P.*CH2.*N.*CH3.*VOUT/);
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').evaluate(button => button.click());
    await page.waitForTimeout(30);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), [], 'Blank measured common mode must not touch the chip');
    assert.deepEqual(t.commands, [], 'Blank measured common mode must not open a run');
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /零差分输入实测共模/);
    await page.locator('#quietNoiseQuietCommonMode').fill('2.45');
    await page.locator('#quietNoiseCommonMode').fill('1.2');
    await page.locator('#quietNoiseTimebaseMs').fill('1.01');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').evaluate(button => button.click());
    await page.waitForTimeout(30);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), [], 'Out-of-range quiet timebase must not touch the chip');
    assert.deepEqual(t.commands, [], 'Out-of-range quiet timebase must not start a run');
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /时基/);
    await page.locator('#quietNoiseTimebaseMs').fill('.2');
    await page.locator('#quietNoiseBlocks').evaluate(input => { input.value = '9'; });
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start = await t.next('start');
    assert.deepEqual(start.settings, { blocks: 1, windowSeconds: .002, measurementMode: 'vout', inputCondition: 'quiet', voutSamplePd: 1 });
    assert.equal(start.scope.timebaseSeconds, .0002);
    assert.equal(start.scope.trigger.levelVolts, 1.2);
    assert.equal(start.operatorConfirmation.expectedCommonModeVolts, 2.45, 'Measured common mode is independent of the scope trigger');
    assert.equal(start.operatorConfirmation.quietInputConfirmed, true);
    assert.deepEqual(start.scope.channels.map(channel => channel.channel), [1, 2, 3]);
    assert.equal(start.monitorPreparation.status, 'verified');
    assert.equal(start.monitorPreparation.preparedChip.glbCtrl1 & 0xba00, 0x0800);
    const analog = { measurementMode: 'vout', inputCondition: 'quiet', monitorMode: 'continuous', blockCount: 1,
      scopeModeNormal: true, timing: { observationDurationSeconds: .0019999, recordDurationSeconds: .002 },
      signals: { ...signals, commonMode: { ...signals.commonMode, meanVolts: 2.45 },
        vout: { meanVolts: 2.6, acRmsVolts: .002, withinBlockAcRmsVolts: .002, betweenBlockMeanRmsVolts: 0, rawVppVolts: .012, constant: false } } };
    t.reply('ready', { total: 1, settings: start.settings });
    await t.next('capture'); t.reply('block-saved', { index: 1, completed: 1, total: 1, summary: analog });
    await t.next('finish'); t.reply('complete', { completed: 1, total: 1, summary: analog });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /已保存完成/);
    assert.match(await page.locator('#quietNoiseSavedPath').textContent(), /quiet_test/);
    assert.equal(t.commands.filter(command => command.type === 'capture').length, 1);
    assert.equal(t.commands.some(command => command.type === 'gain-start' || command.type === 'gain-finish'), false);
    assert.ok((await page.evaluate(() => window.quietMockWrites)).every(command => command.mask !== 0x003c), 'Quiet acquisition must preserve the current PGA gain');
    assert.match(await page.locator('#quietNoiseSignalResults').textContent(), /VDIFF.*2.6.*2.*12/);
    assert.equal(await page.locator('#quietNoiseEventTable').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseEventResults').textContent(), '');
    assert.equal(await page.locator('#quietNoiseVoutRepeatability').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseWorkingResults').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseQuietResult').isVisible(), true);
    assert.match(await page.locator('#quietNoiseQuietResult').textContent(), /交流 RMS 2.*峰峰值 12/);
    assert.doesNotMatch(await page.locator('#quietNoiseQuietResult').textContent(), /漂移 RMS 0(?:[ .；]|$)/);
    assert.match(await page.locator('#quietNoiseQuietResult').textContent(), /整条测量链/);
    assert.match(await page.locator('#quietNoiseResultNote').textContent(), /去.*(?:直流|均值)/);
    assert.doesNotMatch(await page.locator('#quietNoiseReliability').textContent(), /保留了周期输入|背景事件率|候选计数/);
    await page.locator('#quietNoiseMode').selectOption('vout');
    assert.equal(await page.locator('#quietNoiseInputCondition').inputValue(), 'periodic-input');
    assert.equal(await page.locator('#quietNoiseInputCondition').isEnabled(), true);
    assert.equal(await page.locator('#quietNoiseInputCondition option[value="quiet"]').evaluate(option => option.disabled), true);
    assert.equal(await page.locator('#quietNoiseAmplitudeField').isVisible(), true);
    assert.equal(await page.locator('#quietNoiseFrequencyField').isVisible(), true);
    assert.equal(await page.locator('#quietNoiseQuietCommonModeField').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseQuietResult').isVisible(), false);
    assert.equal(await page.locator('#quietNoiseInputConfirmed').isChecked(), false);
    assert.equal(await page.locator('#quietNoiseTimebaseMs').inputValue(), '.2', 'Mode changes preserve the explicit scope timebase');
    assert.deepEqual(t.errors, []);
  } finally { await t.close(); }
}
async function voutWrongStateRejected(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseMode').selectOption('vout');
    await page.evaluate(() => {
      window.quietInitialMonitor = [window.quietMockRegisters.get(0), window.quietMockRegisters.get(2)];
      window.quietFailMonitorOnce = true;
      const original = sendRegReq;
      sendRegReq = async command => {
        if (command.op !== REG.READ && window.quietFailMonitorOnce) {
          window.quietFailMonitorOnce = false;
          window.quietMockWrites.push(command);
          throw new Error('simulated monitor setup failed');
        }
        return original(command);
      };
    });
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /未完成.*simulated monitor setup failed/);
    assert.deepEqual(await page.evaluate(() => [window.quietMockRegisters.get(0),window.quietMockRegisters.get(2)]), await page.evaluate(() => window.quietInitialMonitor));
    assert.equal(await page.evaluate(() => window.quietMockWrites.some(command => command.mask === 0x003c)), false);
    assert.equal(t.errors.length, 0, t.errors.join(String.fromCharCode(10)));
  } finally { await t.close(); }
}
async function periodicVdiffAndManualSetup(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseMode').selectOption('vout');
    assert.equal(await page.locator('#quietNoiseInputConditionField').isVisible(), true);
    assert.equal(await page.locator('#quietNoiseMode').inputValue(), 'vout');
    assert.equal(await page.locator('#quietNoiseBlocks').inputValue(), '3');
    assert.equal(await page.locator('#quietNoiseWindowMs').inputValue(), '10');
    assert.equal(await page.locator('#quietNoiseMemoryDepth').inputValue(), '100000');
    assert.equal(await page.locator('#quietNoiseInputConfirmed').isChecked(), false);
    assert.match(await page.locator('#quietNoiseConfirmText').textContent(), /输入|input/);
    assert.doesNotMatch(await page.locator('#quietNoiseConfirmText').textContent(), /小输入|小信号|小三角|2.7/);
    assert.doesNotMatch(await page.locator('#quietNoiseConfirmText').textContent(), /P\/N处于相同/);
    assert.equal(await page.evaluate(() => window.quietNoiseControls.running()), false);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    await page.evaluate(() => {
      window.quietMockRegisters.set(0x00, (4 << 13) | (2 << 11));
      window.quietMockRegisters.set(0x02, 0xba00);
      sendRegReq = async ({ op, addr, value, mask }) => {
        if (op === REG.READ) return { status: REG.OK, value: window.quietMockRegisters.get(addr) };
        window.quietMockWrites.push({ op, addr, value, mask });
        const actual = (window.quietMockRegisters.get(addr) & ~mask) | (value & mask);
        window.quietMockRegisters.set(addr, actual);
        return { status: REG.OK, value: actual };
      };
    });
    await page.locator('#quietNoiseApplyMonitor').click();
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseApplyStatus').textContent(), /已写入并回读.*ASC CH1.*T_SAMP_PD=1/);
    assert.equal(await page.evaluate(() => window.quietMockRegisters.get(0x00)), (5 << 13) | (2 << 11));
    assert.equal(await page.evaluate(() => window.quietMockRegisters.get(0x02)), 0x0800);
    assert.equal((await page.evaluate(() => window.quietMockWrites)).length, 2);
    await page.locator('#quietNoiseBlocks').fill('1');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start = await t.next('start');
    assert.equal(start.settings.inputCondition, 'periodic-input');
    assert.equal(start.settings.inputFrequencyHz, 1000);
    assert.equal(start.operatorConfirmation.quietInputConfirmed, false);
    assert.equal(start.operatorConfirmation.inputConditionConfirmed, true);
    const analog = { ...summary(1), measurementMode: 'vout', inputCondition: 'periodic-input',
      signals: { ...signals, vout: { meanVolts: 2.6, acRmsVolts: .02, rawVppVolts: .08, constant: false } },
      voutRepeatability: { status: 'available', withinPhaseRmsVolts: .0007, completeCycles: 10, measurementQualified: false } };
    t.reply('ready', { quietNoiseSmallSignalSupported: true, quietNoisePeriodicInputSupported: true, quietNoiseWorkingSupported: true });
    await t.next('capture'); t.reply('block-saved', { index: 1, completed: 1, summary: analog });
    await t.next('finish'); t.reply('complete', { completed: 1, summary: analog });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseVoutRepeatability').textContent(), /VDIFF.*0.7.*P−N Vpp.*仅诊断/);
    assert.match(await page.locator('#quietNoiseVoutRepeatability').getAttribute('class'), /warn/);
    assert.equal(await page.locator('#quietNoiseWorkingResults').isVisible(), false);
    assert.equal((await page.evaluate(() => window.quietMockWrites)).length, 2, 'Start must not write chip settings');
    assert.equal(await page.locator('#quietNoiseVoutSamplePd').inputValue(), '1');
    assert.equal(await page.locator('#quietNoiseVoutSamplePd').isDisabled(), true);
    assert.match(await page.locator('#quietNoiseApplyMonitor').textContent(), /监控|连续/);
    await page.locator('#quietNoiseApplyMonitor').click();
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseApplyStatus').textContent(), /ASC CH1.*T_SAMP_PD=1/);
    assert.equal(await page.evaluate(() => window.quietMockRegisters.get(0x02)), 0x0800);
    await page.locator('#quietNoiseMode').selectOption('working');
    await page.evaluate(() => window.quietMockRegisters.set(0x02, 0xba00));
    await page.locator('#quietNoiseApplyMonitor').click();
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.equal(await page.evaluate(() => window.quietMockRegisters.get(0x02)), 0, 'Normal-operation restore clears calibration/temperature even with VOUT off');
    assert.equal(await page.evaluate(() => window.quietMockRegisters.get(0x00)), (2 << 11), 'VOUT restore preserves external VRH bits');
    assert.match(await page.locator('#quietNoiseApplyStatus').textContent(), /VOUT关闭.*T_SAMP_PD=0/);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function workingReconstructionFlow(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseMode').selectOption('working');
    assert.equal(await page.locator('#quietNoiseMode').inputValue(), 'working');
    assert.equal(await page.locator('#quietNoiseMemoryDepth').inputValue(), '1000000');
    assert.equal(await page.locator('#quietNoiseWindowMs').inputValue(), '10');
    assert.equal(await page.locator('#quietNoiseBlocks').inputValue(), '3');
    const frequency = page.locator('#quietNoiseInputFrequency');
    const windowMs = page.locator('#quietNoiseWindowMs');
    await frequency.fill('250');
    await frequency.press('Tab');
    assert.equal(await windowMs.inputValue(), '10', 'Frequency changes do not overwrite the selected timebase');
    await page.locator('#quietNoiseTimebaseMs').fill('1.8');
    await frequency.fill('1000');
    await frequency.press('Tab');
    assert.equal(await windowMs.inputValue(), '18', 'Frequency change preserves a manually chosen window');
    await page.locator('#quietNoiseMode').selectOption('vout');
    assert.equal(await page.locator('#quietNoiseMemoryDepth').inputValue(), '100000');
    await page.locator('#quietNoiseMode').selectOption('working');
    assert.equal(await windowMs.inputValue(), '18', 'Mode changes retain the selected scope timebase');
    await page.locator('#quietNoiseBlocks').fill('1');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start = await t.next('start');
    assert.equal(start.settings.measurementMode, 'working');
    assert.equal(start.settings.stepSource, 'nominal');
    assert.equal(start.settings.inputFrequencyHz, 1000);
    assert.equal(start.scope.channels.length, 4);
    assert.equal(start.operatorConfirmation.quietInputConfirmed, false);
    t.reply('ready', { quietNoiseSmallSignalSupported: true, quietNoisePeriodicInputSupported: true, quietNoiseWorkingSupported: true });
    await t.next('capture');
    t.reply('progress', { stage: 'acquiring', index: 1 });
    t.reply('progress', { stage: 'exporting', index: 1, channel: 2, pointsReceived: 1000, totalPoints: 10000 });
    const result = { ...summary(1), measurementMode: 'working', inputCondition: 'periodic-input',
      working: { status: 'available', stepSource: 'nominal', upStepVolts: .128, downStepVolts: .128,
        rmseVolts: .012, meanErrorVolts: -.003, errorStdVolts: .0116, maxAbsErrorVolts: .024,
        scoreSampleCount: 1000, measurementQualified: false,
        periodic: { status: 'unavailable', completeCycles: 2, reason: 'At least three complete declared input periods are needed after initialization.' },
        preview: [{ timeSeconds: 0, referenceVolts: 0, reconstructedVolts: 0, errorVolts: 0 },
          { timeSeconds: .001, referenceVolts: .1, reconstructedVolts: .128, errorVolts: .028 },
          { timeSeconds: .002, referenceVolts: -.1, reconstructedVolts: 0, errorVolts: .1 }] } };
    t.reply('block-saved', { index: 1, completed: 1, summary: result });
    await t.next('finish'); t.reply('complete', { completed: 1, summary: result });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseWorkingMetrics').textContent(), /RMSE12 mV.*平均误差-3 mV.*按填写频率.*未覆盖3个/);
    assert.match(await page.locator('#quietNoiseWorkingStatus').textContent(), /仅诊断/);
    assert.match(await page.locator('#quietNoiseWorkingStatus').getAttribute('class'), /warn/);
    assert.equal(await page.locator('#quietNoiseWorkingPlot svg').count(), 1);
    assert.equal(await page.locator('#quietNoiseWorkingPlot svg path').count(), 3);
    assert.match(await page.locator('#quietNoiseWorkingDecoder').textContent(), /首事件.*初始化一次/);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    await page.locator('#quietNoiseMode').selectOption('vout');
    assert.equal(await page.locator('#quietNoiseResult').isVisible(), false, 'Old working chart must not remain as current mode results');
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function oldBridgePeriodicInputRejected(browser, mode = 'events') {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseInputCondition').selectOption('periodic-input');
    if (mode === 'working') await page.locator('#quietNoiseMode').selectOption('working');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    await t.next('start'); t.reply('ready', mode === 'working' ? { quietNoiseSmallSignalSupported: true, quietNoisePeriodicInputSupported: true } : {});
    const abort = await t.next('abort');
    assert.match(abort.reason, mode === 'working' ? /不支持重构与重复性分析.*新版桥/ : /不支持.*周期.*新版桥|不支持.*工作.*新版桥/);
    t.reply('aborted');
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /本轮尚未.*采集\s*RAW/);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function noEventsWorkingAndPresetValidation(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseMode').selectOption('working');
    await page.locator('#quietNoiseDecoderSettings > summary').click();
    await page.locator('#quietNoiseStepSource').selectOption('preset');
    await page.locator('#quietNoiseUpStep').fill('45');
    await page.locator('#quietNoiseDownStep').fill('42');
    await page.locator('#quietNoiseBlocks').fill('1');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start = await t.next('start');
    assert.equal(start.settings.stepSource, 'preset');
    assert.equal(start.settings.upStepMillivolts, 45); assert.equal(start.settings.downStepMillivolts, 42);
    t.reply('ready', { quietNoiseSmallSignalSupported: true, quietNoisePeriodicInputSupported: true, quietNoiseWorkingSupported: true });
    await t.next('capture');
    const result = { ...summary(1), measurementMode: 'working', inputCondition: 'periodic-input',
      working: { status: 'unavailable', reason: 'No UP/DOWN rising event was observed; reference-assisted event initialization is unavailable.',
        periodic: { status: 'unavailable', completeCycles: 0 } } };
    t.reply('block-saved', { index: 1, completed: 1, summary: result });
    await t.next('finish'); t.reply('complete', { completed: 1, summary: result });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.match(await page.locator('#quietNoiseStatus').textContent(), /RAW已保存完成.*未得到可用重构RMSE/);
    assert.match(await page.locator('#quietNoiseWorkingStatus').textContent(), /没有看到脉冲.*源数据已保存/);
    assert.equal(await page.locator('#quietNoiseWorkingPlot').isVisible(), false);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}

async function scopeTable(page) {
  return page.evaluate(() => [1, 2, 3, 4].map(channel => ({
    channel,
    probeRatio: Number(document.querySelector('#quietNoiseCh' + channel + 'Probe').value),
    scaleVolts: Number(document.querySelector('#quietNoiseCh' + channel + 'Scale').value),
    offsetVolts: Number(document.querySelector('#quietNoiseCh' + channel + 'Offset').value),
  })));
}
async function mockNoiseScope(page, { roundThird = false, roundTimebase = false } = {}) {
  await page.evaluate(({ roundThird, roundTimebase }) => {
    window.quietScopeCommands = [];
    window.quietScopeHold = false;
    window.quietScopeReadback = {
      timebaseSeconds: .0002,
      channels: [
        { channel: 1, scaleVolts: .2, offsetVolts: -2.71, probeRatio: 10 },
        { channel: 2, scaleVolts: .5, offsetVolts: -2.69, probeRatio: 1 },
        { channel: 3, scaleVolts: .05, offsetVolts: -2.45, probeRatio: 10 },
        { channel: 4, scaleVolts: 2, offsetVolts: -2.5, probeRatio: 1 },
      ],
    };
    sendScopeSettingsCommand = async command => {
      window.quietScopeCommands.push({ ...command, locked: state.scope.settingsBusy, running: window.quietNoiseControls.running() });
      if (window.quietScopeHold) await new Promise(resolve => { window.quietScopeRelease = resolve; });
      if (command.type === 'read') return { state: 'ok', settings: structuredClone(window.quietScopeReadback), mismatches: [] };
      if (command.type === 'timebase') {
        window.quietScopeReadback.timebaseSeconds = roundTimebase ? .0001 : command.timebaseSeconds;
        return { state: roundTimebase ? 'warning' : 'ok', settings: {timebaseSeconds: window.quietScopeReadback.timebaseSeconds,channels:[]}, mismatches: roundTimebase ? ['Timebase rounded by instrument'] : [] };
      }
      const rounded = roundThird && command.channel === 3;
      return {
        state: rounded ? 'warning' : 'ok',
        settings: {
          timebaseSeconds: window.quietScopeReadback.timebaseSeconds,
          channels: [{ channel: command.channel, scaleVolts: rounded ? .05 : command.scaleVolts,
            offsetVolts: rounded ? -2.46 : command.offsetVolts, probeRatio: rounded ? 1 : command.probeRatio }],
        },
        mismatches: rounded ? ['CH3 scale/offset/probe were rounded by the instrument'] : [],
      };
    };
  }, { roundThird, roundTimebase });
}
async function readScopeOfflineAndPersist(browser) {
  const t = await fixture(browser, { startDisconnected: true }), { page } = t;
  try {
    const read = page.locator('#quietNoiseReadScope'), apply = page.locator('#quietNoiseApplyScope');
    assert.equal(await page.locator('#quietNoiseScopeSettings').evaluate(node => node.open), false);
    assert.equal(await read.isVisible(), true, 'Read is discoverable before opening advanced scope settings');
    assert.equal(await apply.isVisible(), true);
    assert.equal(await read.isEnabled(), true, 'Scope settings do not require chip BLE');
    assert.equal(await apply.isEnabled(), true);
    await page.evaluate(() => {
      window.quietMockReads = []; window.quietMockWrites = [];
      sendRegReq = async command => { window.quietMockWrites.push(command); throw new Error('Scope-only operation must not access chip'); };
    });
    await mockNoiseScope(page);
    const before = await scopeTable(page);
    await page.locator('#quietNoiseInputConfirmed').check();
    await read.click();
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    const commands = await page.evaluate(() => window.quietScopeCommands);
    assert.equal(commands.length, 1);
    assert.equal(commands[0].type, 'read'); assert.equal(commands[0].includeProbeRatios, true);
    assert.equal(commands[0].port, 5025); assert.equal(commands[0].locked, true); assert.equal(commands[0].running, true);
    const imported = await scopeTable(page);
    assert.deepEqual(imported.slice(0, 3), await page.evaluate(() => window.quietScopeReadback.channels.slice(0, 3)));
    assert.deepEqual(imported[3], before[3], 'VOUT read leaves the inactive CH4 table unchanged');
    assert.equal(await page.locator('#quietNoiseTimebaseMs').inputValue(),'0.2');
    assert.equal(await page.locator('#quietNoiseWindowMs').inputValue(),'2');
    assert.equal(await page.locator('#quietNoiseWindowMs').evaluate(node=>node.readOnly),true);
    assert.equal(await page.locator('#quietNoiseInputConfirmed').isChecked(), false);
    assert.equal(await page.evaluate(() => Number(document.querySelector('#scopeCh3Scale').value) * Number(document.querySelector('#scopeCh3ScaleUnit').value)), .05);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    assert.equal(await page.evaluate(() => state.scope.settingsBusy), false);

    await page.locator('#quietNoiseMode').selectOption('events');
    await page.evaluate(() => { window.quietScopeReadback.channels[2] = { channel: 3, scaleVolts: 2, offsetVolts: -2.6, probeRatio: 1 }; });
    await read.click(); await page.waitForFunction(() => !window.quietNoiseControls.running());
    const events = await scopeTable(page);
    assert.deepEqual(events, await page.evaluate(() => window.quietScopeReadback.channels));
    await page.locator('#quietNoiseMode').selectOption('vout');
    assert.deepEqual((await scopeTable(page))[2], imported[2], 'VOUT retains its own CH3 probe, scale and offset');
    await page.reload();
    assert.equal(await page.locator('#quietNoiseMode').inputValue(), 'vout');
    assert.equal(await page.locator('#quietNoiseTimebaseMs').inputValue(),'0.2','Refresh preserves the read-back scope timebase');
    assert.equal(await page.locator('#quietNoiseWindowMs').inputValue(),'2');
    assert.deepEqual((await scopeTable(page)).slice(0, 3), imported.slice(0, 3), 'Page refresh retains displayed VOUT settings');
    await page.locator('#quietNoiseMode').selectOption('events');
    assert.deepEqual(await scopeTable(page), events, 'Page refresh retains all event settings separately');
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function scopeReadbackValidationIsAtomic(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseMode').selectOption('vout');
    await mockNoiseScope(page);
    const original = await scopeTable(page);
    const originalTimebase=await page.locator('#quietNoiseTimebaseMs').inputValue();
    const cases = [
      { channels: [{ channel: 1, scaleVolts: .01, offsetVolts: -2.5, probeRatio: 1 }] },
      { badChannel: 3, invalid: { scaleVolts: 0 } },
      { badChannel: 3, invalid: { probeRatio: null } },
      { timebaseSeconds: 0 },
    ];
    for (const invalid of cases) {
      await page.evaluate(invalid => {
        window.quietScopeReadback = { timebaseSeconds: .001, channels: [1, 2, 3, 4].map(channel => ({ channel, scaleVolts: .01, offsetVolts: -2.5, probeRatio: 1 })) };
        if (invalid.badChannel) Object.assign(window.quietScopeReadback.channels[invalid.badChannel - 1], invalid.invalid);
        if ('channels' in invalid) window.quietScopeReadback.channels = invalid.channels;
        if ('timebaseSeconds' in invalid) window.quietScopeReadback.timebaseSeconds = invalid.timebaseSeconds;
      }, invalid);
      await page.locator('#quietNoiseReadScope').click();
      await page.waitForFunction(() => !window.quietNoiseControls.running());
      assert.deepEqual(await scopeTable(page), original, 'Invalid readback must not partially overwrite a usable table');
      assert.equal(await page.locator('#quietNoiseTimebaseMs').inputValue(),originalTimebase,'Invalid readback also leaves the timebase untouched');
      assert.match(await page.locator('#quietNoiseScopeStatus').getAttribute('class'), /fail/);
      assert.equal(await page.evaluate(() => state.scope.settingsBusy), false);
      assert.equal(await page.locator('#quietNoiseReadScope').isEnabled(), true);
    }
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function applyScopeUsesActualCaptureValues(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await page.locator('#quietNoiseMode').selectOption('vout');
    await page.evaluate(() => window.quietMockRegisters.set(0, (5 << 13) | 12));
    await mockNoiseScope(page, { roundThird: true });
    await page.locator('#quietNoiseTimebaseMs').fill('.123');
    await page.locator('#quietNoiseCh1Scale').fill('.2'); await page.locator('#quietNoiseCh1Offset').fill('-2.71');
    await page.locator('#quietNoiseCh2Probe').selectOption('1');
    await page.locator('#quietNoiseCh3Scale').fill('.07'); await page.locator('#quietNoiseCh3Offset').fill('-2.45');
    const requested = (await scopeTable(page)).slice(0, 3);
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseApplyScope').click();
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    const commands = await page.evaluate(() => window.quietScopeCommands);
    assert.equal(commands.length, 4, 'VOUT applies the explicit timebase then active channels, excluding CH4');
    assert.equal(commands[0].type,'timebase');
    assert.equal(commands[0].timebaseSeconds,.000123);
    for (let index = 0; index < requested.length; index++) {
      const command = commands[index+1];
      assert.equal(command.type, 'apply');
      assert.equal(command.locked, true); assert.equal(command.running, true);
      assert.deepEqual(Object.fromEntries(Object.keys(requested[index]).map(key => [key, command[key]])), requested[index]);
    }
    const actual = (await scopeTable(page)).slice(0, 3);
    assert.deepEqual(actual[2], { channel: 3, probeRatio: 1, scaleVolts: .05, offsetVolts: -2.46 });
    assert.match(await page.locator('#quietNoiseScopeStatus').getAttribute('class'), /warn/);
    assert.equal(await page.locator('#quietNoiseInputConfirmed').isChecked(), false);
    assert.equal(await page.evaluate(() => Number(document.querySelector('#scopeCh3Offset').value) * Number(document.querySelector('#scopeCh3OffsetUnit').value)), -2.46);
    await page.locator('#quietNoiseBlocks').fill('1');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start = await t.next('start');
    assert.deepEqual(start.scope.channels, actual, 'Capture uses instrument readback values shown in the table');
    assert.equal(start.scope.timebaseSeconds,.000123,'Single capture preserves the user-selected timebase without rounding');
    assert.ok(Math.abs(start.settings.windowSeconds-.00123)<1e-15);
    t.reply('ready', { quietNoiseSmallSignalSupported: true, quietNoisePeriodicInputSupported: true, quietNoiseWorkingSupported: true });
    await t.next('capture');
    assert.equal(await page.locator('#quietNoiseReadScope').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseApplyScope').isDisabled(), true);
    t.reply('block-saved', { index: 1, completed: 1, summary: { ...summary(1), measurementMode: 'vout' } });
    await t.next('finish'); t.reply('complete', { completed: 1, summary: { ...summary(1), measurementMode: 'vout' } });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    const writes = await page.evaluate(() => window.quietMockWrites);
    assert.equal(writes.length, 1); assert.equal(writes[0].addr, 2); assert.equal(writes[0].mask, 0xba00); assert.equal(writes[0].value, 0x0800);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function scopeLocksAndFourChannelApply(browser) {
  const t = await fixture(browser), { page } = t;
  try {
    await mockNoiseScope(page);
    await page.evaluate(() => { state.scope.settingsBusy = true; window.quietNoiseControls.syncControls(); });
    assert.equal(await page.locator('#quietNoiseReadScope').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseApplyScope').isDisabled(), true);
    await page.evaluate(() => { state.scope.settingsBusy = false; window.quietNoiseControls.syncControls(); window.quietScopeHold = true; });
    await page.locator('#quietNoiseReadScope').click();
    await page.waitForFunction(() => typeof window.quietScopeRelease === 'function');
    assert.equal(await page.locator('#quietNoiseReadScope').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseApplyScope').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseReadChip').isDisabled(), true);
    assert.equal(await page.locator('#quietNoiseStart').isDisabled(), true);
    assert.equal(await page.locator('#scopeSettingsReadBtn').isDisabled(), true);
    await page.evaluate(() => { window.quietScopeHold = false; window.quietScopeRelease(); });
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    await page.locator('#quietNoiseApplyScope').click();
    await page.waitForFunction(() => !window.quietNoiseControls.running());
    assert.deepEqual(await page.evaluate(() => window.quietScopeCommands.filter(command => command.type === 'apply').map(command => command.channel)), [1, 2, 3, 4]);
    assert.equal(await page.evaluate(() => state.scope.settingsBusy), false);
    assert.deepEqual(await page.evaluate(() => window.quietMockWrites), []);
    assert.equal(t.errors.length, 0, t.errors.join('\n'));
  } finally { await t.close(); }
}
async function roundedTimebaseIsDisplayedAndCaptured(browser) {
  const t=await fixture(browser),{page}=t;
  try {
    await page.locator('#quietNoiseMode').selectOption('vout');
    await mockNoiseScope(page,{roundTimebase:true});
    await page.locator('#quietNoiseTimebaseMs').fill('.123');
    await page.locator('#quietNoiseApplyScope').click();
    await page.waitForFunction(()=>!window.quietNoiseControls.running());
    const commands=await page.evaluate(()=>window.quietScopeCommands);
    assert.equal(commands[0].type,'timebase');
    assert.equal(commands[0].timebaseSeconds,.000123);
    assert.equal(await page.locator('#quietNoiseTimebaseMs').inputValue(),'0.1','Instrument-supported actual timebase replaces the request');
    assert.equal(await page.locator('#quietNoiseWindowMs').inputValue(),'1');
    assert.match(await page.locator('#quietNoiseScopeStatus').getAttribute('class'),/warn/);
    await page.locator('#quietNoiseInputFrequency').fill('2000');
    await page.locator('#quietNoiseMode').selectOption('working');
    await page.locator('#quietNoiseMode').selectOption('vout');
    assert.equal(await page.locator('#quietNoiseTimebaseMs').inputValue(),'0.1','Frequency and mode changes never replace the user/read-back timebase');
    await page.locator('#quietNoiseBlocks').fill('1');
    await page.locator('#quietNoiseInputConfirmed').check();
    await page.locator('#quietNoiseStart').click();
    const start=await t.next('start');
    assert.equal(start.scope.timebaseSeconds,.0001);
    assert.equal(start.settings.windowSeconds,.001);
    t.reply('ready',{quietNoisePeriodicInputSupported:true});
    await t.next('capture');t.reply('block-saved',{index:1,completed:1,summary:{...summary(1),measurementMode:'vout'}});
    await t.next('finish');t.reply('complete',{completed:1});
    await page.waitForFunction(()=>!window.quietNoiseControls.running());
    assert.deepEqual(t.errors,[]);
  }finally{await t.close();}
}
(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    await discoverableWorkflow(browser); await completeFlow(browser); await stopAndUnreliable(browser); await disconnectStops(browser); await invalidAndBackendFailure(browser);
    await voutAnalogFlow(browser, 0); await voutAnalogFlow(browser, 1); await voutWrongStateRejected(browser); await quietVdiffFlow(browser);
    await periodicVdiffAndManualSetup(browser); await workingReconstructionFlow(browser); await oldBridgePeriodicInputRejected(browser); await oldBridgePeriodicInputRejected(browser, 'working'); await noEventsWorkingAndPresetValidation(browser);
    await readScopeOfflineAndPersist(browser); await scopeReadbackValidationIsAtomic(browser); await applyScopeUsesActualCaptureValues(browser); await scopeLocksAndFourChannelApply(browser); await roundedTimebaseIsDisplayedAndCaptured(browser);
    console.log('PASS 19 VDIFF and working-signal UI flows including zero-differential VDIFF, measured-common-mode validation, independent scope trigger, exact quiet timebase, scope read/apply without BLE, atomic readback, persisted modes, rounded capture values, busy locks, automatic continuous VOUT setup and rollback, reconstruction and old-bridge rejection');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
