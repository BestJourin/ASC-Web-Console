'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'usb_transport.js'), 'utf8');
const READ_0 = [0xaa, 0x74, 0x82, 0xf0, 0, 0x74, 0x81, 0xf1, 0xc1, 0xc0, 0x75, 0];
const STOP = [0xaa, 0x75, 0];

class FakeDevice {
  constructor() {
    this.vendorId = 0x1a86;
    this.productId = 0x55de;
    this.productName = 'CH347F test';
    this.opened = false;
    this.frames = [];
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
    if (frame[0] === 0xe2) this.replies.push([0xe2, 1, 0, 0]);
    if (frame[0] === 0xaa && frame[1] === 0x74) {
      if (this.nextReplyParts) {
        this.replies.push(...this.nextReplyParts);
        this.nextReplyParts = null;
      } else if (this.nextReply) {
        this.replies.push(this.nextReply);
        this.nextReply = null;
      } else if (frame[2] === 0x82) {
        const value = this.values.get(frame[4]) || 0;
        this.replies.push([1, 1, 1, value >> 8, value & 0xff]);
      } else if (frame[2] === 0x84) {
        this.values.set(frame[4], (frame[5] << 8) | frame[6]);
        this.replies.push([1, 1, 1, 1]);
      }
    }
    return { status: 'ok', bytesWritten: data.length };
  }

  async transferIn(endpoint, length) {
    assert.equal(endpoint, 6);
    assert.equal(length, 512);
    this.readCalls += 1;
    if (this.blockRead) return new Promise(() => {});
    const bytes = this.replies.shift();
    if (!bytes) throw new Error('No fake response');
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
  const context = vm.createContext({ navigator: { usb }, isSecureContext: true, setTimeout, clearTimeout, Uint8Array, DataView, ...options });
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
  assert.equal(transport.connected, true);
  assert.deepEqual(device.claims, [4]);
  assert.deepEqual(device.frames, [
    [0xe2, 8, 0, 0, 0, 0x81, 0x81, 0, 0, 0, 0],
    [0xaa, 0x61, 0], [0xaa, 0x16, 0], STOP, READ_0,
  ]);
  await transport.disconnect();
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

test('16 mV control word is one complete two-byte register write', async () => {
  const { transport, device } = fixture();
  await transport.connect();
  await transport.register(request(2, 0x020d));
  assert.deepEqual(device.frames.at(-1), [0xaa, 0x74, 0x84, 0xf0, 0x0e, 2, 0x0d, 0x75, 0]);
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
  assert.deepEqual(device.frames.slice(start).map(frame => frame[2]), [0x82, 0x84, 0x82, 0x84]);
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
  assert.equal(device.frames.filter(frame => frame[2] === 0x84).length, 1);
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
  assert.equal(device.frames.filter(frame => frame[2] === 0x84).length, 1);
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
  assert.equal(device.frames.filter(frame => frame[2] === 0x84).length, 0);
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
  assert.deepEqual(device.frames.at(-1), [0xaa, 0x74, 0x84, 0xf0, 0x0e, 2, 0x0d, 0x75, 0]);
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
  completeOldOutput();
  await rejected;
  assert.equal(replacement.readCalls, reads);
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
  assert.equal(device.frames.filter(frame => frame[2] === 0x84).length, 1);
  assert.deepEqual(device.frames.at(-1), STOP);
  assert.equal(device.opened, false);
});
