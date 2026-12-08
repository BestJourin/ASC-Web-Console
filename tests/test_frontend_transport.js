'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const { webcrypto } = require('node:crypto');
const { performance } = require('node:perf_hooks');

const projectRoot = path.resolve(__dirname, '..');

function loadApp() {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) {
      elements.set(id, {
        value: '', checked: false, disabled: false, hidden: false,
        textContent: '', dataset: {}, children: [], options: [],
        classList: { add() {}, remove() {}, toggle() {} },
        closest() { return null; },
        querySelectorAll() { return []; },
        appendChild(child) { this.children.push(child); },
        getContext() { return {}; },
      });
    }
    return elements.get(id);
  }
  const document = {
    getElementById: element,
    querySelectorAll: () => [],
    createElement: (tag) => element(`created-${tag}-${elements.size}`),
  };
  const context = vm.createContext({
    document,
    window: { isSecureContext: true },
    navigator: {},
    location: { protocol: 'http:', hostname: 'localhost' },
    URL,
    AbortController,
    TextEncoder,
    TextDecoder,
    crypto: webcrypto,
    setTimeout,
    clearTimeout,
    console,
  });
  const source = fs.readFileSync(path.join(projectRoot, 'app.js'), 'utf8')
    .replace(/\bbindUi\(\);\s*$/, '');
  vm.runInContext(source, context);
  return { context, element, evaluate: (code) => vm.runInContext(code, context) };
}

test('channel VTH conversion matches the 8 mV code steps used by the ASC manual', () => {
  const app = loadApp();
  for (const [millivolts, code] of [[0, 0], [16, 2], [128, 16], [2040, 255]]) {
    app.element('ch0VthMv').value = String(millivolts);
    assert.equal(app.evaluate('channelVthCodeFromMillivolts(0)'), code);
    assert.equal(app.evaluate(`channelVthMillivoltsFromCode(${code})`), millivolts);
  }
  for (const millivolts of ['164', '-8', '2048', '']) {
    app.element('ch0VthMv').value = millivolts;
    assert.throws(() => app.evaluate('channelVthCodeFromMillivolts(0)'));
  }
});

test('USB basic reads exclude undefined addresses and the write-only reset register', () => {
  const app = loadApp();
  app.evaluate("state.transport = 'usb'; setAscPreset('basic');");
  const addresses = app.evaluate("parseRegisterList($('ascTestReadList').value)");
  assert.ok(addresses.length > 0);
  for (const addr of addresses) {
    assert.doesNotThrow(() => app.evaluate(
      `validateUsbRegisterRequest({op: 1, target: 1, width: 2, addr: ${addr}})`));
    assert.equal(addr % 2, 0);
    assert.notEqual(addr, 0x08);
  }
  for (const addr of [0x08, 0x11, 0x13, 0x21, 0x3c]) {
    assert.throws(() => app.evaluate(
      `validateUsbRegisterRequest({op: 1, target: 1, width: 2, addr: ${addr}})`));
  }
});

test('ASC clock diagnostics flag disabled dependencies and reserved main-clock dividers', () => {
  const app = loadApp();
  const inspect = (glb, pll, hsi) => app.evaluate(`inspectAscClockRegisters(new Map([[2, ${glb}], [4, ${pll}], [6, ${hsi}]]))`);
  assert.equal(inspect(0, 0, 1).warnings.length, 0);
  assert.match(inspect(0, 0, 0).warnings.join('; '), /HSI_EN=0/);
  assert.match(inspect(1, 1, 0).warnings.join('; '), /HSI_EN=0/);
  assert.match(inspect(0x4001, 0, 0).warnings.join('; '), /PLL_EN=0/);
  assert.equal(inspect(0x4001, 0x2000, 0).warnings.length, 0);
  for (const divider of [1, 3, 255]) {
    assert.match(inspect(divider << 1, 0, 1).warnings.join('; '), /reserved divider/);
  }
  for (const divider of [0, 2, 254]) {
    assert.equal(inspect(divider << 1, 0, 1).warnings.length, 0);
  }
});

test('USB communication and clock check performs twelve reads without changing any register', async () => {
  const app = loadApp();
  const requests = [];
  const clocks = new Map([[0, 0x000c], [2, 0], [4, 0x4021], [6, 0x1001]]);
  app.context.registerStub = async (request) => {
    requests.push({ ...request });
    return { ...request, status: 0, value: clocks.get(request.addr) };
  };
  app.evaluate(`
    state.transport = 'usb';
    state.usb = { connected: true, speedKhz: 100, sclStretch: true, register: registerStub };
  `);
  const result = await app.evaluate('checkUsbCommunicationClock()');
  assert.equal(result.reads, 12);
  assert.deepEqual(requests.map(({ addr }) => addr), [0, 2, 4, 6, 0, 2, 4, 6, 0, 2, 4, 6]);
  assert.ok(requests.every(({ op }) => op === 1));
  assert.equal(app.element('usbDiagnosticStatus').dataset.level, 'pass');
  assert.match(app.element('usbDiagnosticStatus').textContent, /100 kHz/);
  assert.match(app.element('usbDiagnosticStatus').textContent, /not measured|未测量/i);
});

test('USB clock diagnostics stop at an unstable read and show a failed result', async () => {
  const app = loadApp();
  const requests = [];
  app.context.registerStub = async (request) => {
    requests.push({ ...request });
    return { ...request, status: 0, value: request.addr === 6 && requests.length < 5 ? 1 : 0 };
  };
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, speedKhz: 100, register: registerStub };");
  await assert.rejects(app.evaluate('checkUsbCommunicationClock()'), /changed between reads|变化|不稳定/i);
  assert.equal(requests.length, 8);
  assert.ok(requests.every(({ op }) => op === 1));
  assert.equal(app.element('usbDiagnosticStatus').dataset.level, 'fail');
});

test('shared register controls route to USB without touching GATT', async () => {
  const app = loadApp();
  const calls = [];
  app.context.registerStub = async (request) => {
    calls.push(JSON.parse(JSON.stringify(request)));
    return { ...request, status: 0, value: 0x020d };
  };
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub };");
  const result = await app.evaluate('sendRegReq({op: 1, target: 1, width: 2, addr: 0x0e, value: 0, mask: 0xffff})');
  assert.equal(result.value, 0x020d);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].addr, 0x0e);
  assert.equal(app.evaluate('state.pendingReg.size'), 0);
  assert.match(app.element('regResult').textContent, /020d/i);
  await assert.rejects(app.evaluate('sendRegReq({op: 1, target: 4, width: 2, addr: 0x0e})'));
  assert.equal(calls.length, 1);
});

test('Bluetooth register requests retain their existing binary protocol', async () => {
  const app = loadApp();
  const packets = [];
  app.context.gattWrite = async (buffer) => {
    const view = new DataView(buffer);
    packets.push(Array.from(new Uint8Array(buffer)));
    app.context.responseSequence = view.getUint8(0);
    app.evaluate('onRegRsp({seq: responseSequence, op: 1, target: 1, status: 0, addr: 0x0e, value: 0x020d, mask: 0xffff})');
  };
  app.evaluate("state.transport = 'bluetooth'; state.chars.regReq = { writeValueWithResponse: gattWrite };");
  const result = await app.evaluate('sendRegReq({op: 1, target: 1, width: 2, addr: 0x0e, value: 0, mask: 0xffff})');
  assert.equal(result.value, 0x020d);
  assert.deepEqual(packets, [[0, 1, 1, 2, 14, 0, 0, 0, 255, 255]]);
  assert.equal(app.evaluate('state.pendingReg.size'), 0);
});

test('USB writes verify their readback before another queued register request can start', async () => {
  const app = loadApp();
  const calls = [];
  app.context.registerStub = async (request) => {
    calls.push({ ...request });
    await new Promise((resolve) => setTimeout(resolve, 2));
    return { ...request, status: 0, value: request.addr === 0x0e ? 0x020d : 0x0001 };
  };
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub };");
  await app.evaluate(`Promise.all([
    sendRegReq({op: 3, target: 1, width: 2, addr: 0x0e, value: 0x0200, mask: 0xff00}),
    sendRegReq({op: 2, target: 1, width: 2, addr: 0x10, value: 0x0001, mask: 0xffff})
  ])`);
  assert.deepEqual(calls.map(({ op, addr }) => [op, addr]), [[3, 0x0e], [1, 0x0e], [2, 0x10], [1, 0x10]]);
});

test('USB readback mismatch rejects the write without replaying it', async () => {
  const app = loadApp();
  const calls = [];
  app.context.registerStub = async (request) => {
    calls.push({ ...request });
    return { ...request, status: 0, value: request.op === 1 ? 0x010d : 0x020d };
  };
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub };");
  await assert.rejects(app.evaluate('sendRegReq({op: 2, target: 1, width: 2, addr: 0x0e, value: 0x020d, mask: 0xffff})'), /readback|回读/i);
  assert.deepEqual(calls.map(({ op }) => op), [2, 1]);
});

test('USB explicit reset is sent once without attempting to read its write-only register', async () => {
  const app = loadApp();
  const calls = [];
  app.context.registerStub = async (request) => {
    calls.push({ ...request });
    return { ...request, status: 0 };
  };
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub };");
  await app.evaluate('sendRegReq({op: 2, target: 1, width: 2, addr: 0x08, value: 1, mask: 0xffff})');
  assert.deepEqual(calls.map(({ op, addr }) => [op, addr]), [[2, 0x08]]);
});

test('a readback mismatch cancels writes already queued in the same batch', async () => {
  const app = loadApp();
  const calls = [];
  app.context.registerStub = async (request) => {
    calls.push({ ...request });
    return { ...request, status: 0, value: 0x000d };
  };
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub };");
  const results = await app.evaluate(`Promise.allSettled([
    sendRegReq({op: 2, target: 1, width: 2, addr: 0x0e, value: 0x020d, mask: 0xffff}),
    sendRegReq({op: 2, target: 1, width: 2, addr: 0x16, value: 0x020d, mask: 0xffff})
  ])`);
  assert.equal(results[0].status, 'rejected');
  assert.equal(results[1].status, 'rejected');
  assert.deepEqual(calls.map(({ op, addr }) => [op, addr]), [[2, 0x0e], [1, 0x0e]]);
});

test('Bluetooth register writes leave at least 100 ms after acknowledgement before the next request', async () => {
  const app = loadApp();
  const starts = [];
  const acknowledgements = [];
  app.context.gattWrite = async (buffer) => {
    const view = new DataView(buffer);
    starts.push(performance.now());
    await new Promise((resolve) => setTimeout(resolve, 5));
    acknowledgements.push(performance.now());
    app.context.response = {
      seq: view.getUint8(0), op: view.getUint8(1), target: 1, status: 0,
      addr: view.getUint16(4, true), value: view.getUint16(6, true), mask: view.getUint16(8, true),
    };
    app.evaluate('onRegRsp(response)');
  };
  app.evaluate("state.transport = 'bluetooth'; state.chars.regReq = { writeValueWithResponse: gattWrite };");
  await app.evaluate(`Promise.all([
    sendRegReq({op: 2, target: 1, width: 2, addr: 0x0e, value: 0x020d, mask: 0xffff}),
    sendRegReq({op: 3, target: 1, width: 2, addr: 0x10, value: 1, mask: 1}),
    sendRegReq({op: 1, target: 1, width: 2, addr: 0x12, value: 0, mask: 0xffff})
  ])`);
  assert.equal(starts.length, 3);
  for (let index = 1; index < starts.length; index += 1) {
    assert.ok(starts[index] - acknowledgements[index - 1] >= 99,
      `request ${index} started ${starts[index] - acknowledgements[index - 1]} ms after the preceding write acknowledgement`);
  }
  assert.equal(app.evaluate('state.pendingReg.size'), 0);
});

test('a failed Bluetooth write releases its queue after the timing margin without replay', async () => {
  const app = loadApp();
  const starts = [];
  let failedAt = 0;
  app.context.gattWrite = async (buffer) => {
    const view = new DataView(buffer);
    starts.push(performance.now());
    if (starts.length === 1) {
      failedAt = performance.now();
      throw new Error('GATT transport write failed');
    }
    app.context.responseSequence = view.getUint8(0);
    app.evaluate('onRegRsp({seq: responseSequence, op: 1, target: 1, status: 0, addr: 0x0e, value: 0x020d, mask: 0xffff})');
  };
  app.evaluate("state.transport = 'bluetooth'; state.chars.regReq = { writeValueWithResponse: gattWrite };");
  const results = await app.evaluate(`Promise.allSettled([
    sendRegReq({op: 2, target: 1, width: 2, addr: 0x0e, value: 0x020d, mask: 0xffff}),
    sendRegReq({op: 1, target: 1, width: 2, addr: 0x0e, value: 0, mask: 0xffff})
  ])`);
  assert.equal(results[0].status, 'rejected');
  assert.equal(results[1].status, 'fulfilled');
  assert.equal(starts.length, 2);
  assert.ok(starts[1] - failedAt >= 99);
  assert.equal(app.evaluate('state.pendingReg.size'), 0);
});

test('USB register operations skip controller-only automatic power commands', async () => {
  const app = loadApp();
  app.evaluate("state.transport = 'usb';");
  for (const id of ['ch0PowerOn', 'frequencyPowerOn', 'powerControlPowerOn', 'ascTestPowerOn']) {
    app.element(id).checked = true;
  }
  await app.evaluate('maybePowerOnForChannel(0)');
  await app.evaluate('maybePowerOnForFrequencyControl()');
  await app.evaluate('maybePowerOnForPowerControl()');
  await app.evaluate('maybePowerOnForAscTest()');
  await app.evaluate('readStatus()');
  await assert.rejects(app.evaluate('ctrl(CTRL.POWER_ON)'), /Bluetooth/i);
});

test('USB reference snapshot reads all 29 registers and never writes', async () => {
  const app = loadApp();
  const requests = [];
  const events = [];
  app.context.registerStub = async (request) => {
    requests.push(JSON.parse(JSON.stringify(request)));
    const value = app.evaluate(`SIVY_REGISTER_EXPECTED.get(${request.addr})`);
    return { ...request, status: 0, value };
  };
  app.context.eventSink = (event) => events.push(JSON.parse(JSON.stringify(event)));
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub }; onSivyTestResult = eventSink;");
  await app.evaluate('runUsbSivyTest(SIVY_TEST.SNAPSHOT, 7)');
  assert.equal(requests.length, 29);
  assert.ok(requests.every((request) => request.op === 1 && request.addr !== 0x08));
  assert.equal(events.length, 30);
  assert.equal(events.at(-1).type, 3);
  assert.equal(events.at(-1).status, 0);
  assert.equal(events.at(-1).matchCount, 29);
  assert.equal(events.at(-1).ioErrorCount, 0);
});

test('USB selected initialization writes only PW_CTRL and verifies its readback', async () => {
  const app = loadApp();
  const requests = [];
  const events = [];
  app.context.registerStub = async (request) => {
    requests.push(JSON.parse(JSON.stringify(request)));
    return { ...request, status: 0, value: 0x36db };
  };
  app.context.eventSink = (event) => events.push(JSON.parse(JSON.stringify(event)));
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub }; onSivyTestResult = eventSink;");
  await app.evaluate('runUsbSivyTest(SIVY_TEST.SELECTED_INIT_WRITE, 8)');
  assert.deepEqual(requests.filter(({ op }) => op !== 1).map(({ op, addr, value }) => ({ op, addr, value })), [
    { op: 2, addr: 0x38, value: 0x36db },
  ]);
  assert.ok(requests.filter(({ op }) => op === 1).length >= 1);
  assert.ok(requests.every(({ addr }) => addr === 0x38));
  assert.equal(events.at(-1).matchCount, 1);
  assert.equal(events.at(-1).status, 0);
});

test('failed test restoration remains visible and preserves the original readback error', async () => {
  const app = loadApp();
  const rows = [];
  let calls = 0;
  app.element('ascTestWriteEnable').checked = true;
  app.element('ascTestWriteAddr').value = '0x0e';
  app.element('ascTestWriteMask').value = '0xff00';
  app.element('ascTestWriteValue').value = '0x0200';
  app.context.rowSink = (row) => rows.push(row);
  app.context.registerStub = async (request) => {
    calls += 1;
    if (calls === 1) return { ...request, status: 0, value: 0x000d };
    if (calls === 2) return { ...request, status: 0, value: 0x020d };
    if (calls === 3) throw new Error('readback failed after successful write');
    throw new Error('USB connection lost before restoring');
  };
  app.evaluate("state.transport = 'usb'; appendAscTestResult = rowSink; sendRegReq = registerStub;");
  await assert.rejects(app.evaluate('runAscRegisterWriteVerify()'), /readback failed/);
  assert.ok(rows.some((row) => row.step === '恢复' && row.pass === false));
});

test('channel batch stops after a thrown register error and records the failed register', async () => {
  const app = loadApp();
  const requests = [];
  const summaries = [];
  const rows = [];
  app.element('ch0WriteConfirm').checked = true;
  app.context.plan = [0x0e, 0x10, 0x12, 0x14].map((addr) => ({
    name: `CH0-${addr.toString(16)}`, addr, value: 0x020d, mask: 0xffff, detail: 'test configuration',
  }));
  app.context.registerStub = async (request) => {
    requests.push({ ...request });
    if (request.addr === 0x10) throw new Error('write acknowledgement lost');
    return { ...request, status: 0 };
  };
  app.context.summarySink = (channel, text, level) => summaries.push({ channel, text, level });
  app.context.rowSink = (channel, row) => rows.push(row);
  app.evaluate(`
    state.transport = 'usb';
    getChannelRegisterPlan = () => plan;
    sendRegReq = registerStub;
    setChannelSummary = summarySink;
    appendChannelResult = rowSink;
  `);
  await assert.rejects(app.evaluate('writeChannelRegisters(0)'), /acknowledgement lost/);
  assert.deepEqual(requests.map(({ addr }) => addr), [0x0e, 0x10]);
  assert.equal(summaries.at(-1).level, 'fail');
  assert.ok(rows.some((row) => row.pass === false && /0x10/i.test(row.addr)));
});

test('frequency batch stops after a thrown register error and records the failed register', async () => {
  const app = loadApp();
  const requests = [];
  const summaries = [];
  const rows = [];
  const order = Array.from(app.evaluate('FREQUENCY_WRITE_ORDER'));
  app.element('frequencyWriteConfirm').checked = true;
  app.context.plan = order.map((addr) => ({
    name: `CLOCK-${addr.toString(16)}`, addr, value: addr === 0x06 ? 1 : 0, mask: 0xffff, detail: 'test clock configuration',
  }));
  app.context.registerStub = async (request) => {
    requests.push({ ...request });
    if (request.op === 1) return { ...request, status: 0, value: request.addr === 0x06 ? 1 : 0 };
    if (request.addr === order[1]) throw new Error('clock register transfer failed');
    return { ...request, status: 0, verified: true };
  };
  app.context.summarySink = (text, level) => summaries.push({ text, level });
  app.context.rowSink = (row) => rows.push(row);
  app.evaluate(`
    state.transport = 'usb';
    getFrequencyRegisterPlan = () => plan;
    sendRegReq = registerStub;
    setFrequencySummary = summarySink;
    appendFrequencyResult = rowSink;
  `);
  await assert.rejects(app.evaluate('writeFrequencyControl()'), /clock register transfer failed/);
  assert.deepEqual(requests.filter(({ op }) => op !== 1).map(({ addr }) => addr), order.slice(0, 2));
  assert.equal(summaries.at(-1).level, 'fail');
  assert.ok(rows.some((row) => row.pass === false && Number(row.addr) === order[1]));
});

test('frequency batch refuses a clock plan with no enabled source before writing', async () => {
  const app = loadApp();
  const requests = [];
  const order = Array.from(app.evaluate('FREQUENCY_WRITE_ORDER'));
  app.element('frequencyWriteConfirm').checked = true;
  app.context.plan = order.map((addr) => ({ name: `CLOCK-${addr}`, addr, value: 0, mask: 0xffff, detail: '' }));
  app.context.registerStub = async (request) => {
    requests.push({ ...request });
    return { ...request, status: 0 };
  };
  app.evaluate("state.transport = 'usb'; getFrequencyRegisterPlan = () => plan; sendRegReq = registerStub;");
  await assert.rejects(app.evaluate('writeFrequencyControl()'), /HSI|clock|时钟/i);
  assert.equal(requests.length, 0);
});

function frequencyHandoverFixture(initialClock, targetClock) {
  const app = loadApp();
  const requests = [];
  const transitions = [];
  const registers = new Map([[0, 0x000c], [2, 0], [4, 0], [6, 1], [0x0a, 0], [0x3a, 0], ...initialClock]);
  app.element('frequencyWriteConfirm').checked = true;
  app.context.plan = JSON.parse(app.evaluate('JSON.stringify(FREQUENCY_REGISTERS)')).map((entry) => ({
    ...entry, value: targetClock.get(entry.addr) ?? registers.get(entry.addr), detail: 'clock handover test',
  }));
  app.context.registerStub = async (request) => {
    requests.push({ ...request });
    if (request.op !== 1) {
      registers.set(request.addr, (registers.get(request.addr) & ~request.mask) | (request.value & request.mask));
      transitions.push(new Map(registers));
    }
    return { ...request, status: 0, value: registers.get(request.addr), verified: request.op !== 1 };
  };
  app.evaluate(`
    state.transport = 'usb';
    getFrequencyRegisterPlan = () => plan;
    sendRegReq = registerStub;
    readFrequencyControl = async () => {};
  `);
  return { app, requests, transitions, registers };
}

test('frequency handover enables HSI and switches to it before disabling the active PLL', async () => {
  const { app, requests, transitions, registers } = frequencyHandoverFixture(
    new Map([[2, 0x4001], [4, 1], [6, 0x1000]]),
    new Map([[2, 0], [4, 0], [6, 0x1001]]));
  await app.evaluate('writeFrequencyControl()');
  const writes = requests.filter(({ op }) => op !== 1);
  assert.deepEqual(writes.slice(0, 2).map(({ addr, value, mask }) => [addr, value, mask]), [[6, 1, 1], [2, 0, 1]]);
  assert.equal(registers.get(2) & 1, 0);
  assert.equal(registers.get(4) & 1, 0);
  assert.equal(registers.get(6) & 1, 1);
  for (const snapshot of transitions) {
    app.context.clockSnapshot = snapshot;
    assert.equal(app.evaluate('inspectAscClockRegisters(clockSnapshot).warnings.length'), 0);
  }
});

test('frequency handover disables HSI only after the external PLL becomes the selected source', async () => {
  const { app, requests, transitions, registers } = frequencyHandoverFixture(
    new Map([[2, 0], [4, 0], [6, 0x1001]]),
    new Map([[2, 0x4001], [4, 1], [6, 0x1000]]));
  await app.evaluate('writeFrequencyControl()');
  const writes = requests.filter(({ op }) => op !== 1);
  const hsiProgramming = writes.find(({ addr }) => addr === 6);
  assert.equal(hsiProgramming.value & 1, 1);
  const inputSelection = writes.findIndex(({ addr, mask }) => addr === 2 && mask === 0x4000);
  const pllProgramming = writes.findIndex(({ addr }) => addr === 4);
  const mainHandover = writes.findIndex(({ addr, mask }) => addr === 2 && mask !== 0x4000);
  assert.ok(inputSelection >= 0 && inputSelection < pllProgramming && pllProgramming < mainHandover);
  assert.deepEqual(writes.at(-1), { target: 1, op: 3, width: 2, addr: 6, value: 0, mask: 1 });
  assert.equal(writes.at(-2).addr, 2);
  assert.equal(registers.get(2), 0x4001);
  assert.equal(registers.get(6) & 1, 0);
  for (const snapshot of transitions) {
    app.context.clockSnapshot = snapshot;
    assert.equal(app.evaluate('inspectAscClockRegisters(clockSnapshot).warnings.length'), 0);
  }
});

test('frequency handover performs no write when its preflight register read fails', async () => {
  const { app, requests } = frequencyHandoverFixture(new Map(), new Map());
  app.context.registerStub = async (request) => {
    requests.push({ ...request });
    throw new Error('preflight connection lost');
  };
  app.evaluate('sendRegReq = registerStub;');
  await assert.rejects(app.evaluate('writeFrequencyControl()'), /preflight connection lost/);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].op, 1);
  assert.match(app.element('frequencySummary').textContent, /before writing/);
});

function registerWriteVerificationFixture({ disconnectAfterWrite = false } = {}) {
  const app = loadApp();
  const rows = [];
  const requests = [];
  let registerValue = 0x000d;
  let readbackFailurePending = false;
  app.element('ascTestWriteEnable').checked = true;
  app.element('ascTestWriteAddr').value = '0x0e';
  app.element('ascTestWriteMask').value = '0xff00';
  app.element('ascTestWriteValue').value = '0x0200';
  app.context.rowSink = (row) => rows.push(row);
  app.context.registerStub = async (request) => {
    requests.push({ ...request });
    if (request.op !== 1) {
      registerValue = (registerValue & ~request.mask) | (request.value & request.mask);
      if ((registerValue & 0xff00) === 0x0200) readbackFailurePending = true;
      return { ...request, status: 0, value: registerValue };
    }
    if (readbackFailurePending) {
      readbackFailurePending = false;
      if (disconnectAfterWrite) app.evaluate('state.usb.connected = false; setConnected = () => {}; setUsbStatus = () => {};');
      throw new Error('acknowledged write readback failed');
    }
    return { ...request, status: 0, value: registerValue };
  };
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub }; appendAscTestResult = rowSink;");
  return { app, rows, requests, value: () => registerValue };
}

test('register write test restores the original value after an acknowledged write readback fails', async () => {
  const { app, rows, requests, value } = registerWriteVerificationFixture();
  await assert.rejects(app.evaluate('runAscRegisterWriteVerify()'), /acknowledged write readback failed/);
  assert.deepEqual(requests.filter(({ op }) => op !== 1).map(({ value }) => value), [0x0200, 0x000d]);
  assert.equal(value(), 0x000d);
  assert.ok(rows.some((row) => row.step === '恢复' && row.pass));
});

test('register write test records unconfirmed restoration without another write after USB is lost', async () => {
  const { app, rows, requests } = registerWriteVerificationFixture({ disconnectAfterWrite: true });
  await assert.rejects(app.evaluate('runAscRegisterWriteVerify()'), /acknowledged write readback failed/);
  assert.equal(requests.filter(({ op }) => op !== 1).length, 1);
  assert.ok(rows.some((row) => row.step === '恢复' && row.pass === false && /恢复|restore/i.test(`${row.status} ${row.note}`)));
});

test('register test reports an uncertain write and unconfirmed restoration after a data NACK', async () => {
  const app = loadApp();
  const rows = [];
  let writes = 0;
  app.element('ascTestWriteEnable').checked = true;
  app.element('ascTestWriteAddr').value = '0x0e';
  app.element('ascTestWriteMask').value = '0xff00';
  app.element('ascTestWriteValue').value = '0x0200';
  app.context.rowSink = row => rows.push(row);
  app.context.registerStub = async request => {
    if (request.op === 1) return { ...request, value: 0x000d, status: 0 };
    writes += 1;
    app.evaluate('state.usb.connected = false;');
    const error = new Error('data-low NACK after an uncertain register write');
    error.details = { operation: 'write', register: 0x0e, phase: 'data-low' };
    throw error;
  };
  app.evaluate("state.transport = 'usb'; state.usb = { connected: true, register: registerStub }; sendRegReq = registerStub; appendAscTestResult = rowSink;");
  await assert.rejects(app.evaluate('runAscRegisterWriteVerify()'), /data-low NACK/);
  assert.equal(writes, 1);
  assert.ok(rows.some(row => row.step === '恢复' && !row.pass && /恢复未确认/.test(row.status)));
});

function bluetoothFixture({ failCharacteristic = null } = {}) {
  const app = loadApp();
  const ids = JSON.parse(app.evaluate('JSON.stringify(UUIDS)'));
  const chars = new Map();
  const requested = [];
  const deviceEvents = new Map();
  const subscriptions = [];
  const writes = [];
  const config = app.evaluate('new DataView(packConfig(state.config))');
  const status = app.evaluate('new DataView(new ArrayBuffer(84))');
  status.setUint8(0, 1);
  status.setUint8(1, 0x0b);
  status.setUint32(24, 27, true);
  status.setUint32(44, 2, true);
  for (const [key, uuid] of Object.entries(ids)) {
    if (key.endsWith('Service')) continue;
    const events = new Map();
    chars.set(uuid, {
      properties: { writeWithoutResponse: false },
      events,
      async startNotifications() { subscriptions.push(key); },
      addEventListener(name, callback) { events.set(name, callback); },
      removeEventListener(name) { events.delete(name); },
      async readValue() { return key === 'config' ? config : status; },
      async writeValueWithResponse(buffer) { writes.push({ key, bytes: Array.from(new Uint8Array(buffer)) }); },
    });
  }
  const server = {
    async getPrimaryService(uuid) {
      requested.push(uuid);
      return {
        async getCharacteristic(charUuid) {
          if (charUuid === ids[failCharacteristic]) throw new Error('Missing characteristic');
          if (!chars.has(charUuid)) throw new Error('Unknown characteristic');
          return chars.get(charUuid);
        },
      };
    },
  };
  const device = {
    name: 'Sivy_ASC_Test', id: 'test-device', disconnects: 0,
    addEventListener(name, callback) { deviceEvents.set(name, callback); },
    gatt: {
      connected: false,
      async connect() { this.connected = true; return server; },
      disconnect() {
        device.disconnects += 1;
        this.connected = false;
        deviceEvents.get('gattserverdisconnected')?.();
      },
    },
  };
  const pickers = [];
  app.context.navigator.bluetooth = { async requestDevice(options) { pickers.push(options); return device; } };
  app.context.onSampleDraw = () => {};
  app.evaluate("state.transport = 'bluetooth'; state.bluetoothReady = true; drawSamples = onSampleDraw;");
  return { app, ids, chars, requested, subscriptions, writes, config, status, device, pickers };
}

test('Bluetooth connection retains status, configuration, sampling and OTA subscriptions', async () => {
  const fixture = bluetoothFixture();
  const { app, ids, chars, device } = fixture;
  await app.evaluate('connect()');
  assert.equal(app.evaluate('state.connected'), true);
  assert.equal(device.gatt.connected, true);
  assert.equal(fixture.pickers.length, 1);
  assert.deepEqual(fixture.requested, [ids.ascService, ids.smpService]);
  assert.deepEqual(fixture.subscriptions, ['status', 'adcData', 'regRsp', 'sivyTestResult', 'smpChar']);
  assert.equal(app.element('dacA').value, 1750);
  assert.equal(String(app.element('adcOkValue').textContent), '27');
  const sample = app.evaluate('new DataView(new ArrayBuffer(20))');
  sample.setUint8(0, 1);
  sample.setUint8(1, 4);
  sample.setUint8(2, 1);
  sample.setUint8(4, 1);
  sample.setInt16(6, 123, true);
  sample.setUint32(8, 456, true);
  sample.setInt32(12, 789, true);
  chars.get(ids.adcData).events.get('characteristicvaluechanged')({ target: { value: sample } });
  assert.equal(app.evaluate('state.samples.length'), 1);
  assert.equal(app.evaluate('state.samples[0].mv'), 789);
  assert.match(app.element('latestSample').textContent, /789 mV/);
  fixture.status.setUint32(24, 28, true);
  chars.get(ids.status).events.get('characteristicvaluechanged')({ target: { value: fixture.status } });
  assert.equal(String(app.element('adcOkValue').textContent), '28');
  await app.evaluate('disconnect()');
  assert.equal(app.evaluate('state.connected'), false);
});

test('Bluetooth DAC, profile and board controls retain their firmware packet formats', async () => {
  const { app, writes } = bluetoothFixture();
  await app.evaluate('connect()');
  app.element('dacA').value = '1640';
  app.element('dacB').value = '1660';
  app.element('profileEnableToggle').checked = true;
  app.element('profileEn0').checked = true;
  app.element('profileReg0').value = '0x0e';
  app.element('profileVal0').value = '0x020d';
  await app.evaluate('writeConfig()');
  const config = writes.find(write => write.key === 'config');
  assert.equal(config.bytes.length, 44);
  assert.deepEqual(config.bytes.slice(4, 8), [0x68, 0x06, 0x7c, 0x06]);
  assert.equal(config.bytes[16], 1);
  assert.equal(config.bytes[19] & 1, 1);
  assert.equal(config.bytes[20], 0x0e);
  assert.deepEqual(config.bytes.slice(28, 30), [0x0d, 0x02]);
  await app.evaluate('ctrl(CTRL.POWER_ON, 0x1234, 0x55667788)');
  const control = writes.find(write => write.key === 'ctrl');
  assert.deepEqual(control.bytes, [0, 2, 0x34, 0x12, 0x88, 0x77, 0x66, 0x55]);
  await app.evaluate('startSivyTest(SIVY_TEST.SNAPSHOT)');
  assert.deepEqual(writes.find(write => write.key === 'sivyTestCtrl').bytes, [0, 1]);
  await app.evaluate('disconnect()');
});

test('a partially initialized Bluetooth connection closes when a characteristic is missing', async () => {
  const { app, device } = bluetoothFixture({ failCharacteristic: 'adcData' });
  await assert.rejects(app.evaluate('connect()'), /Missing characteristic/);
  assert.equal(device.gatt.connected, false);
  assert.ok(device.disconnects >= 1);
  assert.equal(app.evaluate('state.connected'), false);
  assert.equal(app.evaluate('Object.keys(state.chars).length'), 0);
});

test('SMP image requests decode fragmented responses and clear pending commands', async () => {
  const app = loadApp();
  const listeners = new Map();
  const packets = [];
  app.context.smpCharacteristic = {
    properties: { writeWithoutResponse: false },
    async startNotifications() {},
    addEventListener(name, callback) { listeners.set(name, callback); },
    removeEventListener(name) { listeners.delete(name); },
    async writeValueWithResponse(packet) {
      packets.push(Array.from(packet));
      app.context.responseSeq = packet[6];
      const encoded = app.evaluate('cborEncode({images: [{slot: 0, active: true, version: "1.2.3"}]})');
      const response = Uint8Array.from([1, 0, encoded.length >> 8, encoded.length & 255, 0, 1, packet[6], 0, ...encoded]);
      for (const fragment of [response.slice(0, 5), response.slice(5, 11), response.slice(11)]) {
        app.context.fragment = fragment;
        app.evaluate('smp.onNotify(new Uint8Array(fragment))');
      }
    },
  };
  app.evaluate('globalThis.smp = new SmpClient(smpCharacteristic);');
  await app.evaluate('smp.init()');
  const response = await app.evaluate('smp.command(SMP.GROUP_IMAGE, SMP.IMG_STATE, SMP.OP_READ, {})');
  assert.equal(response.images[0].version, '1.2.3');
  assert.deepEqual(packets[0].slice(0, 8), [0, 0, 0, 1, 0, 1, 0, 0]);
  assert.equal(app.evaluate('smp.pending.size'), 0);
});

test('a failed SMP write does not leave a pending timeout behind', async () => {
  const app = loadApp();
  app.context.smpCharacteristic = {
    properties: { writeWithoutResponse: false },
    async writeValueWithResponse() { throw new Error('SMP write failed'); },
  };
  app.evaluate('globalThis.smp = new SmpClient(smpCharacteristic);');
  await assert.rejects(app.evaluate('smp.command(1, 0, 0, {}, 20)'), /SMP write failed/);
  assert.equal(app.evaluate('smp.pending.size'), 0);
});

test('disconnect promptly cancels pending OTA responses', async () => {
  const app = loadApp();
  app.context.smpCharacteristic = {
    properties: { writeWithoutResponse: false },
    async writeValueWithResponse() {},
    removeEventListener() {},
  };
  app.evaluate('state.smp = new SmpClient(smpCharacteristic);');
  const smp = app.evaluate('state.smp');
  const pending = app.evaluate('state.smp.command(1, 0, 0, {}, 1000)');
  const rejected = assert.rejects(pending, /disconnected|断开/i);
  app.evaluate('onDisconnected()');
  await rejected;
  assert.equal(smp.pending.size, 0);
  assert.equal(app.evaluate('state.smp'), null);
});

test('OTA retains chunked upload, image-state verification and explicit test-boot marking', async () => {
  const app = loadApp();
  const calls = [];
  const activeHash = Uint8Array.from({ length: 32 }, () => 0);
  const uploadedHash = Uint8Array.from({ length: 32 }, () => 1);
  app.context.smpCommand = async (group, id, op, body) => {
    calls.push({ group, id, op, body });
    if (id === 1 && op === 2) return { off: body.off + body.data.length };
    if (id === 0 && op === 0) return {
      images: [
        { slot: 0, active: true, hash: activeHash },
        { slot: 1, active: false, bootable: true, hash: uploadedHash },
      ],
    };
    return {};
  };
  app.evaluate(`
    state.smp = { command: smpCommand };
    state.otaBytes = Uint8Array.from({length: 300}, (_, index) => index & 0xff);
    state.otaName = 'test.bin';
    state.otaInfo = {version: '1.2.3'};
    nextFrame = async () => {};
    delay = async () => {};
  `);
  await app.evaluate('uploadOta()');
  const uploads = calls.filter(call => call.id === 1);
  assert.deepEqual(uploads.map(call => [call.body.off, call.body.data.length]), [[0, 128], [128, 128], [256, 44]]);
  assert.equal(uploads[0].body.len, 300);
  assert.equal(uploads[0].body.sha.length, 32);
  assert.equal(uploads[1].body.sha, undefined);
  const markTestBoot = calls.at(-1);
  assert.deepEqual([markTestBoot.group, markTestBoot.id, markTestBoot.op], [1, 0, 2]);
  assert.equal(markTestBoot.body.confirm, false);
  assert.deepEqual(Array.from(markTestBoot.body.hash), Array.from(uploadedHash));
  assert.equal(calls.some(call => call.group === 0), false);
  assert.equal(app.element('otaUploadBtn').disabled, false);
});

test('OTA refuses an upload acknowledgement beyond the chunk that was sent', async () => {
  const app = loadApp();
  const calls = [];
  app.context.smpCommand = async (group, id, op, body) => {
    calls.push({ group, id, op, body });
    return { off: 300 };
  };
  app.evaluate(`
    state.smp = { command: smpCommand };
    state.otaBytes = new Uint8Array(300);
    state.otaName = 'test.bin';
    nextFrame = async () => {};
    delay = async () => {};
  `);
  await assert.rejects(app.evaluate('uploadOta()'), /偏移量无效|offset/i);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.data.length, 128);
  assert.equal(app.element('otaUploadBtn').disabled, false);
});
