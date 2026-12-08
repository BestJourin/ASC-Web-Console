"""Supply preparation for a saved campaign job; no implicit output enabling."""

import math
import time
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone

from asc_test.automation.t06_campaign import campaign_config
from asc_test.automation.t06_cooldown import require_cooldown_complete
from asc_test.automation.t06_instrument_read import retry_instrument_read


def validate_supply_measurement(measurement, channel):
    if (not isinstance(measurement, dict) or measurement.get("readbackKind") != "measured-output"
            or measurement.get("channel") != channel or type(measurement.get("outputEnabled")) is not bool
            or not isinstance(measurement.get("measuredAt"), str) or not measurement["measuredAt"]):
        raise ValueError("Campaign supply is missing actual output voltage/current measurements")
    voltage = measurement.get("measuredVoltageVolts")
    current = measurement.get("measuredCurrentAmps")
    if (type(voltage) not in (int, float) or not math.isfinite(voltage) or not 0 <= voltage <= 32
            or type(current) not in (int, float) or not math.isfinite(current) or not 0 <= current <= 3.2):
        raise ValueError("Campaign supply actual output measurements are invalid")
    return measurement


def verify_supply(result, mapping, initial, voltage=None):
    settings = result.get("settings", {})
    if result.get("mismatches") or settings.get("channel") != mapping["channel"] or settings.get("output") is not True:
        raise ValueError("Campaign supply output is not on or its readback does not match the selected channel")
    if not math.isclose(settings.get("current", -1), initial["current"], rel_tol=1e-6, abs_tol=1e-9):
        raise ValueError("Supply current limit changed; the campaign will not rewrite it")
    if voltage is not None and not math.isclose(settings.get("voltage", -1), voltage, rel_tol=1e-6, abs_tol=1e-6):
        raise ValueError("Campaign supply voltage readback differs from the recorded target")
    return result


def prepare_campaign_job(bridge, store, command, supply_class, generator_class):
    if type(command.get("protocol")) is not int or command["protocol"] != 1 or command.get("type") != "prepare-job":
        raise ValueError("Expected campaign prepare-job protocol 1")
    path, manifest = store.load(command.get("batchId"))
    store.reconcile(path, manifest)
    require_cooldown_complete(manifest)
    job = store.job(manifest, command.get("jobId"))
    pending = next((item for item in manifest["jobs"] if item["status"] not in ("complete", "skipped")), None)
    if pending is None or pending["id"] != job["id"]:
        raise ValueError("Prepare only the next incomplete campaign condition")
    if manifest.get("campaign") is None:
        return {"batch": store.summary(path, manifest), "job": job}
    config = campaign_config(manifest["campaign"])
    if not config["executionReady"]:
        raise ValueError("Campaign supply mapping has not been confirmed")
    mapping = config["supply"]
    if mapping is None:
        return {"batch": store.summary(path, manifest), "job": job}
    with ExitStack() as locks:
        for lock in (bridge.supply_control_lock, bridge.generator_control_lock):
            if not lock.acquire(timeout=1):
                raise RuntimeError("Supply or generator is busy")
            locks.callback(lock.release)
        supply = supply_class(mapping["ip"], mapping["port"])
        def read_supply():
            return retry_instrument_read(
                lambda: supply_class(mapping["ip"], mapping["port"]).configure(
                    {"type": "read", "channel": mapping["channel"]}),
                operation=f"SPD3303X CH{mapping['channel']} supply read at {mapping['ip']}:{mapping['port']}")
        readback = read_supply()
        measurement = validate_supply_measurement(readback.get("measurement"), mapping["channel"])
        settings = readback.get("settings", {})
        if manifest.get("initialSupply") is None:
            if (settings.get("output") is not True or settings.get("channel") != mapping["channel"]
                    or type(settings.get("voltage")) not in (int, float) or not 0 < settings["voltage"] <= 6
                    or type(settings.get("current")) not in (int, float) or not 0 <= settings["current"] <= 3.2):
                raise ValueError("Selected board supply must already be on at a valid 0–6 V setting")
            manifest["initialSupply"] = {**{key: value for key, value in readback.items() if key != "measurement"},
                                         "mapping": mapping, "measurement": measurement,
                                         "readbackKind": "programmed-setpoints"}
            store.save(path, manifest)
        initial = manifest["initialSupply"]["settings"]
        verify_supply(readback, mapping, initial)
        action = job.get("supplyAction", {"mode": "keep-initial-voltage"})
        mode = action["mode"]
        target = action["voltageVolts"] if mode == "set-voltage" else initial["voltage"]
        if mode not in ("set-voltage", "restore-initial-voltage", "keep-initial-voltage"):
            raise ValueError("Unsupported campaign supply action")
        changed = not math.isclose(settings["voltage"], target, rel_tol=1e-6, abs_tol=1e-6)
        if mode == "keep-initial-voltage" and changed:
            raise ValueError("Board input supply changed during the fixed-supply waveform phase")
        if changed:
            generator_config = manifest["generator"]
            with closing(generator_class(generator_config["ip"], generator_config["port"])) as generator:
                if generator.set_output(generator_config["channel"], False) not in ("OFF", "0"):
                    raise RuntimeError("Could not disable input signal before changing board supply voltage")
            adjustment = supply.configure({"type": "batch-voltage", "channel": mapping["channel"],
                "voltage": target, "expectedCurrent": initial["current"],
                "restoreVoltage": mode != "set-voltage"})
            verify_supply(adjustment, mapping, initial, target)
            time.sleep(0.5)
            readback = read_supply()
        verify_supply(readback, mapping, initial, target)
        measurement = validate_supply_measurement(readback.get("measurement"), mapping["channel"])
        at = datetime.now(timezone(timedelta(hours=8))).isoformat()
        recorded = {**{key: value for key, value in readback.items() if key != "measurement"},
                    "mapping": mapping, "targetVoltage": target,
                    "voltageChanged": changed, "preparedAt": at,
                    "readbackKind": "programmed-setpoints"}
        job["supplyReadback"] = recorded
        job["supplyMeasurement"] = measurement
        manifest["lastSupplyReadback"] = recorded
        manifest["lastSupplyMeasurement"] = measurement
        manifest["events"].append({"at": at, "type": "supply-prepared", "jobId": job["id"],
                                    "voltageSetpoint": target, "currentLimitSetpoint": initial["current"],
                                    "measurement": measurement, "changed": changed})
        store.save(path, manifest)
        return {"batch": store.summary(path, manifest), "job": job, "supplyReadback": recorded,
                "supplyMeasurement": measurement}
