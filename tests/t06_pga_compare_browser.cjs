// Offline PGA comparison queue test; all hardware and storage are simulated.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const root = path.resolve(__dirname, '..');
const site = 'http://127.0.0.1:8000';
const profile = 'pga-comparison-v1';
const fixedChip = { ch1Ctrl: 0x010d, glbCtrl0: 12, glbCtrl1: 0, pwCtrl: 0x36db };
const scope = { ip: '192.168.110.10', port: 5025, memoryDepth: 100000, channels: [], trigger: {} };
const generator = { ip: '192.168.110.11', port: 5555, channel: 1, load: 'INF' };

async function fixture(browser) {
  const page = await browser.newPage();
  const commands = [];
  const errors = [];
  let manifest;
  let wrongProfile = false;
  let reportFailure = false;
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url());
    return url.origin === site ? route.fulfill({ path: path.join(root, url.pathname.slice(1) || 'index.html') }) : route.abort();
  });
  await page.routeWebSocket('**/*', (route) => {
    if (new URL(route.url()).pathname !== '/t06-batch') { route.close(); return; }
    route.onMessage((payload) => {
      const command = JSON.parse(String(payload));
      commands.push(command);
      assert.equal(command.profile, profile);
      let state;
      let report;
      if (command.type === 'create') {
        manifest = { id: '20261126_180000_123456_T06_PGA_compare', profile,
          savedPath: 'D:\\runs\\20261126_180000_123456_T06_PGA_compare', gainCodes: command.gainCodes,
          fixedChip: command.chip, scope: command.scope, generator: command.generator, pruningPolicy: command.pruningPolicy,
          jobs: command.gainCodes.map((gainCode, index) => ({ id: `job_${String(index + 1).padStart(3, '0')}`, index,
            phase: 'waveform-pga', settings: { gainCode, vrhMode: 0, amplitudeVpp: 1, frequencyHz: 1000 },
            firstCode: 1, lastCode: 255, status: 'planned', runName: null })) };
        state = 'created';
      } else if (command.type === 'status') state = 'status';
      else if (command.type === 'reserve-job') { manifest.jobs.find((job) => job.id === command.jobId).status = 'active'; state = 'job-reserved'; }
      else if (command.type === 'link-job') { manifest.jobs.find((job) => job.id === command.jobId).runName = command.runName; state = 'job-linked'; }
      else if (command.type === 'finish-job') { manifest.jobs.find((job) => job.id === command.jobId).status = 'complete'; state = 'job-finished'; }
      else if (command.type === 'abort') state = 'aborted';
      else if (command.type === 'comparison-report') {
        if (reportFailure) {
          route.send(JSON.stringify({ type: 't06-batch', state: 'error', message: 'Report disk unavailable' }));
          return;
        }
        state = 'comparison-report';
        report = { reportPath: `${manifest.savedPath}\\analysis\\comparison.json`, capturedThresholdCount: 30,
          eligibleThresholdCount: 25, excludedThresholdCount: 5, matchedPairCount: 5, warningCount: 0 };
      }
      else throw new Error(`Unexpected command ${command.type}`);
      route.send(JSON.stringify({ type: 't06-batch', state, report, batch: wrongProfile ? { ...manifest, profile: 'another-profile' } : manifest }));
    });
  });
  await page.goto(site);
  await page.evaluate(({ fixedChip, scope, generator }) => {
    state.server = { connected: true }; state.chars.regReq = {};
    window.compareRuns = []; window.compareOwner = false; window.compareOwners = [];
    window.t06BaselineAPI = {
      isBusy: () => false, batchOwned: () => window.compareOwner,
      readChipSettings: async () => ({ ...fixedChip, ...(window.compareChipOverride || {}) }),
      getRequestedSettings: () => ({ scope, generator }),
      setBatchOwner(active) { window.compareOwner = active; window.compareOwners.push(active); },
      async runBatchJob(context) {
        window.compareRuns.push(context);
        context.onProgress?.({ batchId: context.batchId, jobId: context.jobId, completed: 2, total: 255,
          zh: '已保存 2/255 档 · CH3', en: 'Saved 2/255 thresholds · CH3', level: 'running' });
        if (window.compareHold) return new Promise((resolve) => { window.compareResolve = resolve; });
        return { status: 'complete', savedPath: `D:\\runs\\20261126_180000_${String(context.jobIndex).padStart(6, '0')}_T06_CH1_baseline` };
      },
      stop() { window.compareResolve?.({ status: 'aborted', savedPath: 'D:\\runs\\20261126_180000_000000_T06_CH1_baseline' }); },
    };
    window.t06PgaCompareControls.syncControls();
  }, { fixedChip, scope, generator });
  return { page, commands, errors, wrongProfile: () => { wrongProfile = true; }, failReport: () => { reportFailure = true; }, close: () => page.close() };
}

async function completesAllSixteenWithoutChangingPowerOrSupply(browser) {
  const test = await fixture(browser); const { page } = test;
  try {
    assert.equal(await page.locator('#t06PgaJobs tr').count(), 16);
    assert.match(await page.locator('#t06PgaSummary').textContent(), /2,104 captures/);
    assert.equal(await page.locator('#t06PgaStart').isDisabled(), true);
    await page.locator('#t06PgaCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('queue saved'));
    assert.equal(test.commands.length, 1);
    const create = test.commands[0];
    assert.deepEqual(create.gainCodes, Array.from({ length: 16 }, (_, code) => code));
    assert.deepEqual(create.baseVrhModes, [0]);
    assert.equal(create.includeZero, false);
    assert.equal(create.pruningPolicy.thresholdFormula, 'input-times-gain');
    assert.equal(create.pruningPolicy.emptyCaptureLimit, 5);
    assert.equal(create.campaign, undefined);
    assert.deepEqual(create.chip, fixedChip);
    assert.deepEqual(await page.evaluate(() => window.compareRuns), []);
    await page.locator('#t06PgaReady').check();
    await page.locator('#t06PgaStart').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('All 16 PGA conditions are complete'));
    await page.waitForFunction(() => !window.t06PgaCompareControls.running());
    assert.match(await page.locator('#t06PgaCaptureStatus').textContent(), /Saved 2\/255 thresholds.*CH3/);
    const runs = await page.evaluate(() => window.compareRuns);
    assert.equal(runs.length, 16);
    assert.deepEqual(runs.map((run) => run.job.gainCode), Array.from({ length: 16 }, (_, code) => code));
    assert.ok(runs.every((run) => run.job.amplitudeVpp === 1 && run.job.frequencyHz === 1000 && run.job.vrhMode === 0));
    assert.ok(runs.every((run) => run.campaign === null && run.includeZero === false));
    assert.ok(runs.every((run) => run.fixedChip.pwCtrl === fixedChip.pwCtrl));
    assert.equal(test.commands.some((command) => command.type === 'prepare-job'), false);
    assert.deepEqual(await page.evaluate(() => window.compareOwners), [true, false]);
    assert.equal(test.commands.filter((command) => command.type === 'comparison-report').length, 1);
    assert.match(await page.locator('#t06PgaReportStatus').textContent(), /comparison.json.*25 eligible/);
    test.failReport();
    await page.locator('#t06PgaReport').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaReportStatus').textContent.includes('Report disk unavailable'));
    assert.match(await page.locator('#t06PgaStatus').textContent(), /All 16 PGA conditions are complete/);
    assert.equal(await page.locator('#t06PgaStart').isDisabled(), true);
    await page.locator('#languageSelect').selectOption('zh');
    assert.match(await page.locator('#t06PgaTitle').textContent(), /16 档 PGA/);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function pausesResumesAndRejectsChangedPower(browser) {
  const test = await fixture(browser); const { page } = test;
  try {
    await page.locator('#t06PgaCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('queue saved'));
    await page.evaluate(() => { window.compareHold = true; });
    await page.locator('#t06PgaReady').check();
    await page.locator('#t06PgaStart').click();
    await page.waitForFunction(() => window.compareRuns.length === 1);
    await page.locator('#t06PgaStop').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('paused'));
    assert.equal(test.commands.filter((command) => command.type === 'finish-job').length, 0);
    await page.locator('#t06PgaLoad').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('Loaded the latest interrupted'));
    assert.equal(await page.locator('#t06PgaReady').isChecked(), false);
    await page.locator('#t06PgaReady').check();
    await page.locator('#t06PgaStart').click();
    await page.waitForFunction(() => window.compareRuns.length === 2);
    assert.equal((await page.evaluate(() => window.compareRuns.at(-1))).childRun, '20261126_180000_000000_T06_CH1_baseline');
    await page.locator('#t06PgaStop').click();
    await page.waitForFunction(() => !window.t06PgaCompareControls.running());
    await page.evaluate(() => { window.compareChipOverride = { pwCtrl: 0 }; });
    await page.locator('#t06PgaStart').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('power readback changed'));
    assert.equal((await page.evaluate(() => window.compareRuns)).length, 2);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function refusesWrongQueueAndPeerOwnership(browser) {
  const test = await fixture(browser); const { page } = test;
  try {
    await page.evaluate(() => { window.compareOwner = true; t06PgaCompareControls.syncControls(); });
    assert.equal(await page.locator('#t06PgaCreate').isDisabled(), true);
    assert.equal(await page.locator('#t06PgaLoad').isDisabled(), true);
    await page.evaluate(() => { window.compareOwner = false; t06PgaCompareControls.syncControls(); });
    await page.locator('#t06PgaCreate').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('queue saved'));
    test.wrongProfile();
    await page.locator('#t06PgaLoad').click();
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('loading was rejected'));
    assert.deepEqual(await page.evaluate(() => window.compareRuns), []);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

async function queuePreparationIsExclusiveAndUsesOnlySharedAcquisitionSettings(browser) {
  const test = await fixture(browser); const { page } = test;
  try {
    await page.evaluate(() => {
      window.t06BaselineAPI.getAcquisitionSettings = () => ({ scope: { memoryDepth: 100000 }, generator: { channel: 1 } });
      window.t06BaselineAPI.getRequestedSettings = () => { throw Error('Single-run conditions are irrelevant'); };
      window.t06BaselineAPI.readChipSettings = () => new Promise((resolve) => { window.releaseComparisonChipRead = resolve; });
    });
    await page.locator('#t06BatchNormal').click();
    await page.locator('#t06PgaCreate').click();
    await page.waitForFunction(() => Boolean(window.releaseComparisonChipRead));
    assert.equal(await page.locator('#t06BatchCreate').isDisabled(), true);
    assert.equal(await page.locator('#t06BatchLoad').isDisabled(), true);
    assert.equal(await page.locator('#t06StartBtn').isDisabled(), true);
    await page.evaluate(async () => {
      window.manualActionRan = false;
      await run(async () => { window.manualActionRan = true; });
      document.querySelector('#t06BatchCreate').disabled = false;
      document.querySelector('#t06BatchCreate').click();
    });
    assert.equal(await page.evaluate(() => window.manualActionRan), false);
    assert.equal(test.commands.length, 0);
    await page.evaluate((chip) => window.releaseComparisonChipRead(chip), fixedChip);
    await page.waitForFunction(() => document.querySelector('#t06PgaStatus').textContent.includes('queue saved'));
    assert.equal(test.commands.length, 1);
    assert.equal(test.commands[0].profile, profile);
    assert.deepEqual(test.errors, []);
  } finally { await test.close(); }
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try { await completesAllSixteenWithoutChangingPowerOrSupply(browser); await pausesResumesAndRejectsChangedPower(browser); await refusesWrongQueueAndPeerOwnership(browser); await queuePreparationIsExclusiveAndUsesOnlySharedAcquisitionSettings(browser);
    process.stdout.write('PGA comparison profile, 16-code execution, fixed settings, pause/resume and profile isolation: OK\n'); }
  finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
