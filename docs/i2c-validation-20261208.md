# I2C write investigation — 2026-12-08

## Software changes

- All physical USB register writes wait at least 100 ms after the write reply
  before another register transaction can start. Initialization waits 20 ms after
  pin mux, 20 ms after timing setup, and 100 ms after STOP before probing.
- USB WRITE and UPDATE_BITS immediately read back the requested bits. Batches
  stop on failure; previously queued writes are cancelled. Reset is write-only.
- Failed USB transfers send STOP and release the adapter. No write is replayed.
  Errors identify register address, operation and the byte that was NACKed.
- Connection diagnostics read 0x00/0x02/0x04/0x06 three times without changing
  clock configuration. The page exposes SCL stretching and the configured rate.
- Clock-control batches validate dependencies and use HSI during PLL programming.
  The PLL input is selected before PLL programming and final source handover.
- BLE ASC register requests also serialize and wait 100 ms after write replies.
  Firmware-internal BLE test/profile timing cannot be changed by this page.

## Automated verification

66 Node tests pass, including physical-call timestamp gaps, NACK phases,
write/readback ordering, batch cancellation, clock handover, disconnect handling,
preserving original values in register tests, and existing Bluetooth/OTA behavior.

Headless Edge with a simulated WebUSB adapter passes register write/readback,
16 mV threshold decoding, 29-register snapshot, NACK STOP/close, bilingual UI,
driver link and desktop/mobile layout checks. This is software verification,
not an actual-board reliability pass.

## Actual-board results

CH347F / 1A86:55DE / MI_04 uses WinUSB. ASC address is 0x78. Each run followed
an ASC power cycle. Clock diagnostics completed 12/12 successful stable reads
before writing. Values decoded as main HSI, HSI enabled at nominal 48 MHz,
PLL enabled, HSI PLL input, no MC division. No clock register was changed by
these hardware tests.

| Configuration | Test writes | Successful verified writes before failure | Failure | Shortest measured post-write wait |
| --- | --- | --- | --- | --- |
| 100 kHz, stretch off | Alternate CH0–CH3 threshold code by one step, retain other bits | 6 | 0x1E data-high NACK | 100.6 ms |
| 20 kHz, stretch on | Same threshold test | 3 | 0x26 data-high NACK | 100.6 ms |
| 20 kHz, stretch on | Repeated original 0x000D values, no configuration change | 2 | 0x1E data-high NACK | 101.3 ms |

The transport closed after each failure; restoration could not be verified
over the failed bus. After the first two runs, the user power-cycled the ASC;
the next run read all four channel controls back as 0x000D. The final run only
wrote those unchanged original values. No reset, PLL, HSI or calibration writes
were used in these actual-board tests.

## Remaining investigation

Actual-board write reliability is **not accepted**. Waiting 100 ms, lowering
the configured bus rate and enabling SCL stretching did not eliminate the fault.
This also reproduces without changing threshold values. These observations do
not by themselves identify an electrical, slave-state or adapter cause.

The next check is SDA/SCL DC voltage against DGND while idle, both in the failed
state and after an ASC power cycle. An oscilloscope or logic analyzer is needed
to identify the failing ACK and actual SCL/SDA timing. Browser logs cannot measure
rise time, SCL waveform, rail stability or PLL lock. Do not use GPIO6/7 to infer
SCL/SDA levels, and do not send unverified GPIO recovery pulses.

The user measured SDA = 3.3 V and SCL = 3.3 V after restarting the ASC. This is
consistent with normal idle high levels after recovery. It does not establish
the failed-state levels, pull-up strength or signal quality during transactions.

An independent Python/ctypes WinUSB diagnostic then reproduced the failure
without the browser. It used the same initialization, three clock-register read
rounds, and read-original/write-same/wait-100-ms/readback flow at 20 kHz with
stretching enabled. Seven writes verified successfully; the eighth, writing
CH3_CTRL[0x26] = 0x000D, returned the raw ACK bytes `01 01 00` (data-high NACK).
The diagnostic sent STOP, released WinUSB and left the ASC powered for voltage
measurement. It did not change the driver or channel configuration.

In that failed state, with all communications stopped, the user measured
SDA = 3.29 V and SCL = 3.29 V. Neither line was continuously held low at the
time of measurement. A DC measurement cannot establish the transaction waveform
or rule out brief glitches, slow rise times or faults inside either endpoint.

After that measurement, one independent read-only reconnect successfully read
0x00/0x02/0x04/0x06/0x0E. A further unchanged-value run added a minimum 100 ms
idle period before **every** register transaction, in addition to 100 ms after
each write ACK. It still failed on write seven at 0x1E (data-high, raw reply
`01 01 00`), after six successful write/readback checks. One subsequent reconnect
then failed at the 0x00 read address stage with raw reply `00 02`. No write was
attempted on that unsuccessful reconnect.

Consequently, adding read-to-write turnaround delays did not resolve the issue.
The next physical configuration checks are wire length, pull-up arrangement and
whether another active I2C master is connected to the same SDA/SCL pair. A
webpage's transport selector cannot arbitrate an independently running MCU.

The user confirmed approximately 15 cm signal wires and no other connected
I2C master. The native USB chip-info command from WCH's driver (`CA 01 00 00`)
returned `CA 04 00 01 20 00 00`; its raw firmware field is `0x2001`. This is
recorded without inferring a release version or attempting a firmware update.

A channel-isolation run after an ASC restart wrote only CH0_CTRL[0x0E] =
0x000D, with 100 ms idle between transactions and after writes. Its first write
verified; the second returned the same data-high NACK (`01 01 00`). This rules
out treating the observed problem as limited to CH2/CH3 registers. The following
bytewise-write trial stopped at its initial read-address NACK, before sending
any write; that trial does not test the bytewise hypothesis.

After another ASC restart, a bytewise-command trial sent the same original value
in one START/STOP transaction using four `OUT|1` commands instead of one `OUT|4`.
The first attempted CH0 write returned `01 00` (register-address NACK). This
alternative was not validated on the adapter and was **not** applied to the
website transport. No further write test is justified without a new comparison
or instrumentation; an alternate I2C master, including the original BLE MCU
controller if available, can provide that comparison.

The user has the original BLE controller and rewired the ASC to it for an
alternate-master comparison. USBToolBox SDA/SCL were to be disconnected so only
one master drives the ASC bus. A browser test will read the original channel
controls, repeat unchanged-value writes with 100 ms margins and explicitly
read back each result. BLE connection success alone is not a successful ASC
I2C comparison; actual REG_RSP status and values must pass.

The first BLE comparison read the expected clock/channel values and completed
11 write/readback checks. A twelfth unchanged-value write returned REG_RSP
status 0, but its subsequent read was interrupted by `GATT operation failed for
unknown reason`. Across received responses, 31 reads and 12 writes all had
status 0. This run is incomplete due to the BLE link; it is not evidence of an
ASC I2C NACK. A slower follow-up disables this page's ADC/status notifications
and spaces requests to reduce BLE traffic without changing ASC settings.

## Alternate-master result

The slower BLE comparison **passed all 20 unchanged-value writes and all 20
immediate readback checks**, rotating through CH0–CH3. All 48 received register
reads and all 20 writes returned REG_RSP status 0. Each channel control remained
0x000D. No clock, reset, calibration or threshold change was used. The page
closed the BLE connection after the test.

This establishes that the ASC can complete these operations through the other
master under the tested conditions. Together with reproducing USB failures
without a browser, it shifts the investigation toward the CH347F-to-ASC bus
path, its timing/signal compatibility or adapter behavior. It does not alone
prove a defective adapter, because controller output timing, wiring and power
conditions can differ between the two master configurations.

At this stage USB reliability remained unaccepted. The software changes were
kept local until the staged-write tests below passed. Reinstalling WinUSB had
no supporting evidence: USB transfers succeeded and the adapter returned
explicit I2C NACK bytes.

## Additional software/configuration investigation

The user requested continued investigation instead of ending at a hardware
recommendation. Review reconfirmed the standard stream packets against WCH's
driver. The board manual sections 5.1–5.2 specify QSPI_CTRL.TYPE=1 for I2C
configuration, while the previously read reset value was 0. A test at address
0x78, 100 kHz, stretching off, with 100 ms idle before all transactions set only
that bit and verified it. Thirty-eight unchanged-value writes/readbacks passed;
write 39 returned data-high NACK at 0x1E. This configuration does not eliminate
the fault. The planned QSPI restore could not run after the NACK, so the user
was informed that an ASC power cycle is needed to return the volatile setting
to reset state. No clock or calibration register was written.

## Address-to-data settling fix

Keeping A2/A1/A0 at 0 (address 0x78), split the write at the register/data
boundary while retaining a single I2C START/STOP transaction:

```text
AA 74 82 F0 register 00  -> wait for two ACKs
wait at least 2 ms
AA 82 MSB LSB 75 00     -> wait for two ACKs
wait at least 100 ms, then read back
```

No STOP or new address is sent between the two stages. The second packet resumes
the I2C stream. A NACK or disconnect in either stage immediately ends the
operation with best-effort STOP; the write is not replayed. This provides a
practical compatibility fix for the failing register-to-data transition; the
precise wire-level root cause is still not measured.

Independent WinUSB actual-board validation of this write sequence:

| Configuration | Result |
| --- | --- |
| 100 kHz, stretch off, 100 ms idle before transactions | 40/40 unchanged-value writes and readbacks passed |
| 100 kHz, stretch off, no extra read-to-write idle | 100/100 unchanged-value writes and readbacks passed |
| 100 kHz, stretch off, alternating 16/32 mV on four channels | 80/80 writes and readbacks passed; all four original values restored and verified |
| 20 kHz, stretch on, no extra read-to-write idle | 100/100 unchanged-value writes and readbacks passed |

QSPI_CTRL was explicitly read as 0x0000 after the first 100-write run, so these
passes do not depend on changing QSPI.TYPE. Clock/PLL/HSI settings remained
unchanged. No driver change, GPIO rewiring, address change or local bridge was
needed. The production transport now uses this staged sequence for every WRITE
and UPDATE_BITS, retaining its serial queue, revision guards and 100 ms settling.

### Browser actual-board acceptance

Desktop Edge running the actual project page passed 32 alternating threshold
updates plus four restoration writes through the shared register request flow.
Every write verified its requested bits. All four original values (0x000D)
were restored and independently read back. Instrumented USB call timestamps
reported a minimum 2.0 ms between header ACK and data submission, 100.3 ms
between final write ACK and the next transaction, and 102.7 ms between a final
write ACK and the next write header. These are software API timestamps, not
oscilloscope measurements of wire timing.

The final 29-register snapshot matched all 29 references with zero mismatches
and zero I2C errors. Clock diagnostics reported no configuration warnings.
An earlier browser trial completed its write/restore loop but failed during
instrumentation due to an incorrect packet-length predicate; that measurement
script was corrected before the recorded acceptance run above.

The tested staged-write implementation is accepted for this connected ASC and
CH347F. This does not establish universal hardware compatibility or a measured
electrical root cause. The existing driver, 0x78 address and original wiring
remain sufficient; the unused GPIO prototype is not part of the project.
