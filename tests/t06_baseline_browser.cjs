// Offline browser test. Requires Playwright and Edge, with no instrument access.
const assert = require('node:assert/strict');
const { EventEmitter, on } = require('node:events');
const path = require('node:path');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const site = 'http://127.0.0.1:8000';
const defaultPower = { pwrCtl: 3, ampIn: 3, pga: 3, sampAmp: 3, comp: 3 };
const thresholdEncoding = 'code-times-8mv-v2';
const legacyThresholdEncoding = 'code-plus-one-times-8mv-v1';
const samplingPolicy = 'two-cycles-target-points-v1';
const savedPath = 'D:\\test-runs\\20261124_120000_T06_CH1_baseline';
const defaultScopeSettings = {
  ip: '192.168.110.10', port: 5025,
  memoryDepth: 100000,
  channels: [
    { channel: 1, scaleVolts: 0.5, offsetVolts: -2.7, probeRatio: 10 },
    { channel: 2, scaleVolts: 0.5, offsetVolts: -2.7, probeRatio: 10 },
    { channel: 3, scaleVolts: 1, offsetVolts: -2.6, probeRatio: 10 },
    { channel: 4, scaleVolts: 1, offsetVolts: -2.6, probeRatio: 10 },
  ],
  trigger: { sourceChannel: 1, slope: 'rising', levelVolts: null },
};
const windowAt2500Hz = {
  cycles: 2,
  durationSeconds: 0.0008,
  pointsPerChannel: 1000000,
  sampleIntervalSeconds: 8e-10,
  sampleRateSaPerSecond: 1250000000,
  rawCycles: 2,
  rawPointsPerChannel: 1000000,
  targetPointsPerChannel: 1000000,
  targetSampleRateSaPerSecond: 1250000000,
  pointTargetMet: true,
};
const assessment = {
  status: 'ok',
  eventThresholdVolts: 2.5,
  up: { meanMillivolts: 31.8, count: 14, eventCount: 18 },
  down: { meanMillivolts: 32.1, count: 13, eventCount: 17 },
};

async function fixture(browser, startMv, endMv, chipConnected = true, storage = {}) {
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    const filename = url.pathname.slice(1) || 'index.html';
    return route.fulfill({ path: path.join(root, filename) });
  });

  const emitter = new EventEmitter();
  const inbox = on(emitter, 'command', { signal: AbortSignal.timeout(20000) });
  let socket;
  let lastStartProtocol;
  await page.routeWebSocket('**/*', (route) => {
    if (!['/t06', '/scope-control'].includes(new URL(route.url()).pathname)) {
      route.close();
      return;
    }
    socket = route;
    route.onMessage((payload) => emitter.emit('command', JSON.parse(String(payload))));
  });
  await page.goto(site);
  const start = page.locator('#t06StartBtn');
  assert.equal(await start.isDisabled(), true);
  assert.equal(await page.locator('#t06ResumeBtn').isEnabled(), true);
  assert.equal(await page.locator('#t06LastCapture').isHidden(), true);
  assert.match(await page.locator('#t06Baseline .scope-settings-note').first().textContent(), /saves two cycles/);
  assert.equal(await page.locator('#t06StartMv').inputValue(), '8');
  assert.equal(await page.locator('#t06EndMv').inputValue(), '2040');
  assert.equal(await page.locator('#t06FrequencyHz').inputValue(), '1000');
  assert.equal(await page.locator('#t06AmplitudeVpp').inputValue(), '3');
  assert.equal(await page.locator('#t06GainCode').inputValue(), '3');
  assert.equal(await page.locator('#t06VrhMode').inputValue(), '0');
  assert.equal(await page.locator('#t06ChipChannel').inputValue(), '1');
  assert.equal(await page.locator('#t06PruningEnabled').isChecked(), false);
  for (const channel of [1, 2, 3, 4]) {
    assert.equal(await page.locator('#t06ScopeCh' + channel + 'ProbeRatio').inputValue(), '10');
  }
  assert.equal(await page.locator('#t06ConditionsTitle').textContent(), 'Run conditions');
  assert.match(await page.locator('#t06ConditionsSummary').textContent(), /PGA 0x3 · 1×.*VRH 00b · Internal reference [(]default[)].*Frequency 1,000 Hz.*Differential amplitude 3 Vpp/);
  assert.match(await page.locator('#t06SignalSlope').textContent(), /Theoretical rising slope.*source setpoint.*6,000 V\/s = 6 mV\/µs/);
  assert.match(await page.locator('#t06SamplingPlan').textContent(), /100,000 real points\/channel.*two cycles \(2 ms\).*50 MSa\/s/);
  assert.equal(await page.locator('#t06TriggerSource').inputValue(), '1');
  assert.equal(await page.locator('#t06TriggerLevel').inputValue(), '');
  assert.equal(await page.locator('#t06TriggerLevel').getAttribute('placeholder'), 'Auto (range center)');
  assert.equal(await page.locator('#t06MemoryDepth').inputValue(), '100000');
  assert.deepEqual(await page.locator('#t06MemoryDepth option').evaluateAll((options) => options.map(({ value }) => value)),
    ['10000', '100000', '1000000']);
  assert.equal(await page.locator('#t06ScopeCh1Scale').inputValue(), '500');
  assert.equal(await page.locator('#t06ScopeCh2Scale').inputValue(), '500');
  for (const channel of [3, 4]) {
    assert.equal(await page.locator(`#t06ScopeCh${channel}Scale`).inputValue(), '1');
    assert.equal(await page.locator(`#t06ScopeCh${channel}ScaleUnit`).inputValue(), '1');
    assert.equal(await page.locator(`#t06ScopeCh${channel}Offset`).inputValue(), '-2.6');
    assert.equal(await page.locator(`#t06ScopeCh${channel}OffsetUnit`).inputValue(), '1');
  }
  assert.equal(await page.locator('#scopeCh3Offset').inputValue(), '-250');
  await page.evaluate((connected) => {
    state.server = { connected };
    state.chars.regReq = connected ? {} : null;
    window.t06MockRegisters = new Map([[0x00, 0x040c], [0x02, 0x0040],
      [0x0e, 0x010d], [0x16, 0x010d], [0x1e, 0x010d], [0x26, 0x010d],
      [0x18, 0], [0x38, 0xb6db]]);
    window.t06MockWrites = [];
    sendRegReq = async ({ target, op, addr, mask, value }) => {
      const previous = window.t06MockRegisters.get(addr);
      if (op === REG.READ) return { status: REG.OK, value: previous };
      window.t06MockWrites.push({ target, op, addr, mask, value });
      const next = (previous & ~mask) | (value & mask);
      window.t06MockRegisters.set(addr, next);
      return { status: REG.OK, value: next };
    };
    setConnected(connected);
  }, chipConnected);
  await page.locator('#t06StartMv').fill(String(startMv));
  await page.locator('#t06EndMv').fill(String(endMv));
  return {
    page, start, errors,
    resume: page.locator('#t06ResumeBtn'),
    stop: page.locator('#t06StopBtn'),
    status: page.locator('#t06Status'),
    writes: () => page.evaluate(() => window.t06MockWrites),
    next: async (type) => {
      const { value: [command] } = await inbox.next();
      assert.equal(command.type, type);
      if (type === 'start') lastStartProtocol = command.protocol;
      return command;
    },
    reply: (state, values = {}) => socket.send(JSON.stringify({ type: 't06', state, savedPath, ...storage, powerControlSupported: true,
      perChannelProbeRatiosSupported: true, standalonePruningSupported: true,
      ...(state === 'ready' && [11, 12].includes(lastStartProtocol) ? { samplingPolicySupported: true, samplingPolicy } : {}), thresholdEncoding, ...values })),
    replyScope: (state, values = {}) => socket.send(JSON.stringify({ type: 'scope-control', state, ...values })),
    url: () => new URL(socket.url()),
    close: async () => {
      await inbox.return();
      await page.close();
    },
  };
}

async function appliesIndependentPowerConditions(browser) {
  const test = await fixture(browser, 512, 512);
  try {
    const { page } = test;
    const selected = { pwrCtl: 0, ampIn: 3, pga: 2, sampAmp: 4, comp: 7 };
    for (const [element, value] of [['PwrCtl', '0'], ['Pga', '2'], ['SampAmp', '4'], ['Comp', '7']]) {
      await page.locator('#t06Power' + element).selectOption(value);
    }
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /PWR_CTL 25%.*PW_AMPIN Keep current.*PW_PGA 75%.*PW_SAMPAMP 125%.*PW_COMP 200%/);
    await test.start.click();
    const start = await test.next('start');
    assert.equal(start.protocol, 11);
    assert.equal(start.samplingPolicy, samplingPolicy);
    assert.equal(start.thresholdEncoding, thresholdEncoding);
    assert.equal(start.chip.pwCtrl, 0xb6db);
    assert.deepEqual(start.settings.powerLevels, selected);
    assert.equal(await page.locator('#t06PowerPga').isDisabled(), true);
    test.reply('ready', { total: 1, cycles: 2, settings: start.settings });
    const configured = await test.next('configure-chip');
    const bits = 0 | (3 << 3) | (2 << 6) | (4 << 9) | (7 << 12);
    assert.equal(configured.pwCtrl, 0x8000 | bits);
    assert.deepEqual(await test.writes(), [{ target: 1, op: 3, addr: 0x38, mask: 0x7fff, value: bits }]);
    test.reply('configured', { total: 1, settings: start.settings });
    const capture = await test.next('capture');
    assert.equal(capture.pwCtrl, 0x8000 | bits);
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /PW_AMPIN 100%/);
    test.reply('saved', { code: 64, completed: 1, total: 1 });
    await test.next('finish');
    test.reply('complete', { completed: 1, total: 1 });
    await page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.equal(await page.locator('#powerPgaLevel').inputValue(), '3');
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function selectedChipChannelZeroUsesOnlyItsOwnRegister(browser) {
  const test = await fixture(browser, 8, 8);
  try {
    const { page } = test;
    await page.locator('#t06ChipChannel').selectOption('0');
    await page.locator('#t06GainCode').selectOption('5');
    await page.locator('#t06ScopeCh2ProbeRatio').selectOption('1');
    await page.locator('#t06ScopeCh4ProbeRatio').selectOption('1');
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /CH0/);
    assert.match(await page.locator('#t06ScopeChannels').textContent(), /AIN0P.*AIN0N.*AIN0UP.*AIN0DP/s);
    assert.equal(await page.evaluate(() => t06BaselineAPI.readChipSettings().then((chip) => chip.ch1Ctrl)), 0x010d);
    await test.start.click();
    const start = await test.next('start');
    assert.equal(start.chipChannel, 0);
    assert.equal(start.chip.chipChannel, 0);
    assert.equal(start.settings.gainCode, 5);
    assert.deepEqual(start.scope.channels.map((c) => c.probeRatio), [10, 1, 10, 1]);
    assert.ok(start.pruningPolicy == null);
    for (const id of ['t06ChipChannel', 't06PruningEnabled', 't06ScopeCh2ProbeRatio', 't06ProbeChannel']) {
      assert.equal(await page.locator('#' + id).isDisabled(), true);
    }
    test.reply('ready', { chipChannel: 0, total: 1, cycles: 2, settings: start.settings,
      scopeChannels: { 1: 'AIN0P', 2: 'AIN0N', 3: 'AIN0UP', 4: 'AIN0DP' } });
    const configured = await test.next('configure-chip');
    assert.equal(configured.chipChannel, 0);
    assert.equal(configured.ch1Ctrl, 0x0115);
    test.reply('configured', { chipChannel: 0, total: 1, settings: start.settings });
    const capture = await test.next('capture');
    assert.equal(capture.chipChannel, 0);
    assert.equal(capture.ch1Ctrl, 0x0115);
    test.reply('saved', { chipChannel: 0, code: 1, completed: 1, total: 1 });
    await test.next('finish');
    test.reply('complete', { chipChannel: 0, completed: 1, total: 1 });
    await page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.deepEqual(await test.writes(), [
      { target: 1, op: 3, addr: 0x0e, mask: 0x003c, value: 0x0014 },
      { target: 1, op: 3, addr: 0x0e, mask: 0xff00, value: 0x0100 },
    ]);
    assert.equal(await page.evaluate(() => t06MockRegisters.get(0x16)), 0x010d);
    assert.equal(await page.locator('#t06ChipChannel').inputValue(), '0');
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function selectedChannelRejectsLegacyBridgeBeforeAnyWrite(browser) {
  const test = await fixture(browser, 8, 8);
  try {
    await test.page.locator('#t06ChipChannel').selectOption('0');
    await test.page.locator('#t06GainCode').selectOption('5');
    await test.start.click();
    const start = await test.next('start');
    assert.equal(start.chipChannel, 0);
    test.reply('ready', { total: 1, cycles: 2, settings: start.settings });
    await test.next('abort');
    test.reply('aborted', { completed: 0, total: 1 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await test.status.textContent(), /channel|CH0|bridge/i);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function rejectsLegacyBridgeWithoutRequestedFeatureAcknowledgment(browser) {
  for (const feature of ['probe', 'pruning']) {
    const test = await fixture(browser, 8, 8);
    try {
      const { page } = test;
      await page.locator('#t06GainCode').selectOption('5');
      if (feature === 'probe') {
        await page.locator('#t06ScopeCh3ProbeRatio').selectOption('1');
      } else {
        await page.locator('details').filter({ has: page.locator('#t06PruningEnabled') }).locator('summary').click();
        await page.locator('#t06PruningEnabled').check();
      }
      await test.start.click();
      const start = await test.next('start');
      if (feature === 'probe') assert.equal(start.scope.channels[2].probeRatio, 1);
      else assert.ok(start.pruningPolicy);
      test.reply('ready', { total: 1, cycles: 2, settings: start.settings,
        ...(feature === 'probe' ? { perChannelProbeRatiosSupported: undefined }
          : { standalonePruningSupported: false }) });
      await test.next('abort');
      test.reply('aborted', { completed: 0, total: 1 });
      await page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
      assert.match(await test.status.textContent(), feature === 'probe'
        ? /per-channel probe ratios/i : /standalone pruning support/i);
      assert.deepEqual(await test.writes(), []);
      assert.equal(await page.evaluate(() => t06MockRegisters.get(0x16)), 0x010d);
      assert.deepEqual(test.errors, []);
    } finally { await test.close(); }
  }
}

async function setsIndependentScopeProbeChannelsWithoutChip(browser) {
  const test = await fixture(browser, 8, 8, false);
  try {
    const { page } = test;
    const before = await page.locator('#t06ScopeCh1ProbeRatio').inputValue();
    await page.locator('#t06ProbeChannel').selectOption('3');
    await page.locator('#t06Ch1ProbeOneBtn').click();
    assert.deepEqual(await test.next('channel-probe'), {
      type: 'channel-probe', channel: 3, ip: '192.168.110.10', port: 5025, probeRatio: 1,
    });
    test.replyScope('ok', { settings: { channel: 3, probeRatio: 1 }, mismatches: [] });
    await page.waitForFunction(() => !document.querySelector('#t06Ch1ProbeOneBtn').disabled);
    assert.match(await page.locator('#t06Ch1ProbeStatus').textContent(), /CH3.*×1/);
    assert.equal(await page.locator('#t06ScopeCh3ProbeRatio').inputValue(), '1');
    assert.equal(await page.locator('#t06ScopeCh1ProbeRatio').inputValue(), before);
    await page.locator('#t06ProbeChannel').selectOption('4');
    await page.locator('#t06Ch1ProbeTenBtn').click();
    assert.equal((await test.next('channel-probe')).channel, 4);
    test.replyScope('ok', { settings: { channel: 1, probeRatio: 10 }, mismatches: [] });
    await page.waitForFunction(() => !document.querySelector('#t06Ch1ProbeOneBtn').disabled);
    assert.match(await page.locator('#t06Ch1ProbeStatus').getAttribute('class'), /fail|warn/);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function standalonePruningUsesExplicitSettingsAndSeparateSkipCount(browser) {
  const test = await fixture(browser, 8, 2040);
  try {
    const { page } = test;
    assert.equal(await page.locator('#t06PruningEnabled').isChecked(), false);
    await page.locator('details').filter({ has: page.locator('#t06PruningEnabled') }).locator('summary').click();
    await page.locator('#t06PruningEnabled').check();
    await page.locator('#t06PruningVoltageFormula').selectOption('biased-differential');
    await page.locator('#t06PruningThresholdFormula').selectOption('input-times-gain');
    assert.match(await page.locator('#t06PruningSummary').textContent(), /4\.78|five|5/);
    await test.start.click();
    const start = await test.next('start');
    assert.deepEqual(start.pruningPolicy, { version: 1, voltageFormula: 'biased-differential',
      thresholdFormula: 'input-times-gain', peakLimitVolts: 4.78, commonModeVolts: 2.7, emptyCaptureLimit: 5 });
    assert.equal(await page.locator('#t06PruningEnabled').isDisabled(), true);
    test.reply('ready', { total: 255, cycles: 2, settings: start.settings });
    await test.next('configure-chip');
    test.reply('configured', { total: 255, settings: start.settings });
    for (let code = 1; code <= 5; code += 1) {
      assert.equal((await test.next('capture')).code, code);
      test.reply('saved', { code, completed: code, total: 255,
        nextCode: code === 5 ? 256 : code + 1, skippedCodeCount: code === 5 ? 250 : 0 });
    }
    await test.next('finish');
    test.reply('complete', { completed: 5, total: 255, skippedCodeCount: 250 });
    await page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await test.status.textContent(), /5\/255.*250 pruned/);
    assert.deepEqual((await test.writes()).filter((w) => w.mask === 0xff00).map((w) => w.value >>> 8), [1, 2, 3, 4, 5]);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function selectedChipChannelResumeKeepsSavedIdentity(browser) {
  const test = await fixture(browser, 8, 16);
  try {
    const { page } = test;
    await page.locator('#t06ChipChannel').selectOption('0');
    await test.resume.click();
    const discovery = await test.next('resume-info');
    assert.equal(discovery.chipChannel, 0);
    const runName = '20261201_120000_123456_T06_CH0_baseline';
    const settings = { gainCode: 3, vrhMode: 0, frequencyHz: 1000, amplitudeVpp: 1, powerLevels: defaultPower };
    test.reply('resume-info', { chipChannel: 0, runName, savedPath: 'E:\\runs\\CH0-resume',
      firstCode: 1, lastCode: 2, nextCode: 2, completed: 1, total: 2, settings,
      samplingPolicy, scope: defaultScopeSettings, generator: { ip: '192.168.110.11', port: 5555, channel: 1, load: 'INF' } });
    const start = await test.next('start');
    assert.equal(start.chipChannel, 0);
    assert.equal(start.resumeRun, runName);
    assert.equal(start.chip.chipChannel, 0);
    test.reply('ready', { chipChannel: 0, nextCode: 2, completed: 1, total: 2, cycles: 2, settings,
      samplingPolicy, samplingPolicySupported: true });
    const configured = await test.next('configure-chip');
    assert.equal(configured.chipChannel, 0);
    test.reply('configured', { chipChannel: 0, total: 2, settings });
    const capture = await test.next('capture');
    assert.deepEqual([capture.code, capture.chipChannel], [2, 0]);
    test.reply('saved', { chipChannel: 0, code: 2, completed: 2, total: 2 });
    await test.next('finish');
    test.reply('complete', { chipChannel: 0, completed: 2, total: 2 });
    await page.waitForFunction(() => !document.querySelector('#t06ResumeBtn').disabled);
    assert.deepEqual(await test.writes(), [{ target: 1, op: 3, addr: 0x0e, mask: 0xff00, value: 0x0200 }]);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function staticStandalonePruningReturnsWithoutConfigureOrThresholdWrite(browser) {
  const test = await fixture(browser, 8, 2040);
  try {
    const { page } = test;
    await page.locator('#t06ChipChannel').selectOption('0');
    await page.locator('#t06GainCode').selectOption('7');
    await page.locator('#t06AmplitudeVpp').fill('4');
    await page.locator('details').filter({ has: page.locator('#t06PruningEnabled') }).locator('summary').click();
    await page.locator('#t06PruningEnabled').check();
    await test.start.click();
    const start = await test.next('start');
    assert.equal(start.chipChannel, 0);
    assert.ok(start.pruningPolicy);
    test.reply('skipped', { chipChannel: 0, completed: 0, total: 255, skippedCodeCount: 255,
      skipDecision: { reason: 'peak-voltage-exceeds-limit' } });
    await page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await test.status.textContent(), /condition skipped.*no waveform measured.*peak-voltage-exceeds-limit/i);
    assert.deepEqual(await test.writes(), []);
    assert.equal(await page.evaluate(() => t06MockRegisters.get(0x0e)), 0x010d);
    assert.equal(await page.locator('#t06ChipChannel').isEnabled(), true);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function usesNewThresholdRegisterEncoding(browser) {
  const test = await fixture(browser, 8, 2040);
  try {
    const result = await test.page.evaluate(async () => {
      document.getElementById('ch1VthMv').value = '8';
      const planned = getChannelRegisterPlan(1)[0].value;
      const before = await readChipCh1Threshold();
      const maximum = await writeChipCh1Threshold(2040);
      const minimum = await writeChipCh1Threshold(8);
      const invalid = [];
      for (const value of [0, 7, 2048]) {
        try { await writeChipCh1Threshold(value); }
        catch (_) { invalid.push(value); }
      }
      await writeChipCh1ThresholdCode(0); // Existing raw code remains available to legacy resume.
      return { planned, before, maximum, minimum, invalid, zero: await readChipCh1Threshold() };
    });
    assert.equal(result.planned, 0x010d);
    assert.equal(result.before, 8);
    assert.equal(result.maximum, 2040);
    assert.equal(result.minimum, 8);
    assert.deepEqual(result.invalid, [0, 7, 2048]);
    assert.equal(result.zero, 0);
    assert.deepEqual(await test.writes(), [
      { target: 1, op: 3, addr: 0x16, mask: 0xff00, value: 0xff00 },
      { target: 1, op: 3, addr: 0x16, mask: 0xff00, value: 0x0100 },
      { target: 1, op: 3, addr: 0x16, mask: 0xff00, value: 0 },
    ]);
    await test.start.click();
    const start = await test.next('start');
    assert.deepEqual([start.startCode, start.endCode], [1, 255]);
    assert.equal(start.thresholdEncoding, thresholdEncoding);
    test.reply('error', { message: 'Mock end of encoding check', completed: 0, total: 255 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function rejectsUnconfirmedThresholdEncoding(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.start.click();
    await test.next('start');
    test.reply('ready', { total: 3, cycles: 2, thresholdEncoding: undefined });
    const abort = await test.next('abort');
    assert.match(abort.reason, /threshold encoding does not match/);
    test.reply('aborted', { completed: 0, total: 3 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function rejectsUnsupportedTargetPointCapture(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.start.click();
    await test.next('start');
    test.reply('ready', { total: 3, cycles: 2, samplingPolicySupported: false, samplingPolicy: undefined });
    const abort = await test.next('abort');
    assert.match(abort.reason, /does not support two-cycle target-point capture/);
    test.reply('aborted', { completed: 0, total: 3 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function rejectsPowerWriteReadbackMismatch(browser) {
  const test = await fixture(browser, 512, 512);
  try {
    await test.page.locator('#t06PowerComp').selectOption('7');
    await test.start.click();
    const start = await test.next('start');
    await test.page.evaluate(() => {
      const prior = sendRegReq;
      sendRegReq = (request) => request.addr === 0x38 && request.op === REG.UPDATE_BITS
        ? Promise.resolve({ status: REG.OK, value: 0xb6db }) : prior(request);
    });
    test.reply('ready', { total: 1, cycles: 2, settings: start.settings });
    await test.next('abort');
    test.reply('aborted', { completed: 0, total: 1 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await test.status.textContent(), /power readback mismatched/);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function updatesRunConditionsImmediately(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    const { page } = test;
    const summary = page.locator('#t06ConditionsSummary');
    const slope = page.locator('#t06SignalSlope');
    await page.locator('#t06AmplitudeVpp').fill('6');
    assert.match(await slope.textContent(), /12,000 V\/s = 12 mV\/µs/);
    await page.locator('#t06FrequencyHz').fill('2000');
    assert.match(await slope.textContent(), /24,000 V\/s = 24 mV\/µs/);
    assert.match(await page.locator('#t06SamplingPlan').textContent(), /100,000 real points\/channel.*two cycles \(1 ms\).*100 MSa\/s/);
    await page.locator('#t06MemoryDepth').selectOption('10000');
    assert.match(await page.locator('#t06SamplingPlan').textContent(), /10,000 real points\/channel.*10 MSa\/s/);
    await page.locator('#t06MemoryDepth').selectOption('100000');
    await page.locator('#t06FrequencyHz').fill('100000');
    assert.match(await page.locator('#t06SamplingPlan').textContent(), /two cycles \(20 µs\).*5 GSa\/s.*four-channel 2 GSa\/s.*maximum real samples/);
    await page.locator('#t06FrequencyHz').fill('2000');
    await page.locator('#t06GainCode').selectOption('5');
    await page.locator('#t06VrhMode').selectOption('2');
    assert.match(await summary.textContent(), /PGA 0x5 · 2×.*External reference input.*2,000 Hz.*6 Vpp/);
    await page.locator('#languageSelect').selectOption('zh');
    assert.match(await summary.textContent(), /PGA 0x5 · 2×.*外部基准输入.*2,000 Hz.*6 Vpp/);
    assert.match(await slope.textContent(), /理论上升斜率（信号源设定） 24,000 V\/s = 24 mV\/µs/);
    assert.equal(await page.locator('#t06GainCode').inputValue(), '5');
    assert.equal(await page.locator('#t06VrhMode').inputValue(), '2');
    assert.equal(await page.locator('#t06FrequencyHz').inputValue(), '2000');
    assert.equal(await page.locator('#t06AmplitudeVpp').inputValue(), '6');
    await page.locator('#t06GainCode').selectOption('current');
    await page.locator('#t06VrhMode').selectOption('current');
    assert.match(await summary.textContent(), /PGA 保持当前（开始时回读确认）.*VRH 保持当前（开始时回读确认）/);
    await page.locator('#t06AmplitudeVpp').fill('');
    assert.match(await slope.textContent(), /输入有效频率与差分幅度后计算/);
    assert.doesNotMatch(await summary.textContent(), /NaN|undefined/);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function completesSweep(browser) {
  const test = await fixture(browser, 32, 40);
  try {
    const { page } = test;
    assert.ok(await page.evaluate(() => Boolean(document.querySelector('#t06Baseline')
      .compareDocumentPosition(document.querySelector('#scopeAnalogMonitor')) & Node.DOCUMENT_POSITION_FOLLOWING)));
    await page.locator('#generatorChannel').selectOption('2');
    await page.locator('#generatorLoad').selectOption('50');
    await page.locator('#scopeAccessKey').fill('fixture + key');
    await page.locator('#t06GainCode').selectOption('5');
    await page.locator('#t06VrhMode').selectOption('2');
    await page.locator('#t06FrequencyHz').fill('2500');
    await page.locator('#t06AmplitudeVpp').fill('3.25');
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /PGA 0x5 · 2×.*External reference input.*2,500 Hz.*3.25 Vpp/);
    assert.match(await page.locator('#t06SignalSlope').textContent(), /16,250 V\/s = 16.25 mV\/µs/);
    await page.locator('#t06ScopeCh1Scale').fill('750');
    await page.locator('#t06ScopeCh1ScaleUnit').selectOption('1');
    assert.equal(await page.locator('#t06ScopeCh1Scale').inputValue(), '0.75');
    await page.locator('#t06ScopeCh4OffsetUnit').selectOption('0.001');
    await page.locator('#t06ScopeCh4Offset').fill('-1250');
    await page.locator('#t06TriggerSource').selectOption('4');
    await page.locator('#t06TriggerSlope').selectOption('falling');
    await page.locator('#t06TriggerLevel').fill('1.75');
    await page.locator('#t06MemoryDepth').selectOption('1000000');
    await test.start.click();
    const run = await test.next('start');
    assert.equal(test.url().pathname, '/t06');
    assert.equal(test.url().searchParams.get('key'), 'fixture + key');
    assert.equal(run.protocol, 11);
    assert.equal(run.samplingPolicy, samplingPolicy);
    assert.equal(run.thresholdEncoding, thresholdEncoding);
    assert.deepEqual(run.scope, {
      ...defaultScopeSettings,
      memoryDepth: 1000000,
      channels: [
        { ...defaultScopeSettings.channels[0], scaleVolts: 0.75 },
        defaultScopeSettings.channels[1],
        defaultScopeSettings.channels[2],
        { ...defaultScopeSettings.channels[3], offsetVolts: -1.25 },
      ],
      trigger: { sourceChannel: 4, slope: 'falling', levelVolts: 1.75 },
    });
    assert.deepEqual(run.generator, { ip: '192.168.110.11', port: 5555, channel: 2, load: '50' });
    assert.deepEqual([run.startCode, run.endCode], [4, 5]);
    assert.equal(run.chip.ch1Ctrl, 0x010d);
    assert.equal(run.chip.glbCtrl0, 0x040c);
    assert.equal(run.chip.glbCtrl1, 0x0040);
    assert.deepEqual(run.settings, { gainCode: 5, vrhMode: 2, frequencyHz: 2500, amplitudeVpp: 3.25, powerLevels: defaultPower });
    assert.equal(await page.locator('#t06GainCode').isDisabled(), true);
    assert.equal(await page.locator('#t06VrhMode').isDisabled(), true);
    assert.equal(await page.locator('#t06FrequencyHz').isDisabled(), true);
    assert.equal(await page.locator('#t06AmplitudeVpp').isDisabled(), true);
    assert.equal(await page.locator('#t06ScopeCh1Scale').isDisabled(), true);
    assert.equal(await page.locator('#t06ScopeCh4OffsetUnit').isDisabled(), true);
    assert.equal(await page.locator('#t06TriggerSource').isDisabled(), true);
    assert.equal(await page.locator('#t06TriggerSlope').isDisabled(), true);
    assert.equal(await page.locator('#t06TriggerLevel').isDisabled(), true);
    assert.equal(await page.locator('#t06MemoryDepth').isDisabled(), true);
    assert.equal(await page.locator('#t06Ch1ProbeOneBtn').isDisabled(), true);
    assert.deepEqual(await test.writes(), []);
    test.reply('preparing', { total: 2 });
    const normalizedSettings = { ...run.settings, nominalGain: 2, vrhModeName: 'external-input' };
    test.reply('ready', { total: 2, cycles: 2, settings: normalizedSettings });
    const configured = await test.next('configure-chip');
    assert.deepEqual(configured, { type: 'configure-chip', ch1Ctrl: 0x0115, glbCtrl0: 0x140c, glbCtrl1: 0x0040, pwCtrl: 0xb6db });
    assert.deepEqual(await test.writes(), [
      { target: 1, op: 3, addr: 0x16, mask: 0x003c, value: 0x0014 },
      { target: 1, op: 3, addr: 0x00, mask: 0x1800, value: 0x1000 },
    ]);
    test.reply('configured', { total: 2, settings: normalizedSettings });
    const first = await test.next('capture');
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /Adopted run conditions.*PGA 0x5 · 2×.*External reference input.*2,500 Hz.*3.25 Vpp/);
    assert.deepEqual([first.code, first.ch1Ctrl, first.glbCtrl0], [4, 0x0415, 0x140c]);
    assert.equal(await page.locator('#scopePgaApplyBtn').isDisabled(), true);
    assert.equal(await page.locator('#generatorApplyBtn').isDisabled(), true);
    assert.equal((await test.writes()).length, 3);
    test.reply('capture-progress', { phase: 'acquiring', code: 4, completed: 0, total: 2 });
    test.reply('capture-progress', { phase: 'exporting', channel: 2, points: 15000, totalPoints: 1000000 });
    await page.waitForFunction(() => document.querySelector('#t06Status').textContent.includes('CH2'));
    assert.match(await test.status.textContent(), /Saving 32 mV · CH2 · 15,000\/1,000,000 points/);
    test.reply('saved', { code: 4, completed: 1, total: 2, window: windowAt2500Hz,
      assessment: { ...assessment, quality: 'review-required' } });
    const second = await test.next('capture');
    assert.deepEqual([second.code, second.ch1Ctrl, second.glbCtrl0], [5, 0x0515, 0x140c]);
    assert.match(await page.locator('#t06Assessment').textContent(), /32 mV code.*UP 31\.8 mV.*14 eligible steps, 18 events.*DOWN 32\.1 mV/);
    assert.match(await page.locator('#t06Assessment').textContent(), /needs review/);
    assert.match(await page.locator('#t06LastCapture').getAttribute('class'), /warn/);
    const sampling = await page.locator('#t06Sampling').textContent();
    assert.match(sampling, /2 cycles \(800 µs, 1,000,000 points\/channel\).*0.8 ns\/sample \(1.25 GSa\/s\)/);
    assert.match(sampling, /2 cycles \(1,000,000 points\/channel\)/);
    assert.match(sampling, /Target 1,000,000 points\/channel \(1.25 GSa\/s\): met/);
    test.reply('saved', { code: 5, completed: 2, total: 2,
      window: { ...windowAt2500Hz, inputDifferentialVpp: 3, pointTargetMet: false, pointsPerChannel: 40000 },
      inputAmplitudeVerified: false, screenshotStatus: 'missing',
      assessment: { ...assessment, status: 'partial', up: { ...assessment.up, pairing: 'opposite-direction' },
        down: { meanMillivolts: null, count: 0, eventCount: 2 } } });
    await test.next('finish');
    test.reply('complete', { completed: 2, total: 2 });
    await page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await page.locator('#t06Sampling').textContent(), /40,000 points\/channel.*not met.*real samples were saved/);
    assert.ok((await test.status.textContent()).includes(savedPath));
    assert.match(await test.status.textContent(), /Generator output remains on and the oscilloscope has resumed continuous acquisition/);
    await page.locator('#languageSelect').selectOption('zh');
    assert.match(await page.locator('#t06Assessment').textContent(), /40 mV 档.*DOWN 样本不足（0 段有效步幅，2 个事件）/);
    assert.match(await page.locator('#t06Assessment').textContent(), /差分输入实测 3 Vpp，超出设定容差/);
    assert.match(await page.locator('#t06Assessment').textContent(), /UP 31\.8 mV.*以上一反向事件为参考/);
    assert.match(await page.locator('#t06Assessment').textContent(), /示波器截图读取超时或失败，波形已保存/);
    assert.match(await page.locator('#t06LastCapture').getAttribute('class'), /\bwarn\b/);
    assert.equal(await page.locator('#scopePgaApplyBtn').isEnabled(), true);
    assert.equal(await page.locator('#t06ScopeCh1Scale').isEnabled(), true);
    assert.equal(await page.locator('#t06TriggerLevel').isEnabled(), true);
    assert.equal(await page.locator('#t06MemoryDepth').isEnabled(), true);
    assert.equal(await page.locator('#scopeCh1Scale').inputValue(), '100');
    assert.equal(await page.locator('#generatorAmplitude').inputValue(), '1');
    assert.deepEqual(await test.writes(), [
      { target: 1, op: 3, addr: 0x16, mask: 0x003c, value: 0x0014 },
      { target: 1, op: 3, addr: 0x00, mask: 0x1800, value: 0x1000 },
      { target: 1, op: 3, addr: 0x16, mask: 0xff00, value: 0x0400 },
      { target: 1, op: 3, addr: 0x16, mask: 0xff00, value: 0x0500 },
    ]);
    await test.start.click();
    await test.next('start');
    assert.equal(await page.locator('#t06LastCapture').isHidden(), true);
    test.reply('error', { message: 'Mock end of next run', completed: 0, total: 2 });
    await page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function stopsAfterCurrentCapture(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.page.locator('#t06GainCode').selectOption('current');
    await test.page.locator('#t06VrhMode').selectOption('current');
    await test.start.click();
    const run = await test.next('start');
    assert.deepEqual(run.settings, { gainCode: 3, vrhMode: 0, frequencyHz: 1000, amplitudeVpp: 3, powerLevels: defaultPower });
    assert.deepEqual(run.scope, defaultScopeSettings);
    test.reply('ready', { total: 3, cycles: 2 });
    assert.equal((await test.next('configure-chip')).ch1Ctrl, 0x010d);
    assert.deepEqual(await test.writes(), []);
    test.reply('configured', { total: 3 });
    assert.equal((await test.next('capture')).code, 1);
    assert.match(await test.page.locator('#t06ConditionsSummary').textContent(), /Adopted run conditions.*PGA 0x3 · 1×.*Internal reference [(]default[)]/);
    assert.doesNotMatch(await test.page.locator('#t06ConditionsSummary').textContent(), /Keep current/);
    await test.stop.click();
    test.reply('saved', { code: 1, completed: 1, total: 3 });
    assert.equal(typeof (await test.next('abort')).reason, 'string');
    test.reply('aborted', { message: 'stopped', completed: 1, total: 3 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.ok((await test.status.textContent()).includes(savedPath));
    assert.equal((await test.writes()).length, 1);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function stopsOnBridgeError(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.start.click();
    await test.next('start');
    test.reply('ready', { total: 3, cycles: 2 });
    await test.next('configure-chip');
    test.reply('configured', { total: 3 });
    assert.equal((await test.next('capture')).code, 1);
    test.reply('error', { message: 'Scope did not trigger', completed: 0, total: 3 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await test.status.textContent(), /Scope did not trigger/);
    assert.ok((await test.status.textContent()).includes(savedPath));
    assert.equal((await test.writes()).length, 1);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function retainsConfirmedSaveIfScopeRunRecoveryFails(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.start.click();
    await test.next('start');
    test.reply('preparing', { phase: 'retrying-control', operation: 'read scope identity/status/sample rate', attempt: 2, maxAttempts: 6 });
    await test.page.waitForFunction(() => document.querySelector('#t06Status').textContent.includes('fresh connection 2/6'));
    test.reply('ready', { total: 3, cycles: 2 });
    await test.next('configure-chip');
    test.reply('configured', { total: 3 });
    assert.equal((await test.next('capture')).code, 1);
    test.reply('capture-progress', { phase: 'retrying-control', operation: 'start AUTO/RUN', attempt: 3, maxAttempts: 6 });
    await test.page.waitForFunction(() => document.querySelector('#t06Status').textContent.includes('fresh connection 3/6'));
    test.reply('error', { message: 'Threshold 0x01 is already saved; could not restore scope acquisition', completed: 1, total: 3, skippedCodeCount: 0 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await test.status.textContent(), /Confirmed 1\/3 thresholds/);
    assert.match(await test.status.textContent(), /already saved/);
    assert.equal((await test.writes()).length, 1);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function doesNotWriteChipWhenBridgeRejectsSetup(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.page.locator('#t06GainCode').selectOption('5');
    await test.page.locator('#t06VrhMode').selectOption('1');
    await test.start.click();
    await test.next('start');
    test.reply('error', { message: 'Oscilloscope is busy', completed: 0, total: 3 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await test.status.textContent(), /Oscilloscope is busy/);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function rejectsStaleFourCycleBridge(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.page.locator('#t06GainCode').selectOption('5');
    await test.start.click();
    assert.equal((await test.next('start')).protocol, 11);
    test.reply('error', { message: 'Expected T06 start protocol 5 or 6' });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.match(await test.status.textContent(), /Restart the updated bridge and refresh the page/);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function rejectsWrongCycleCapability(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.page.locator('#t06GainCode').selectOption('5');
    await test.start.click();
    await test.next('start');
    test.reply('ready', { total: 3 });
    const abort = await test.next('abort');
    assert.match(abort.reason, /does not support two-cycle T06 capture/);
    test.reply('aborted', { completed: 0, total: 3 });
    await test.page.waitForFunction(() => !document.querySelector('#t06StartBtn').disabled);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function resumesWithSavedSettings(browser, encoding = legacyThresholdEncoding, savedSamplingPolicy, grouped = false) {
  const runName = '20261124_120000_123456_T06_CH1_baseline';
  const groupedPath = 'E:\\runs\\20261124_115900_T06_batch_PGA0-7_Input1-4Vpp_Th01-FF\\conditions\\20261124_120000_PGA5_3p25Vpp_2500Hz_Th03-06';
  const test = await fixture(browser, 1000, 1008, true, grouped ? { runName, savedPath: groupedPath } : {});
  try {
    const { page } = test;
    await page.locator('#t06GainCode').selectOption('0');
    await page.locator('#t06VrhMode').selectOption('0');
    await page.locator('#t06FrequencyHz').fill('3000');
    await page.locator('#t06AmplitudeVpp').fill('');
    assert.equal(await test.resume.isEnabled(), true);
    await test.resume.click();
    assert.deepEqual(await test.next('resume-info'), { type: 'resume-info', protocol: 8, chipChannel: 1 });
    assert.equal(await test.resume.isDisabled(), true);
    assert.equal(await test.start.isDisabled(), true);
    assert.deepEqual(await test.writes(), []);
    await page.evaluate(() => {
      window.t06MockRegisters.set(0x16, 0x0415);
      window.t06MockRegisters.set(0x00, 0x140c);
    });
    const savedSettings = { gainCode: 5, vrhMode: 2, frequencyHz: 2500, amplitudeVpp: 3.25,
      powerLevels: { ...defaultPower, comp: 7 } };
    test.reply('resume-info', {
      thresholdEncoding: encoding,
      samplingPolicy: savedSamplingPolicy,
      completed: 2, total: 4, firstCode: 3, lastCode: 6, nextCode: 5,
      settings: savedSettings,
      scope: defaultScopeSettings,
      generator: { ip: '192.168.110.11', port: 5555, channel: 2, load: '50' },
      initialChip: { ch1Ctrl: 0x010d, glbCtrl0: 0x040c, glbCtrl1: 0x0040 },
    });
    const start = await test.next('start');
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /Saved resume conditions.*PGA 0x5 · 2×.*External reference input.*2,500 Hz.*3.25 Vpp/);
    assert.match(await page.locator('#t06SignalSlope').textContent(), /16,250 V\/s = 16.25 mV\/µs/);
    assert.match(await page.locator('#t06SamplingPlan').textContent(), savedSamplingPolicy
      ? /100,000 real points\/channel.*125 MSa\/s/ : /historical acquisition policy/);
    assert.deepEqual(start, {
      type: 'start', protocol: 8, chipChannel: 1, resumeRun: grouped ? runName : '20261124_120000_T06_CH1_baseline', chip: { ch1Ctrl: 0x0415, glbCtrl0: 0x140c, glbCtrl1: 0x0040, pwCtrl: 0xb6db },
      build: start.build,
    });
    test.reply('ready', { completed: 2, total: 4, nextCode: 5, cycles: 2, settings: savedSettings, thresholdEncoding: encoding,
      samplingPolicy: savedSamplingPolicy, samplingPolicySupported: Boolean(savedSamplingPolicy) });
    assert.deepEqual(await test.next('configure-chip'), { type: 'configure-chip', ...start.chip, pwCtrl: 0xf6db });
    assert.deepEqual(await test.writes(), [{ target: 1, op: 3, addr: 0x38, mask: 0x7fff, value: 0x76db }]);
    test.reply('configured', { total: 4, settings: savedSettings });
    assert.equal((await test.next('capture')).code, 5);
    assert.match(await test.status.textContent(), encoding === legacyThresholdEncoding ? /Capturing 48 mV/ : /Capturing 40 mV/);
    assert.match(await test.status.textContent(), /saved 2\/4 thresholds/);
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /Adopted resume conditions.*2,500 Hz.*3.25 Vpp/);
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /PW_COMP 200%/);
    await page.locator('#languageSelect').selectOption('zh');
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /续扫采用条件.*PGA 0x5 · 2×.*外部基准输入.*2,500 Hz.*3.25 Vpp/);
    assert.match(await page.locator('#t06SignalSlope').textContent(), /16.25 mV\/µs/);
    assert.equal(await page.locator('#t06FrequencyHz').inputValue(), '3000');
    assert.equal(await page.locator('#t06AmplitudeVpp').inputValue(), '');
    await page.locator('#languageSelect').selectOption('en');
    test.reply('saved', { code: 5, completed: 3, total: 4, window: windowAt2500Hz, assessment });
    assert.equal((await test.next('capture')).code, 6);
    test.reply('saved', { code: 6, completed: 4, total: 4, window: windowAt2500Hz, assessment });
    await test.next('finish');
    test.reply('complete', { completed: 4, total: 4 });
    await page.waitForFunction(() => !document.querySelector('#t06ResumeBtn').disabled);
    assert.match(await test.status.textContent(), /Saved 4\/4 thresholds/);
    assert.ok((await test.status.textContent()).includes(grouped ? groupedPath : savedPath));
    assert.match(await page.locator('#t06ConditionsSummary').textContent(), /Adopted resume conditions.*2,500 Hz.*3.25 Vpp/);
    assert.deepEqual(await test.writes(), [
      { target: 1, op: 3, addr: 0x38, mask: 0x7fff, value: 0x76db },
      { target: 1, op: 3, addr: 0x16, mask: 0xff00, value: 0x0500 },
      { target: 1, op: 3, addr: 0x16, mask: 0xff00, value: 0x0600 },
    ]);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function resumesLegacyZeroCodeWithoutRemapping(browser) {
  const test = await fixture(browser, 8, 24);
  try {
    await test.resume.click();
    await test.next('resume-info');
    const settings = { gainCode: 3, vrhMode: 0, frequencyHz: 1000, amplitudeVpp: 3, powerLevels: defaultPower };
    test.reply('resume-info', { completed: 0, total: 1, firstCode: 0, lastCode: 0, nextCode: 0,
      settings, thresholdEncoding: undefined });
    await test.next('start');
    test.reply('ready', { completed: 0, total: 1, nextCode: 0, cycles: 2, settings, thresholdEncoding: undefined });
    await test.next('configure-chip');
    test.reply('configured', { total: 1, settings });
    const capture = await test.next('capture');
    assert.equal(capture.code, 0);
    assert.equal(capture.ch1Ctrl, 0x000d);
    assert.match(await test.status.textContent(), /Capturing 8 mV/);
    test.reply('saved', { code: 0, completed: 1, total: 1 });
    await test.next('finish');
    test.reply('complete', { completed: 1, total: 1 });
    await test.page.waitForFunction(() => !document.querySelector('#t06ResumeBtn').disabled);
    assert.deepEqual(await test.writes(), [{ target: 1, op: 3, addr: 0x16, mask: 0xff00, value: 0 }]);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function showsResumeDiscoveryError(browser) {
  const test = await fixture(browser, 8, 24, false);
  try {
    await test.resume.click();
    await test.next('resume-info');
    test.reply('error', { message: 'No interrupted T06 run' });
    await test.page.waitForFunction(() => !document.querySelector('#t06ResumeBtn').disabled);
    assert.match(await test.status.textContent(), /Could not resume the last T06 run.*No interrupted T06 run/);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function finalizesCompleteCheckpointWithoutChip(browser) {
  const test = await fixture(browser, 8, 24, false);
  try {
    await test.resume.click();
    await test.next('resume-info');
    test.reply('resume-info', {
      thresholdEncoding: undefined,
      completed: 3, total: 3, firstCode: 0, lastCode: 2, nextCode: 3,
      settings: { gainCode: 3, vrhMode: 0, frequencyHz: 1000, amplitudeVpp: 3 },
    });
    const start = await test.next('start');
    assert.deepEqual(start, { type: 'start', protocol: 8, chipChannel: 1, resumeRun: '20261124_120000_T06_CH1_baseline', build: start.build });
    test.reply('ready', { completed: 3, total: 3, nextCode: 3, cycles: 2, thresholdEncoding: undefined });
    await test.next('finish');
    assert.match(await test.page.locator('#t06ConditionsSummary').textContent(), /Saved resume conditions.*PGA 0x3 · 1×.*1,000 Hz.*3 Vpp/);
    test.reply('complete', { completed: 3, total: 3 });
    await test.page.waitForFunction(() => !document.querySelector('#t06ResumeBtn').disabled);
    assert.match(await test.status.textContent(), /Saved 3\/3 thresholds/);
    assert.doesNotMatch(await test.status.textContent(), /Generator output/);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function setsCh1ProbeWithoutChip(browser) {
  const test = await fixture(browser, 8, 24, false);
  try {
    const one = test.page.locator('#t06Ch1ProbeOneBtn');
    const ten = test.page.locator('#t06Ch1ProbeTenBtn');
    const probeStatus = test.page.locator('#t06Ch1ProbeStatus');
    const scopeStatus = test.page.locator('#scopeSettingsReadBtn');
    await test.page.locator('#scopeAccessKey').fill('local-key');
    assert.equal(await test.start.isDisabled(), true);
    assert.equal(await one.isEnabled(), true);
    assert.equal(await probeStatus.isHidden(), true);
    await one.click();
    assert.deepEqual(await test.next('ch1-probe'), {
      type: 'ch1-probe', ip: '192.168.110.10', port: 5025, probeRatio: 1,
    });
    assert.equal(test.url().pathname, '/scope-control');
    assert.equal(test.url().searchParams.get('key'), 'local-key');
    assert.equal(await one.isDisabled(), true);
    assert.equal(await ten.isDisabled(), true);
    assert.equal(await scopeStatus.isDisabled(), true);
    test.replyScope('ok', { settings: { probeRatio: 1 }, mismatches: [] });
    await test.page.waitForFunction(() => !document.querySelector('#t06Ch1ProbeTenBtn').disabled);
    assert.match(await probeStatus.textContent(), /CH1 probe attenuation reads ×1/);
    await test.page.locator('#languageSelect').selectOption('zh');
    assert.match(await probeStatus.textContent(), /CH1 探头倍率回读为 ×1/);
    await ten.click();
    assert.equal((await test.next('ch1-probe')).probeRatio, 10);
    test.replyScope('warning', { settings: { probeRatio: 1 }, mismatches: ['probeRatio mismatch'] });
    await test.page.waitForFunction(() => !document.querySelector('#t06Ch1ProbeTenBtn').disabled);
    assert.match(await probeStatus.textContent(), /请求 CH1 ×10，示波器回读 ×1/);
    assert.match(await probeStatus.getAttribute('class'), /warn/);
    await ten.click();
    await test.next('ch1-probe');
    test.replyScope('error', { message: 'Scope unavailable' });
    await test.page.waitForFunction(() => !document.querySelector('#t06Ch1ProbeTenBtn').disabled);
    assert.match(await probeStatus.textContent(), /Scope unavailable/);
    assert.match(await probeStatus.getAttribute('class'), /fail/);
    assert.equal(await scopeStatus.isEnabled(), true);
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally {
    await test.close();
  }
}

async function batchOwnershipBlocksManualActionsBetweenJobs(browser) {
  const test = await fixture(browser, 8, 8);
  try {
    const result = await test.page.evaluate(async () => {
      let actions = 0;
      t06BaselineAPI.setBatchOwner(true);
      const betweenJobs = !t06BaselineControls.running();
      await run(async () => { actions += 1; });
      const whileOwned = actions;
      t06BaselineAPI.setBatchOwner(false);
      await run(async () => { actions += 1; });
      return { betweenJobs, whileOwned, afterRelease: actions };
    });
    assert.deepEqual(result, { betweenJobs: true, whileOwned: 0, afterRelease: 1 });
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function queuePreparationLocksSingleRunsAndManualWrites(browser) {
  const test = await fixture(browser, 8, 8);
  try {
    const result = await test.page.evaluate(async () => {
      let actions = 0;
      const originalBatch = window.t06BatchControls;
      const originalCompare = window.t06PgaCompareControls;
      window.t06BatchControls = { running: () => true };
      t06BaselineControls.syncControls();
      const batchBlockedSingle = document.getElementById('t06StartBtn').disabled;
      await run(async () => { actions += 1; });
      window.t06BatchControls = originalBatch;
      window.t06PgaCompareControls = { running: () => true };
      t06BaselineControls.syncControls();
      const compareBlockedSingle = document.getElementById('t06StartBtn').disabled;
      await run(async () => { actions += 1; });
      window.t06PgaCompareControls = originalCompare;
      t06BaselineControls.syncControls();
      document.getElementById('t06StartMv').value = '2040';
      document.getElementById('t06EndMv').value = '8';
      document.getElementById('t06FrequencyHz').value = '';
      const acquisition = t06BaselineAPI.getAcquisitionSettings();
      return { batchBlockedSingle, compareBlockedSingle, actions, target: acquisition.scope.memoryDepth };
    });
    assert.deepEqual(result, { batchBlockedSingle: true, compareBlockedSingle: true, actions: 0, target: 100000 });
    assert.deepEqual(await test.writes(), []);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function batchJobPreservesPowerRegardlessOfSingleRunSelectors(browser) {
  const test = await fixture(browser, 8, 8);
  try {
    const { page } = test;
    await page.locator('#t06PowerPga').selectOption('7');
    await page.locator('#t06ChipChannel').selectOption('0');
    await page.locator('details').filter({ has: page.locator('#t06PruningEnabled') }).locator('summary').click();
    await page.locator('#t06PruningEnabled').check();
    await page.locator('#t06PruningVoltageFormula').selectOption('user-common-mode-times-gain');
    await page.locator('#t06PruningThresholdFormula').selectOption('input-divided-by-gain');
    await page.evaluate(({ scope, generator }) => {
      const fixedChip = { ch1Ctrl: t06MockRegisters.get(0x16), glbCtrl0: t06MockRegisters.get(0),
        glbCtrl1: t06MockRegisters.get(2), pwCtrl: t06MockRegisters.get(0x38) };
      window.singleRunBeforeBatch = ['t06Status', 't06ConditionsSummary', 't06Assessment', 't06Sampling'].map((id) => document.getElementById(id).textContent);
      window.batchProgressSnapshots = [];
      t06BaselineAPI.setBatchOwner(true);
      window.batchResult = t06BaselineAPI.runBatchJob({ batchId: '20261126_160000_123456_T06_batch',
        jobId: 'job_001', jobIndex: 0, job: { gainCode: 5, vrhMode: 0, frequencyHz: 1000, amplitudeVpp: 1 },
        fixedChip, scope, generator, includeZero: false,
        onProgress(snapshot) {
          window.batchProgressSnapshots.push(snapshot);
          if (window.batchProgressSnapshots.length === 1) throw new Error('Simulated display error must not interrupt capture');
        } });
    }, { scope: defaultScopeSettings, generator: { ip: '192.168.110.11', port: 5555, channel: 1, load: 'INF' } });
    const start = await test.next('start');
    assert.equal(start.protocol, 12);
    assert.equal(start.chipChannel, 1);
    assert.ok(start.pruningPolicy == null);
    assert.deepEqual(start.batchContext, { batchId: '20261126_160000_123456_T06_batch', jobId: 'job_001' });
    assert.deepEqual(start.settings.powerLevels, defaultPower);
    assert.deepEqual([start.startCode, start.endCode], [1, 255]);
    test.reply('ready', { total: 255, cycles: 2, settings: start.settings });
    const configured = await test.next('configure-chip');
    assert.equal(configured.pwCtrl, 0xb6db);
    assert.equal((await test.writes()).some((write) => write.addr === 0x38), false);
    assert.equal((await test.writes()).some((write) => write.addr === 0x0e), false);
    test.reply('configured', { total: 255, settings: start.settings });
    const capture = await test.next('capture');
    assert.equal(capture.code, 1);
    test.reply('capture-progress', { phase: 'exporting', channel: 2, points: 30000, totalPoints: 100000 });
    await page.waitForFunction(() => window.batchProgressSnapshots.some((s) => s.channel === 2 && s.points === 30000));
    const reading = await page.evaluate(() => window.batchProgressSnapshots.at(-1));
    assert.deepEqual([reading.completed, reading.total, reading.jobId], [0, 255, 'job_001']);
    assert.match(reading.en, /CH2.*30,000\/100,000/);
    assert.deepEqual(await page.evaluate(() => ['t06Status', 't06ConditionsSummary', 't06Assessment', 't06Sampling'].map((id) => document.getElementById(id).textContent)), await page.evaluate(() => window.singleRunBeforeBatch));
    await page.evaluate(() => t06BaselineAPI.stop());
    test.reply('saved', { code: 1, completed: 1, total: 255, assessment, window: windowAt2500Hz });
    await test.next('abort');
    test.reply('aborted', { completed: 1, total: 255 });
    const result = await page.evaluate(() => window.batchResult);
    assert.equal(result.status, 'aborted');
    assert.equal(result.completed, 1);
    const savedProgress = await page.evaluate(() => window.batchProgressSnapshots.at(-1));
    assert.equal(savedProgress.completed, 1);
    assert.equal(savedProgress.lastCapture.visible, true);
    assert.match(savedProgress.lastCapture.assessment, /UP/);
    assert.match(savedProgress.lastCapture.sampling, /points\/channel/);
    assert.doesNotMatch(savedProgress.en, /T06 baseline/);
    assert.deepEqual(await page.evaluate(() => ['t06Status', 't06ConditionsSummary', 't06Assessment', 't06Sampling'].map((id) => document.getElementById(id).textContent)), await page.evaluate(() => window.singleRunBeforeBatch));
    assert.equal(await test.start.isDisabled(), true);
    assert.equal((await test.writes()).some((write) => write.addr === 0x38), false);
    await page.evaluate(() => t06BaselineAPI.setBatchOwner(false));
    assert.equal(await test.start.isEnabled(), true);
    assert.equal(await page.locator('#t06ChipChannel').inputValue(), '0');
    assert.equal(await page.locator('#t06PruningEnabled').isChecked(), true);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function batchZeroDiagnosticResumesWithTheOriginalRawCode(browser) {
  const test = await fixture(browser, 8, 8);
  try {
    await test.page.locator('#t06ChipChannel').selectOption('0');
    await test.page.evaluate(() => {
      t06BaselineAPI.setBatchOwner(true);
      window.batchResult = t06BaselineAPI.runBatchJob({ batchId: '20261126_160000_123456_T06_batch',
        jobId: 'job_001', jobIndex: 0, childRun: '20261124_120000_T06_CH1_baseline', includeZero: true,
        job: { gainCode: 3, vrhMode: 0, frequencyHz: 1000, amplitudeVpp: 1 },
        fixedChip: { ch1Ctrl: 0x010d, glbCtrl0: 0x040c, glbCtrl1: 0x0040, pwCtrl: 0xb6db } });
    });
    const discovery = await test.next('resume-info');
    assert.equal(discovery.batchContext.jobId, 'job_001');
    assert.equal(discovery.chipChannel, 1);
    const settings = { gainCode: 3, vrhMode: 0, frequencyHz: 1000, amplitudeVpp: 1, powerLevels: defaultPower };
    test.reply('resume-info', { firstCode: 0, lastCode: 255, nextCode: 0, completed: 0, total: 256,
      settings, samplingPolicy, scope: defaultScopeSettings });
    const start = await test.next('start');
    assert.equal(start.protocol, 8);
    assert.equal(start.includeZero, true);
    test.reply('ready', { firstCode: 0, nextCode: 0, completed: 0, total: 256, cycles: 2, settings,
      samplingPolicy, samplingPolicySupported: true });
    await test.next('configure-chip');
    test.reply('configured', { settings, total: 256 });
    const capture = await test.next('capture');
    assert.equal(capture.code, 0);
    assert.equal(capture.ch1Ctrl >>> 8, 0);
    await test.page.evaluate(() => t06BaselineAPI.stop());
    test.reply('saved', { code: 0, completed: 1, total: 256 });
    await test.next('abort');
    test.reply('aborted', { completed: 1, total: 256 });
    const result = await test.page.evaluate(() => window.batchResult);
    assert.equal(result.status, 'aborted');
    await test.page.evaluate(() => t06BaselineAPI.setBatchOwner(false));
    assert.equal(await test.page.locator('#t06ChipChannel').inputValue(), '0');
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function batchTailPruningStopsFurtherWritesAndCompletesWithSeparateSkipCount(browser) {
  const test = await fixture(browser, 8, 8);
  try {
    await test.page.evaluate(({ scope, generator }) => {
      t06BaselineAPI.setBatchOwner(true);
      window.batchResult = t06BaselineAPI.runBatchJob({ batchId: '20261126_160000_123456_T06_batch',
        jobId: 'job_001', jobIndex: 0, job: { gainCode: 3, vrhMode: 0, frequencyHz: 1000, amplitudeVpp: 1 },
        fixedChip: { ch1Ctrl: 0x010d, glbCtrl0: 0x040c, glbCtrl1: 0x0040, pwCtrl: 0xb6db },
        scope, generator, includeZero: false });
    }, { scope: defaultScopeSettings, generator: { ip: '192.168.110.11', port: 5555, channel: 1, load: 'INF' } });
    const start = await test.next('start');
    test.reply('ready', { total: 255, cycles: 2, settings: start.settings });
    await test.next('configure-chip');
    test.reply('configured', { total: 255, settings: start.settings });
    for (let code = 1; code <= 5; code += 1) {
      assert.equal((await test.next('capture')).code, code);
      test.reply('saved', { code, completed: code, total: 255, nextCode: code === 5 ? 256 : code + 1,
        skippedCodeCount: code === 5 ? 250 : 0 });
    }
    await test.next('finish');
    test.reply('complete', { completed: 5, total: 255, skippedCodeCount: 250 });
    const result = await test.page.evaluate(() => window.batchResult);
    assert.deepEqual([result.status, result.completed, result.skipped], ['complete', 5, 250]);
    const writes = await test.writes();
    assert.deepEqual(writes.filter((write) => write.mask === 0xff00).map((write) => write.value >>> 8), [1, 2, 3, 4, 5]);
    assert.match(await test.status.textContent(), /250 pruned/);
    await test.page.evaluate(() => t06BaselineAPI.setBatchOwner(false));
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function campaignPowerPhaseWritesOnlyPlannedPowerBitsAfterBridgeAuthorization(browser) {
  const test = await fixture(browser, 8, 8);
  try {
    await test.page.evaluate(({ scope, generator }) => {
      t06BaselineAPI.setBatchOwner(true);
      window.batchResult = t06BaselineAPI.runBatchJob({ batchId: '20261126_160000_123456_T06_batch',
        jobId: 'job_055', jobIndex: 54,
        job: { phase: 'power-single', gainCode: 3, vrhMode: 0, frequencyHz: 2500, amplitudeVpp: 4,
          powerLevels: { pwrCtl: 3, ampIn: 3, pga: 1, sampAmp: 3, comp: 3 },
          powerAction: { mode: 'set-levels', mask: 0x7fff, targetRegister: 0xb65b } },
        fixedChip: { ch1Ctrl: 0x010d, glbCtrl0: 0x040c, glbCtrl1: 0x0040, pwCtrl: 0xb6db },
        scope, generator, includeZero: false });
    }, { scope: defaultScopeSettings, generator: { ip: '192.168.110.11', port: 5555, channel: 1, load: 'INF' } });
    const start = await test.next('start');
    assert.equal(start.settings.powerLevels.pga, 1);
    assert.deepEqual(await test.writes(), []);
    test.reply('ready', { total: 255, cycles: 2, settings: start.settings, powerWriteAllowed: true });
    const configured = await test.next('configure-chip');
    assert.equal(configured.pwCtrl, 0xb65b);
    assert.deepEqual((await test.writes()).filter((write) => write.addr === 0x38),
      [{ target: 1, op: 3, addr: 0x38, value: 0x365b, mask: 0x7fff }]);
    test.reply('configured', { total: 255, settings: start.settings });
    const capture = await test.next('capture');
    assert.equal(capture.pwCtrl, 0xb65b);
    await test.page.evaluate(() => t06BaselineAPI.stop());
    test.reply('saved', { code: 1, completed: 1, total: 255 });
    await test.next('abort');
    test.reply('aborted', { completed: 1, total: 255 });
    assert.equal((await test.page.evaluate(() => window.batchResult)).status, 'aborted');
    await test.page.evaluate(() => t06BaselineAPI.setBatchOwner(false));
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    await updatesRunConditionsImmediately(browser);
    await selectedChipChannelZeroUsesOnlyItsOwnRegister(browser);
    await selectedChannelRejectsLegacyBridgeBeforeAnyWrite(browser);
    await rejectsLegacyBridgeWithoutRequestedFeatureAcknowledgment(browser);
    await selectedChipChannelResumeKeepsSavedIdentity(browser);
    await setsIndependentScopeProbeChannelsWithoutChip(browser);
    await standalonePruningUsesExplicitSettingsAndSeparateSkipCount(browser);
    await staticStandalonePruningReturnsWithoutConfigureOrThresholdWrite(browser);
    await usesNewThresholdRegisterEncoding(browser);
    await rejectsUnconfirmedThresholdEncoding(browser);
    await rejectsUnsupportedTargetPointCapture(browser);
    await appliesIndependentPowerConditions(browser);
    await rejectsPowerWriteReadbackMismatch(browser);
    await completesSweep(browser);
    await stopsAfterCurrentCapture(browser);
    await stopsOnBridgeError(browser);
    await retainsConfirmedSaveIfScopeRunRecoveryFails(browser);
    await doesNotWriteChipWhenBridgeRejectsSetup(browser);
    await rejectsStaleFourCycleBridge(browser);
    await rejectsWrongCycleCapability(browser);
    await resumesWithSavedSettings(browser);
    await resumesWithSavedSettings(browser, thresholdEncoding);
    await resumesWithSavedSettings(browser, thresholdEncoding, samplingPolicy);
    await resumesWithSavedSettings(browser, thresholdEncoding, samplingPolicy, true);
    await resumesLegacyZeroCodeWithoutRemapping(browser);
    await showsResumeDiscoveryError(browser);
    await finalizesCompleteCheckpointWithoutChip(browser);
    await setsCh1ProbeWithoutChip(browser);
    await batchOwnershipBlocksManualActionsBetweenJobs(browser);
    await queuePreparationLocksSingleRunsAndManualWrites(browser);
    await batchJobPreservesPowerRegardlessOfSingleRunSelectors(browser);
    await batchZeroDiagnosticResumesWithTheOriginalRawCode(browser);
    await batchTailPruningStopsFurtherWritesAndCompletesWithSeparateSkipCount(browser);
    await campaignPowerPhaseWritesOnlyPlannedPowerBitsAfterBridgeAuthorization(browser);
    process.stdout.write('T06 browser selected ASC channels, independent probes, explicit pruning, legacy resume, batch isolation, sweep results and bridge errors: OK\n');
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
