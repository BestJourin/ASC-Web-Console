// Offline queue test. All hardware and batch storage calls are simulated.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const root = path.resolve(__dirname, '..');
const site = 'http://127.0.0.1:8000';
const inputs = [[1, 1000], [1, 10000], [1, 100000], [4, 250], [4, 2500], [4, 25000]];
const fixedChip = { ch1Ctrl: 0x010d, glbCtrl0: 12, glbCtrl1: 0, pwCtrl: 0x36db };
const scope = { ip: '192.168.110.10', port: 5025, memoryDepth: 100000, channels: [], trigger: {} };
const generator = { ip: '192.168.110.11', port: 5555, channel: 1, load: 'INF' };

function makeBatch(command) {
  const jobs = (command.baseVrhModes || [0, 2]).flatMap((vrhMode) => inputs.flatMap(([amplitudeVpp, frequencyHz]) =>
    command.gainCodes.map((gainCode) => ({ phase: 'waveform-pga', settings: { amplitudeVpp, frequencyHz, gainCode, vrhMode }, status: 'planned', runName: null }))));
  const campaign = command.campaign;
  if (campaign?.enabled) {
    const add = (phase, amplitudeVpp, frequencyHz, supplyAction, powerAction, levels) => {
      for (const vrhMode of campaign.vrhModes) for (const gainCode of campaign.gainCodes) {
        jobs.push({ phase, settings: { amplitudeVpp, frequencyHz, gainCode, vrhMode, powerLevels: levels },
          supplyAction, powerAction, status: 'planned', runName: null });
      }
    };
    if (campaign.supplyScanEnabled) for (const voltageVolts of [3, 5, 5.5]) for (const [amplitude, frequency] of [[1, 10000], [4, 2500]]) {
      add('supply', amplitude, frequency, { mode: 'set-voltage', voltageVolts }, { mode: 'keep-fixed' },
        Object.fromEntries(['pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'].map((key, index) => [key, (command.chip.pwCtrl >> (index * 3)) & 7])));
    }
    if (campaign.powerSingleEnabled) for (const field of ['pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp']) for (const percent of [50, 100, 150, 200]) {
      add('power-single', 4, 2500, { mode: 'restore-initial-voltage' }, { mode: 'set-levels', field, percent },
        { pwrCtl: 3, ampIn: 3, pga: 3, sampAmp: 3, comp: 3, [field]: percent / 25 - 1 });
    }
    if (campaign.powerAllEnabled) for (const percent of [50, 100, 150, 200]) {
      add('power-all', 4, 2500, { mode: 'restore-initial-voltage' }, { mode: 'set-levels', field: 'all', percent },
        Object.fromEntries(['pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'].map((key) => [key, percent / 25 - 1])));
    }
  }
  jobs.forEach((job, index) => {
    Object.assign(job, { id: `job_${String(index + 1).padStart(3, '0')}`, index, firstCode: 1, lastCode: 255 });
    if (command.pruningPolicy) {
      const gain = [.5, 2/3, .8, 1, 4/3, 2, 8/3, 4, .25, 1/3, .4, .5, 2/3, 1, 4/3, 2][job.settings.gainCode];
      const peak = command.pruningPolicy.voltageFormula === 'biased-differential'
        ? 2.7 + job.settings.amplitudeVpp * gain / 2 : (job.settings.amplitudeVpp / 2 + 2.7) * gain;
      const limit = 1000 * (command.pruningPolicy.thresholdFormula === 'input-times-gain'
        ? job.settings.amplitudeVpp * gain : job.settings.amplitudeVpp / gain);
      job.pruningDecision = { peakVolts: peak, thresholdLimitMillivolts: limit,
        firstSkippedThresholdCode: Math.min(256, Math.floor((limit + 1e-9) / 8) + 1), skipCondition: peak > 4.78 };
      if (job.phase !== 'waveform-pga') job.pruningDecision.skipCondition = false;
      if (job.pruningDecision.skipCondition) job.status = 'skipped';
    }
  });
  return { id: '20261126_160000_123456_T06_batch', savedPath: 'D:\\runs\\20261126_160000_123456_T06_batch',
    gainCodes: command.gainCodes, baseVrhModes: command.baseVrhModes || [0, 2], campaign,
    includeZero: false, firstCode: 1, pruningPolicy: command.pruningPolicy,
    fixedChip: command.chip, scope: command.scope, generator: command.generator, jobs };
}

async function fixture(browser, campaign = false, options = {}) {
  const page = await browser.newPage();
  const errors = [];
  const commands = [];
  let manifest;
  let serverNow = 1000;
  let cooldownFailure = false;
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    return route.fulfill({ path: path.join(root, url.pathname.slice(1) || 'index.html') });
  });
  await page.routeWebSocket('**/*', (route) => {
    if (new URL(route.url()).pathname !== '/t06-batch') { route.close(); return; }
    route.onMessage((payload) => {
      const command = JSON.parse(String(payload));
      commands.push(command);
      let state;
      let cooldownStatus;
      if (command.type === 'create') { manifest = makeBatch(command); state = 'created'; }
      else if (command.type === 'status') state = 'status';
      else if (command.type === 'prepare-job') { state = 'job-prepared'; }
      else if (command.type === 'reserve-job') {
        assert.ok(command.jobId);
        manifest.jobs.find((job) => job.id === command.jobId).status = 'active'; state = 'job-reserved';
      } else if (command.type === 'link-job') {
        manifest.jobs.find((job) => job.id === command.jobId).runName = command.runName; state = 'job-linked';
      } else if (command.type === 'finish-job') {
        manifest.jobs.find((job) => job.id === command.jobId).status = 'complete'; state = 'job-finished';
      } else if (command.type === 'cooldown-start') {
        if (cooldownFailure) {
          route.send(JSON.stringify({ type: 't06-batch', state: 'error', message: 'Generator output OFF could not be verified' }));
          return;
        }
        const count = manifest.jobs.filter((job) => job.status === 'complete').length;
        manifest.cooldown = { afterCompletedJobs: Math.floor(count / 5) * 5, state: 'resting',
          readyAtUnixSeconds: serverNow + (options.cooldownSeconds || 0) };
        state = 'cooldown-started';
        cooldownStatus = { remainingSeconds: options.cooldownSeconds || 0, serverTimeUnixSeconds: serverNow };
      } else if (command.type === 'cooldown-status') {
        state = 'cooldown-status';
        cooldownStatus = { remainingSeconds: Math.max(0, manifest.cooldown.readyAtUnixSeconds - serverNow), serverTimeUnixSeconds: serverNow };
      } else if (command.type === 'cooldown-finish') {
        assert.ok(serverNow >= manifest.cooldown.readyAtUnixSeconds);
        manifest.cooldown.state = 'complete'; state = 'cooldown-finished';
      } else if (command.type === 'abort') state = 'aborted';
      else throw new Error(`Unexpected command ${command.type}`);
      route.send(JSON.stringify({ type: 't06-batch', state, batch: manifest, cooldownStatus }));
    });
  });
  await page.goto(site);
  await page.evaluate(({ fixedChip, scope, generator }) => {
    window.realBatchAcquisitionSettings = window.t06BaselineAPI.getAcquisitionSettings;
    document.getElementById('supplyIp').value = '192.168.110.12';
    document.getElementById('supplyChannel').value = '1';
    state.server = { connected: true }; state.chars.regReq = {};
    window.batchRuns = []; window.batchOwners = []; window.batchHold = false; window.batchPower = fixedChip.pwCtrl;
    window.batchProgressCallbacks = [];
    window.t06BaselineAPI = {
      isBusy: () => false,
      batchOwned: () => window.batchOwners.at(-1) || false,
      readChipSettings: async () => ({ ...fixedChip, pwCtrl: window.batchPower, ...(window.batchChipOverride || {}) }),
      getRequestedSettings: () => ({ scope, generator }),
      setBatchOwner: (active) => window.batchOwners.push(active),
      async runBatchJob(context) {
        window.batchRuns.push(context);
        window.batchProgressCallbacks.push(context.onProgress);
        if (window.batchHold || (window.batchHoldAt && window.batchRuns.length >= window.batchHoldAt)) {
          return new Promise((resolve) => { window.batchRunResolve = resolve; });
        }
        if (context.job.phase?.startsWith('power-')) {
          window.batchPower = (fixedChip.pwCtrl & 0x8000) | ['pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp'].reduce((sum, key, index) =>
            sum | (context.job.powerLevels[key] << (3 * index)), 0);
        }
        return { status: 'complete', savedPath: `D:\\runs\\20261126_160000_${String(context.jobIndex).padStart(6, '0')}_T06_CH1_baseline` };
      },
      stop() { window.batchRunResolve?.({ status: window.batchCompleteOnStop ? 'complete' : 'aborted', savedPath: 'D:\\runs\\20261126_160000_000000_T06_CH1_baseline' }); },
    };
    window.t06BatchControls.syncControls();
  }, { fixedChip, scope, generator });
  if (!campaign) {
    await page.locator('#t06CampaignSupply').uncheck();
    await page.locator('#t06CampaignPower').uncheck();
    await page.locator('#t06BatchBaseVrh').selectOption('both');
  }
  return { page, commands, errors, get manifest() { return manifest; },
    advanceServer: (seconds) => { serverNow += seconds; }, failCooldown: () => { cooldownFailure = true; }, close: () => page.close() };
}

async function configAndReferenceGroups(browser) {
  const test = await fixture(browser); const { page } = test;
  try {
    assert.deepEqual(await page.locator('#t06BatchGains input:checked').evaluateAll((nodes) => nodes.map((input) => Number(input.value))), [0, 1, 2, 3, 4, 5, 6, 7]);
    assert.equal(await page.locator('#t06BatchCreate').isEnabled(), true);
    assert.equal(await page.locator('#t06BatchStart').isDisabled(), true);
    assert.match(await page.locator('#t06BatchSummary').textContent(), /8\/8/);
    assert.equal(test.commands.length, 0);
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 0);
    await page.locator('#t06BatchNormal').click();
    assert.equal(await page.locator('#t06BatchGains input:checked').count(), 8);
    assert.match(await page.locator('#t06BatchSummary').textContent(), /96 conditions.*24 skipped.*13,866 captures/);
    assert.equal(await page.locator('#t06BatchJobs tr').count(), 96);
    assert.equal(await page.locator('#t06BatchZero').count(), 0);
    await page.locator('#t06BatchRulesDetails > summary').click();
    await page.locator('#t06BatchVoltageFormula').selectOption('user-common-mode-times-gain');
    await page.locator('#t06BatchThresholdFormula').selectOption('input-divided-by-gain');
    assert.match(await page.locator('#t06BatchSummary').textContent(), /42 skipped.*10,986 captures/);
    await page.locator('#t06BatchVoltageFormula').selectOption('biased-differential');
    await page.locator('#t06BatchThresholdFormula').selectOption('input-times-gain');
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    assert.equal(test.commands.length, 1);
    assert.deepEqual(test.commands[0].gainCodes, [0, 1, 2, 3, 4, 5, 6, 7]);
    assert.deepEqual(test.commands[0].chip, fixedChip);
    assert.equal(test.commands[0].includeZero, false);
    assert.deepEqual(test.commands[0].pruningPolicy, { version: 1,
      voltageFormula: 'biased-differential', thresholdFormula: 'input-times-gain',
      peakLimitVolts: 4.78, commonModeVolts: 2.7, emptyCaptureLimit: 5 });
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 0);
    assert.equal(await page.locator('#t06BatchVoltageFormula').isDisabled(), true);
    assert.equal(await page.locator('#t06BatchThresholdFormula').isDisabled(), true);
    assert.equal(await page.locator('#t06BatchStart').isDisabled(), true);
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => window.batchRuns.length === 36 && !document.querySelector('#t06BatchReferenceReady').disabled);
    assert.equal(await page.locator('#t06BatchReferenceReady').isChecked(), false);
    assert.match(await page.locator('#t06BatchReferenceNote').textContent(), /external VRH/);
    assert.equal(await page.locator('#t06BatchStart').isDisabled(), true);
    const internal = await page.evaluate(() => window.batchRuns);
    assert.ok(internal.every((context) => context.job.vrhMode === 0));
    assert.deepEqual(internal[0].fixedChip, fixedChip);
    assert.equal(internal[0].jobId, 'job_001');
    assert.equal(internal[0].includeZero, false);
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    assert.match(await page.locator('#t06BatchStatus').textContent(), /actual external reference voltage/);
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 36);
    await page.locator('#t06BatchExternalVolts').fill('2.5');
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('Batch complete'));
    const contexts = await page.evaluate(() => window.batchRuns);
    assert.equal(contexts.length, 72);
    assert.ok(contexts.slice(36).every((context) => context.job.vrhMode === 2));
    assert.ok(test.commands.filter((command) => command.type === 'reserve-job').slice(36).every((command) => command.externalReferenceVolts === 2.5));
    assert.equal(test.manifest.jobs.filter((job) => job.status === 'complete').length, 72);
    assert.equal(test.manifest.jobs.filter((job) => job.status === 'skipped').length, 24);
    assert.deepEqual(contexts[0].pruningPolicy, test.manifest.pruningPolicy);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function fixedPowerAndPause(browser) {
  const test = await fixture(browser); const { page } = test;
  try {
    await page.locator('#t06BatchLowNoise').click();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    await page.evaluate(() => { window.batchChipOverride = { pwCtrl: 0 }; });
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('power readback changed'));
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 0);
    assert.equal(test.commands.filter((command) => command.type === 'reserve-job').length, 0);
    await page.evaluate(() => { window.batchChipOverride = null; window.batchHold = true; });
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => window.batchRuns.length === 1);
    await page.locator('#t06BatchStop').click();
    await page.waitForFunction(() => /Batch (queue )?paused/.test(document.querySelector('#t06BatchStatus').textContent));
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 1);
    assert.equal(test.commands.filter((command) => command.type === 'finish-job').length, 0);
    assert.ok(test.commands.some((command) => command.type === 'abort'));
    assert.deepEqual(await page.evaluate(() => window.batchOwners), [true, false, true, false]);
    await page.locator('#t06BatchNew').click();
    assert.deepEqual(await page.locator('#t06BatchGains input:checked').evaluateAll((nodes) => nodes.map((input) => Number(input.value))), [0, 1, 2, 3, 4, 5, 6, 7]);
    await page.locator('#t06BatchLoad').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('Loaded the latest interrupted batch'));
    assert.deepEqual(await page.locator('#t06BatchGains input:checked').evaluateAll((nodes) => nodes.map((input) => Number(input.value))), [8, 9, 10, 11, 12, 13, 14, 15]);
    assert.equal(await page.locator('#t06BatchReferenceReady').isChecked(), false);
    assert.equal(await page.locator('#t06BatchStart').isDisabled(), true);
    const first = test.manifest.jobs[0];
    assert.equal(first.runName, '20261126_160000_000000_T06_CH1_baseline');
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => window.batchRuns.length === 2);
    const resumed = await page.evaluate(() => window.batchRuns.at(-1));
    assert.equal(resumed.childRun, first.runName);
    assert.equal(resumed.jobId, 'job_001');
    await page.locator('#t06BatchStop').click();
    await page.waitForFunction(() => !document.querySelector('#t06BatchReferenceReady').disabled);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function appendedSupplyAndPowerStages(browser) {
  const test = await fixture(browser, true); const { page } = test;
  try {
    assert.equal(await page.locator('#t06CampaignSupply').isChecked(), true);
    assert.equal(await page.locator('#t06CampaignPower').isChecked(), true);
    assert.equal(await page.locator('#t06CampaignSupplyChannel').inputValue(), '1');
    assert.equal(await page.locator('#t06CampaignSupplyRail').inputValue(), 'board-input');
    assert.equal(await page.locator('#t06CampaignSupplyConfirmed').isChecked(), true);
    assert.equal(await page.locator('#t06CampaignPga').inputValue(), '3');
    assert.deepEqual(await page.locator('#t06BatchGains input:checked').evaluateAll((nodes) => nodes.map((input) => Number(input.value))), [0, 1, 2, 3, 4, 5, 6, 7]);
    assert.equal(test.commands.length, 0);
    assert.match(await page.locator('#t06BatchSummary').textContent(), /48 base \+ 30 appended = 78 conditions/);
    assert.match(await page.locator('#t06BatchSummary').textContent(), /12 skipped.*14,193 captures/);
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    const command = test.commands[0];
    assert.deepEqual(command.gainCodes, [0, 1, 2, 3, 4, 5, 6, 7]);
    assert.deepEqual(command.baseVrhModes, [0]);
    assert.deepEqual(command.campaign.gainCodes, [3]);
    assert.deepEqual(command.campaign.vrhModes, [0]);
    assert.deepEqual(command.campaign.supply, { ip: '192.168.110.12', port: 5025, channel: 1, rail: 'board-input', confirmed: true });
    assert.equal(command.campaign.powerStageSupplyVolts, null);
    assert.equal(test.manifest.jobs.length, 78);
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 0);
    assert.equal(await page.locator('#t06CampaignSupplyChannel').isDisabled(), true);
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('Batch complete'));
    const contexts = await page.evaluate(() => window.batchRuns);
    assert.equal(contexts.length, 66);
    const rests = test.commands.filter((command) => command.type === 'cooldown-start');
    assert.equal(rests.length, 13);
    assert.equal(test.commands.filter((command) => command.type === 'cooldown-finish').length, 13);
    assert.equal(test.commands.filter((command) => command.type === 'prepare-job').length, 66);
    assert.ok(contexts.slice(0, 36).every((context) => context.job.phase === 'waveform-pga'));
    const supplyJobs = contexts.filter((context) => context.job.phase === 'supply').map((context) => context.job);
    assert.deepEqual(supplyJobs.map((job) => [job.supplyAction.voltageVolts, job.amplitudeVpp, job.frequencyHz]),
      [[3, 1, 10000], [3, 4, 2500], [5, 1, 10000], [5, 4, 2500], [5.5, 1, 10000], [5.5, 4, 2500]]);
    const singleJobs = contexts.filter((context) => context.job.phase === 'power-single').map((context) => context.job);
    assert.equal(singleJobs.length, 20);
    for (const job of singleJobs) {
      assert.deepEqual([job.amplitudeVpp, job.frequencyHz], [4, 2500]);
      for (const [field, code] of Object.entries(job.powerLevels)) assert.equal(code, field === job.powerAction.field ? job.powerAction.percent / 25 - 1 : 3);
      assert.equal(job.supplyAction.mode, 'restore-initial-voltage');
    }
    const allJobs = contexts.filter((context) => context.job.phase === 'power-all').map((context) => context.job);
    assert.equal(allJobs.length, 4);
    assert.deepEqual(allJobs.map((job) => job.powerAction.percent), [50, 100, 150, 200]);
    assert.ok(contexts.every((context) => context.campaign?.supply.channel === 1));
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function cooldownWaitsTwoMinutesBeforeTheSixthMeasuredCondition(browser) {
  const test = await fixture(browser, true, { cooldownSeconds: 120 }); const { page } = test;
  try {
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    await page.evaluate(() => { window.batchHoldAt = 6; });
    await page.clock.install();
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('120 more seconds'));
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 5);
    assert.equal(await page.locator('#t06BatchNew').isDisabled(), true);
    assert.match(await page.locator('#t06BatchStop').textContent(), /Pause queue now/);
    test.advanceServer(119);
    await page.clock.runFor(119000);
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 5);
    assert.equal(test.commands.filter((command) => command.type === 'cooldown-finish').length, 0);
    test.advanceServer(1);
    await page.clock.runFor(1000);
    await page.waitForFunction(() => window.batchRuns.length === 6);
    const finishIndex = test.commands.findIndex((command) => command.type === 'cooldown-finish');
    assert.ok(finishIndex >= 0);
    assert.equal(test.commands.slice(0, finishIndex).filter((command) => command.type === 'reserve-job').length, 5);
    await page.locator('#t06BatchStop').click();
    await page.waitForFunction(() => !window.t06BatchControls.running());
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function cooldownPauseAndReloadCannotSkipTheRest(browser) {
  const test = await fixture(browser, true, { cooldownSeconds: 120 }); const { page } = test;
  try {
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('120 more seconds'));
    await page.locator('#t06BatchStop').click();
    await page.waitForFunction(() => !window.t06BatchControls.running());
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 5);
    assert.equal(test.commands.filter((command) => command.type === 'cooldown-finish').length, 0);
    await page.locator('#t06BatchLoad').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('Loaded the latest interrupted'));
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('120 more seconds'));
    assert.equal(test.commands.filter((command) => command.type === 'cooldown-start').length, 2);
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 5);
    await page.locator('#t06BatchStop').click();
    await page.waitForFunction(() => !window.t06BatchControls.running());
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function pauseAtFifthCompletionStillDisablesOutput(browser) {
  const test = await fixture(browser, true, { cooldownSeconds: 120 }); const { page } = test;
  try {
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    await page.evaluate(() => { window.batchHoldAt = 5; window.batchCompleteOnStop = true; });
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => window.batchRuns.length === 5);
    await page.locator('#t06BatchStop').click();
    await page.waitForFunction(() => !window.t06BatchControls.running());
    assert.equal(test.commands.filter((command) => command.type === 'cooldown-start').length, 1);
    assert.equal(test.commands.filter((command) => command.type === 'cooldown-finish').length, 0);
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 5);
    assert.equal(test.commands.at(-1).type, 'abort');
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function unconfirmedGeneratorOffStopsBeforeTheNextCondition(browser) {
  const test = await fixture(browser, true); const { page } = test;
  try {
    test.failCooldown();
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('OFF could not be verified'));
    await page.waitForFunction(() => !window.t06BatchControls.running());
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 5);
    assert.equal(test.commands.filter((command) => command.type === 'finish-job').length, 5);
    assert.equal(test.commands.filter((command) => command.type === 'cooldown-finish').length, 0);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function baseOnlyCampaignDoesNotEnableAppendedHardwareStages(browser) {
  const test = await fixture(browser); const { page } = test;
  try {
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06BatchBaseVrh').selectOption('internal');
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    const command = test.commands[0];
    assert.deepEqual(command.baseVrhModes, [0]);
    assert.equal(command.campaign.enabled, false);
    assert.equal(command.campaign.supplyScanEnabled, false);
    assert.equal(command.campaign.powerSingleEnabled, false);
    assert.equal(command.campaign.powerAllEnabled, false);
    assert.equal(command.campaign.supply, null);
    assert.equal(test.manifest.jobs.length, 48);
    assert.ok(test.manifest.jobs.every((job) => job.phase === 'waveform-pga'));
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 0);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function usesTheExistingSupplyPanelSelectionWithoutAnotherWiringQuestion(browser) {
  const test = await fixture(browser, true); const { page } = test;
  try {
    await page.locator('#supplyPanel summary').click();
    await page.locator('#supplyIp').fill('192.168.110.99');
    await page.locator('#supplyChannel').selectOption('2');
    assert.equal(await page.locator('#t06CampaignSupplyChannel').inputValue(), '2');
    assert.equal(await page.locator('#t06CampaignSupplyIp').inputValue(), '192.168.110.99');
    assert.equal(await page.locator('#t06CampaignSupplyConfirmed').isHidden(), true);
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    assert.deepEqual(test.commands[0].campaign.supply,
      { ip: '192.168.110.99', port: 5025, channel: 2, rail: 'board-input', confirmed: true });
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 0);
  } finally { await test.close(); }
}

async function reconnectKeepsQueueAndResetHandlersLocked(browser) {
  const test = await fixture(browser, true); const { page } = test;
  try {
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    const savedSummary = await page.locator('#t06BatchSummary').textContent();
    // A peer controller owns acquisition. A reconnect must restore its lock,
    // and reset handlers must remain safe even if a stale enabled event arrives.
    await page.evaluate(() => {
      window.savedPgaControls = window.t06PgaCompareControls;
      window.t06PgaCompareControls = { running: () => true, syncControls() {} };
      setConnected(true);
    });
    for (const id of ['t06BatchNormal', 't06BatchLowNoise', 't06BatchClear', 't06BatchNew']) {
      assert.equal(await page.locator('#' + id).isDisabled(), true);
      await page.evaluate((id) => document.getElementById(id).dispatchEvent(new MouseEvent('click')), id);
    }
    assert.equal(await page.locator('#t06BatchSummary').textContent(), savedSummary);
    assert.equal(await page.locator('#t06BatchGains input:checked').count(), 8);
    await page.evaluate(() => {
      window.t06PgaCompareControls = window.savedPgaControls;
      window.batchHold = true;
      setConnected(true);
    });
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => window.batchRuns.length === 1);
    await page.evaluate(() => { setConnected(true); setConnected(true); });
    const runningSummary = await page.locator('#t06BatchSummary').textContent();
    for (const id of ['t06BatchNormal', 't06BatchLowNoise', 't06BatchClear', 't06BatchNew']) {
      assert.equal(await page.locator('#' + id).isDisabled(), true);
      await page.evaluate((id) => document.getElementById(id).dispatchEvent(new MouseEvent('click')), id);
    }
    assert.equal(await page.locator('#t06BatchSummary').textContent(), runningSummary);
    assert.equal(await page.locator('#t06BatchGains input:checked').count(), 8);
    assert.equal(await page.locator('#t06BatchStop').isEnabled(), true);
    assert.equal(await page.locator('#t06PgaCreate').isDisabled(), true);
    await page.locator('#t06BatchStop').click();
    await page.waitForFunction(() => !window.t06BatchControls.running());
    assert.ok(test.commands.some((command) => command.type === 'abort' && command.batchId === test.manifest.id));
    assert.equal(await page.locator('#t06BatchNew').isEnabled(), true);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function ignoresInvalidSingleRunConditionsWhenSavingItsOwnFixedPlan(browser) {
  const test = await fixture(browser, true); const { page } = test;
  try {
    await page.evaluate(() => {
      t06BaselineAPI.getAcquisitionSettings = window.realBatchAcquisitionSettings;
      t06BaselineAPI.getRequestedSettings = () => { throw Error('Unrelated single-run conditions must not be read'); };
    });
    await page.locator('#t06StartMv').fill('2040');
    await page.locator('#t06EndMv').fill('8');
    await page.locator('#t06FrequencyHz').fill('');
    await page.locator('#t06AmplitudeVpp').fill('');
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    assert.equal(test.commands.length, 1);
    assert.equal(test.commands[0].scope.memoryDepth, 100000);
    assert.equal(test.manifest.jobs.length, 78);
    assert.deepEqual(test.manifest.jobs[0].settings, { amplitudeVpp: 1, frequencyHz: 1000, gainCode: 0, vrhMode: 0 });
    assert.equal((await page.evaluate(() => window.batchRuns)).length, 0);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function captureProgressBelongsToBatchAndResumeCountsAreNotAddedTwice(browser) {
  const test = await fixture(browser, true); const { page } = test;
  try {
    const baselineBefore = await page.locator('#t06Status').textContent();
    await page.locator('#t06BatchCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('queue saved'));
    test.manifest.jobs[0].completedCaptures = 2;
    test.manifest.jobs[1].completedCaptures = 12;
    test.manifest.jobs[1].status = 'complete';
    await page.locator('#t06BatchLoad').click();
    await page.waitForFunction(() => document.querySelector('#t06BatchStatus').textContent.includes('Loaded the latest interrupted batch'));
    assert.match(await page.locator('#t06BatchSummary').textContent(), /Confirmed saved 14 thresholds/);
    await page.evaluate(() => { window.batchHold = true; });
    await page.locator('#t06BatchReferenceReady').check();
    await page.locator('#t06BatchStart').click();
    await page.waitForFunction(() => window.batchRuns.length === 1);
    const send = async (fields) => page.evaluate((fields) => {
      const context = window.batchRuns[0];
      window.batchProgressCallbacks[0]({ batchId: context.batchId, jobId: context.jobId,
        completed: 2, total: 255, skipped: 0, zh: '正在读取 CH2 · 30,000/100,000 点',
        en: 'Reading CH2 · 30,000/100,000 points', level: 'running', ...fields });
    }, fields);
    await send({ phase: 'exporting', channel: 2, points: 30000, totalPoints: 100000 });
    assert.match(await page.locator('#t06BatchCaptureStatus').textContent(), /CH2.*30,000\/100,000/);
    assert.match(await page.locator('#t06BatchCaptureProgress').textContent(), /condition 2\/255.*Queue confirmed saved 14 thresholds/);
    await send({ phase: 'retrying-transfer', en: 'Retrying CH2, attempt 2/6' });
    assert.match(await page.locator('#t06BatchCaptureProgress').textContent(), /Queue confirmed saved 14 thresholds/);
    await send({ completed: 3, phase: 'saved', en: 'Confirmed saved 3/255 thresholds' });
    await send({ completed: 3 });
    assert.match(await page.locator('#t06BatchCaptureProgress').textContent(), /Queue confirmed saved 15 thresholds/);
    assert.match(await page.locator('#t06BatchSummary').textContent(), /Confirmed saved 15 thresholds/);
    await send({ batchId: 'wrong-batch', completed: 200 });
    assert.match(await page.locator('#t06BatchCaptureProgress').textContent(), /Queue confirmed saved 15 thresholds/);
    await send({ completed: 4, skipped: 251, lastCapture: { visible: true, level: 'warn',
      assessment: 'UP 32 mV · screenshot missing', sampling: '2 cycles · 100,000 points/channel' } });
    assert.match(await page.locator('#t06BatchCaptureProgress').textContent(), /4\/255.*251 pruned.*Queue confirmed saved 16 thresholds/);
    assert.equal(await page.locator('#t06BatchLastCapture').isVisible(), true);
    assert.match(await page.locator('#t06BatchAssessment').textContent(), /screenshot missing/);
    assert.match(await page.locator('#t06BatchSampling').textContent(), /100,000 points/);
    assert.equal(await page.locator('#t06Status').textContent(), baselineBefore);
    assert.equal(await page.locator('#t06PgaCaptureStatus').isHidden(), true);
    await page.locator('#t06BatchStop').click();
    await page.waitForFunction(() => /Batch (queue )?paused/.test(document.querySelector('#t06BatchStatus').textContent));
    assert.match(await page.locator('#t06BatchCaptureProgress').textContent(), /Queue confirmed saved 16 thresholds/);
    await page.locator('#t06BatchNew').click();
    assert.equal(await page.locator('#t06BatchCaptureProgress').isHidden(), true);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try { await configAndReferenceGroups(browser); await fixedPowerAndPause(browser); await appendedSupplyAndPowerStages(browser); await cooldownWaitsTwoMinutesBeforeTheSixthMeasuredCondition(browser); await cooldownPauseAndReloadCannotSkipTheRest(browser); await pauseAtFifthCompletionStillDisablesOutput(browser); await unconfirmedGeneratorOffStopsBeforeTheNextCondition(browser); await baseOnlyCampaignDoesNotEnableAppendedHardwareStages(browser); await usesTheExistingSupplyPanelSelectionWithoutAnotherWiringQuestion(browser); await reconnectKeepsQueueAndResetHandlersLocked(browser); await ignoresInvalidSingleRunConditionsWhenSavingItsOwnFixedPlan(browser); await captureProgressBelongsToBatchAndResumeCountsAreNotAddedTwice(browser); process.stdout.write('T06 batch configuration, reference gates, appended supply/power stages, fixed settings, cooldown, reconnect locks, pause and routed progress: OK\n'); }
  finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
