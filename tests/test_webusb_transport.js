'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'usb_transport.js'), 'utf8');
const READ_0 = [0xaa, 0x74, 0x82, 0xf0, 0, 0x74, 0x81, 0xf1, 0xc1, 0xc0, 0x75, 0];
const STOP = [0xaa, 0x75, 0];
const writeHeader = (register = 0x0e) => [0xaa, 0x74, 0x82, 0xf0, register, 0];
const writeData = (value = 0x020d) => [0xaa, 0x82, value >> 8, value & 0xff, 0x75, 0];
const isWriteHeader = frame => frame[1] === 0x74 && frame.length === 6;
const isWriteData = frame => frame[1] === 0x82 && frame.length === 6;

class FakeDevice {
  constructor() {
    this.vendorId = 0x1a86;
    this.productId = 0x55de;
    this.productName = 'CH347F test';
    this.opened = false;
    this.frames = [];
    this.events = [];
    this.replies = [];
    this.claims = [];
    this.releases = [];
    this.closes = 0;
    this.haltsCleared = [];
    this.readCalls = 0;
    this.values = new Map([[0, 0x000c], [0x0e, 0x000d]]);
    const alternate = { alternateSetting: 0, interfaceClass: 0xff, endpoints: [
      { endpointNumber: 6, direction: 'in', type: 'bulk', packetSize: 512 },
      { endpointNumber: 6, direction: 'out', type: 'bulk', packetSize: 512 },
    ] };
    this.configuration = { interfaces: [
      { interfaceNumber: 0, alternates: [{ interfaceClass: 2, endpoints: [] }] },
      { interfaceNumber: 4, alternate, alternates: [alternate] },
    ] };
  }

  async open() { this.opened = true; }
  async selectConfiguration() {}
  async claimInterface(number) {
    if (this.claimError) throw this.claimError;
    this.claims.push(number);
  }
  async selectAlternateInterface() {}
  async releaseInterface(number) { this.releases.push(number); }
  async close() { this.closes += 1; this.opened = false; }
  async clearHalt(direction, endpoint) { this.haltsCleared.push({ direction, endpoint }); }

  async transferOut(endpoint, data) {
    assert.equal(endpoint, 6);
    const frame = Array.from(data);
    this.frames.push(frame);
    this.events.push({ kind: 'out', at: performance.now(), frame });
    if (frame[0] === 0xe2) this.replies.push([0xe2, 1, 0, 0]);
    if (frame[0] === 0xaa && (frame[1] === 0x74 || isWriteData(frame))) {
      if (isWriteHeader(frame)) this.pendingRegister = frame[4];
      if (this.nextReplyParts) {
        this.replies.push(...this.nextReplyParts);
        this.nextReplyParts = null;
      } else if (this.nextReply) {
        this.replies.push(this.nextReply);
        this.nextReply = null;
      } else if (isWriteData(frame)) {
        assert.notEqual(this.pendingRegister, undefined, 'data must continue an open write transaction');
        const reply = this.nextDataReply || [1, 1];
        this.nextDataReply = null;
        if (reply.length === 2 && reply.every(ack => ack === 1)) this.values.set(this.pendingRegister, (frame[2] << 8) | frame[3]);
        this.pendingRegister = undefined;
        this.replies.push(reply);
      } else if (isWriteHeader(frame)) {
        this.replies.push([1, 1]);
      } else if (frame[2] === 0x82) {
        const value = this.values.get(frame[4]) || 0;
        this.replies.push([1, 1, 1, value >> 8, value & 0xff]);
      }
    }
    if (frame.length === 3 && frame[1] === 0x75) this.pendingRegister = undefined;
    return { status: 'ok', bytesWritten: data.length };
  }

  async transferIn(endpoint, length) {
    assert.equal(endpoint, 6);
    assert.equal(length, 512);
    this.readCalls += 1;
    if (this.blockRead) return new Promise(() => {});
    const bytes = this.replies.shift();
    if (!bytes) throw new Error('No fake response');
    this.events.push({ kind: 'in', at: performance.now(), bytes });
    // Exercise the DataView offset rather than assuming its buffer starts at 0.
    const buffer = Uint8Array.from([0xee, ...bytes, 0xee]).buffer;
    return { status: 'ok', data: new DataView(buffer, 1, bytes.length) };
  }
}

function fixture(options = {}) {
  const device = new FakeDevice();
  const selected = [];
  const listeners = new Map();
  const usb = {
    requestDevice(request) { selected.push(request); return Promise.resolve(device); },
    addEventListener(name, callback) { listeners.set(name, callback); },
    removeEventListener(name) { listeners.delete(name); },
  };
  const context = vm.createContext({ navigator: { usb }, isSecureContext: true, setTimeout, clearTimeout, Uint8Array, DataView, performance, ...options });
  vm.runInContext(source, context);
  const Transport = vm.runInContext('UsbI2cTransport', context);
  const notifications = [];
  const transport = new Transport({ onDisconnect: error => notifications.push(error), timeoutMs: 30 });
  return { device, transport, selected, listeners, notifications };
}

const request = (op = 1, value = 0, mask = 0xffff) => ({ op, target: 1, width: 2, addr: 0x0e, value, mask });

test('picker runs synchronously and CH347F initializes and probes the defined register', async () => {
  const { transport, device, selected } = fixture();
  const connecting = transport.connect({ address: 0x78, speedKhz: 100 });
  assert.equal(selected.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(selected[0])), { filters: [{ vendorId: 0x1a86, productId: 0x55de }] });
  const result = await connecting;
  assert.equal(result.probeValue, 0x000c);
  assert.equal(result.writeDelayMs, 100);
  assert.equal(result.sclStretch, false);
  assert.equal(transport.connected, true);
  assert.deepEqual(device.claims, [4]);
  assert.deepEqual(device.frames, [
    [0xe2, 8, 0, 0, 0, 0x81, 0x81, 0, 0, 0, 0],
    [0xaa, 0x61, 0], [0xaa, 0x16, 0], STOP, READ_0,
  ]);
  await transport.disconnect();
});

test('initialization settles after pin mux, timing settings and STOP before probing', async () => {
  const { transport, device } = fixture();
  await transport.connect({ speedKhz: 20, sclStretch: true });
  const outputs = device.events.filter(event => event.kind === 'out');
  const muxAck = device.events.find(event => event.kind === 'in');
  assert.deepEqual(outputs[1].frame, [0xaa, 0x60, 0]);
  assert.deepEqual(outputs[2].frame, [0xaa, 0x15, 0]);
  assert.ok(outputs[1].at - muxAck.at >= 20, 'pin mux acknowledgement must settle for at least 20 ms');
  assert.ok(outputs[3].at - outputs[2].at >= 20, 'clock settings must settle for at least 20 ms');
  assert.ok(outputs[4].at - outputs[3].at >= 100, 'initial STOP must settle for at least 100 ms');
  await transport.disconnect();
});

test('invalid SCL stretch options do not open a device or display the picker', async () => {
  const { transport, device, selected } = fixture();
  await assert.rejects(transport.connect({ sclStretch: 'on' }), error => error.code === 'INVALID_ARGUMENT');
  assert.equal(selected.length, 0);
  assert.equal(device.opened, false);
});

test('staged writes wait after register ACK and keep START/STOP around both big-endian data bytes', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  const start = device.events.length;
  await transport.register(request(2, 0xabcd));
  const events = device.events.slice(start);
  assert.deepEqual(events.filter(event => event.kind === 'out').map(event => event.frame), [writeHeader(), writeData(0xabcd)]);
  assert.deepEqual(events[1].bytes, [1, 1]);
  assert.ok(events[2].at - events[1].at >= 2, 'data phase must wait at least 2 ms after register ACK');
  assert.equal(events[0].frame.includes(0x75), false, 'register phase must not release the I2C transaction');
  assert.equal(events[2].frame.includes(0x74), false, 'data phase must continue without a repeated START');
  assert.equal(device.values.get(0x0e), 0xabcd);
  await transport.disconnect();
});

test('disconnect between register and data phases sends STOP without writing data or reaching a replacement connection', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  const start = device.frames.length;
  const originalSettle = transport.settle.bind(transport);
  let notifyStageStarted;
  const stageStarted = new Promise(resolve => { notifyStageStarted = resolve; });
  transport.settle = (milliseconds, revision) => {
    if (milliseconds !== 2) return originalSettle(milliseconds, revision);
    const waiting = originalSettle(1000, revision);
    notifyStageStarted();
    return waiting;
  };
  const pending = transport.register(request(2, 0x020d));
  const rejected = assert.rejects(pending, error => error.code === 'USB_DISCONNECTED');
  await stageStarted;
  await transport.disconnect();
  await rejected;
  assert.deepEqual(device.frames.slice(start), [writeHeader(), STOP]);
  assert.equal(device.values.get(0x0e), 0x000d);
  const replacement = new FakeDevice();
  await transport.connect({ device: replacement });
  assert.equal(replacement.frames.some(isWriteData), false);
  assert.equal(transport.connected, true);
  await transport.disconnect();
});

test('every write ACK settles for 100 ms before readback or the next masked write', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.events.length = 0;
  await Promise.all([
    transport.register(request(2, 0x020d)),
    transport.register(request()),
    transport.register(request(3, 0x0400, 0xff00)),
    transport.register(request(2, 0x060d)),
  ]);
  const writes = device.events.filter(event => event.kind === 'out' && isWriteData(event.frame));
  assert.equal(writes.length, 3);
  for (const write of writes) {
    const index = device.events.indexOf(write);
    const ack = device.events[index + 1];
    assert.equal(ack.kind, 'in');
    const nextBusAccess = device.events.slice(index + 2).find(event => event.kind === 'out' && event.frame[1] === 0x74);
    const end = nextBusAccess?.at ?? performance.now();
    assert.ok(end - ack.at >= 100, 'each data ACK needs at least 100 ms before another register access');
  }
  await transport.disconnect();
});

test('a failed write stops immediately but preserves its 100 ms cooldown', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.events.length = 0;
  device.nextDataReply = [1, 0];
  await assert.rejects(transport.register(request(2, 0x020d)), error => error.code === 'I2C_NACK');
  const ack = device.events.filter(event => event.kind === 'in').at(-1);
  const stop = device.events.find(event => event.kind === 'out' && event.frame.length === STOP.length);
  // STOP must run while the write cooldown remains pending, never wait for it.
  assert.ok(transport.writeReadyAt > stop.at);
  assert.ok(stop.at >= ack.at);
  assert.equal(transport.connected, false);
  const failureDeadline = transport.writeReadyAt;
  await transport.connect({ device });
  const probe = device.events.filter(event => event.kind === 'out' && event.frame[2] === 0x82).at(-1);
  assert.ok(probe.at >= failureDeadline);
  assert.equal(device.frames.filter(isWriteHeader).length, 1);
  await transport.disconnect();
});

test('all write and read NACK phases identify the exact register and transmitted byte', async () => {
  const cases = [
    { op: 2, phases: ['address-write', 'register', 'data-high', 'data-low'] },
    { op: 1, phases: ['address-write', 'register', 'address-read'] },
  ];
  for (const { op, phases } of cases) {
    for (let index = 0; index < phases.length; index += 1) {
      const { transport, device } = fixture();
      await transport.connect();
      if (op === 2 && index >= 2) device.nextDataReply = [...Array(index - 2).fill(1), 0];
      else device.nextReply = [...Array(index).fill(1), 0];
      await assert.rejects(transport.register(request(op, 0x020d)), error => {
        assert.equal(error.code, 'I2C_NACK');
        assert.equal(error.details.register, 0x0e);
        assert.equal(error.details.address, 0x78);
        assert.equal(error.details.operation, op === 2 ? 'write' : 'read');
        assert.equal(error.details.phase, phases[index]);
        assert.equal(error.details.transmittedByte, index + 1);
        assert.match(error.message, /register 0x0E/);
        assert.ok(error.message.includes(phases[index]));
        return true;
      });
      assert.equal(device.opened, false);
      if (op === 2 && index < 2) assert.equal(device.frames.filter(isWriteData).length, 0, 'a refused register phase must never send data');
    }
  }
});

test('USB write errors retain register context and cooldown without retrying', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  const originalOutput = device.transferOut.bind(device);
  let attempts = 0;
  device.transferOut = (endpoint, data) => {
    if (isWriteData(Array.from(data))) {
      attempts += 1;
      throw new DOMException('The USB write pipe closed.', 'NetworkError');
    }
    return originalOutput(endpoint, data);
  };
  await assert.rejects(transport.register(request(2, 0x020d)), error => {
    assert.equal(error.code, 'USB_TRANSFER');
    assert.equal(error.details.operation, 'write');
    assert.equal(error.details.register, 0x0e);
    assert.equal(error.details.address, 0x78);
    assert.match(error.message, /register 0x0E/);
    return true;
  });
  assert.equal(attempts, 1);
  assert.ok(transport.writeReadyAt > performance.now());
  assert.deepEqual(device.frames.at(-1), STOP);
});

test('disconnect after the data ACK cancels the 100 ms delay and queued readback', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  const start = device.frames.length;
  const pendingWrite = transport.register(request(2, 0x020d));
  const pendingRead = transport.register(request());
  const rejectedWrite = assert.rejects(pendingWrite, error => error.code === 'USB_DISCONNECTED');
  const rejectedRead = assert.rejects(pendingRead, error => error.code === 'USB_DISCONNECTED');
  while (!device.frames.some(isWriteData) || !transport.pendingDelays.size) await new Promise(resolve => setTimeout(resolve, 0));
  await transport.disconnect();
  await Promise.all([rejectedWrite, rejectedRead]);
  assert.equal(transport.pendingDelays.size, 0);
  assert.equal(transport.connected, false);
  assert.deepEqual(device.frames.slice(start), [writeHeader(), writeData(), STOP]);
});

test('register reads use repeated start, final NACK and STOP with big-endian data', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.values.set(0x0e, 0x020d);
  const response = await transport.register(request());
  assert.equal(response.value, 0x020d);
  assert.equal(response.status, 0);
  assert.deepEqual(device.frames.at(-1), [0xaa, 0x74, 0x82, 0xf0, 0x0e, 0x74, 0x81, 0xf1, 0xc1, 0xc0, 0x75, 0]);
  await transport.disconnect();
});

test('a register reply split across USB transfers is collected without losing ACKs', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.nextReplyParts = [[1, 1, 1], [2, 0x0d]];
  const response = await transport.register(request());
  assert.equal(response.value, 0x020d);
  await transport.disconnect();
});

test('16 mV control word keeps two big-endian data bytes in one staged register transaction', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  await transport.register(request(2, 0x020d));
  assert.deepEqual(device.frames.slice(-2), [writeHeader(), writeData()]);
  assert.equal(device.values.get(0x0e), 0x020d);
  await transport.disconnect();
});

test('concurrent masked updates remain atomic and preserve other bits', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.values.set(0x0e, 0xa00d);
  const start = device.frames.length;
  await Promise.all([transport.register(request(3, 0x0200, 0xff00)), transport.register(request(3, 0x0010, 0x003c))]);
  assert.equal(device.values.get(0x0e), 0x0211);
  assert.deepEqual(device.frames.slice(start), [
    [0xaa, 0x74, 0x82, 0xf0, 0x0e, 0x74, 0x81, 0xf1, 0xc1, 0xc0, 0x75, 0], writeHeader(), writeData(0x020d),
    [0xaa, 0x74, 0x82, 0xf0, 0x0e, 0x74, 0x81, 0xf1, 0xc1, 0xc0, 0x75, 0], writeHeader(), writeData(0x0211),
  ]);
  await transport.disconnect();
});

test('a truncated NACK reply is recognized immediately and releases the bus', async () => {
  const { transport, device, notifications } = fixture();
  await transport.connect();
  device.nextReply = [0];
  const previousReads = device.readCalls;
  await assert.rejects(transport.register(request(2, 0x020d)), error => error.code === 'I2C_NACK');
  assert.equal(device.readCalls - previousReads, 1);
  assert.deepEqual(device.frames.at(-1), STOP);
  assert.equal(device.frames.filter(isWriteHeader).length, 1);
  assert.equal(device.frames.filter(isWriteData).length, 0);
  assert.equal(transport.connected, false);
  assert.equal(device.opened, false);
  assert.deepEqual(device.releases, [4]);
  assert.equal(notifications.length, 1);
});

test('failed connection probe cannot report the ASC online', async () => {
  const { transport, device } = fixture();
  device.nextReply = [0];
  await assert.rejects(transport.connect(), error => error.code === 'I2C_NACK');
  assert.equal(transport.connected, false);
  assert.equal(device.opened, false);
  assert.deepEqual(device.frames.at(-1), STOP);
});

test('USB timeout closes the device and never repeats a write', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.blockRead = true;
  await assert.rejects(transport.register(request(2, 0x020d)), error => error.code === 'USB_TIMEOUT');
  assert.equal(device.frames.filter(isWriteHeader).length, 1);
  assert.equal(device.frames.filter(isWriteData).length, 0);
  assert.equal(device.opened, false);
  assert.equal(transport.connected, false);
});

test('extra reply bytes are rejected rather than reused as register data', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.nextReply = [1, 1, 1, 0, 0x0d, 0x99];
  await assert.rejects(transport.register(request()), error => error.code === 'USB_PROTOCOL');
  assert.equal(device.opened, false);
});

test('invalid register requests never reach the USB endpoints', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  const count = device.frames.length;
  for (const bad of [request(4), { ...request(), addr: 0x11 }, { ...request(), target: 3 }, { ...request(), width: 1 }, { ...request(), value: 0x10000 }, { ...request(), addr: 8 }]) {
    await assert.rejects(transport.register(bad), error => error.code === 'INVALID_ARGUMENT');
  }
  assert.equal(device.frames.length, count);
  await transport.disconnect();
});

test('interface claim failure provides the exact Windows driver binding', async () => {
  const { transport, device } = fixture();
  device.claimError = new Error('Unable to claim interface');
  await assert.rejects(transport.connect(), error => error.code === 'USB_DRIVER_REQUIRED' && error.message.includes('MI_04'));
  assert.equal(device.opened, false);
  assert.equal(device.frames.length, 0);
});

test('native DOMException codes still produce the driver installation guidance', async () => {
  const { transport, device } = fixture();
  device.claimError = new DOMException('Unable to claim interface.', 'NetworkError');
  await assert.rejects(transport.connect(), error => {
    assert.equal(error.code, 'USB_DRIVER_REQUIRED');
    assert.match(error.message, /driver download button/);
    assert.match(error.message, /MI_04/);
    return true;
  });
  assert.equal(device.opened, false);
  assert.equal(device.frames.length, 0);
});

test('native DOMException transfer errors become structured USB failures', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.transferIn = async () => { throw new DOMException('The device was disconnected.', 'NetworkError'); };
  await assert.rejects(transport.register(request()), error => {
    assert.equal(error.code, 'USB_TRANSFER');
    assert.match(error.message, /device was disconnected/);
    return true;
  });
  assert.equal(device.opened, false);
  assert.equal(transport.connected, false);
});

test('another USB interface cannot be mistaken for the I2C interface', async () => {
  const { transport, device } = fixture();
  device.configuration.interfaces[1].interfaceNumber = 2;
  await assert.rejects(transport.connect(), error => error.code === 'USB_INTERFACE');
  assert.deepEqual(device.claims, []);
  assert.equal(device.opened, false);
});

test('physical USB removal clears the connection and notifies the page', async () => {
  const { transport, device, listeners, notifications } = fixture();
  await transport.connect();
  listeners.get('disconnect')({ device });
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(transport.connected, false);
  assert.equal(device.opened, false);
  assert.equal(notifications[0].code, 'USB_DISCONNECTED');
});

test('queued operations cannot continue after the preceding I2C failure', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.nextReply = [0];
  const results = await Promise.allSettled([transport.register(request()), transport.register(request(2, 0x020d))]);
  assert.deepEqual(results.map(result => result.status), ['rejected', 'rejected']);
  assert.equal(device.frames.filter(isWriteHeader).length, 0);
});

test('page disconnect sends STOP and closes only the claimed interface', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  await transport.disconnect();
  await transport.disconnect();
  assert.deepEqual(device.frames.at(-1), STOP);
  assert.deepEqual(device.releases, [4]);
  assert.equal(device.closes, 1);
});

test('a late failure from an old connection cannot close a newer connection', async () => {
  const { transport, device } = fixture();
  transport.timeoutMs = 200;
  await transport.connect();
  let rejectOldRead;
  device.transferIn = () => new Promise((_, reject) => { rejectOldRead = reject; });
  const pending = transport.register(request());
  while (!rejectOldRead) await new Promise(resolve => setTimeout(resolve, 0));
  await transport.disconnect();
  const replacement = new FakeDevice();
  await transport.connect({ device: replacement });
  rejectOldRead(new Error('The old USB pipe closed'));
  await assert.rejects(pending);
  assert.equal(transport.connected, true);
  assert.equal(replacement.opened, true);
  assert.equal((await transport.register(request())).value, 0x000d);
  await transport.disconnect();
});

test('a queued request retains the validated address and value', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  const write = request(2, 0x020d);
  const pending = transport.register(write);
  write.addr = 0x08;
  write.value = 1;
  await pending;
  assert.deepEqual(device.frames.slice(-2), [writeHeader(), writeData()]);
  await transport.disconnect();
});

test('an old successful write completion cannot read a new connection reply', async () => {
  const { transport, device } = fixture();
  transport.timeoutMs = 300;
  await transport.connect();
  let completeOldOutput;
  const originalOutput = device.transferOut.bind(device);
  device.transferOut = (endpoint, bytes) => {
    if (bytes[1] !== 0x74) return originalOutput(endpoint, bytes);
    return new Promise(resolve => {
      completeOldOutput = () => resolve({ status: 'ok', bytesWritten: bytes.length });
    });
  };
  const pending = transport.register(request(2, 0x020d));
  const rejected = assert.rejects(pending, error => error.code === 'USB_DISCONNECTED');
  while (!completeOldOutput) await new Promise(resolve => setTimeout(resolve, 0));
  await transport.disconnect();
  const replacement = new FakeDevice();
  await transport.connect({ device: replacement });
  const reads = replacement.readCalls;
  const readyAt = transport.writeReadyAt;
  completeOldOutput();
  await rejected;
  assert.equal(replacement.readCalls, reads);
  assert.equal(transport.writeReadyAt, readyAt);
  assert.equal(transport.connected, true);
  await transport.disconnect();
});

test('disconnect while the picker is open prevents a late selection from opening USB', async () => {
  const { transport, device } = fixture();
  let selectDevice;
  transport.usb.requestDevice = () => new Promise(resolve => { selectDevice = resolve; });
  const pending = transport.connect();
  const rejected = assert.rejects(pending, error => error.code === 'USB_DISCONNECTED');
  await assert.rejects(transport.connect(), error => error.code === 'USB_BUSY');
  await transport.disconnect();
  selectDevice(device);
  await rejected;
  assert.equal(device.opened, false);
  assert.deepEqual(device.claims, []);
});

test('a USB open that completes after timeout is closed without claiming the interface', async () => {
  const { transport, device } = fixture();
  let finishOpening;
  device.open = () => new Promise(resolve => {
    finishOpening = () => { device.opened = true; resolve(); };
  });
  await assert.rejects(transport.connect(), error => error.code === 'USB_TIMEOUT');
  finishOpening();
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(device.opened, false);
  assert.deepEqual(device.claims, []);
});

test('a stalled USB input is cleared and the failed write is not repeated', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  device.transferIn = async () => ({ status: 'stall', data: null });
  await assert.rejects(transport.register(request(2, 0x020d)), error => error.code === 'USB_TRANSFER');
  assert.deepEqual(device.haltsCleared, [{ direction: 'in', endpoint: 6 }]);
  assert.equal(device.frames.filter(isWriteHeader).length, 1);
  assert.equal(device.frames.filter(isWriteData).length, 0);
  assert.deepEqual(device.frames.at(-1), STOP);
  assert.equal(device.opened, false);
});
