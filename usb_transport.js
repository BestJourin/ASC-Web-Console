'use strict';

// Protocol definitions follow WCH's public ch34x_mphsi_master_linux driver.
// CH347F NACK handling also uses atiic 1.8.17's measured protocol notes.
// See third_party/ch347-webusb/NOTICE.md for sources and attribution.
const CH347_USB = Object.freeze({
  vendorId: 0x1a86,
  productId: 0x55de,
  interfaceNumber: 4,
  stream: 0xaa,
  start: 0x74,
  stop: 0x75,
  output: 0x80,
  input: 0xc0,
  end: 0x00,
  speeds: Object.freeze({ 20: 0, 100: 1, 400: 2, 750: 3 }),
});

class UsbI2cTransport {
  constructor({ usb = globalThis.navigator?.usb, onDisconnect = () => {}, timeoutMs = 2500 } = {}) {
    this.usb = usb;
    this.onDisconnect = onDisconnect;
    this.timeoutMs = timeoutMs;
    this.device = null;
    this.interfaceNumber = null;
    this.endpointIn = null;
    this.endpointOut = null;
    this.connected = false;
    this.connecting = false;
    this.claimed = false;
    this.queue = Promise.resolve();
    this.revision = 0;
    this.deviceDisconnected = (event) => {
      if (event.device !== this.device) return;
      const error = this.error('USB device disconnected. Reconnect the adapter and select it again.', 'USB_DISCONNECTED');
      void this.fail(error);
    };
  }

  error(message, code) {
    const error = new Error(message);
    error.code = code;
    return error;
  }

  static supported() {
    return globalThis.isSecureContext !== false && !!globalThis.navigator?.usb;
  }

  async connect({ address = 0x78, speedKhz = 100, device } = {}) {
    if (this.device || this.connected || this.connecting) throw this.error('Disconnect the current USB device first.', 'USB_BUSY');
    if (!Number.isInteger(address) || address < 0x78 || address > 0x7f) {
      throw this.error('ASC I2C address must be between 0x78 and 0x7F.', 'INVALID_ARGUMENT');
    }
    if (!Object.hasOwn(CH347_USB.speeds, speedKhz)) {
      throw this.error('I2C speed must be 20, 100, 400 or 750 kHz.', 'INVALID_ARGUMENT');
    }
    if (!this.usb?.requestDevice || globalThis.isSecureContext === false) {
      throw this.error('WebUSB requires desktop Chrome or Edge and an HTTPS or localhost page.', 'USB_UNSUPPORTED');
    }

    // The picker runs before the first await, preserving the user's click.
    let selected;
    this.connecting = true;
    const revision = ++this.revision;
    try {
      selected = await (device || this.usb.requestDevice({ filters: [{ vendorId: CH347_USB.vendorId, productId: CH347_USB.productId }] }));
    } catch (error) {
      this.connecting = false;
      if (error.name === 'NotFoundError') throw this.error('No USB device was selected.', 'USB_CANCELLED');
      throw this.error(`USB selection failed: ${error.message}`, 'USB_PERMISSION');
    }
    this.connecting = false;
    if (revision !== this.revision) throw this.error('The USB connection changed during device selection.', 'USB_DISCONNECTED');
    if (selected.vendorId !== CH347_USB.vendorId || selected.productId !== CH347_USB.productId) {
      throw this.error('Select the CH347F USB adapter (VID 1A86, PID 55DE).', 'USB_UNSUPPORTED_DEVICE');
    }

    this.device = selected;
    this.address = address;
    this.speedKhz = speedKhz;
    this.usb.addEventListener?.('disconnect', this.deviceDisconnected);
    try {
      const opening = selected.open();
      void opening.then(() => {
        if (revision !== this.revision) return this.cleanup(() => selected.close());
      }, () => {});
      await this.timed(opening, 'opening the USB adapter');
      this.checkRevision(revision);
      if (selected.configuration === null) {
        await this.timed(selected.selectConfiguration(1), 'selecting the USB configuration');
        this.checkRevision(revision);
      }
      const selection = this.findInterface(selected.configuration);
      this.interfaceNumber = selection.number;
      this.endpointIn = selection.input;
      this.endpointOut = selection.output;
      try {
        const claiming = selected.claimInterface(selection.number);
        void claiming.then(() => {
          if (revision !== this.revision) return this.cleanup(() => selected.releaseInterface(selection.number));
        }, () => {});
        await this.timed(claiming, 'claiming USB interface 4');
        this.checkRevision(revision);
      } catch (error) {
        if (typeof error.code === 'string') throw error;
        throw this.error('Install the ASC WebUSB driver using the driver download button, close other USB tools, then reconnect. Target interface: 1A86:55DE / MI_04.', 'USB_DRIVER_REQUIRED');
      }
      this.claimed = true;
      if (selection.alternate !== selected.configuration.interfaces.find((item) => item.interfaceNumber === selection.number)?.alternate?.alternateSetting) {
        await this.timed(selected.selectAlternateInterface(selection.number, selection.alternate), 'selecting the USB interface');
      }
      this.checkRevision(revision);

      // WCH's function-switch index 3 gives SCL/SDA to I2C instead of UART1
      // flow control. Only interface 4 is claimed by this transport.
      await this.output(Uint8Array.of(0xe2, 8, 0, 0, 0, 0x81, 0x81, 0, 0, 0, 0), revision);
      const switched = await this.reply(4, 0, revision);
      if (switched[0] !== 0xe2 || switched[1] !== 1 || switched[2] !== 0 || switched[3] !== 0) {
        throw this.error('CH347F refused the I2C pin configuration.', 'USB_PROTOCOL');
      }
      await this.output(Uint8Array.of(CH347_USB.stream, 0x60 | CH347_USB.speeds[speedKhz], CH347_USB.end), revision);
      await this.output(Uint8Array.of(CH347_USB.stream, 0x16, CH347_USB.end), revision);
      await this.output(this.stopPacket(), revision);
      const probeValue = await this.readRegister(0x00, revision);
      this.checkRevision(revision);
      this.connected = true;
      return { connected: true, address, speedKhz, deviceName: selected.productName || 'CH347F', probeValue };
    } catch (error) {
      const failure = typeof error.code === 'string' ? error : this.error(`Install the ASC WebUSB driver using the driver download button, close other USB tools, then reconnect. Target interface: 1A86:55DE / MI_04. ${error.message}`, 'USB_DRIVER_REQUIRED');
      if (revision === this.revision) await this.fail(failure, false);
      throw failure;
    }
  }

  findInterface(configuration) {
    const iface = configuration?.interfaces.find((item) => item.interfaceNumber === CH347_USB.interfaceNumber);
    for (const alternate of iface?.alternates || []) {
      const input = alternate.endpoints.find((item) => item.type === 'bulk' && item.direction === 'in');
      const output = alternate.endpoints.find((item) => item.type === 'bulk' && item.direction === 'out');
      if (alternate.interfaceClass === 0xff && input && output) {
        return { number: iface.interfaceNumber, alternate: alternate.alternateSetting, input: input.endpointNumber, output: output.endpointNumber };
      }
    }
    throw this.error('CH347F interface 4 with bulk input/output endpoints was not found. Check the adapter and WinUSB binding.', 'USB_INTERFACE');
  }

  checkRevision(revision) {
    if (revision !== this.revision || !this.device) throw this.error('The USB connection changed during the operation.', 'USB_DISCONNECTED');
  }

  async timed(operation, description) {
    let timer;
    try {
      return await Promise.race([
        operation,
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(this.error(`USB timeout while ${description}. Reconnect before repeating a write.`, 'USB_TIMEOUT')), this.timeoutMs);
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  }

  async output(bytes, revision = this.revision) {
    this.checkRevision(revision);
    const device = this.device;
    const endpoint = this.endpointOut;
    const result = await this.timed(device.transferOut(endpoint, bytes), 'sending an I2C command');
    this.checkRevision(revision);
    if (result.status !== 'ok' || result.bytesWritten !== bytes.length) {
      if (result.status === 'stall') await this.cleanup(() => device.clearHalt('out', endpoint));
      throw this.error(`USB output failed (${result.status}, ${result.bytesWritten}/${bytes.length} bytes).`, 'USB_TRANSFER');
    }
  }

  async reply(length, ackCount = 0, revision = this.revision) {
    const bytes = [];
    while (bytes.length < length) {
      this.checkRevision(revision);
      const device = this.device;
      const endpoint = this.endpointIn;
      const result = await this.timed(device.transferIn(endpoint, 512), 'receiving an I2C reply');
      this.checkRevision(revision);
      if (result.status !== 'ok' || !result.data?.byteLength) {
        if (result.status === 'stall') await this.cleanup(() => device.clearHalt('in', endpoint));
        throw this.error(`USB input failed (${result.status}).`, 'USB_TRANSFER');
      }
      bytes.push(...new Uint8Array(result.data.buffer, result.data.byteOffset, result.data.byteLength));
      if (bytes.length > length) throw this.error('Unexpected bytes in the CH347F reply. Disconnect and reconnect the adapter.', 'USB_PROTOCOL');
      // CH347F truncates its reply at a NACK. Check ACKs before waiting for
      // data bytes that the device will never send.
      const refused = bytes.slice(0, ackCount).findIndex((ack) => ack !== 1);
      if (refused !== -1) {
        throw this.error(`I2C NACK from 0x${this.address.toString(16)} at transmitted byte ${refused + 1}. Check board power, BSL, address and signal levels; a stuck ASC may need a power cycle.`, 'I2C_NACK');
      }
    }
    return Uint8Array.from(bytes);
  }

  stopPacket() {
    return Uint8Array.of(CH347_USB.stream, CH347_USB.stop, CH347_USB.end);
  }

  async readRegister(register, revision = this.revision) {
    const address = this.address << 1;
    await this.output(Uint8Array.of(
      CH347_USB.stream, CH347_USB.start, CH347_USB.output | 2, address, register,
      CH347_USB.start, CH347_USB.output | 1, address | 1,
      CH347_USB.input | 1, CH347_USB.input, CH347_USB.stop, CH347_USB.end,
    ), revision);
    const response = await this.reply(5, 3, revision);
    return (response[3] << 8) | response[4];
  }

  async writeRegister(register, value, revision = this.revision) {
    await this.output(Uint8Array.of(
      CH347_USB.stream, CH347_USB.start, CH347_USB.output | 4,
      this.address << 1, register, value >> 8, value & 0xff,
      CH347_USB.stop, CH347_USB.end,
    ), revision);
    await this.reply(4, 4, revision);
  }

  validateRequest(request) {
    if (request.target !== 1 || request.width !== 2) throw this.error('USB-I2C uses ASC 16-bit register data.', 'INVALID_ARGUMENT');
    if (![1, 2, 3].includes(request.op)) throw this.error('Unsupported register operation.', 'INVALID_ARGUMENT');
    if (!Number.isInteger(request.addr) || request.addr < 0 || request.addr > 0x3a || request.addr % 2) {
      throw this.error('Use a defined even ASC register address from 0x00 through 0x3A.', 'INVALID_ARGUMENT');
    }
    for (const key of ['value', 'mask']) {
      if (!Number.isInteger(request[key]) || request[key] < 0 || request[key] > 0xffff) {
        throw this.error(`${key} must be a 16-bit unsigned integer.`, 'INVALID_ARGUMENT');
      }
    }
    if (request.addr === 0x08 && (request.op !== 2 || request.value !== 1)) {
      throw this.error('GLB_RST is write-only. Reset with an explicit write of 0x0001.', 'INVALID_ARGUMENT');
    }
  }

  register(request) {
    request = { ...request };
    try {
      this.validateRequest(request);
    } catch (error) {
      return Promise.reject(error);
    }
    const revision = this.revision;
    const task = this.queue.then(async () => {
      this.checkRevision(revision);
      if (!this.connected) throw this.error('The USB device is disconnected.', 'USB_DISCONNECTED');
      try {
        let value = request.value;
        if (request.op === 1) value = await this.readRegister(request.addr, revision);
        if (request.op === 2) await this.writeRegister(request.addr, value, revision);
        if (request.op === 3) {
          const original = await this.readRegister(request.addr, revision);
          value = (original & (~request.mask & 0xffff)) | (value & request.mask);
          if (request.mask) await this.writeRegister(request.addr, value, revision);
        }
        this.checkRevision(revision);
        return { ...request, value, status: 0 };
      } catch (error) {
        const failure = typeof error.code === 'string' ? error : this.error(`USB transfer failed: ${error.message}`, 'USB_TRANSFER');
        if (revision === this.revision) await this.fail(failure);
        throw failure;
      }
    });
    this.queue = task.catch(() => {});
    return task;
  }

  async releaseDevice() {
    const device = this.device;
    const claimed = this.claimed;
    const interfaceNumber = this.interfaceNumber;
    const endpointOut = this.endpointOut;
    this.device = null;
    this.claimed = false;
    this.usb?.removeEventListener?.('disconnect', this.deviceDisconnected);
    if (!device) return;
    // STOP is included in every transaction. Repeat it once if CH347F stopped
    // interpreting the command stream after an unacknowledged byte.
    if (device.opened && claimed) {
      await this.cleanup(() => device.transferOut(endpointOut, this.stopPacket()));
      await this.cleanup(() => device.releaseInterface(interfaceNumber));
    }
    if (device.opened) await this.cleanup(() => device.close());
  }

  async cleanup(action) {
    let timer;
    try {
      await Promise.race([Promise.resolve().then(action), new Promise((resolve) => { timer = setTimeout(resolve, 250); })]);
    } catch (_) {
      // Removed devices and failed USB pipes can reject cleanup operations.
    } finally {
      clearTimeout(timer);
    }
  }

  async fail(error, notify = true) {
    const hadDevice = this.device !== null;
    this.connected = false;
    this.revision += 1;
    await this.releaseDevice();
    if (hadDevice && notify) this.onDisconnect(error);
  }

  async disconnect() {
    this.connected = false;
    this.revision += 1;
    await this.releaseDevice();
  }
}
