# Sivy ASC Register Console

This repository publishes the Web Bluetooth console for the Sivy-1 ASC
register bring-up firmware. The live page is available at:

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
be switched off manually. Update
and restart `scope_bridge.py`, and refresh the page after upgrading.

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
2048 mV is the maximum. The chip must be connected for these actions.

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
same stopped range is retried up to three times, with source/mode verification;
only a full valid block is written. A socket timeout/closed connection during
waveform transfer opens a fresh connection and rechecks identity, STOP, depth,
sample rate, acquisition type, timebase, preamble, scale, and offset before
retrying that uncommitted chunk. Changed metadata or three failed attempts
abort the save. The unusable buffered socket is discarded. Failures name the SCPI query or
channel/range and are retained with partial point counts inside INCOMPLETE.txt.
The running bridge build is shown by `/health` and in successful record metadata.
Restart the bridge after updating Python code; refreshing the page alone does
not update the running process.
Screenshot requests use a separate connection with up to three attempts. A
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

The supply shares the existing bridge URL and access key. Update and restart
`scope_bridge.py` after upgrading; remote proxies must forward `/supply`. The
bridge connects over LAN SCPI port 5025 and verifies the SPD3303X identity.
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
live view. Update `scope_bridge.py` on the bridge PC and restart
`start-scope-bridge.cmd` after upgrading the page. Remote reverse proxies must
also forward WebSocket requests for `/scope-control`. An older bridge does not
support these controls.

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

Regression checks (Python uses only the standard library; browser checks
require Node.js, Playwright, and an installed Microsoft Edge):

```text
python -m unittest discover -s tests -v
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

Each VTH control uses millivolts rather than a raw register value. The Sivy-1
register table defines `VTH[15:8]` as follows:

```text
raw code 0x00..0xFF = 8..2048 mV
VTH_code = VTH_mV / 8 - 1
VTH_mV   = (VTH_code + 1) * 8
```

The input therefore accepts only `8..2048 mV` in exact `8 mV` steps. The
browser does not silently round an entered threshold.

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
