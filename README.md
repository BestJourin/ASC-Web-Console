# Sivy ASC Register Console

This repository publishes a Bluetooth and USB-I2C register console for the
Sivy ASC evaluation board. The live page is available at:

```text
https://bestjourin.github.io/ASC-Web-Console/
```

The console connects to `firmware/sivy_asc_test`, whose default BLE name is
`Sivy_ASC_Test`. It is a laboratory bring-up tool, not a production device
management portal.

## Language

The page starts in English. Use the **Language** selector in the header to
switch between a complete English view and a complete Chinese view. The
selected language is stored only in the browser's local storage.

## Features

- Select Bluetooth or USB-I2C in the connection card. USB uses direct browser
  WebUSB access to the CH347F. Windows uses WinUSB for the adapter's I2C interface.
- Web Bluetooth device selection, connection state, runtime checks, logs, and
  localized error messages.
- Status and configuration access, DAC control, sampling visualization, ASC
  profile editing, generic `REG_REQ` / `REG_RSP` operations, and BLE OTA.
- Sivy I2C reference testing: a 29-register read-only snapshot,
  firmware evaluation over BLE or browser evaluation over USB, CSV export, and the guarded default
  `PW_CTRL[0x38] = 0x36DB` initialization write.
- Complete independent writable controls for CH0 through CH3. Each channel
  exposes `CTRL`, `FEAT`, `AVG_WORKWIN`, and `AVG_WAITWIN`, calculates its own
  bitfields, writes through `UPDATE_BITS`, decodes readback values, verifies
  writable bits only, and exports a channel-specific CSV.
- Clock and frequency controls for `GLB_CTRL0[0x00]`, `GLB_CTRL1[0x02]`,
  `PLL_CTRL[0x04]`, `HSI_CTRL[0x06]`, `QSPI_CTRL[0x0A]`, and `CO_CTRL[0x3A]`,
  including main/PLL source selection, HSI and PLL tuning, MC/QSPI dividers,
  output pulse width, bandwidth selection, and clock output routing.
- Five independent eight-level `PW_CTRL[0x38]` power controls for `PWR_CTL`,
  `PW_AMPIN`, `PW_PGA`, `PW_SAMPAMP`, and `PW_COMP`, with protected masked
  writes and per-field readback decoding.

## Four-Channel Register Controls

The channel panel maps the same writable fields independently across all four
register groups:

| Channel | `CTRL` | `FEAT` | `AVG_WORKWIN` | `AVG_WAITWIN` |
| --- | --- | --- | --- | --- |
| CH0 | `0x0E` | `0x10` | `0x12` | `0x14` |
| CH1 | `0x16` | `0x18` | `0x1A` | `0x1C` |
| CH2 | `0x1E` | `0x20` | `0x22` | `0x24` |
| CH3 | `0x26` | `0x28` | `0x2A` | `0x2C` |

Each VTH control uses millivolts rather than a raw register value. The evaluation
board manual V1.0 (2026-10-22), sections 5.4 and 7.3.1, defines `VTH[15:8]` as follows:

```text
raw code 0x00..0xFF = 0..2040 mV
VTH_code = VTH_mV / 8
VTH_mV   = VTH_code * 8
```

The input therefore accepts only `0..2040 mV` in exact `8 mV` steps. The
browser does not silently round an entered threshold.
For example, CH0 enabled at gain 1x and threshold 16 mV is `CH0_CTRL[0x0E] = 0x020D`.

## USB-I2C through WebUSB

The public HTTPS page talks directly to CH347F through WebUSB. Use desktop
Chrome or Edge. First connect the adapter and install WinUSB for the adapter's
SPI/I2C/JTAG interface on Windows. Then select **USB-IIC**, click **Connect device**,
and select the CH347 in the browser's device picker. Bluetooth and USB share
register reads/writes, the 29-register snapshot, channel controls, clock controls,
and power-register controls.

### One driver installer

On Windows 10/11 x64, download [ASC WebUSB Driver Setup](assets/driver/ASC-WebUSB-Driver-Setup.exe)
from the console's **Install USB driver** link. Plug in the CH347F, run the EXE,
and approve the Windows administrator prompt. The installer automatically matches
**VID 1A86 / PID 55DE / MI 04** and installs WinUSB. Users do not choose an
interface, enter IDs, install Python, or run command scripts.

Return to the public HTTPS page and click **Connect device**. The browser asks
for permission to access the selected USB adapter. The device driver remains
installed for subsequent visits. MI 00 and MI 02 serve the adapter's serial ports.

[Driver setup and vendor-driver restoration](docs/webusb-driver.md)

The installer is built from the source in `installer/` with libwdi. WinUSB is a
Microsoft system driver. The setup EXE currently has no publisher Authenticode
signature, so Windows may show an unknown-publisher or SmartScreen prompt.
Driver installation and the browser's device authorization require user consent.
See `installer/README.md` for the build and license information.

WinUSB binding changes the driver used for MI 04. WCH DLL applications require
the WCH driver for that interface, so restore it when returning to those tools.
The original WCH ZIP contains architecture-specific drivers and SDK files. This
console's one-file installer replaces that manual setup for WebUSB use.

### Write timing and diagnostics

CH347F writes use one I2C transaction carried by two USB command packets:
`START + address(W) + register`, then, after both ACKs and at least **2 ms**,
`data MSB + data LSB + STOP`. There is no STOP or repeated START between these
stages. This provides address-to-data settling for this ASC/CH347F combination.
Both data bytes remain in the same write transaction, high byte first.

Every physical USB register write is followed by at least **100 ms** of settling
before readback or another transaction. Bluetooth ASC register requests are also
serialized, with a 100 ms margin after write responses. The browser cannot change
the internal timing of firmware-run Bluetooth test/profile commands.

USB writes are verified immediately against the requested bits before a batch
can continue. A failed transfer sends STOP and closes the connection; writes are
never automatically retried. Errors include the register and NACK phase
(address, register byte, high data byte, or low data byte). Explicit reset writes
are not read back because the reset register is write-only.

On connection, **Check communication and clocks** reads clock registers three
times to check ACKs, stable readback, enabled clock sources, and the MC divider.
It does not write clock settings. Clock changes use HSI temporarily, select PLL
input before programming PLL, and disable HSI only after the main clock handover.
The UI offers 20/100/400 kHz and optional SCL clock stretching. WCH's documented
CH347F stretch commands are `AA 15 00` (on) and `AA 16 00` (off).

Configured SCL speed and register-derived clock settings are not waveform or
PLL-lock measurements. CH347F GPIO6/7 are not SCL/SDA; this console does not
claim to sample those bus levels or perform unverified GPIO bus recovery.
If the ASC still NACKs after reconnecting, power-cycle the ASC before further
writes. A 100 ms margin alone cannot resolve every electrical or chip-state fault.

### Board connection and register access

Power the ASC evaluation board through Type-C. With power off when changing
connections, set BSL=0 and VOUT_SEL=3.3V, then connect SDA, SCL and DGND. Use
7-bit address 0x78 when A2/A1/A0 are zero and start at 100 kHz. A connection
reads GLB_CTRL0 directly to verify that the ASC responds. The adapter alone
appearing in the device picker does not establish a working I2C connection.

The browser transport claims the CH347F interface, selects its I2C pin
function, and uses the documented CH347 I2C stream protocol. Register addresses
are 8-bit, and register data is 16-bit, high byte first. A write sends both data
bytes in one transaction. Reads use a repeated start and NACK the final byte.
Each transaction includes STOP, with an additional best-effort STOP after a
failed transaction. Writes are not repeated automatically.

Disconnect in the page before another application takes the adapter. Closing
the page releases the browser's USB device claim. The page is delivered by
GitHub Pages and does not require a local communication server or launcher.

### I2C failures

The former message `I2C transfer failed. The connection was closed` meant that
the WCH DLL reported failure and the local service released its device handle.
It did not identify which address or data byte was rejected. If the vendor
application also fails before a driver change, incomplete I2C transactions,
board power, bus levels and the slave's state remain possible causes. Prior
recovery after an ASC power cycle makes the slave/bus state worth checking.

CH347F may return a reply truncated at NACK. The WebUSB transport checks each
address/data ACK and sends STOP on failure rather than waiting for bytes the
adapter will never return. A physically held bus may still need the board's
power-cycle procedure. SDA/SCL waveforms are needed to identify that root cause.

The USB adapter provides ASC register access. The BLE controller provides
board power switching, DAC controls, MCU diagnostics, ADC notifications and OTA.
The page shows those controls when Bluetooth is selected.

## Clock and Frequency Controls

The frequency panel maps the v4p4 register table fields without changing the
firmware protocol. It uses the existing 16-bit ASC `REG_REQ` / `REG_RSP`
transport and updates only these masks:

| Register | Address | Controlled fields | Mask |
| --- | --- | --- | --- |
| `GLB_CTRL0` | `0x00` | `CLK_SEL`, `SAMP_CTRL`, `CC_SEL` | `0x061D` |
| `GLB_CTRL1` | `0x02` | `CLK_IN_SEL`, `MC_SEL`, `SAMPSW_SEL`, `PLL_CLK_SEL` | `0x45FF` |
| `PLL_CTRL` | `0x04` | all PLL fields | `0xFFFF` |
| `HSI_CTRL` | `0x06` | `HSI_EN`, `HSI_SEL`, `HSI_TRIM` | `0x1FFF` |
| `QSPI_CTRL` | `0x0A` | `SCLK_FRQ` | `0x0060` |
| `CO_CTRL` | `0x3A` | `COSEL` | `0x0038` |

`SAMP_CTRL=0..7` maps to output pulse widths of `1`, `2`, `3`, `4`, `5`, `6`,
`10`, and `20` MC cycles. `MC_SEL` accepts `0` for no division or an even
divider from `2` through `254`. HSI trim is exposed as an independent 5-bit
coarse code and 6-bit fine code that combine into `HSI_TRIM[10:0]`.

Writes configure HSI and PLL before changing the main source selection in
`GLB_CTRL1`. The panel then reads all six registers back and compares only the
controlled mask bits.

The PLL section also calculates an estimated numeric output frequency. HSI
input uses the selected nominal 48 or 72 MHz value and explicitly excludes the
unknown trim offset. ECLK/HSE input uses a user-supplied MHz value that is only
used by the calculator and is never written to a register. Normal mode applies
the selected M/N/P ratio; bypass mode reports the input frequency directly.

## PW_CTRL Levels

Each writable three-bit power field has its own slider. Levels `0..7` map to
`25%`, `50%`, `75%`, `100%`, `125%`, `150%`, `175%`, and `200%`. All five
fields default to level `3`, which produces `0x36DB`.

```text
value = (pwr_ctl << 0) | (pw_ampin << 3) | (pw_pga << 6)
      | (pw_sampamp << 9) | (pw_comp << 12)
mask  = 0x7FFF
```

Bit 15 is reserved and is never changed by the masked update. Readback decodes
each field into its corresponding slider, so different hardware levels remain
independent instead of being synchronized to one shared control.

## Browser and Firmware Requirements

- Use desktop Chrome or Edge, or an Android browser with Web Bluetooth support.
  iPhone and iPad browsers do not expose Web Bluetooth.
- GitHub Pages provides HTTPS. For local development, `http://localhost` is
  also a secure context for Web Bluetooth in Chrome and Edge.
- Flash `firmware/sivy_asc_test` and verify that the device is advertising as
  `Sivy_ASC_Test`. The ASC I2C connection uses `i2c22`, SCL `P1.11`, SDA
  `P1.12`, and 7-bit device address `0x78`.

## Local Development

```powershell
git clone https://github.com/BestJourin/ASC-Web-Console.git
cd ASC-Web-Console
python -m http.server 8080
```

Open `http://localhost:8080/` in Chrome or Edge. For a local HTTPS endpoint,
run the included script once to trust its development CA and then start the
server:

```powershell
.\start-https.ps1 -TrustCertificate
.\start-https.ps1
```

Open `https://127.0.0.1:8443/`. The generated `.local-certs/` directory holds
local certificate private keys and must never be committed or shared.

## Publishing and Safety

The GitHub Actions workflow in `.github/workflows/pages.yml` deploys the
repository's `main` branch to GitHub Pages. This console can write ASC
registers and trigger BLE OTA operations after a browser user explicitly
selects a nearby device. Use it only with authorized test hardware.

Before a firmware release, review BLE write permissions, OTA permissions,
register-reference publication scope, and all board-level safety constraints.
Production deployments require separate pairing/bonding, SMP authentication,
private signing keys, and a fixed partition layout.
