# Sivy ASC Register Console

**Single zero-differential VDIFF test (2026-12-03).** Select
**VDIFF fluctuations at zero differential input** after the active test ends.
Keep the stable quiet P/N connection, enter the measured common mode, and
capture one P/N/VOUT record at the current PGA. Monitor mode T_SAMP_PD=1 is
set and verified automatically; PGA does not change. Results show the VDIFF
mean, mean-removed AC RMS and Vpp, with full RAW/analysis saved. This test
does not compute periodic scatter, between-record drift or zero-input pulse
counts. Existing PGA campaigns and their saved data are preserved. Do not
refresh the running acquisition page or restart its bridge to load changes.

**Explicit VDIFF timebase (2026-12-03).** Read scope settings synchronizes the
actual timebase into the noise/VDIFF form. Apply writes the timebase and reads
it back along with vertical settings. The displayed ms/div is authoritative
for single and 16-gain acquisition; the record window is derived as ten
divisions. Input frequency and mode changes do not reset the timebase.
Unsupported or mismatched instrument settings are reported rather than
silently rounded during acquisition. Use bridge build
`20261203-vdiff-explicit-timebase`.

**16-gain VDIFF waveform comparison (2026-12-03).** Supply the external input
yourself, for example 1 Vpp at 1 kHz; the console does not control the generator
for this test. Open **VDIFF / working-signal tests**, keep CH1=P, CH2=N,
CH3=VOUT, and synchronize the scope settings. The amplitude and frequency fields
record operator declarations; actual differential input is measured from P-N.
Starting a VDIFF capture automatically routes the selected ASC channel to VOUT
and sets `T_SAMP_PD=1`, then verifies the full readback before acquisition.
Temperature output and calibration bypass paths are cleared with masked writes.
Use **Start all 16 PGA gains** to acquire three RAW records per gain by default,
with a 1-second settling delay and the current capture window. P and N need
not be equal; the trigger-level field is not a 2.7 V common-mode target.
The page overlays each gain's three VDIFF records on shared voltage axes;
full RAW and per-record statistics are saved under each gain folder and
`summary.csv` compares gains. This is a working-waveform comparison, not an
automatic noise-quality ranking. The original PGA is restored and verified
after completion, stop or error when BLE is available; monitoring remains
enabled at `T_SAMP_PD=1`. Keep the page open.
Only all 16 complete groups plus verified restoration request one parent
archive. Refresh and use build `20261203-vdiff-auto-monitor`.

**Noise scope controls (2026-12-03).** The noise panel now offers
**Read scope settings into this table** after front-panel adjustments, and
**Apply table settings and read back** for changing V/div, offset, and probe
ratio from the page. Acquisition uses the table values. The browser remembers
these settings, including separate CH3 values for VOUT and pulse modes.
Refresh the page and use bridge build `20261203-noise-scope-controls`.

**Pulse boundary sweeps (2026-12-03).** Open **Pulse boundary sweep** at the
top of the local page. Sweep generator amplitude at a fixed frequency or sweep
frequency at a fixed amplitude. Choose equal increments, percentage ratios, or
an ordered custom list. Each point waits, records full P/N/UP/DOWN RAW, verifies
generator/chip settings, and evaluates editable pulse-count, direction, width,
and frequency-normalized event-density criteria. Repeated records confirm
failures. Results show an observed normal/failed bracket, including unresolved
points and later recoveries. The selected generator channel must be configured
as a 50% symmetric triangle in Vpp units. The sweep restores its starting
amplitude, frequency, and output state on completion, stop, or error, and
reports any restoration failure. Use build `20261203-generator-sweep`.
See the [Chinese pulse boundary sweep procedure](docs/GENERATOR_SWEEP_CN.md).

**Noise measurements (2026-12-02).** Select **Noise measurements** at the top
of the page. Select the wired ASC channel and click **Set VOUT and read back**.
The default keeps the small periodic input and normal chip sampling. Set scope
CH3 scale and probe ratio under **Acquisition settings and probe ratios**. The
same settings section offers continuous VOUT diagnostics. **UP/DOWN
reconstruction** uses four probes and reports RMSE against the measured input.
The current page and bridge build is `20261203-noise-scope-controls`.

**Quiet-input noise update (2026-12-01):** the new standalone **Quiet-input
noise / 静态噪声与背景事件** panel records scope CH1/CH2 as VP/VN and CH3/CH4
as UP/DOWN for the selected ASC CH0–CH3. It only reads the current chip
threshold/PGA/VRH/bias configuration; it does not write the chip, generator or
power supply. Prepare an allowed, stable common-mode connection with zero
differential input manually, confirm the physical probe ratios, and check the
confirmation box before starting. Do not short two active generator outputs.

It reports observed VP/VN/differential/common-mode AC RMS and background
candidate pulse counts, with short/censored pulses and time-resolution checks.
Input AC RMS includes source/probe/scope contributions and is not intrinsic ASC
noise, SNR or ENOB. Repeated AUTO/RUN RAW records have transfer dead time: only
actual saved timestamp spans count as observation; wall time and unobserved
gaps are separate. These AUTO snapshots are not guaranteed unbiased continuous
rare-event counting. Zero candidates do not establish zero noise or a
continuous-duration upper limit. Non-normal acquisition and undersampling
prevent a reliable event-rate claim. Current coupling/bandwidth and instrument
noise-floor effects must be controlled and documented by the operator.

Each run groups its numbered RAW blocks, analysis, capture hashes, run manifest
and summary under one readable static-noise folder. It uses the existing
E: source / D: lossless archive configuration; only a fully completed round
requests compression. Stops/failures keep partial sources. The bridge uses
authenticated `/quiet-noise` protocol 1, respects the scope/generator/supply
locks, and leaves acquisition stopped. Refresh the page and restart the bridge
to load build `20261201-quiet-input-noise`; no measurement starts on page load.

**T06 single-condition update (2026-12-01):** select ASC CH0–CH3 independently
of scope CH1–CH4; new records identify the selected chip channel. Standalone
pruning is optional and disabled by default. Each scope input has a physical
probe-ratio selector (×1/×10); requested and actual ratios must match before
acquisition. Refresh the page and restart the bridge to load build
`20261201-t06-chip-channel-pruning`. Saved batch campaigns remain on ASC CH1.

**Latest source location (2026-12-01):** new source captures save to
`E:\runs`; lossless campaign archives remain in
`D:\ASC-Web-Console\runs`. Existing D/E data directories are unchanged.
Each automation is compressed together after all groups finish. Pauses, failures,
successful child groups and individual thresholds do not trigger campaign packing.
The E: source is retained after verification. Startup does not migrate data or
resume historical archive requests.

**Storage update (2026-11-30):** future source measurements use grouped automation
folders in `E:\runs`; verified lossless TAR+Zstandard level-9 archives use
`D:\ASC-Web-Console\runs`, one folder and one archive per automation campaign.
New campaigns place numbered group folders directly inside the campaign: a
78-condition plan creates groups 001–078, including skipped-group records.
Each group name gives readable date/time and test variables; the intermediate
`conditions` directory is no longer used for new campaigns. Existing runs keep
their original paths and remain resumable.
See [STORAGE_LAYOUT.md](docs/STORAGE_LAYOUT.md) for naming, resume compatibility,
compression, integrity verification and the current removable-drive maintenance
state. This storage specification supersedes older default/custom-folder paths
in the historical sections below. Historical migration is stopped.

This repository publishes the Web Bluetooth console for the Sivy-1 ASC
register bring-up firmware. The live page is available at:

```text
https://bestjourin.github.io/ASC-Web-Console/
```

The console connects to `firmware/sivy_asc_test`, whose default BLE name is
`Sivy_ASC_Test`. It is a laboratory bring-up tool, not a production device
management portal.

## Repository layout

- The root contains `index.html`, the Windows launchers, the bridge and archive
  commands, and `storage-config.json` for the test PC's data locations. The bridge
  imports `asc_test/` from the same project directory.
- `assets/js/` holds browser scripts and `assets/css/` holds styles.
- `asc_test/automation/` controls test runs, `asc_test/analysis/` processes
  measurements, and `asc_test/storage/` handles capture storage.
- `configs/` holds test plans and `tests/` contains offline regression checks.
- `tools/` contains manual maintenance utilities. From the repository root,
  run `python -m tools.archive_roundtrip --help` for archive verification options.
  `python -m tools.check_storage` performs a local write/read probe.
  `tools/history/` holds scripts for past storage migrations and archive tasks.
- `docs/` contains operating guides and `docs/history/` contains dated handoff
  notes. See the [design notes](docs/DESIGN.md), [archive recovery guide](docs/ARCHIVE_RECOVERY.md),
  and [2026-12-01 handoff](docs/history/HANDOFF_START_HERE_20261201.md).
- `runs/`, `raw_data/`, `reports/`, and `outputs/` hold local measurements
  and analysis artifacts.

## Language

The page starts in English. Use the **Language** selector in the header to
switch between a complete English view and a complete Chinese view. The
selected language is stored only in the browser's local storage.

## Features

- Web Bluetooth device selection, connection state, runtime checks, logs, and
  localized error messages.
- Status and configuration access, DAC control, ASC profile editing, generic
  `REG_REQ` / `REG_RSP` operations, and BLE OTA.
- Sivy I2C reference testing: a 29-register read-only snapshot, device-side
  PASS/FAIL reporting, CSV export, and the guarded default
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
- A guarded one-click bring-up workflow that connects a Sivy-prefixed BLE
  device, runs the 29-register I2C reference test, configures only CH1 to a
  32 mV threshold, and verifies the four CH1 registers.
- A native H.264 live-screen view for the RIGOL MHO 5054, decoded in the web
  page through WebCodecs.
- **Enlarge view / 放大画面** expands the scope panel across the page and sizes
  the screen to the browser window. The page stays scrollable and its controls
  remain usable. Click **Restore size / 恢复大小** to return to the normal
  layout. The existing Fullscreen button remains a separate option.
- Independent CH1–CH4 vertical scales and signed vertical offsets, plus a
  shared main timebase, with explicit writes and instrument readback.
- One-click stop-and-save threshold tests: full acquisition-memory CSVs, instrument
  screenshot, and test metadata, with per-threshold automatic trial numbering.
- Explicit RIGOL DG4102 signal-generator setup for CH1 or CH2, triangle,
  sine, square, or pulse output, with configurable Vpp, frequency, and load.
- A compact SIGLENT SPD3303X entry for CH1/CH2 voltage, maximum current, and
  explicit per-channel output on/off with actual state readback.

## Opening the Published Console

After this branch is merged and deployed, open the public page directly in
desktop Chrome or Edge:

```text
https://bestjourin.github.io/ASC-Web-Console/
```

No local Python server is needed. GitHub Pages already serves the page over
HTTPS, which satisfies the browser's Web Bluetooth secure-context requirement.
The local `http.server` command is only needed when previewing changes that
have not yet been published. Changes made in this branch are not visible at
the public URL until they are pushed, merged, and deployed by GitHub Actions.

The one exception is the real RIGOL oscilloscope screen. A public web page
cannot open the oscilloscope's raw TCP/SCPI connection, so a small local bridge
must be running on the test PC. Bluetooth, the I2C test, and CH1 configuration
still work without that bridge.

## One-Click Bring-Up

The workflow intentionally stops if a prerequisite fails:

| Step | Completion rule | Failure behavior |
| --- | --- | --- |
| BLE connection | The browser picker returns a device whose advertised name starts with `Sivy`. | No later step runs. |
| I2C reference test | All 29 results are received, with zero I2C errors and a reference table matching the web console. | Numeric value-only mismatches produce a warning and continue. Communication, incomplete, unknown, or firmware-reference failures stop the workflow. |
| CH1 configuration | PGA is set to `1x` (`0x3`), confirm-write is selected, VTH is set to `32 mV`, and all four masked writes read back correctly. | CH0, CH2, and CH3 are not written. A write or readback mismatch stops with a failure result. |

The primary action is **一键连接并测试** near the top of the page. It opens the
browser-native Bluetooth picker with the `Sivy` name prefix. Web Bluetooth
requires this one user selection. Browsers normally do not expose the selected
device's Bluetooth MAC address, and `requestDevice()` cannot filter by address.
If a browser returns an address in MAC format, the workflow additionally
checks it against the target. Otherwise the target address
`C3:09:E1:7D:0D:08` is shown so the operator can verify it in the browser
picker.

## RIGOL MHO 5054 Live Screen

The configured instrument is a RIGOL MHO 5054:

```text
IP:  192.168.110.10
MAC: 00:19:AF:AD:06:A4
```

The IP address is used for the network connection. The MAC address is for
operator verification only.

For the normal local setup, the bridge runs on the same computer as the browser
and the address stays `ws://127.0.0.1:8765`; when moving to another network,
normally only the instrument IPs need to change. The test PC must be able to
ping and reach those IPs, either directly or over the organization's VPN.

Opening the published GitHub Pages console from anywhere does not remove the
need for a bridge: the public page cannot open the oscilloscope's TCP video or
SCPI ports directly. The bridge may run locally or as a permanent lab gateway.

After **Connect scope**, the page keeps the connection requested until you click
**Disconnect scope**, change source, close the page, or use instrument shutdown.
The video handshake has an 8-second timeout, but the established stream has no
idle-frame deadline, so pausing the instrument does not expire the connection.
Instrument Ping frames receive masked Pong replies on the instrument connection,
including when a Ping interrupts a fragmented video message. The bridge reads
the browser side as well, releasing the instrument stream on explicit disconnect.
A 2-second heartbeat checks the complete browser–bridge–instrument path. If the
connection stops responding for 5 seconds, the page starts a new connection
immediately, without waiting for the old connection's close handshake. Failed
connection attempts retry with 1/2/4/5-second backoff while the page stays open.
The disconnect button remains available during backoff and cancels all retries.
Network, power, and browser suspension can still interrupt transport; the page
restores it automatically when available and displays the reconnecting state.

An open video socket or a heartbeat does not mean that the screen is updating.
The page reports online video only after a decoded frame is drawn. After about
5 seconds without a displayed frame, it immediately reconnects the video stream
even if heartbeats still arrive, and independently attempts a read-only SCPI
screenshot through the authenticated control connection. Successful fallback
screenshots refresh about every 2 seconds during recovery. Screenshot
fallback is labeled separately and does not run or stop acquisition. Saving
and setting operations wait for an active screenshot read and take priority.
Update and restart the Python bridge for the `screen-read` action. A 250 ms
watchdog detects the 5-second deadline; a new connection still takes network
and decoder startup time. Explicit setting/save operations defer a frame-stall
reconnect until they finish; manual disconnect cancels all automatic recovery.

### Disable Outputs And Stop Acquisition

The **Disable outputs and stop acquisition / 一键关闭输出并暂停** button sits near the top of
the instrument configuration area. It uses the IP addresses currently displayed
on the page and the authenticated `/instruments` bridge endpoint. One click:

- Sends OFF to both DG4102 outputs and verifies both output states.
- Disables both SPD3303X timers and sends OFF to CH1, CH2, and CH3, including in
  tracking mode. CH1/CH2 and timer state are verified. The documented status
  register has no CH3 output bit, so CH3 remains explicitly marked for panel verification.
- Sends an explicit STOP to the scope, disconnects its stream, and cancels reconnect.
- Sends ASC power-off and reads back its state when BLE is connected, then disconnects
  BLE. An absent BLE connection is reported as unconfirmed power-off.

The three network instruments are handled independently, so one offline or
misconfigured instrument does not prevent attempts on the others. Every result
is shown; missing confirmation is never described as successful output-off or STOP.
Setpoint fields need not be valid and are not applied. Wait for a current
instrument operation or capture to finish before using this button. It disables
outputs/acquisition and does not disconnect AC power to the three instruments.
True AC power control requires an additional controllable outlet or network PDU;
none is configured or integrated yet, so instrument mains power must currently
be switched off manually. Update the project directory on the bridge PC,
restart the bridge from the project root, and refresh the page.

### Bridge Access Key And Public Deployment

The page includes an **访问密钥** field and a configurable data-bridge URL.
Every `/video`, `/scope`, `/scope-control`, `/generator`, `/supply`, and `/instruments` WebSocket request includes that key
when one is entered.

For a public lab gateway, use a reverse proxy with a valid TLS certificate and
bind the bridge only to loopback:

```powershell
$env:SIVY_BRIDGE_KEY = "replace-with-a-long-random-secret"
python scope_bridge.py --bind 127.0.0.1 --port 8765 `
  --scope-ip 192.168.110.10 --scope-port 5025
```

Publish only the `wss://bridge.example.com` endpoint through the HTTPS reverse
proxy. In the web page, enter that WSS address and the same access key.

A direct TLS bind is also supported:

```powershell
python scope_bridge.py --bind 0.0.0.0 --port 8765 `
  --tls-cert bridge-cert.pem --tls-key bridge-key.pem `
  --access-key "replace-with-a-long-random-secret"
```

Do not expose the instrument ports `9001`, `5025`, or `5555`, and do not expose
the bridge as unencrypted remote `ws://`. The bridge refuses a non-loopback
plain-WS bind by default. The access key is a basic shared secret, not a
multi-user account system; use VPN/IP allowlists or additional authentication
for a production lab deployment.

Browsers are not allowed to launch a local executable from a web page. Start
`start-scope-bridge.cmd` manually on the test PC and keep its window open while
using the oscilloscope or generator. The project does not install a Windows
login/startup task.

To show the oscilloscope screen:

1. Connect the MHO 5054 and test PC to the same LAN.
2. Double-click `start-scope-bridge.cmd` on the test PC and keep its window
   open.
3. In the web page's **实时波形监视** panel, keep
   **RIGOL 高帧率实时画面** selected.
4. Confirm the IP address and click **连接示波器**. The page normally reaches
   the original instrument frame rate.
5. Use **全屏显示** to maximize the instrument screen.

The bridge relays the RIGOL H.264 WebSocket stream on port `9001`; the browser
decodes it with the native WebCodecs API. The bridge uses only the Python
standard library. It is restricted to the public console origin and local
development origins. A custom origin can be added with `--allowed-origin`.

`start-scope-bridge.cmd` prefers Python 3.12, then falls back to the default
Python 3 launcher, and finally to the `python` command in PATH. Python 3.14 is
also compatible with the bridge, so it is not necessary to make 3.12 the
system-wide default interpreter.

The default local bridge base address is:

```text
ws://127.0.0.1:8765
```

### Threshold Test: Stop And Save

Next to the scope controls, **Chip CH1 threshold / 芯片 CH1 阈值** moves the
existing CH1 VTH input into the scope area. **Read current threshold** reads
CH1_CTRL over BLE. **Set CH1 threshold** writes the entered 8 mV step with a
VTH-only mask and verifies readback. **Next threshold (+8 mV)** first reads the
actual chip value, increments by 8 mV, writes only VTH, and verifies it again;
2040 mV is the maximum under the revised `code × 8 mV` encoding. The chip must be connected for these actions.

**Scope test recording / 示波器测试记录** provides an optional trial number,
a default runs folder, an optional custom folder picker, and **Stop and save
data / 暂停并保存数据**. Threshold saves read the actual chip CH1 threshold over BLE
before touching the scope. If the read fails, saving stops without assigning
a threshold name. The readback mV value becomes the run-folder prefix and the
assessment target, for example `32_4`. Trial numbers are never restored from
browser storage. Saved CSV samples are not changed.

The capture selector offers **threshold**, **output demo**, and **output latency**. Threshold keeps the chip CH1 readback, mV-based run name, and pulse assessment. Demo saves enabled scope channels and actual generator readback without grading. Latency saves all four RAW CSV channels to the default bridge runs folder under a latency_frequencyMHz_amplitudeVpp_thresholdmV_trial name (for example latency_2p5MHz_2Vpp_1248mV_1). The latency form defaults to 2.5 MHz, 2 Vpp, and 1248 mV, and all three values are editable and saved with the generator readback in JSON.

For latency, wire scope CH1 to input differential +, CH2 to input differential −, CH3 to output pulse +, and CH4 to output pulse −. Verify scope voltage/probe ranges and generator settings before applying the signal. The start time is when CH1−CH2 has fallen by the entered amplitude from its preceding sustained high plateau, with an interpolated crossing. The level is taken from the highest sufficiently flat window before each edge, not a raw peak sample; short coupled spikes are rejected. The end time is the interpolated crossing of CH3−CH4 through 50% of its sustained stable pulse excursion relative to its preceding baseline. The output plateau likewise requires a multi-sample flat window instead of three high samples. The result reports a median over matched pulses, spread, sample interval, and event timestamps. No pass/fail limit or probe/cable skew compensation is applied. Saved runs can be recalculated by name.

At 2.5 MHz, the period is 400 ns and half-period 200 ns. Set a scope sample rate of at least 100 MSa/s (20 samples per half-period), with at least five captured periods and enough memory depth; verify the actual rate with the scope readback. The four-cycle 10 MSa/s preset supplies only one sample per 100 ns and is insufficient. Saving a waveform does not change the acquisition settings. If sampling, generator readback, input crossings, or output pulse plateau are inadequate, the raw files remain saved and the analysis reports insufficient data.
The separate **CH1 PGA gain test · VOUT analog monitor** panel appears before the ASC four-channel register configuration and uses the v4p4 register map. Choose the CH1 PGA_GAIN code here and click **Apply CH1 PGA and read back**; this changes only CH1_CTRL[5:2]. Changing the dropdown alone does not write the chip. In the VOUT monitor panel select TOUT_SEL=101b (GLB_CTRL0[15:13], mask 0xE000, value 0xA000) and T_SAMP_PD=1 (GLB_CTRL1[11], mask/value 0x0800), then click **Apply and read back**. This routes channel 1's internal VDIFF monitor to the chip VOUT pin and enables continuous observation while normal sampling is suppressed. The scope channel names CH1–CH4 are unrelated to chip CH1. Observe VOUT with a scope probe; setting the chip registers may change its waveform, but the UI does not directly control scope display channels or guarantee a visible gain change.

For a PGA waveform record, select **CH1 PGA gain observation** under scope test records. Saving first reads and verifies chip CH1_CTRL, TOUT_SEL, and T_SAMP_PD. The bridge reads the selected generator channel and names the folder from the verified gain code and actual generator frequency/amplitude: for example pga_CH1_G3_0p01MHz_0p1Vpp_1. It stores full RAW CSV traces for all enabled scope channels, generator readback, chip register readbacks, and a scope screenshot when available. The generator output must be ON and report Vpp. If chip or generator readback is missing, it refuses to label the run as PGA. VOUT is an internal VDIFF monitor, not a documented calibrated PGA output. Compare VOUT amplitudes across gain codes under fixed input conditions, but do not call VOUT/input an absolute PGA gain without an independently verified transfer relationship. Restore T_SAMP_PD=0 and TOUT_SEL=000b after observing.

### T06 CH1 threshold baseline

Open **T06 · CH1 阈值自动化基线** above the manual PGA panel. Connect chip BLE, enable chip CH1, and select normal sampling (`T_SAMP_PD=0`). Set bandwidth before starting. Use the biased differential input fixture and match the generator load to it. Connect scope CH1–CH4 to AIN1P, AIN1N, AIN1UP and AIN1DP, respectively. T06 enables all four channels and applies the editable scales and offsets shown in its panel. For the default 3 Vpp input, CH1 and CH2 start at 500 mV/div and −2.7 V. CH3 and CH4 both start at 1 V/div and −2.6 V.

Use **CH1 设为 ×1** or **CH1 设为 ×10** to set and read back the scope's CH1 probe ratio independently of BLE and the sweep. Every new T06 run and resumed acquisition explicitly resets CH1–CH4 to ×10, then applies scale and offset and verifies all four ratios before enabling generator output. A mismatch stops setup. `run.json.scopeReadback.channels` records `probeRatio`, and each `capture.json.scope.probeSetupReadback` preserves the initialization readback. Match physical probes to ×10 as well. Choose an edge trigger source, slope and level in the T06 panel. The default is CH1 rising with a blank level, which uses the source channel's display center. The scope runs in Auto sweep mode.

Select a CH1 PGA code and a global VRH mode under **本轮测试条件**, or keep the current settings. New runs default to PGA code 3 (nominal 1×) and VRH internal-default. The summary displays the requested conditions and the adopted conditions after startup readback. Resuming uses the saved run conditions. VRH `00b` and `01b` use the internal reference, `10b` takes an external reference on the VRH pin, and `11b` routes the internal reference to that pin. Provide an external reference for `10b` and disconnect any external drive before selecting `11b`. The difference between the two internal modes is still TBD in D0.14. Requested changes are applied once with masked writes to `CH1_CTRL[5:2]` and `GLB_CTRL0[12:11]` and read back before enabling the generator.

Enter the triangle frequency in Hz and differential amplitude in Vpp. The defaults are 1 kHz and 3 Vpp. The DG4102 verifies the requested frequency and amplitude with 50% symmetry and zero generator offset. The ASC input range depends on supply and bias. The D0.14 design targets are up to 6 Vpp differential at AVDD 5 V and common mode 2.7 V, or up to 8 Vpp at AVDD 6 V and common mode 3.2 V.

The conditions panel updates the symmetric triangle's theoretical differential rising slope as frequency or Vpp changes: `S = 2 × frequencyHz × amplitudeVpp` V/s. Divide by 1,000 for mV/µs. For 3 Vpp at 1 kHz the value is 6 mV/µs; 6 Vpp gives 12 mV/µs. The corresponding falling slope has the negative sign. Each run and capture saves `signalSlope` with requested and generator-readback values. Measured slope summaries from valid input-ramp fits are saved in `assessment.json` alongside the independent threshold calculations.

Under **芯片内部功耗条件**, choose global, input-amplifier, PGA, sample-amplifier, and comparator power independently from 25% to 200%. Each field defaults to **保持当前**, resolved by startup readback. T06 writes `PW_CTRL[14:0]` using mask `0x7FFF`, preserves bit 15, and verifies the whole register before starting acquisition and at each threshold. `settings.powerLevels` stores the five codes. `powerControl` in `run.json` and `capture.json` records the register readback and five percentages. Resume restores saved power levels. For older runs with no power metadata, the current readback is recorded from the resume onward.

New T06 runs use `samplingPolicy: two-cycles-target-points-v1`. The default target is 100,000 real points per channel over two periods; the required rate is `points × generatorReadbackFrequency / 2`. For example, 1 kHz needs 50 MSa/s and 10 kHz needs 500 MSa/s. The MHO5054 four-channel limit is 2 GSa/s, so 100 kHz can supply at most 40,000 real points over two periods. At a hardware or available-rate limit, keep the frequency and two-period duration, and save the maximum real samples available. Never interpolate or pad samples. The point selector also offers 10,000 or 1,000,000 targets.

The bridge enables fine timebase adjustment (`:TIMebase:VERNier ON`), sets memory depth, and adjusts timebase from actual RAW coverage, using up to four feedback captures plus one restoration of the best valid setting. `:ACQuire:SRATe?` is a readback; the bridge does not issue an unsupported sample-rate write. It verifies the actual interval and real point count before export, preserves the best record covering two periods if rate settings prevent an exact match, and records all attempts in `sampling_check.json`. The window metadata records target and actual points, sample rate, hardware limits and actual saved duration. Old interrupted runs retain their original sampling policy. Reload the page after updating: older pages are blocked from starting new runs.

After the threshold is confirmed, the scope runs for at least 0.5 s before T06 pauses it and saves aligned CH1–CH4 RAW traces. It then resumes and waits 0.5 s before the next threshold. A `CH1−CH2` amplitude outside ±5% of the setpoint generates a warning, and the sweep continues.

The default sweep is 8–2040 mV in 8 mV steps (255 codes, `0x01..0xFF`). Use the start and end fields to run a subset. After setup, each step updates only `CH1_CTRL[15:8]`, verifies the readbacks, and waits for the current record to be saved before advancing. Threshold millivolts in the file names and JSON are nominal code values, including in external reference mode.

New runs use `thresholdEncoding: "code-times-8mv-v2"`: `0x01 = 8 mV`, `0xFF = 2040 mV`. This follows the reported chip-design revision; local D0.14 documentation still describes the earlier `(code + 1) × 8 mV` mapping. Revised code `0x00` has unconfirmed hardware behavior and is excluded from normal sweeps and manual settings. Unversioned historical runs retain `code-plus-one-times-8mv-v1`: `0x00 = 8 mV`, `0xFF = 2048 mV`. Resume displays the saved labels and writes the original raw codes directly, without changing completed captures. New `run.json`, `capture.json`, and `assessment.json` record the encoding. Assessments additionally record the raw code and nominal threshold separately from waveform-derived UP/DOWN measurements.

The step assessment starts with the same-direction method in D0.14 §7.5. The rising 2.5 V crossing on CH3 (UP) or CH4 (DOWN) sets each event time by linear interpolation. It fits actual `CH1−CH2` ramps away from the turns and pulse edges. The guard radius is now `min(400 ns, 20% of the nearest event gap)`; low-frequency results retain the earlier guard, while dense pulses no longer remove every fit sample. It estimates input voltage at each event and averages differences between consecutive same-direction events on one ramp. When no such pair exists, the immediately preceding opposite event on the adjacent ramp may supply the held-input reference. UP and DOWN remain separate.

An independent check estimates each event voltage as `(mean of input in preceding 20 ns + mean in following 20 ns) / 2`, then differences adjacent event voltages. The before/after difference around one event is not a threshold. This check requires at least four real samples on each side and rejects overlapping windows or boundary/turn crossings. `assessment.json` saves per-event estimates, per-pair results, actual guard durations, exclusion reasons, the cross-check and quality warnings independently of CSVs. Large input ripple, too few steps or method disagreement marks the result `review-required` on the page; producing a number does not make the measurement a passing baseline.

The T06 page and JSON report the two saved periods, actual samples per channel, sample interval from the RAW preamble, and total RAW coverage in periods. If RAW coverage is too short, the bridge widens the scope timebase one step and repeats the run and pause at the same threshold. A remaining short capture stops the sweep with its measured coverage and sample interval. The existing manual 50 MSa/s preset is separate. In that preset the time interval is 20 ns per sample, and 10,000 points per channel cover two periods at 10 kHz.

T06 starts a waveform transfer in blocks of up to 10,000 samples. If a block stalls or arrives short, the bridge retries from the first unwritten point with blocks of up to 2,500 samples. Each block permits 6 total attempts (previously 3), including failed reconnects. Transport stalls use a fresh SCPI connection and verify the paused scope record before reading again. If the block attempts fail, T06 archives partial files under `retry_attempts` and reacquires the same threshold with 2,500-point blocks, for up to 4 total acquisitions (previously 2). Exhaustion stops the sweep at that threshold while retaining completed captures. Retry progress refreshes the page's waiting timer. Settings mismatches and disk errors are reported instead of retried blindly. General screenshot capture and scope configuration readback permit 6 total attempts (previously 3). The separate two-period coverage/timebase correction is unchanged.

Transient connection, send and metadata-query transport failures also enter the
four-attempt T06 reacquisition path. This classification applies to network I/O,
not filesystem errors or instrument-setting mismatches. New `capture.json` records
include `rawFileIntegrityVersion=1` and each CSV's committed byte size and point
count. Recovery checks those sizes; older CSVs are checked for the expected header
and exact line count, with a cache keyed by file version to avoid repeated full reads.

T06 scope identity/status/sample-rate reads and explicit AUTO/RUN targets now allow
six attempts on fresh TCP connections with bounded backoff. A timed-out acquisition
query reports its exact SCPI command instead of only `timed out`; retry attempts
and the last failing operation are retained in `run.json`. STOP transport failures
restart only an uncommitted threshold through the existing four-acquisition path;
the program never blindly retries the `run-stop` toggle or an instrument mismatch.
If RAW data were committed before restoring RUN failed, keep that commit and resume
at the next unsaved code rather than reacquiring or double-counting it. The page
shows control reconnection progress and preserves the server-confirmed saved count
on failure. Restart bridge build `20261127-scope-control-retry` and refresh the page
to activate this recovery; existing queues and RAW files remain unchanged.

Each sweep gets a new `runs/YYYYMMDD_HHMMSS_ffffff_T06_CH1_baseline` folder, with timestamps in UTC+08:00. `run.json` records the requested settings, generator readback, scope timebase and memory depth, and completed steps. Each `code_XX_NNNNmV` subfolder contains `CH1.csv` through `CH4.csv` from the same paused RAW record and `scope.jpg` from the paused scope display when available. The screen image can include persistence traces. T06 permits 4 total screenshot requests (previously 2), on fresh connections with a 1.5-second limit per attempt. `capture.json` records the screenshot status, PGA and VRH settings, requested and read-back frequency and amplitude, chip registers, sample window, and measured differential Vpp and extrema. The threshold calculations are stored in `assessment.json`. Both `capture.json` and the corresponding `run.json` entry provide its `assessmentFile` and `assessmentStatus`. A failed screenshot or an insufficient assessment still allows waveform saving. A stopped or failed sweep retains completed steps and `INCOMPLETE.txt`. The stop button finishes the current step before ending the sweep. Once enabled, the generator output stays on until switched off separately. After a completed sweep the scope continues acquiring. Restart the bridge and refresh the page after updating the files.

This baseline records waveform data for each threshold. The T06 characterization described by SIVY-ASC-V01 also requires repeated event measurements, threshold statistics, DNL/INL, and matching across conditions.

Use **续扫上次中断的 T06** to continue the most recent interrupted sweep in its original run directory. The bridge uses the saved sweep settings and finds the first threshold without a complete capture. It keeps completed captures and moves any files from the interrupted attempt to `retry_attempts` before measuring that threshold again. The run manifest records each resume and the previous interruption.

### T06 independent PGA comparison

Use **T06 · 16 档 PGA 独立对比** to screen all PGA codes `0x0–0xF` with a fixed
1 Vpp / 1 kHz differential triangle and internal VRH. Save a new comparison queue,
confirm the fixture, then start; saving alone does not start instruments. The five
power fields and board supply are retained. Scope settings are shared with the
T06 panel above, independently of its single-run frequency, amplitude and threshold
selectors. Each condition resets all four probes to ×10 and uses the existing
two-cycle RAW export, screenshots, retries and pause/resume path.

Each PGA sweeps `01–FF` subject to the same default pruning: nominal threshold
`VTH / G > 1 V` skips the higher codes; equality is retained. Thus `64 mV / 0.25`
is 256 mV and remains measurable, while PGA 0.25× stops after code `1F` (248 mV),
since code `20` (256 mV) refers to 1.024 V at the input. The five-successful-empty
capture rule also applies. All sixteen gains satisfy the 4.78 V engineering peak
estimate at this input. Static pruning allows at most 2,104 captures, approximately
31.98 GB of four-channel 100,000-point CSVs, before images, metadata and retries.

The independent queue is saved in `runs/<timestamp>_T06_PGA_compare/batch.json`;
child T06 directories remain alongside it in `runs` and are linked by the manifest.
**加载上次 PGA 对比队列** resumes only a comparison queue, without loading the
large campaign. The comparison, single-run and large-campaign controllers are
mutually exclusive.

On completion or pause, a separate `analysis/` directory receives `comparison.json`,
`thresholds.csv` and `matched_pairs.csv`. **更新已保存数据的对比汇总** rebuilds these
derived files from saved assessments, leaving waveform CSVs and per-capture
assessments unchanged. Compare the equal nominal gain pairs `0↔B`, `1↔C`, `3↔D`,
`4↔E`, `5↔F` on common eligible codes using input-referred error, event-step spread
and UP/DOWN difference. Missing pulses, calculation errors, amplitude mismatches
and quality warnings are retained with their reasons and excluded from pair metrics.
A single 1 kHz run supports screening; it does not select a universal winning mode
or automatically choose the final eight PGA codes.

The comparison report also distinguishes RAW peak-to-peak excursions from a
triangle-body amplitude diagnostic based on qualified full rising and falling
ramps. A spike can inflate global max-minus-min without changing the input's
underlying triangle slope. The diagnostic preserves RAW extrema, the original
amplitude flag, and strict comparison exclusions; it does not automatically accept
spike-contaminated measurements. At 1 kHz and 100,000 points over two cycles, the
20 ns sample interval is insufficient for four samples per side of the optional
20 ns cross-check window. The primary ramp-fit method remains available.

When deploying these fixes, wait for an active capture to finish or pause, then
restart the bridge and reload the page. Source edits do not update an already
running browser controller or bridge process.

### T06 batch acquisition

The **T06 · 批量数据采集队列** panel prepares six differential triangle inputs (1 Vpp at 1/10/100 kHz; 4 Vpp at 250 Hz/2.5/25 kHz) and defaults to all eight **normal PGA codes `0x0–0x7`**, with gains 0.5×, 2/3×, 0.8×, 1×, 4/3×, 2×, 8/3× and 4×. Opening the page or choosing new queue configuration selects this normal group; loading a historical queue preserves its saved selection. The default uses internal `VRH=0` only: 48 base conditions plus 30 supply/power conditions. Selecting internal plus external-input `VRH=2` remains available for a 96-condition base matrix. The configured plan is recorded in `configs/t06_batch_plan.json`; the page initializes the same defaults without requiring that file to be fetched. Save a new queue after connecting the chip, confirm reference readiness, then start. Nothing starts automatically.

New batches exclude `00` and scan `01–FF`: 24,480 captures before pruning. The queue runs internal reference first, then waits for the operator to confirm external-reference wiring and enter the actual externally supplied voltage. That voltage is operator-declared metadata, not an instrument measurement. Setup confirmation is required again after loading an interrupted batch. Historical saved queues keep their recorded code bounds and policy.

The default pruning policy uses the selected nominal PGA gain `G`: skip a whole condition when the engineering swing estimate `2.7 + Vpp × G / 2 > 4.78 V`; stop ascending threshold codes when nominal `VTH > Vpp × G`. Equality is retained. The threshold conversion follows `input-referred threshold = VTH / G`. The swing rule assumes a fixed 2.7 V output bias and is an estimate, not a measured internal voltage limit. Both formulas and all operands are recorded in `pruningPolicy` and each skipped condition's `pruningDecision`; explicitly selected custom formulas remain available.

Independently, five consecutive successfully saved threshold captures with zero RAW UP and zero RAW DOWN 2.5 V rising crossings terminate that condition's higher codes. The five measured records are retained. Acquisition errors, failed calculations, non-finite samples and high outputs without a rising event do not qualify as empty captures. Input-fit quality does not replace raw event counting. `capture.json.pulseCounts` and `run.json` retain the evidence; `run.json.pruning.skippedRanges` stores the exact unmeasured range and reason. Resume restores the streak from committed captures. A condition is complete only when actual captures plus validated skipped ranges account for all requested codes. Skipped codes never receive invented waveform files or threshold values.

Batch creation only reads chip settings and saves a plan. The base waveform/PGA phase changes signal amplitude/frequency, PGA, VRH and threshold, without writing `PW_CTRL` or supply settings. Power and fixed register bits are checked before every condition and capture. The explicitly appended supply and power phases below have separate recorded write permissions. Every condition resets all four scope probes to ×10 and reuses T06's RAW export, screenshot, sampling adjustment and retry logic. The generator remains on during each code sweep; changing conditions reconfigures it through the established setup sequence.

Live capture progress appears in the owning campaign panel: current condition, confirmed saved thresholds, separately pruned thresholds, queue-wide confirmed saves, channel read points, transfer retries, save directory, latest threshold assessment and actual sampling resolution. Reading part of a waveform does not increment confirmed saves; only the bridge's saved acknowledgement does. Resume replaces the active condition's prior count instead of adding it twice. Loading an interrupted queue shows its saved total before starting. The independent 16-code comparison receives its own progress, while the single-condition panel retains its own status and results.

`runs/<timestamp>_T06_batch/batch.json` stores the 96-condition plan, fixed snapshot, reference confirmations and links to each timestamped T06 child directory alongside it in `runs`. Each child records `batchContext` and retains independent CSVs, settings, image and analysis. A completed condition is accepted only after its committed capture files are verified. Browser or bridge interruption retains the first incomplete condition and code. Reopen the page, load the saved batch, confirm reference readiness and continue. Calculation errors never discard captured CSVs or advance past missing waveform data.

A full queue is large because CSV stores both time and voltage as text: about 38 bytes per sample per channel. Four channels × 100,000 points is about 15.2 MB per capture. The unpruned six-input matrix is roughly 335 GB after accounting for the 100 kHz rate limit. Under the default rules, choosing ordinary codes 0–7 gives at most 13,866 measured codes (24 entire conditions skipped), about 187 GB of RAW CSV; choosing low-noise codes 8–15 gives at most 12,354 measured codes (12 conditions skipped), about 173 GB. Images, metadata and retry attempts add storage. Five-empty-capture pruning may reduce it further. The page estimates remaining data and available disk. Keep the browser and instrument connections active during execution.

### Appended board-supply and power stages

The large T06 queue now rests after every five **completed conditions**, across
stage boundaries. A condition is a full input/PGA/reference threshold sweep;
whole-condition skips do not count. If another condition remains, the bridge turns
the selected generator output OFF and verifies it before a 120-second rest.
Supply voltage and the five power fields remain unchanged during the rest.
The page displays a countdown and permits immediate queue pause. The next
condition's existing setup turns the signal back on after the bridge confirms
the full rest; the final condition has no extra rest. Single-run tests and the
independent 16-code PGA comparison keep their existing cadence.

`batch.json.cooldownPolicy`, `cooldown` and `events` record the completion boundary,
OFF verification and rest timestamps. Loading/resuming cannot bypass an owed
rest. A rest interrupted by pause, bridge restart or lost instrument-control
continuity starts a fresh confirmed 120 seconds. Skipped conditions and previously
completed rest boundaries never create duplicate rests. Do not reload a running
test to install this change: restart the bridge and refresh only after acquisition
has finished or been paused.

The current large-campaign default uses internal VRH for the first 48 waveform/PGA conditions, followed by 30 appended conditions (78 before pruning). The latter use PGA code 3 (nominal 1×), internal VRH and `01–FF` threshold sweeps:

| Stage | Conditions | Fixed input / settings |
| --- | ---: | --- |
| Board supply | 3 / 5 / 5.5 V × two inputs = 6 | 1 Vpp at 10 kHz and 4 Vpp at 2.5 kHz; original power settings |
| Individual power | five fields × 50 / 100 / 150 / 200% = 20 | 4 Vpp at 2.5 kHz; other four fields at 100% |
| Combined power | all five at 50 / 100 / 150 / 200% = 4 | 4 Vpp at 2.5 kHz |

The board input is the already connected channel selected in the existing supply panel. Queue creation snapshots its IP and channel without changing hardware. Before the first condition, the executor reads and saves the initial voltage/current-limit/output settings. The output must already be on; it is never enabled automatically. Waveform/PGA conditions keep these supply and power settings. Supply conditions turn off generator drive before a voltage change, write only the selected supply's voltage, preserve its current limit and all outputs, wait for settling and verify the setpoint. Before the power scans, restore the initial supply voltage. Each captured threshold now stores actual SPD3303X output voltage/current measurements separately from set voltage/current-limit readbacks.

Actual output measurements use the official [SPD3303X Quick Start, Remote control section](https://siglentna.com/download/2512/), pages 26–28: `MEASure:VOLTage? CH<n>` and `MEASure:CURRent? CH<n>`. `capture.json` and `run.json` store the selected channel, measured values, output state and UTC timestamp under `supplyMeasurement`; `supplyReadback.settings.voltage/current` remain setpoints/current limit. The measured values are reported at the power supply's output terminals, not independently at the board load. Captures from before this bridge update retain only the setpoints and are not retroactively assigned measurements.

During each stopped capture, supply and generator read-only snapshots retry transport failures on at most six fresh connections, with bounded backoff. The waveform stays stopped during these reads; retries never replay a voltage, current-limit or output write. Configuration/identity/measurement validation failures still pause immediately. Read retries are recorded in `run.json.instrumentReadRetries` and shown in batch progress. Exhausted errors name the instrument, endpoint and failing SCPI query. Completed thresholds stay committed and resume starts at the next unsaved code.

Only `power-single` and `power-all` conditions authorize masked writes to `PW_CTRL[14:0]`, preserve bit 15 and verify each planned target. The duplicate 100% conditions are retained as requested. All other chip settings remain fixed except the existing PGA/VRH/threshold scan fields. A supply-stage diagnostic is not eliminated by the old 4.78 V whole-condition estimate. Nominal threshold limits and five-empty-record tail pruning remain recorded.

Each job stores its phase, supply/power actions and supply preparation history. `capture.json` additionally stores stage supply readbacks, power-register percentages and raw pulse observations separately from analysis. No pulses at 3 V are retained as observations and are never labeled a passing functional result. If the supply change disconnects BLE or fixed-register/readback checks fail, preserve the condition's voltage and interruption reason and pause the queue. Reconnect and resume through the queue; do not infer normal operation from missing data. No actual supply or power scan is launched merely by saving this plan.

### Scope record storage

By default, the Python bridge saves directly to **`runs` beside
`scope_bridge.py`**, currently `D:\时维\ASC-Web-Console\runs`. The folder is
created automatically and ignored by Git. No browser folder selection is needed
for this default. Each run is a separate subdirectory. The location belongs to
the computer running the bridge; the success message shows its actual full path.
Use **Use default runs folder / 使用默认 runs 文件夹** to restore this behavior.
The bridge supports `--runs-dir` to explicitly select a different root.

For a custom destination on the browser PC, click **Choose another save folder /
选择其他保存文件夹** using desktop Chrome or Edge on HTTPS or localhost.
Clicking Save checks the scope state,
sends `:STOP` only when it is not already stopped, verifies STOP, and exports
every enabled CH1–CH4 analog channel. Acquisition remains stopped afterward.
Name conflicts and creation of the run directory are checked before stopping.
Custom browser folder selection/permission is also checked first.
An already stopped scope is supported: it is saved without sending `:RUN` or
another `:STOP`. BLE is required for threshold mode's fresh CH1 read; a live video connection is not required. A failed
save shows the control/file error and any reserved path, with an incomplete
marker retained. Only a confirmed completion is shown as saved.

Each test is placed in its own folder, for example:

```text
runs/
  32_4/
    32_4_CH1.csv
    32_4_CH2.csv
    32_4.jpg
    32_4.json
```

CSV columns are `time_s,voltage_V`. The export uses **RAW mode to read the full
currently acquired memory of each enabled analog channel**, including samples
outside the visible screen. It queries the stopped instrument's memory depth
and reads every sample in consecutive batches of up to 10,000 points. ASCII
voltage text is retained as returned by the instrument; the waveform preamble
reconstructs the time axis.

Each range change waits for operation completion and verifies START, STOP, and
POINTS before reading. A completely framed short response is discarded and the
same stopped range is retried up to five times, with source/mode verification;
only a full valid block is written. A socket timeout/closed connection during
waveform transfer opens a fresh connection and rechecks identity, STOP, depth,
sample rate, acquisition type, timebase, preamble, scale, and offset before
retrying that uncommitted chunk. Changed metadata or six failed attempts
abort the save. The unusable buffered socket is discarded. Failures name the SCPI query or
channel/range and are retained with partial point counts inside INCOMPLETE.txt.
The running bridge build is shown by `/health` and in successful record metadata.
Restart the bridge after updating Python code; refreshing the page alone does
not update the running process.
Screenshot requests use a separate connection with up to six attempts. A
display-query timeout therefore cannot leave the waveform socket's buffered
reader unusable. Repeated screenshot failure is recorded as a warning and
as screenshotStatus=missing; complete CSV and JSON can still be saved without
a JPEG.

No 1,000-point screen limit or deliberate sampling
reduction is applied. This is the current acquisition record, not historical
recordings, digital channels, a vendor-native WFM file, or unprocessed ADC codes.
The currently selected acquisition mode (including averaging/high resolution)
determines the data stored in instrument memory.

JSON records the label, trial, timestamp, scope identity, source IP, acquisition
type, sample rate, memory depth, scales, offsets, main timebase, per-channel
point counts, preambles, and warnings. The JPEG comes directly from the stopped
instrument. Original remote waveform readout parameters are restored afterward
where possible. Acquisition settings, memory depth, and sample rate are never
changed to create a new capture.

Each save also queries the DG4102 at the generator IP shown on the page, after
the scope has stopped. The same JSON includes a `generator` object with instrument
identity, IP, query timestamps, selected UI channel, and actual settings for both
CH1 and CH2: waveform, amplitude and its instrument unit, frequency, voltage
offset, output state, load, and ramp symmetry or square/pulse duty cycle when
applicable. Unsaved form values are not treated as instrument readback. These
queries do not change the generator settings or output. Both default and custom
save folders use this behavior. If readback fails, scope files still save, while
`generator.status` is `error`, its reason is recorded, and the page shows a warning.

Large captures can take several minutes or longer and create large CSV files.
The bridge writes bounded chunks directly to local disk by default, then sends
small progress messages. In custom browser-folder mode, each chunk is acknowledged
only after a successful browser file write. A progress indicator shows percent.
Keep the page open and do not operate the scope during export. Each network I/O
is bounded, the browser uses a renewable two-minute inactivity timeout, disk
acknowledgements allow 90 seconds, and the overall operation allows up to 24
hours. Point counts, selected RAW/ASCII mode, requested ranges, and STOP state
are checked. Inconsistent depth, rejected RAW mode, short data, disconnects or
disk failures cannot become successful partial captures. Older bridge/page
protocols are rejected; update both together.

With trial blank, the saving side scans its destination for the **same threshold**,
then uses the highest existing trial number plus one (e.g. trials 1 and 3 → 4).
Explicit trial numbers that already exist are rejected. Failed saves keep an
`INCOMPLETE.txt` marker and reserve their number; they are not reported as
successful. Existing records are never intentionally overwritten. Default runs
use the existing scope lock plus exclusive directory/file creation. Custom-folder
browser tabs serialize saves using the Web Locks API when available.

Update and restart the Python bridge after upgrading the page. This feature
uses the existing `/scope-control` connection and access key, with no additional
runtime packages. Only the custom browser destination requires the browser's
native user selection and permission. Default local saving uses protocol 3;
the custom-folder stream retains protocol 2. Update bridge and page together.

### SPD3303X Voltage, Maximum Current, And Output

Expand **SIGLENT SPD3303X DC Power Supply / 直流电源 SIGLENT SPD3303X** below
the signal generator. Enter the supply IP, select CH1 or CH2, enter voltage
(0–32 V) and maximum current (0–3.2 A), then click **Apply voltage and current
limit / 应用电压与最大电流**. **Read current settings** loads the selected
channel's existing setpoints and actual output on/off state. Use **Enable CH1/CH2
output / 开启 CH1/CH2 输出** or **Disable CH1/CH2 output / 关闭 CH1/CH2 输出**
to explicitly turn the selected channel on or off. These buttons use setpoints
already stored on the instrument; edited form values must be applied separately.
No extra Python packages are required.

The supply shares the existing bridge URL and access key. After upgrading,
update the project directory on the bridge PC and restart the bridge from the
project root. Remote proxies must forward `/supply`. The bridge connects over
LAN SCPI port 5025 and verifies the SPD3303X identity.
Application writes and verifies the current limit before changing voltage. If
the current limit is not accepted, voltage is left unchanged and the page
shows the actual settings. Output on/off state is preserved. Use independent mode with that channel's
timer off for both setpoint changes and output control. A channel or IP change
clears the old values and marks output state unknown. CH3 is not controlled here.

The output action sends `OUTPut CH<n>,ON` or `OUTPut CH<n>,OFF` only for the
selected channel. It never writes voltage/current or changes tracking/timers.
Actual output is read from `SYSTem:STATus?` (bit 4 for CH1, bit 5 for CH2), with
a warning if the instrument does not accept the requested state. The other
channel output is checked for changes. Connection errors clear the displayed
state to unknown and ask for a fresh read; commands are not automatically retried.
Loading or refreshing the page never turns on the supply.

Commands and status bits follow the official SPD3303X Quick Start, Remote
control section (printed pages 25–31), available from Siglent's document
download page. Restart the updated bridge and refresh the page to use output
controls and state readback.

### Oscilloscope Run/Stop And Single

The **Scope acquisition control / 示波器采集控制** section is below the connection
fields. **Run / Stop** reads the instrument status first, then starts a stopped
scope or stops an active scope. **Single** matches the instrument's Single key:
it arms one trigger and stops when the trigger condition is met; it does not
force a trigger or save files. **Read acquisition status** refreshes the sampled
status, including WAIT, RUN, AUTO, TD, or STOP. These controls work without BLE
or the video stream. Update and restart the bridge when upgrading the page.

The authenticated `/scope-control` endpoint uses `run-stop`, `single`, and
`acquisition-read`. It verifies the MHO5054 identity, uses `:RUN`, `:STOP`, and
`:SINGle`, and reads `:TRIGger:STATus?`; Single also checks `:TRIGger:SWEep?`. It
does not wait for a Single acquisition to complete. The buttons share the scope
operation lock and are disabled while a capture is being saved. Status is a
sample from the latest action, rather than continuous monitoring. After a
connection failure, read status before retrying a toggle.

New acquisitions started with this page default to the four-cycle preset:
40 us/div and 10,000 points per channel for a 10 kHz input. Saved runs 32_2
through 32_4 verified 10 MSa/s for that pair. The bridge checks the rate
after starting and requests STOP if it is not exactly 10 MSa/s.
The point-count selector also offers 10,000, 1,000,000, or preserving the
instrument setting. Every page load selects the four-cycle preset; old browser
preferences cannot silently restore one million. Before `:RUN` from STOP or
`:SINGle`, the exact 50 MSa/s option requires the verified 20 us/div and
10,000-point combination from saved run 32_1. It preserves any manually
applied timebase and reports a conflict before starting if it differs from
20 us/div. A stopped scope can report the previous capture rate, so the
bridge checks the rate after starting and requests STOP if it is not exactly
50,000,000 Sa/s. At 10 kHz, four cycles across ten display divisions call
for 40 us/div; select a fixed point count or preserve instrument settings
when that display span takes priority. Otherwise, before
`:SINGle`, the bridge sets `:ACQuire:MDEPth`, verifies completion and reads the
requested depth back. Failed verification prevents starting the acquisition.
Changing the selector alone, reading status, pausing, and saving never resize a
record. Saving an existing million-point record therefore still saves all one
million points; start a new acquisition from the page to use the smaller depth.
Restart the bridge and refresh the page after this update.
The readout switches through NORM before RAW to clear the MHO5054 firmware's
stale memory window after reducing depth. This does not restart acquisition.
On 2026-11-17, real MHO5054 validation saved CH2/CH3/CH4 with 10,000 points each,
a JPEG, and generator readback in `runs/32_9` in 1.58 seconds, remaining stopped.

Offline analysis of `runs/16_3` found 12 main positive pulses on CH3/CH4 with
recorded half-height widths of about 118–143 ns. Across its 500 µs record, 10,000
uniform samples imply 50 ns spacing. All 12 exceeded 2.5 V in each of 100
decimation phases, but only 2–3 samples remained above half height per pulse.
This supports presence tests on these main pulses, not precise width or edge
measurement. Few-nanosecond transients on other channels can be missed. A changed
timebase or narrower near-threshold pulses need another sampling check; the
simulation does not establish the instrument's real 10k acquisition behavior.
Higher point counts remain available for these cases.

### Automatic Pulse Assessment

The default runs-folder save stops the scope and writes the CSV capture.
Assessment is a separate action: enter a saved folder name and click
**Assess named run**, or click **Assess latest run** to select the most recent
complete capture with a numeric mV folder name and CH1/CH2/CH3/CH4 CSVs.
The latest selection uses the saved timestamp in the capture JSON and skips
incomplete runs. Neither action changes the saved CSVs or contacts the scope.
Either CH3 or CH4 may pulse first. All CSV events remain available for audit;
the saved ten-division display window is assessed. Nearby same-output pulses
within a measured half-period are grouped as candidates, regardless of local
CH2 slope. Each group may have one or two choices; three same-output pulses,
mixed outputs in one half-cycle, or nonalternating outputs fail. Dynamic
programming ranks each full sequence by its mean absolute percentage error
against the folder target. Upper and lower transition groups each require mean absolute error at most 30%.
The absolute value is taken for each step's error before averaging, so high
and low errors cannot cancel. Individual out-of-range steps remain visible
for diagnosis but do not alone fail the run.
One passing sequence is OK, several passing sequences require REVIEW, and no
passing sequence is FAIL. For FAIL a closest diagnostic path and its failing
steps are shown; this path is not a confirmed trigger. CH2 switching
spikes are not used to choose a pulse because both true and false output
events may have them. CH1 and CH2 are now both recorded. At each aligned
sample the measured differential is CH1 minus CH2; measured common mode is
(CH1+CH2)/2. A local line fit excludes 0.5 microseconds around each output
pulse and uses clean points up to 3 microseconds on either side. Trigger
selection, adjacent steps, and upper/lower averages use fitted CH1−CH2
voltages. The old 2.98 V midpoint and estimated complementary waveform are
no longer used. Missing or nearly flat CH1 data yields REVIEW; reacquire
after connecting the probe. Both signed steps remain in the result.
The verdict's upper and lower threshold values are separate averages of the
absolute CH1−CH2 voltage change from the previous opposite-output pulse to
each current upper or lower pulse. The first pulse has no preceding comparison
and is counted as a pulse but excluded from the step average. Raw CH1−CH2
levels at pulse times remain available in the assessment data for inspection.
Candidate indices, selected events and differences are retained in JSON. The
assessment itself reads all four saved channel CSVs and the numeric mV
target parsed from the run folder name before its final trial suffix.
Generator readback and scope settings are not required.
The page's **Reassess saved CSVs** action accepts an existing default-runs
folder name. For example, 32_1 means a 32 mV target for trial 1. It
rereads the four CSV files and performs the same check without contacting
either instrument or changing source files. A code-only folder prefix cannot
be converted to an mV threshold, so the verdict is not assessed.
Absent
channels, unusable data, or nonnumeric labels are inconclusive or not assessed.
The verdict and fit details are returned to the page when assessment is
requested. Custom browser-folder saves still export the original data but
cannot be assessed through the bridge's default runs folder.
Automatic assessment is limited to 200,000 points per channel; larger records
remain saved without a verdict. The chip CH1 threshold controls program only
the VTH bits and verify the actual register value.

### Oscilloscope Scale, Offset, And Timebase

The **Oscilloscope scale and offset / 示波器量程与偏移** controls are below the
live view. After upgrading the page, update the project directory on the bridge
PC and use `start-scope-bridge.cmd` from the project root to restart the bridge.
Remote reverse proxies must also forward WebSocket requests for
`/scope-control`. An older bridge does not support these controls.

1. Confirm the instrument IP, bridge URL, and access key. Click **Read all
   settings / 读取全部设置** to load actual values for CH1–CH4 and the main timebase.
   The controls also work without starting the video stream.
2. Enter a channel's vertical scale in mV/div or V/div and its signed vertical
   offset in mV or V. Click **Apply channel / 应用通道** on that row. Only the
   selected channel's scale and offset are written.
3. Enter the main timebase in ns/div, µs/div, ms/div, or s/div and click
   **Apply timebase / 应用主时基**. The MHO5054 main timebase is shared by all
   channels; independent timebases per channel are not provided by this control.

Changing units converts the displayed number while preserving its value.
CH1–CH4 start with fixed, editable page defaults: CH1 and CH2 **100 mV/div, −2.7 V**
offset; CH3 **1 V/div, −250 mV** offset; CH4 **1 V/div, −2.6 V** offset. These
are not instrument readback and are sent only when **Apply channel** is clicked.
The main timebase starts empty. Reading settings replaces the fields
with actual instrument values; reloading the page restores the fixed defaults. Editing
fields, connecting video, and changing language never apply settings. Values
are written only after clicking Apply and are queried back over SCPI; the form
then displays the actual instrument values. If the instrument rounds or clamps
a setting, the page shows a warning instead of claiming an exact match.
Available ranges depend on probe attenuation, input impedance, and the
instrument. Offset uses the same signed voltage convention as the instrument.

The dedicated `/scope-control` WebSocket uses `read`, `apply`, and `timebase`
messages. The bridge sends `:CHANnel<n>:SCALe`, `:CHANnel<n>:OFFSet`, or
`:TIMebase:MAIN:SCALe`, waits for `*OPC?`, and queries the actual settings.
Control operations and screenshot capture are serialized; H.264 video remains
on its separate connection. A write followed by a network failure may still
have taken effect: read all settings again before retrying.

Run the offline regression checks from the repository root. The complete
Python suite requires Python 3.14 for its standard-library Zstandard module.
The bridge supports Python 3.12. Browser checks require Node.js, Playwright,
and an installed Microsoft Edge.

```text
py -3.14 -m unittest discover -s tests -v
node tests/scope_settings_browser.cjs
node tests/instrument_integration.cjs
```

The last command starts the actual bridge and a local TCP/SCPI instrument
simulator, then drives the page using real browser WebSockets. It connects
only to loopback; it needs local TCP port 5025 to be free and exits without
changing any laboratory instrument. See `tests/INSTRUMENT_AUDIT.md` for scope
and hardware verification limits.

The page no longer subscribes to the ASC `ADC_DATA` BLE notification, so
routine BLE bandwidth is not consumed by unused debug samples. A generic
waveform message remains available for future numeric-waveform sources:

Waveform message:

```json
{
  "type": "waveform",
  "unit": "V",
  "channels": [
    {
      "name": "CH1",
      "xStart": 0,
      "xStep": 0.000001,
      "samples": [0.0, 0.5, 1.0, 0.5, 0.0]
    }
  ]
}
```

Screenshot message:

```json
{
  "type": "screenshot",
  "mimeType": "image/png",
  "data": "<base64 PNG bytes>"
}
```

`channels[].points` may also be used instead of `samples`; points can be
objects such as `{"x": 0, "y": 1.2}` or two-element arrays such as `[0, 1.2]`.

## RIGOL DG4102 Signal Generator

The signal-generator section is independent from the one-click bring-up flow.
The default DG4102 address is `192.168.110.11`; the SCPI connection and
instrument identity were verified against the physical instrument. Choose a
channel and waveform, set amplitude and frequency, then click
**应用并打开输出**. The bridge sends the complete SCPI configuration over this
device's LAN socket port `5555` and reads the settings back.

Defaults:

| Setting | Default |
| --- | --- |
| Channel | CH1 |
| Waveform | Triangle |
| Amplitude | 1 Vpp |
| Frequency | 1 kHz |
| Output load | High-Z |
| Output state | On after Apply |

Available waveforms are triangle, sine, square, and pulse. Square and pulse use
a 50% duty cycle; triangle uses 50% ramp symmetry. Offset is set to 0 V. A
separate **关闭当前通道** action disables output without changing the waveform
settings.

Waveforms are selected with `:SOURce<n>:FUNCtion:SHAPe <wave>`: `RAMP` for
triangle, `SINusoid` for sine, `SQUare` for square, and `PULSe` for pulse.
Triangle also sets and verifies `:SOURce<n>:FUNCtion:RAMP:SYMMetry 50`. A bare
`:SOURce<n>:FUNCtion:RAMP` is not the waveform selection command and can leave
the previous sine waveform selected, producing a `SIN` readback mismatch.
The bridge verifies waveform, triangle symmetry, amplitude, and frequency
before sending the requested output-on command. A failed check does not send
output-on; it does not automatically turn off an output that was already on.
Restart the updated Python bridge to apply this fix. The corrected sequence
has been verified against the official DG4000 Programming Guide and local TCP
instrument simulations; the waveform fix still needs physical verification.

The test PC must be able to reach `192.168.110.11`. If the instrument address
changes on another network, update it in the page. Generator control remains
intentionally separate from the automated BLE/I2C/CH1 workflow.

The page does not include VXI-11 or HiSLIP drivers. The included bridge uses
the RIGOL raw SCPI socket for screenshots. Signal-generator control is outside
the current scope.

If raw channel samples are needed later, the bridge can be extended with:

| Item | Needed detail |
| --- | --- |
| Instrument identity | Exact oscilloscope brand and model number. |
| Network access | Instrument IP address, bridge PC address, ports, subnet/VLAN rules, and any login credentials. |
| Command protocol | Vendor SCPI command reference or another documented API, including the oscilloscope trace or screenshot query. |
| Data mapping | Scope channel-to-EVB mapping, voltage/current units, timebase, sample format, and whether the live view should use raw trace data or screenshots. |

The bridge keeps raw SCPI out of the public GitHub Pages frontend. The current
implementation prioritizes the full instrument screenshot; numeric waveform
decoding can be added without changing the public page.

## Four-Channel Register Controls

The channel panel sits directly below the instrument configuration section,
above the general status and register-test panels, so VTH is easier to reach.
It maps the same writable fields independently across all four
register groups:

| Channel | `CTRL` | `FEAT` | `AVG_WORKWIN` | `AVG_WAITWIN` |
| --- | --- | --- | --- | --- |
| CH0 | `0x0E` | `0x10` | `0x12` | `0x14` |
| CH1 | `0x16` | `0x18` | `0x1A` | `0x1C` |
| CH2 | `0x1E` | `0x20` | `0x22` | `0x24` |
| CH3 | `0x26` | `0x28` | `0x2A` | `0x2C` |

Each VTH control uses millivolts rather than a raw register value. The revised
chip mapping for `VTH[15:8]` is:

```text
normal raw codes 0x01..0xFF = 8..2040 mV
VTH_code = VTH_mV / 8
VTH_mV   = VTH_code * 8
```

The input therefore accepts only `8..2040 mV` in exact `8 mV` steps. The
browser does not silently round an entered threshold. New manual capture metadata
records `thresholdEncoding` and the freshly read `chipThresholdCode`.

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

### Small-input working tests

The noise panel now distinguishes a quiet input from the small periodic input
needed by some differential fixtures to maintain common-mode bias. Small-input
runs retain the actual P/N waveforms and never label their complete AC RMS as
random noise. The four-probe working mode captures P/N/UP/DOWN in normal sampling,
reconstructs using frozen nominal or explicitly preset directional steps, and
reports total RMSE, signed mean error and repeat-cycle error scatter. One input
reference anchor initializes each record; no per-cycle re-anchoring or step fitting
is used. Repeat-cycle scatter uses the declared input frequency and is a system
repeatability measure, not intrinsic chip noise or ADC SNR. Missing events or
insufficient periods produce unavailable metrics while retaining RAW. See
`reports/20261202_working_noise/小输入工作测试_照着做.md` for the short procedure.
Originals remain under the configured E: source root; a completed round queues one
lossless D: archive. Existing runs are not renamed or changed.

### VOUT observations

Use scope CH1 for P, CH2 for N and CH3 for VOUT. Select the actual ASC channel
in the noise panel. **Set VOUT and read back** routes that channel to VOUT and
clears the temperature and calibration/bypass bits. By default the chip
continues normal sampling (PD=0). To pause sampling updates for a continuous
diagnostic capture, select state 1 under **Acquisition settings and probe ratios**
and click **Set continuous VOUT and read back**. **Start acquisition and save**
verifies the chip settings and saves full scope RAW. With a quiet input, the
window can be up to 10 ms. With a periodic input, it can be up to 1 s. Use a
high-impedance probe and record the bandwidth and vertical range. VOUT AC RMS
describes the entire measured waveform, including any periodic input, monitor
residual, and instrument contributions.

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
