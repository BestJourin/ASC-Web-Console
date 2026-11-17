// Runs the actual browser WebSocket, Python bridge, and local TCP instrument simulator.
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs/promises');
const readline = require('node:readline');
const { chromium } = require('playwright');

(async () => {
  const fixture = spawn(process.env.PYTHON || 'python', [path.join(__dirname, 'instrument_simulator.py')], { windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
  let logs = '';
  fixture.stderr.on('data', (chunk) => { logs += chunk.toString(); });
  const lines = readline.createInterface({ input: fixture.stdout });
  let browser;
  try {
    const ready = await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error(`Fixture startup timed out: ${logs}`)), 10000);
      lines.once('line', (line) => { clearTimeout(timeout); resolve(JSON.parse(line)); });
      fixture.once('exit', (code) => { clearTimeout(timeout); reject(new Error(`Fixture exited ${code}: ${logs}`)); });
    });
    browser = await chromium.launch({ channel: 'msedge', headless: true });
    const page = await browser.newPage({ viewport: { width: 1366, height: 1000 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(ready.page);
    await page.locator('#languageSelect').selectOption('zh');
    await page.locator('#scopeStreamUrl').fill(ready.bridge);
    await page.locator('#scopeAccessKey').fill('offline-test-key');
    await page.locator('#scopeInstrumentIp').fill('127.0.0.1');
    await page.locator('#supplyPanel summary').click();
    await page.locator('#supplyIp').fill('127.0.0.1');
    const snapshot = async () => (await page.request.get(`${ready.page}/__simulation`)).json();
    const change = async (data) => page.request.post(`${ready.page}/__simulation`, { data });
    const action = async (id) => {
      await page.locator(`#${id}`).click();
      if (id.startsWith('generator')) {
        await page.waitForFunction(() => !document.getElementById('generatorStatus').classList.contains('running'));
      }
      await page.waitForFunction((target) => !document.getElementById(target).disabled, id);
    };
    const supply = page.locator('#supplySummary');
    const scope = page.locator('#scopeSettingsStatus');
    const generator = page.locator('#generatorSummary');
    const generatorSnapshot = async () => (await page.request.get(`${ready.page}/__generator`)).json();
    const generatorFault = async (data) => page.request.post(`${ready.page}/__generator`, { data });
    await page.locator('#generatorIp').fill('127.0.0.1');
    await page.locator('#generatorWaveform').selectOption('sine');
    await action('generatorApplyBtn');
    assert.match(await generator.getAttribute('class'), /pass/, await generator.innerText());
    assert.equal((await generatorSnapshot()).channels['1'].shape, 'SIN');
    for (const channel of [1, 2]) {
      await page.locator('#generatorChannel').selectOption(String(channel));
      await page.locator('#generatorWaveform').selectOption('triangle');
      const before = await generatorSnapshot();
      await action('generatorApplyBtn');
      assert.match(await generator.getAttribute('class'), /pass/);
      const after = await generatorSnapshot();
      assert.equal(after.channels[channel].shape, 'RAMP');
      assert.equal(after.channels[channel].symmetry, 50);
      assert.equal(after.channels[channel].output, 'ON');
      assert.deepEqual(after.channels[3 - channel], before.channels[3 - channel]);
      assert.ok(after.commands.slice(before.commands.length).includes(`:SOURce${channel}:FUNCtion:SHAPe RAMP`));
    }
    await page.locator('#generatorChannel').selectOption('1');
    await page.locator('#generatorWaveform').selectOption('sine');
    await action('generatorApplyBtn');
    assert.match(await generator.getAttribute('class'), /pass/);
    await action('generatorOutputOffBtn');
    await generatorFault({ fault: 'reject-shape' });
    await page.locator('#generatorWaveform').selectOption('triangle');
    let generatorBefore = await generatorSnapshot();
    await action('generatorApplyBtn');
    assert.match(await generator.getAttribute('class'), /fail/);
    assert.match(await generator.innerText(), /requested RAMP, received SIN/);
    assert.equal((await generatorSnapshot()).channels['1'].output, 'OFF');
    assert.ok(!(await generatorSnapshot()).commands.slice(generatorBefore.commands.length).includes(':OUTPut1:STATe ON'));
    await generatorFault({ fault: '' });
    await action('generatorApplyBtn');
    assert.match(await generator.getAttribute('class'), /pass/);
    await action('generatorReadBtn');
    assert.equal(await page.locator('#generatorWaveform').inputValue(), 'triangle');
    await action('generatorOutputOffBtn');
    await generatorFault({ fault: 'reject-symmetry', reset: true });
    generatorBefore = await generatorSnapshot();
    await action('generatorApplyBtn');
    assert.match(await generator.getAttribute('class'), /fail/);
    assert.match(await generator.innerText(), /symmetry readback mismatch/);
    assert.ok(!(await generatorSnapshot()).commands.slice(generatorBefore.commands.length).includes(':OUTPut1:STATe ON'));
    await generatorFault({ fault: '' });
    for (const [waveform, expected] of [['triangle', 'RAMP'], ['square', 'SQU'], ['pulse', 'PULS'], ['sine', 'SIN']]) {
      await page.locator('#generatorWaveform').selectOption(waveform);
      await action('generatorApplyBtn');
      assert.match(await generator.getAttribute('class'), /pass/);
      assert.equal((await generatorSnapshot()).channels['1'].shape, expected);
    }
    await action('generatorOutputOffBtn');
    await action('supplyReadBtn');
    assert.match(await supply.innerText(), /已读取/);
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '3.3');
    await page.locator('#supplyVoltage').fill('2.5');
    await page.locator('#supplyCurrent').fill('0.08');
    await action('supplyApplyBtn');
    assert.match(await supply.innerText(), /已应用并回读/);
    let state = await snapshot();
    assert.deepEqual(state.supply['1'], { voltage: 2.5, current: 0.08 });
    assert.deepEqual(state.supply['2'], { voltage: 1.8, current: 0.05 });
    assert.deepEqual(state.output, { 1: true, 2: false, 3: true });
    assert.ok(!state.commands.some((command) => /OUTPUT|RESET|RECALL/i.test(command)));

    await change({ fault: 'reject-current' });
    await page.locator('#supplyVoltage').fill('5');
    await page.locator('#supplyCurrent').fill('0.01');
    await action('supplyApplyBtn');
    assert.match(await supply.innerText(), /停止写入电压/);
    state = await snapshot();
    assert.equal(state.supply['1'].voltage, 2.5);
    assert.equal(state.supply['1'].current, 0.08);

    await change({ status: 8 });
    const countBeforeTracking = state.commands.length;
    await action('supplyApplyBtn');
    assert.match(await supply.getAttribute('class'), /fail/);
    state = await snapshot();
    assert.ok(state.commands.slice(countBeforeTracking).every((command) => command.endsWith('?')));
    await change({ status: 4, fault: 'drop-after-current' });
    await page.locator('#supplyVoltage').fill('3');
    await page.locator('#supplyCurrent').fill('0.06');
    await action('supplyApplyBtn');
    assert.match(await supply.getAttribute('class'), /fail/);
    assert.match(await supply.innerText(), /部分生效/);
    await action('supplyReadBtn');
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '2.5');
    assert.equal(await page.locator('#supplyCurrent').inputValue(), '0.06');
    await change({ fault: 'round' });
    await page.locator('#supplyVoltage').fill('2.555');
    await action('supplyApplyBtn');
    assert.match(await supply.getAttribute('class'), /warn/);
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '2.56');

    // Explicit output writes are channel isolated and never apply edited fields.
    const setpointsBeforeOutput = (await snapshot()).supply;
    await page.locator('#supplyVoltage').fill('5');
    await page.locator('#supplyCurrent').fill('0.2');
    const beforeOutput = (await snapshot()).commands.length;
    await action('supplyOutputOffBtn');
    assert.match(await supply.getAttribute('class'), /pass/);
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /CH1 输出：关闭/);
    assert.deepEqual((await snapshot()).output, { 1: false, 2: false, 3: true });
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '5');
    await action('supplyOutputOnBtn');
    await action('supplyOutputOnBtn');
    assert.deepEqual((await snapshot()).output, { 1: true, 2: false, 3: true });
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /CH1 输出：开启/);
    await page.locator('#supplyChannel').selectOption('2');
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /CH2 输出：未知/);
    assert.equal(await page.locator('#supplyVoltage').inputValue(), '');
    await action('supplyOutputOnBtn');
    assert.deepEqual((await snapshot()).output, { 1: true, 2: true, 3: true });
    await action('supplyOutputOffBtn');
    assert.deepEqual((await snapshot()).output, { 1: true, 2: false, 3: true });
    assert.deepEqual((await snapshot()).supply, setpointsBeforeOutput);
    assert.ok((await snapshot()).commands.slice(beforeOutput).every((command) => command.endsWith('?') || /^OUTPut CH[12],(?:ON|OFF)$/.test(command)));
    for (const status of [8, 132]) {
      await change({ status });
      const beforeGuard = (await snapshot()).commands.length;
      await action('supplyOutputOnBtn');
      assert.match(await supply.getAttribute('class'), /fail/);
      assert.ok((await snapshot()).commands.slice(beforeGuard).every((command) => command.endsWith('?')));
    }
    await change({ status: 4, fault: 'reject-output' });
    await action('supplyOutputOnBtn');
    assert.match(await supply.getAttribute('class'), /warn/);
    assert.match(await supply.innerText(), /未按要求生效/);
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /CH2 输出：关闭/);
    await change({ fault: 'bad-supply-status' });
    await action('supplyOutputOnBtn');
    assert.match(await supply.getAttribute('class'), /fail/);
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /未知/);
    await change({ fault: 'drop-after-output' });
    await action('supplyOutputOnBtn');
    assert.match(await supply.getAttribute('class'), /fail/);
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /未知/);
    assert.deepEqual((await snapshot()).output, { 1: true, 2: true, 3: true });
    await action('supplyReadBtn');
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /CH2 输出：开启/);
    await action('supplyOutputOffBtn');
    await page.locator('#supplyChannel').selectOption('1');
    await action('supplyReadBtn');
    await page.locator('#supplyPanel').screenshot({ path: path.join(require('node:os').tmpdir(), 'asc-spd3303x-output-desktop.png') });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('#supplyPanel').screenshot({ path: path.join(require('node:os').tmpdir(), 'asc-spd3303x-output-mobile.png') });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    const beforeLanguage = (await snapshot()).commands.length;
    await page.locator('#languageSelect').selectOption('en');
    assert.match(await page.locator('#supplyOutputStatus').innerText(), /CH1 output: ON/);
    assert.match(await page.locator('#supplyOutputOffBtn').innerText(), /Disable CH1/);
    assert.equal(/[\p{Script=Han}]/u.test(await page.locator('#supplyPanel').innerText()), false);
    assert.equal((await snapshot()).commands.length, beforeLanguage);
    await page.locator('#languageSelect').selectOption('zh');
    await page.setViewportSize({ width: 1366, height: 1000 });

    await action('scopeSettingsReadBtn');
    assert.match(await scope.innerText(), /已读取/);
    for (let channel = 1; channel <= 4; channel += 1) {
      await page.locator(`#scopeCh${channel}Scale`).fill(String(20 * channel));
      await page.locator(`#scopeCh${channel}Offset`).fill(String(-10 * channel));
      await action(`scopeCh${channel}ApplyBtn`);
      assert.match(await scope.getAttribute('class'), /pass/);
    }
    await page.locator('#scopeTimebaseUnit').selectOption('1e-6');
    await page.locator('#scopeTimebase').fill('2');
    await action('scopeTimebaseApplyBtn');
    state = await snapshot();
    assert.equal(state.timebase, 0.000002);
    for (let channel = 1; channel <= 4; channel += 1) {
      assert.deepEqual(state.scope[channel], { scale: channel * 0.02, offset: -channel * 0.01 });
    }
    await change({ fault: 'disconnect' });
    await action('scopeSettingsReadBtn');
    assert.match(await scope.getAttribute('class'), /fail/);
    await action('scopeSettingsReadBtn');
    assert.match(await scope.getAttribute('class'), /pass/);

    await page.locator('#scopeAccessKey').fill('wrong-key');
    const countBeforeAuth = (await snapshot()).commands.length;
    await action('supplyOutputOffBtn');
    assert.match(await supply.getAttribute('class'), /fail/);
    assert.equal((await snapshot()).commands.length, countBeforeAuth);
    await action('supplyReadBtn');
    assert.match(await supply.getAttribute('class'), /fail/);
    assert.equal((await snapshot()).commands.length, countBeforeAuth);
    await page.locator('#scopeAccessKey').fill('offline-test-key');
    await action('supplyReadBtn');
    assert.match(await supply.getAttribute('class'), /pass/);

    // Use actual browser filesystem handles; replace only the human directory picker with OPFS.
    await change({ identity: 'scope', triggerStatus: 'RUN', fault: '' });
    const acquisition = page.locator('#scopeAcquisitionStatus');
    assert.equal(await page.locator('#scopeAcquisitionPoints').inputValue(), '10000');
    for (const [button, expected] of [['scopeAcquisitionReadBtn', 'RUN'], ['scopeRunStopBtn', 'STOP'], ['scopeRunStopBtn', 'RUN'], ['scopeSingleBtn', 'WAIT']]) {
      await action(button);
      assert.match(await acquisition.innerText(), new RegExp(expected));
      assert.match(await acquisition.getAttribute('class'), /pass/);
    }
    await change({ fault: 'instant-single' });
    await action('scopeSingleBtn');
    assert.match(await acquisition.innerText(), /STOP/);
    await change({ fault: 'reject-single' });
    await action('scopeSingleBtn');
    assert.match(await acquisition.getAttribute('class'), /fail/);
    await change({ fault: '', triggerStatus: 'STOP', memoryDepth: 1000000 });
    const depthCommandStart = (await snapshot()).commands.length;
    await action('scopeRunStopBtn');
    assert.match(await acquisition.innerText(), /10000/);
    let depthState = await snapshot();
    assert.equal(depthState.memoryDepth, 10000);
    const depthCommands = depthState.commands.slice(depthCommandStart);
    assert.ok(depthCommands.indexOf(':ACQuire:MDEPth 10000') < depthCommands.indexOf(':RUN'));
    assert.ok(depthCommands.indexOf(':ACQuire:MDEPth?') < depthCommands.indexOf(':RUN'));
    await change({ fault: 'reject-depth', triggerStatus: 'STOP', memoryDepth: 1000000 });
    const rejectDepthStart = (await snapshot()).commands.length;
    await action('scopeSingleBtn');
    assert.match(await acquisition.getAttribute('class'), /fail/);
    assert.equal((await snapshot()).commands.slice(rejectDepthStart).includes(':SINGle'), false);
    await page.locator('#scopeAcquisitionPoints').selectOption('preserve');
    await change({ fault: '', triggerStatus: 'STOP', memoryDepth: 25003 });
    await action('scopeRunStopBtn');
    assert.equal((await snapshot()).memoryDepth, 25003);
    await page.locator('#scopeAcquisitionPoints').selectOption('10000');
    await change({ fault: '', triggerStatus: 'RUN', memoryDepth: 25003 });
    const captureCommandStart = (await snapshot()).commands.length;
    const captureStopBaseline = (await snapshot()).commands.filter((command) => command === ':STOP').length;
    const actualGeneratorAtSave = await generatorSnapshot();
    // Unsaved form edits must not be mistaken for instrument settings.
    await page.locator('#generatorAmplitude').fill('7.777');
    await page.locator('#generatorFrequency').fill('654321');
    await page.evaluate(async () => {
      const root = await navigator.storage.getDirectory();
      const directory = await root.getDirectoryHandle('threshold-capture-tests', { create: true });
      await directory.getDirectoryHandle('32mV_1', { create: true });
      await directory.getDirectoryHandle('32mV_3', { create: true });
      await directory.getDirectoryHandle('64mV_99', { create: true });
      window.showDirectoryPicker = async () => directory;
    });
    await action('scopeCaptureFolderBtn');
    const captureStatus = page.locator('#scopeCaptureStatus');
    assert.equal(await page.locator('#scopeCaptureThreshold').inputValue(), '');
    assert.equal(await page.locator('#scopeCaptureTrial').inputValue(), '');
    const beforeEmpty = (await snapshot()).commands.length;
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    assert.equal((await snapshot()).commands.length, beforeEmpty);
    await change({ identity: 'scope', triggerStatus: 'RUN' });
    await page.locator('#scopeCaptureThreshold').fill('32mV');
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    assert.match(await captureStatus.innerText(), /32mV_4/);
    state = await snapshot();
    assert.equal(state.triggerStatus, 'STOP');
    assert.equal(state.commands.filter((command) => command === ':STOP').length, captureStopBaseline + 1);
    assert.equal(state.waveformReadout.FORMAT, 'BYTE');
    const saved = await page.evaluate(async () => {
      const root = await navigator.storage.getDirectory();
      const directory = await (await root.getDirectoryHandle('threshold-capture-tests')).getDirectoryHandle('32mV_4');
      const names = [];
      for await (const [name] of directory.entries()) names.push(name);
      const csv = await (await (await directory.getFileHandle('32mV_4_CH1.csv')).getFile()).text();
      const metadata = JSON.parse(await (await (await directory.getFileHandle('32mV_4.json')).getFile()).text());
      const jpeg = new Uint8Array(await (await (await directory.getFileHandle('32mV_4.jpg')).getFile()).arrayBuffer());
      return { names, csv, metadata, jpeg: Array.from(jpeg.slice(0, 3)) };
    });
    assert.deepEqual(saved.names.sort(), ['32mV_4.jpg', '32mV_4.json', '32mV_4_CH1.csv', '32mV_4_CH2.csv'].sort());
    const rows = saved.csv.trim().split(/\r?\n/);
    assert.equal(rows[0], 'time_s,voltage_V');
    assert.equal(rows.length, 25004);
    for (let index = 0; index < 25003; index++) {
      const [time, voltage] = rows[index + 1].split(',').map(Number);
      assert.ok(Math.abs(time - (index * 1e-6 - 4e-6)) < 1e-14);
      assert.ok(Math.abs(voltage - 0.01 * (index - 3)) < 1e-8);
    }
    assert.equal(saved.metadata.mode, 'raw');
    assert.equal(saved.metadata.memoryDepth, 25003);
    assert.equal(saved.metadata.sampleRate, 1000000);
    assert.ok(saved.metadata.channels.every((channel) => channel.points === 25003 && channel.preamble[1] === 2));
    assert.ok(state.commands.includes(':WAVeform:MODE RAW'));
    assert.ok(state.commands.includes(':WAVeform:STARt 20001'));
    assert.ok(state.commands.includes(':WAVeform:STOP 25003'));
    assert.equal(saved.metadata.threshold, '32mV');
    assert.equal(saved.metadata.trial, 4);
    assert.equal(saved.metadata.complete, true);
    assert.equal(saved.metadata.generator.status, 'ok');
    assert.equal(saved.metadata.generator.source, 'instrument-readback');
    assert.equal(saved.metadata.generator.channels.length, 2);
    for (const entry of saved.metadata.generator.channels) {
      const actual = actualGeneratorAtSave.channels[entry.channel];
      assert.equal(entry.waveform, actual.shape);
      assert.equal(entry.amplitudeVpp, actual.amplitude);
      assert.equal(entry.frequencyHz, actual.frequency);
      assert.equal(entry.offsetVolts, actual.offset);
      assert.equal(entry.output, actual.output);
      assert.equal(entry.load, actual.load);
    }
    const generatorAfterSave = await generatorSnapshot();
    assert.deepEqual(generatorAfterSave.channels, actualGeneratorAtSave.channels);
    assert.ok(generatorAfterSave.commands.slice(actualGeneratorAtSave.commands.length).every((command) => command.endsWith('?')));
    assert.equal(saved.metadata.wasStopped, false);
    assert.deepEqual(saved.jpeg, [255, 216, 255]);
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.innerText(), /32mV_5/);
    assert.equal((await snapshot()).commands.filter((command) => command === ':STOP').length, captureStopBaseline + 1);
    await page.locator('#scopeCaptureTrial').fill('4');
    const beforeDuplicate = (await snapshot()).commands.length;
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    assert.equal((await snapshot()).commands.length, beforeDuplicate);
    await page.locator('#scopeCaptureTrial').fill('');
    await change({ fault: 'incomplete-waveform' });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    const incomplete = await page.evaluate(async () => {
      const root = await navigator.storage.getDirectory();
      const dir = await (await root.getDirectoryHandle('threshold-capture-tests')).getDirectoryHandle('32mV_6');
      const names = []; for await (const [name] of dir.entries()) names.push(name); return names;
    });
    assert.ok(incomplete.includes('INCOMPLETE.txt'));
    assert.ok(!incomplete.some((name) => name.endsWith('.json')));
    await change({ fault: '' });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.innerText(), /32mV_7/);
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    await page.locator('#scopeCaptureThreshold').fill('0x04');
    await page.locator('#scopeCaptureTrial').fill('2');
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.innerText(), /0x04_2/);
    await page.locator('#scopeCaptureTrial').fill('');
    await change({ enabledChannels: [] });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    await change({ enabledChannels: [1, 2], fault: 'bad-preamble' });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    await change({ triggerStatus: 'RUN', fault: 'ignore-stop' });
    const beforeIgnoredStop = (await snapshot()).commands.length;
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    assert.ok(!(await snapshot()).commands.slice(beforeIgnoredStop).some((command) => command === ':WAVeform:DATA?'));
    await change({ triggerStatus: 'STOP', fault: '' });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    // Deep-memory failures must never be reported as complete records.
    for (const fault of ['unknown-depth', 'reject-raw', 'reject-points', 'truncated-preamble', 'wrong-range', 'short-later-chunk', 'disconnect-mid-capture', 'resume-mid-capture']) {
      await page.locator('#scopeCaptureThreshold').fill(`fault-${fault}`);
      await change({ triggerStatus: 'STOP', fault });
      await action('scopeCaptureSaveBtn');
      assert.match(await captureStatus.getAttribute('class'), /fail/, fault);
      const names = await page.evaluate(async (label) => {
        const root = await navigator.storage.getDirectory();
        const directory = await (await root.getDirectoryHandle('threshold-capture-tests')).getDirectoryHandle(`${label}_1`);
        const names = []; for await (const [name] of directory.entries()) names.push(name); return names;
      }, `fault-${fault}`);
      assert.ok(names.includes('INCOMPLETE.txt'), fault);
      assert.ok(!names.some((name) => name.endsWith('.json')), fault);
      await change({ fault: '', triggerStatus: 'STOP' });
    }
    // A real filesystem writer failure must stop transfer and retain the marker.
    await page.locator('#scopeCaptureThreshold').fill('disk-full');
    await page.evaluate(() => {
      window.originalCaptureWrite = FileSystemWritableFileStream.prototype.write;
      FileSystemWritableFileStream.prototype.write = async function (data) {
        if (typeof data === 'string' && data.split('\n').length > 100) throw new DOMException('Simulated disk full', 'QuotaExceededError');
        return window.originalCaptureWrite.call(this, data);
      };
    });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    assert.match(await captureStatus.innerText(), /disk full/);
    await page.evaluate(() => { FileSystemWritableFileStream.prototype.write = window.originalCaptureWrite; });
    // Recover with all four channels and several larger chunks per channel.
    await change({ fault: '', triggerStatus: 'STOP', enabledChannels: [1, 2, 3, 4], memoryDepth: 100003 });
    await page.locator('#scopeCaptureThreshold').fill('deep-four-channels');
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    const deep = await page.evaluate(async () => {
      const root = await navigator.storage.getDirectory();
      const directory = await (await root.getDirectoryHandle('threshold-capture-tests')).getDirectoryHandle('deep-four-channels_1');
      const metadata = JSON.parse(await (await (await directory.getFileHandle('deep-four-channels_1.json')).getFile()).text());
      const channels = [];
      for (let channel = 1; channel <= 4; channel++) {
        const text = await (await (await directory.getFileHandle(`deep-four-channels_1_CH${channel}.csv`)).getFile()).text();
        const rows = text.trim().split(/\r?\n/);
        channels.push({ rows: rows.length, first: rows[1], middle: rows[50002], last: rows.at(-1) });
      }
      const names = []; for await (const [name] of directory.entries()) names.push(name);
      return { metadata, channels, names };
    });
    assert.ok(!deep.names.includes('INCOMPLETE.txt'));
    assert.equal(deep.metadata.channels.length, 4);
    for (let channel = 1; channel <= 4; channel++) {
      const result = deep.channels[channel - 1];
      assert.equal(result.rows, 100004);
      for (const [name, index] of [['first', 0], ['middle', 50001], ['last', 100002]]) {
        const [time, voltage] = result[name].split(',').map(Number);
        assert.ok(Math.abs(time - (index * 1e-6 - 4e-6)) < 1e-14);
        assert.ok(Math.abs(voltage - channel * 0.01 * (index - 3)) < 1e-7);
      }
    }
    assert.ok(!(await snapshot()).commands.slice(captureCommandStart).includes(':RUN'));
    await change({ enabledChannels: [1, 2], memoryDepth: 25003 });
    const beforeInvalidName = (await snapshot()).commands.length;
    await page.locator('#scopeCaptureThreshold').fill('bad/name');
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    assert.equal((await snapshot()).commands.length, beforeInvalidName);
    await page.locator('#scopeCaptureThreshold').fill('0x04');
    await action('scopeCaptureSaveBtn');
    // Default route writes all files directly to the bridge PC, without a picker.
    await action('scopeCaptureDefaultBtn');
    assert.match(await page.locator('#scopeCaptureFolder').innerText(), /ASC-Web-Console.*runs/);
    await page.evaluate(() => { window.showDirectoryPicker = async () => { throw new Error('Default save must not open a folder picker'); }; });
    for (const name of ['bridge-default_1', 'bridge-default_3', 'unrelated_99']) await fs.mkdir(path.join(ready.runsDirectory, name));
    await page.locator('#scopeCaptureThreshold').fill('bridge-default');
    await change({ identity: 'scope', triggerStatus: 'RUN', fault: '', memoryDepth: 25003, enabledChannels: [1, 2] });
    const beforeLocalStops = (await snapshot()).commands.filter((command) => command === ':STOP').length;
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    assert.ok((await captureStatus.innerText()).includes(path.join(ready.runsDirectory, 'bridge-default_4')));
    const localRun = path.join(ready.runsDirectory, 'bridge-default_4');
    assert.deepEqual((await fs.readdir(localRun)).sort(), ['bridge-default_4.jpg', 'bridge-default_4.json', 'bridge-default_4_CH1.csv', 'bridge-default_4_CH2.csv'].sort());
    for (const channel of [1, 2]) {
      const rows = (await fs.readFile(path.join(localRun, `bridge-default_4_CH${channel}.csv`), 'utf8')).trim().split(/\r?\n/);
      assert.equal(rows.length, 25004);
      for (let index = 0; index < 25003; index++) {
        const [time, voltage] = rows[index + 1].split(',').map(Number);
        assert.ok(Math.abs(time - (index * 1e-6 - 4e-6)) < 1e-14);
        assert.ok(Math.abs(voltage - channel * 0.01 * (index - 3)) < 1e-7);
      }
    }
    const localMetadata = JSON.parse(await fs.readFile(path.join(localRun, 'bridge-default_4.json'), 'utf8'));
    assert.equal(localMetadata.complete, true);
    assert.equal(localMetadata.schemaVersion, 3);
    assert.equal(localMetadata.trial, 4);
    assert.equal(localMetadata.mode, 'raw');
    assert.equal(localMetadata.savedPath, localRun);
    assert.equal(localMetadata.channels.length, 2);
    assert.equal(localMetadata.generator.status, 'ok');
    assert.equal(localMetadata.generator.channels.length, 2);
    assert.equal(localMetadata.generator.channels[0].frequencyHz, actualGeneratorAtSave.channels[1].frequency);
    assert.equal((await snapshot()).triggerStatus, 'STOP');
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.innerText(), /bridge-default_5/);
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    const stoppedRun = path.join(ready.runsDirectory, 'bridge-default_5');
    const stoppedMetadata = JSON.parse(await fs.readFile(path.join(stoppedRun, 'bridge-default_5.json'), 'utf8'));
    assert.equal(stoppedMetadata.wasStopped, true);
    assert.equal(stoppedMetadata.complete, true);
    assert.deepEqual((await fs.readdir(stoppedRun)).sort(), ['bridge-default_5.jpg', 'bridge-default_5.json', 'bridge-default_5_CH1.csv', 'bridge-default_5_CH2.csv'].sort());
    assert.equal((await snapshot()).commands.filter((command) => command === ':STOP').length, beforeLocalStops + 1);
    await page.locator('#scopeCaptureTrial').fill('4');
    const beforeLocalDuplicate = (await snapshot()).commands.length;
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    assert.equal((await snapshot()).commands.length, beforeLocalDuplicate);
    await page.locator('#scopeCaptureTrial').fill('');
    await change({ fault: 'short-later-chunk' });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /fail/);
    const incompleteLocal = await fs.readdir(path.join(ready.runsDirectory, 'bridge-default_6'));
    assert.ok(incompleteLocal.includes('INCOMPLETE.txt'));
    assert.ok(!incompleteLocal.some((name) => name.endsWith('.json')));
    const failedMarker = await fs.readFile(path.join(ready.runsDirectory, 'bridge-default_6', 'INCOMPLETE.txt'), 'utf8');
    assert.match(failedMarker, /expected 10000 points, received 2/);
    assert.match(failedMarker, /20261117-capture-10k/);
    await change({ fault: '' });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    assert.match(await captureStatus.innerText(), /bridge-default_7/);
    await page.locator('#scopeCaptureThreshold').fill('short-once-recovered');
    await change({ fault: 'short-once' });
    const retryStart = (await snapshot()).commands.length;
    const startRestoredAfterRetry = (await snapshot()).waveformReadout.START;
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    const retryCommands = (await snapshot()).commands.slice(retryStart);
    assert.equal(retryCommands.filter((command) => command === ':WAVeform:STARt 10001').length,
      3 + (startRestoredAfterRetry === '10001' ? 1 : 0));
    const retryRun = path.join(ready.runsDirectory, 'short-once-recovered_1');
    const retryMetadata = JSON.parse(await fs.readFile(path.join(retryRun, 'short-once-recovered_1.json'), 'utf8'));
    assert.equal(retryMetadata.complete, true);
    assert.equal(retryMetadata.bridgeBuild, '20261117-capture-10k');
    for (const channel of [1, 2]) {
      const rows = (await fs.readFile(path.join(retryRun, `short-once-recovered_1_CH${channel}.csv`), 'utf8')).trim().split(/\r?\n/);
      assert.equal(rows.length, 25004);
      for (const index of [9999, 10000, 19999, 20000, 25002]) {
        const [time, voltage] = rows[index + 1].split(',').map(Number);
        assert.ok(Math.abs(time - (index * 1e-6 - 4e-6)) < 1e-14);
        assert.ok(Math.abs(voltage - channel * 0.01 * (index - 3)) < 1e-7);
      }
    }
    await generatorFault({ fault: 'snapshot-error' });
    await page.locator('#scopeCaptureThreshold').fill('generator-offline');
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /warn/);
    const offlineMetadata = JSON.parse(await fs.readFile(path.join(ready.runsDirectory, 'generator-offline_1', 'generator-offline_1.json'), 'utf8'));
    assert.equal(offlineMetadata.complete, true);
    assert.equal(offlineMetadata.generator.status, 'error');
    assert.match(offlineMetadata.generator.error, /Expected RIGOL DG4102/);
    assert.ok(offlineMetadata.warnings.some((warning) => warning.includes('Generator configuration readback failed')));
    assert.equal((await snapshot()).triggerStatus, 'STOP');
    await generatorFault({ fault: '' });
    // New 10k acquisition -> pause/save must write the full new record, not a truncated old one.
    await change({ fault: '', triggerStatus: 'STOP', memoryDepth: 1000000, enabledChannels: [2, 3, 4],
      waveformReadout: { SOURCE: 'CHAN2', MODE: 'RAW', START: '10001', STOP: '20000', POINTS: '10000' } });
    await action('scopeRunStopBtn');
    assert.equal((await snapshot()).memoryDepth, 10000);
    assert.equal((await snapshot()).waveformReadout.START, '10001');
    await page.locator('#scopeCaptureThreshold').fill('ten-thousand-points');
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    const tenKRun = path.join(ready.runsDirectory, 'ten-thousand-points_1');
    const tenKMetadata = JSON.parse(await fs.readFile(path.join(tenKRun, 'ten-thousand-points_1.json'), 'utf8'));
    assert.equal(tenKMetadata.complete, true);
    assert.equal(tenKMetadata.memoryDepth, 10000);
    assert.deepEqual(tenKMetadata.enabledChannels, [2, 3, 4]);
    for (const channel of [2, 3, 4]) {
      const rows = (await fs.readFile(path.join(tenKRun, `ten-thousand-points_1_CH${channel}.csv`), 'utf8')).trim().split(/\r?\n/);
      assert.equal(rows.length, 10001);
      const [time, voltage] = rows.at(-1).split(',').map(Number);
      assert.ok(Math.abs(time - (9999e-6 - 4e-6)) < 1e-14);
      assert.ok(Math.abs(voltage - channel * 0.01 * (9999 - 3)) < 1e-7);
    }
    assert.equal((await snapshot()).triggerStatus, 'STOP');
    await page.locator('#scopeCapture').screenshot({ path: path.join(require('node:os').tmpdir(), 'asc-scope-capture-desktop.png') });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.locator('#scopeCapture').screenshot({ path: path.join(require('node:os').tmpdir(), 'asc-scope-capture-mobile.png') });
    await page.locator('#languageSelect').selectOption('en');
    assert.match(await captureStatus.innerText(), /Saved to/);
    await page.locator('#languageSelect').selectOption('zh');
    const videoSnapshot = async () => (await page.request.get(`${ready.page}/__video`)).json();
    const waitVideoConnections = async (minimum) => {
      const deadline = Date.now() + 6500;
      let latest = await videoSnapshot();
      while (latest.connections < minimum && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 100));
        latest = await videoSnapshot();
      }
      assert.ok(latest.connections >= minimum, `Expected ${minimum} video connections, received ${JSON.stringify(latest)}`);
      return latest;
    };
    const validJpeg = await page.evaluate(() => {
      const source = document.createElement('canvas'); source.width = 320; source.height = 200;
      const ctx = source.getContext('2d'); ctx.fillStyle = '#00aa66'; ctx.fillRect(0, 0, 320, 200);
      return source.toDataURL('image/jpeg').split(',')[1];
    });
    await change({ screenJpeg: validJpeg });
    await page.locator('#scopeConnectBtn').click();
    await page.waitForFunction(() => document.querySelector('#scopeConnectBtn').textContent.includes('断开'));
    await page.waitForFunction(() => state.scope.previewActive, null, { timeout: 10000 });
    let video = await waitVideoConnections(2);
    assert.ok(video.connections >= 2, 'No video frames for 5 seconds must start a new connection');
    assert.equal(video.active, 1);
    assert.ok(video.pongs >= 1, 'The instrument must receive the response to its own ping');
    assert.ok(video.heartbeats >= 1, 'Browser heartbeat must reach the instrument');
    assert.match(await page.locator('#scopeConnectionStatus').innerText(), /截图/);
    assert.equal(await page.locator('#scopeEmpty').getAttribute('class'), 'scope-empty hidden');
    const beforePreviewSave = await snapshot();
    await page.locator('#scopeCaptureThreshold').fill('preview-stopped');
    await page.evaluate(() => { state.scope.lastPreviewAttemptAt = -Infinity; requestScopePreview(state.scope.socket); });
    await action('scopeCaptureSaveBtn');
    assert.match(await captureStatus.getAttribute('class'), /pass/);
    const previewMetadata = JSON.parse(await fs.readFile(path.join(ready.runsDirectory, 'preview-stopped_1', 'preview-stopped_1.json'), 'utf8'));
    assert.equal(previewMetadata.complete, true);
    assert.equal(previewMetadata.wasStopped, true);
    assert.equal((await snapshot()).commands.filter((command) => command === ':STOP').length, beforePreviewSave.commands.filter((command) => command === ':STOP').length);
    const beforeVideoDrop = (await videoSnapshot()).connections;
    await page.request.post(`${ready.page}/__video`, { data: {} });
    video = await waitVideoConnections(beforeVideoDrop + 1);
    assert.equal(video.connections, beforeVideoDrop + 1, 'Unexpected upstream disconnect must reconnect automatically');
    await page.locator('#scopeConnectBtn').click();
    await new Promise((resolve) => setTimeout(resolve, 1200));
    assert.equal((await videoSnapshot()).active, 0);
    assert.equal((await videoSnapshot()).connections, video.connections, 'Explicit disconnect must suppress reconnect');
    await page.locator('#scopeConnectBtn').click();
    await new Promise((resolve) => setTimeout(resolve, 200));
    await page.locator('#supplyIp').fill('127.0.0.2');
    for (const channel of ['1', '2']) {
      await page.locator('#generatorChannel').selectOption(channel);
      await action('generatorApplyBtn');
    }
    await change({ identity: 'scope', triggerStatus: 'RUN', status: 0xc8, output: { 1: true, 2: true, 3: true } });
    const beforeAllOff = await snapshot();
    const beforeGeneratorOff = await generatorSnapshot();
    await action('instrumentsOffBtn');
    const offStatus = page.locator('#instrumentsOffStatus');
    assert.match(await offStatus.getAttribute('class'), /warn/);
    assert.match(await offStatus.innerText(), /CH3.*面板确认/);
    assert.match(await offStatus.innerText(), /ASC.*未连接/);
    state = await snapshot();
    assert.deepEqual(state.output, { 1: false, 2: false, 3: false });
    assert.equal(state.status & 0xc0, 0);
    assert.equal(state.triggerStatus, 'STOP');
    assert.ok(state.commands.slice(beforeAllOff.commands.length).every((command) => !command.includes(':RUN') && !command.includes(' ON') && !command.includes(':VOLTage ') && !command.includes(':CURRent ')));
    const genOff = await generatorSnapshot();
    assert.equal(genOff.channels['1'].output, 'OFF');
    assert.equal(genOff.channels['2'].output, 'OFF');
    assert.ok(genOff.commands.slice(beforeGeneratorOff.commands.length).includes(':OUTPut1:STATe OFF'));
    assert.ok(genOff.commands.slice(beforeGeneratorOff.commands.length).includes(':OUTPut2:STATe OFF'));
    const connectionsAtShutdown = (await videoSnapshot()).connections;
    await new Promise((resolve) => setTimeout(resolve, 1200));
    assert.equal((await videoSnapshot()).active, 0);
    assert.equal((await videoSnapshot()).connections, connectionsAtShutdown, 'Unified shutdown must also cancel reconnect');
    await page.locator('#generatorIp').fill('invalid');
    await change({ triggerStatus: 'RUN', output: { 1: true, 2: true, 3: true } });
    await action('instrumentsOffBtn');
    assert.match(await offStatus.getAttribute('class'), /fail/);
    state = await snapshot();
    assert.equal(state.triggerStatus, 'STOP', 'Generator failure must not prevent stopping the scope');
    assert.deepEqual(state.output, { 1: false, 2: false, 3: false });
    await page.locator('#languageSelect').selectOption('en');
    assert.match(await offStatus.innerText(), /output-off not confirmed/);
    assert.equal(/[\p{Script=Han}]/u.test(await page.locator('.instruments-off').innerText()), false);
    await page.locator('.instruments-off').screenshot({ path: path.join(require('node:os').tmpdir(), 'asc-all-instruments-off-mobile.png') });
    await page.reload();
    assert.equal(await page.locator('#scopeAcquisitionPoints').inputValue(), '10000');
    assert.equal(await page.locator('#scopeCaptureThreshold').inputValue(), '');
    assert.equal(await page.locator('#scopeCaptureTrial').inputValue(), '');
    assert.match(await page.locator('#scopeCaptureFolder').innerText(), /ASC-Web-Console.*runs/);
    assert.deepEqual(errors, []);
    console.log('PASS: real Edge WebSocket -> Python bridge -> TCP SCPI simulators; DG4102 SIN-to-RAMP on both channels, shape/symmetry verification before output, rejected writes without output enable, all four waveform regressions; default runs real disk writes, full RAW acquisition, numbering/failure protection; supply ON/OFF, scope settings, localization and mobile layout.');
  } finally {
    if (browser) await browser.close();
    lines.close();
    fixture.stdin.end();
    await new Promise((resolve) => {
      const timer = setTimeout(() => { fixture.kill(); resolve(); }, 4000);
      fixture.once('exit', () => { clearTimeout(timer); resolve(); });
      if (fixture.exitCode !== null) { clearTimeout(timer); resolve(); }
    });
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
