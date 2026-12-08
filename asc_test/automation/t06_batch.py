"""Persistent T06 batch planning; instrument access stays in the existing T06 path."""

import ipaddress
import json
import math
import re
import threading
import shutil
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from asc_test.storage.run_storage import (create_batch_path, resolve_id, iter_runs, request_archive,
                         preflight_storage, sync_batch_groups)

from asc_test.automation.threshold_encoding import THRESHOLD_ENCODING
from asc_test.automation.t06_sampling import SAMPLING_POLICY
from asc_test.automation.t06_campaign import append_campaign_jobs, campaign_config, target_power_register
from asc_test.automation.t06_cooldown import (POLICY as COOLDOWN_POLICY, COMMANDS as COOLDOWN_COMMANDS, applicable as cooldown_applicable,
                          validate_cooldown, ensure_cooldown, require_cooldown_complete, release_cooldown_lease)


BATCH_NAME = re.compile(r"\d{8}_\d{6}_\d{6}_T06_(?:batch|PGA_compare)")
CHILD_NAME = re.compile(r"\d{8}_\d{6}_\d{6}_T06_CH1_baseline")
JOB_NAME = re.compile(r"job_\d{3}")
FIXED_KEYS = ("ch1Ctrl", "glbCtrl0", "glbCtrl1", "pwCtrl")
POWER_SHIFTS = {"pwrCtl": 0, "ampIn": 3, "pga": 6, "sampAmp": 9, "comp": 12}
INPUTS = ((1, 1000), (1, 10000), (1, 100000), (4, 250), (4, 2500), (4, 25000))
VRH_MODES = (0, 2)
PGA_COMPARISON_PROFILE = "pga-comparison-v1"
PGA_COMPARISON_ITEM = "T06_PGA_compare"
RUN_TIMEZONE = timezone(timedelta(hours=8))
_LOCK = threading.RLock()


def _now():
    return datetime.now(RUN_TIMEZONE).isoformat()


def _json(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Invalid T06 batch record: {path.name}")
    return value


def _save(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as output:
        output.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)


def _chip(value):
    if (not isinstance(value, dict)
            or any(type(value.get(key)) is not int or not 0 <= value[key] <= 0xffff for key in FIXED_KEYS)):
        raise ValueError("T06 batch requires CH1_CTRL, GLB_CTRL0, GLB_CTRL1 and PW_CTRL readbacks")
    chip = {key: value[key] for key in FIXED_KEYS}
    if not chip["ch1Ctrl"] & 1 or chip["glbCtrl1"] & 0x0800:
        raise ValueError("Enable chip CH1 and normal sampling before starting a batch")
    return chip


def check_fixed_chip(fixed, actual):
    """PGA, threshold and VRH may vary; power and every other read bit may not."""
    fixed, actual = _chip(fixed), _chip(actual)
    masks = {"ch1Ctrl": 0x00c3, "glbCtrl0": 0xe7ff, "glbCtrl1": 0xffff, "pwCtrl": 0xffff}
    for key, mask in masks.items():
        if (fixed[key] & mask) != (actual[key] & mask):
            raise ValueError(f"Batch fixed {key} changed; restore the original setting before continuing")
    return actual


def check_job_chip(fixed, actual, job, *, configured=False):
    """Allow planned power changes only inside the explicit power-scan phases."""
    fixed, actual = _chip(fixed), _chip(actual)
    power_phase = job.get("phase") in ("power-single", "power-all")
    if not power_phase:
        return check_fixed_chip(fixed, actual)
    # Check every fixed bit using a copy with only the authorized power field
    # normalized. The reserved power bit remains part of the strict check.
    if (fixed["pwCtrl"] ^ actual["pwCtrl"]) & 0x8000:
        raise ValueError("Batch fixed pwCtrl reserved bit changed")
    check_fixed_chip(fixed, {**actual, "pwCtrl": fixed["pwCtrl"]})
    action = job.get("powerAction")
    expected = target_power_register(fixed, job["settings"]["powerLevels"])
    if (not isinstance(action, dict) or action.get("mode") != "set-levels"
            or action.get("mask") != 0x7fff or action.get("targetRegister") != expected):
        raise ValueError("Power phase lacks a valid planned PW_CTRL target")
    if configured and actual["pwCtrl"] != expected:
        raise ValueError("Campaign power readback differs from the saved condition target")
    return actual


def _gain_codes(value):
    if (not isinstance(value, list) or len(value) != 8
            or any(type(code) is not int or not 0 <= code <= 15 for code in value)
            or len(set(value)) != 8):
        raise ValueError("Choose exactly eight distinct PGA codes from 0 to 15")
    return list(value)


def _profile(value):
    if value not in (None, PGA_COMPARISON_PROFILE):
        raise ValueError("Unsupported T06 batch profile")
    return value


def _comparison_codes(value=None):
    if value is not None and (not isinstance(value, list) or len(value) != 16
            or any(type(code) is not int or code != index for index, code in enumerate(value))):
        raise ValueError("PGA comparison requires all sixteen PGA codes in order 0 to 15")
    return list(range(16))


def _connection(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"Missing batch {name} settings")
    ipaddress.ip_address(value.get("ip", ""))
    if type(value.get("port")) is not int or not 1 <= value["port"] <= 65535:
        raise ValueError(f"Invalid batch {name} port")
    return json.loads(json.dumps(value, allow_nan=False))


def _scope(value):
    value = _connection(value, "scope")
    if value.get("memoryDepth") not in (10000, 100000, 1000000) or type(value.get("memoryDepth")) is not int:
        raise ValueError("Invalid batch target sample count")
    channels = value.get("channels")
    if not isinstance(channels, list) or len(channels) != 4:
        raise ValueError("Batch requires settings for scope CH1–CH4")
    for channel, entry in enumerate(channels, 1):
        if not isinstance(entry, dict) or type(entry.get("channel")) is not int or entry["channel"] != channel:
            raise ValueError("Batch scope channels must be ordered CH1–CH4")
        for field in ("scaleVolts", "offsetVolts"):
            number = entry.get(field)
            if type(number) not in (int, float) or not math.isfinite(number) or abs(number) > 1e6:
                raise ValueError(f"Invalid batch CH{channel} {field}")
        if entry["scaleVolts"] <= 0:
            raise ValueError("Batch scope scales must be positive")
    trigger = value.get("trigger")
    if (not isinstance(trigger, dict) or type(trigger.get("sourceChannel")) is not int
            or trigger["sourceChannel"] not in (1, 2, 3, 4) or trigger.get("slope") not in ("rising", "falling")):
        raise ValueError("Invalid batch trigger settings")
    level = trigger.get("levelVolts")
    if level is not None and (type(level) not in (int, float) or not math.isfinite(level) or abs(level) > 1e6):
        raise ValueError("Invalid batch trigger voltage")
    return value


def plan_jobs(gain_codes, fixed_chip, include_zero=False, pruning_policy=None, base_vrh_modes=VRH_MODES,
              *, profile=None):
    comparison = _profile(profile) == PGA_COMPARISON_PROFILE
    gains = _comparison_codes(gain_codes) if comparison else _gain_codes(gain_codes)
    fixed = _chip(fixed_chip)
    if type(include_zero) is not bool:
        raise ValueError("includeZero must be a boolean")
    if (not isinstance(base_vrh_modes, (list, tuple)) or not base_vrh_modes
            or any(type(mode) is not int or mode not in VRH_MODES for mode in base_vrh_modes)
            or len(set(base_vrh_modes)) != len(base_vrh_modes)):
        raise ValueError("Base VRH modes must be a nonempty selection of 0 and 2")
    if comparison and (list(base_vrh_modes) != [0] or include_zero is not False):
        raise ValueError("PGA comparison uses internal VRH and threshold codes 0x01–0xFF")
    power = {key: (fixed["pwCtrl"] >> shift) & 7 for key, shift in POWER_SHIFTS.items()}
    jobs = []
    for vrh in base_vrh_modes:
        for input_index, (amplitude, frequency) in enumerate(((1, 1000),) if comparison else INPUTS, 1):
            for gain in gains:
                index = len(jobs)
                job = {"id": f"job_{index + 1:03d}", "index": index, "inputIndex": input_index,
                             "settings": {"gainCode": gain, "vrhMode": vrh,
                                          "frequencyHz": frequency, "amplitudeVpp": amplitude,
                                          "powerLevels": dict(power)},
                             "firstCode": 0 if include_zero else 1, "lastCode": 255,
                             "status": "planned", "runName": None, "completedCaptures": 0}
                if pruning_policy is not None:
                    from asc_test.automation.t06_pruning import job_pruning
                    decision = job_pruning(job["settings"], pruning_policy)
                    job["pruningDecision"] = decision
                    if decision["skipCondition"]:
                        job.update(status="skipped", skipDecision=decision, skipReason=decision["reason"],
                                   skippedCaptures=job["lastCode"] - job["firstCode"] + 1)
                jobs.append(job)
    return jobs


class BatchStore:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def create(self, command):
        fixed = _chip(command.get("chip"))
        profile = _profile(command.get("profile"))
        comparison = profile == PGA_COMPARISON_PROFILE
        gains = _comparison_codes(command.get("gainCodes")) if comparison else _gain_codes(command.get("gainCodes"))
        include_zero = command.get("includeZero", False)
        if include_zero is not False:
            raise ValueError("New T06 batches scan 0x01–0xFF; code 0x00 is excluded")
        pruning_policy = command.get("pruningPolicy")
        if pruning_policy is not None:
            if not isinstance(pruning_policy, dict):
                raise ValueError("Invalid T06 pruning policy")
            pruning_policy = json.loads(json.dumps(pruning_policy, allow_nan=False))
        if comparison:
            from asc_test.automation.t06_pruning import DEFAULT_PRUNING_POLICY
            if pruning_policy is not None and pruning_policy != DEFAULT_PRUNING_POLICY:
                raise ValueError("PGA comparison uses the documented fixed pruning policy")
            pruning_policy = dict(DEFAULT_PRUNING_POLICY)
            if "campaign" in command:
                raise ValueError("PGA comparison cannot append supply or power stages")
        campaign = campaign_config(command["campaign"]) if "campaign" in command else None
        base_vrh_modes = command.get("baseVrhModes", [0] if campaign is not None or comparison else list(VRH_MODES))
        if campaign is None and not comparison and "baseVrhModes" in command:
            raise ValueError("A custom base VRH selection requires a campaign configuration")
        jobs = plan_jobs(gains, fixed, include_zero, pruning_policy, base_vrh_modes, profile=profile)
        if campaign is not None:
            jobs = append_campaign_jobs(jobs, fixed, campaign, pruning_policy)
        scope = _scope(command.get("scope"))
        generator = _connection(command.get("generator"), "generator")
        if (type(generator.get("channel")) is not int or generator["channel"] not in (1, 2)
                or generator.get("load") not in ("INF", "50")):
            raise ValueError("Invalid batch generator channel or load")
        started = datetime.now(RUN_TIMEZONE)
        test_item = PGA_COMPARISON_ITEM if comparison else "T06_batch"
        batch_id = started.strftime("%Y%m%d_%H%M%S_%f") + "_" + test_item
        manifest = {"schemaVersion": 4 if comparison else 3 if campaign is not None else 2, "testItem": test_item, "id": batch_id,
                    "startedAt": started.isoformat(), "updatedAt": started.isoformat(), "status": "planned",
                    "gainCodes": gains, "vrhModes": list(base_vrh_modes), "includeZero": include_zero,
                    "zeroCodeKind": "special-unconfirmed" if include_zero else "excluded",
                    "firstCode": 0 if include_zero else 1, "lastCode": 255,
                    "thresholdEncoding": THRESHOLD_ENCODING, "samplingPolicy": SAMPLING_POLICY,
                    "fixedChip": fixed, "scope": scope, "generator": generator,
                    "powerPolicy": "read-and-verify-no-write", "supplyPolicy": "do-not-write",
                    "webBuild": str(command.get("build", ""))[:100], "jobs": jobs, "events": []}
        if pruning_policy is not None:
            manifest["pruningPolicy"] = pruning_policy
        if comparison:
            manifest.update(profile=profile, baseVrhModes=[0],
                            inputs=[{"amplitudeVpp": 1, "frequencyHz": 1000}])
        else:
            manifest["cooldownPolicy"] = dict(COOLDOWN_POLICY)
        if campaign is not None:
            manifest.update(campaign=campaign, baseVrhModes=list(base_vrh_modes),
                            powerPolicy="phase-controlled", supplyPolicy="voltage-scan-preserve-current")
        path = create_batch_path(self.root, batch_id, manifest)
        self.save(path, manifest)
        return self.summary(path, manifest)

    def path(self, batch_id):
        if not isinstance(batch_id, str) or not BATCH_NAME.fullmatch(batch_id):
            raise ValueError("Invalid T06 batch id")
        return resolve_id(self.root, batch_id, kind="batch")

    def load(self, batch_id=None, *, profile=None):
        profile = _profile(profile)
        if batch_id is None:
            suffix = PGA_COMPARISON_ITEM if profile == PGA_COMPARISON_PROFILE else "T06_batch"
            candidates = sorted(iter_runs(self.root, kind="batch"), key=lambda item: item[0], reverse=True)
            for candidate_id, candidate in candidates:
                if candidate.is_symlink() or not BATCH_NAME.fullmatch(candidate_id) or not candidate_id.endswith("_" + suffix):
                    continue
                path, manifest = self.load(candidate_id, profile=profile)
                if manifest["status"] != "complete":
                    return path, manifest
            raise ValueError("No interrupted T06 batch was found")
        path = self.path(batch_id)
        manifest = _json(path / "batch.json")
        comparison = manifest.get("schemaVersion") == 4
        expected_item = PGA_COMPARISON_ITEM if comparison else "T06_batch"
        if (manifest.get("id") != batch_id or manifest.get("testItem") != expected_item
                or not batch_id.endswith("_" + expected_item)
                or profile is not None and manifest.get("profile") != profile):
            raise ValueError("Invalid T06 batch manifest")
        schema = manifest.get("schemaVersion", 1)
        if schema not in (1, 2, 3, 4) or schema in (2, 3, 4) and manifest.get("includeZero") is not False:
            raise ValueError("Invalid T06 batch schema or zero-code policy")
        validate_cooldown(manifest)
        if comparison:
            from asc_test.automation.t06_pruning import DEFAULT_PRUNING_POLICY
            if (manifest.get("profile") != PGA_COMPARISON_PROFILE or "campaign" in manifest
                    or manifest.get("baseVrhModes") != [0] or manifest.get("vrhModes") != [0]
                    or manifest.get("inputs") != [{"amplitudeVpp": 1, "frequencyHz": 1000}]
                    or manifest.get("pruningPolicy") != DEFAULT_PRUNING_POLICY):
                raise ValueError("PGA comparison fixed profile changed")
        elif manifest.get("profile") is not None:
            raise ValueError("Unexpected profile in a regular T06 batch")
        campaign = campaign_config(manifest.get("campaign")) if schema == 3 else None
        if schema == 3 and (manifest.get("campaign") != campaign or manifest.get("vrhModes") != manifest.get("baseVrhModes")):
            raise ValueError("T06 campaign configuration changed")
        base_vrh_modes = manifest.get("baseVrhModes") if schema in (3, 4) else VRH_MODES
        expected = plan_jobs(manifest.get("gainCodes"), manifest.get("fixedChip"), manifest.get("includeZero"),
                             manifest.get("pruningPolicy"), base_vrh_modes,
                             profile=PGA_COMPARISON_PROFILE if comparison else None)
        if campaign is not None:
            expected = append_campaign_jobs(expected, manifest["fixedChip"], campaign, manifest.get("pruningPolicy"))
        if (manifest.get("firstCode") != expected[0]["firstCode"] or manifest.get("lastCode") != 255
                or manifest.get("thresholdEncoding") != THRESHOLD_ENCODING
                or manifest.get("samplingPolicy") != SAMPLING_POLICY
                or manifest.get("powerPolicy") != ("phase-controlled" if campaign is not None else "read-and-verify-no-write")
                or manifest.get("supplyPolicy") != ("voltage-scan-preserve-current" if campaign is not None else "do-not-write")):
            raise ValueError("T06 batch fixed policies changed")
        jobs = manifest.get("jobs")
        if not isinstance(jobs, list) or len(jobs) != len(expected):
            raise ValueError("Invalid T06 batch job list")
        for actual, wanted in zip(jobs, expected):
            if (not isinstance(actual, dict)
                    or any(actual.get(key) != wanted[key] for key in ("id", "index", "inputIndex", "settings", "firstCode", "lastCode"))
                    or actual.get("status") not in ("planned", "active", "failed", "aborted", "complete", "skipped")
                    or actual.get("pruningDecision") != wanted.get("pruningDecision")):
                raise ValueError("T06 batch job settings changed")
            if comparison and any(key in actual for key in ("phase", "supplyAction", "powerAction", "executionReady")):
                raise ValueError("PGA comparison cannot contain supply or power phase actions")
            if campaign is not None and any(actual.get(key) != wanted.get(key) for key in (
                    "phase", "supplyAction", "powerAction", "executionReady", "pendingReasons",
                    "diagnosticCondition", "voltagePruningEnabled", "nominalGain", "pruningPolicy")):
                raise ValueError("T06 campaign phase actions changed")
            if wanted["status"] == "skipped":
                if (actual["status"] != "skipped" or actual.get("runName") is not None
                        or actual.get("skipDecision") != wanted["skipDecision"]
                        or actual.get("skipReason") != wanted["skipReason"]
                        or actual.get("completedCaptures") != 0
                        or actual.get("skippedCaptures") != wanted["skippedCaptures"]):
                    raise ValueError("T06 batch condition skip changed")
            elif actual["status"] == "skipped":
                raise ValueError("T06 batch condition cannot be skipped without pruning evidence")
        return path, manifest

    def bind_supply_snapshot(self, batch_id, snapshot):
        """Save the first selected-channel readback; later calls cannot replace it."""
        with _LOCK:
            path, manifest = self.load(batch_id)
            config = manifest.get("campaign")
            mapping = config.get("supply") if isinstance(config, dict) else None
            if not config or not config.get("executionReady") or not mapping:
                raise ValueError("Campaign supply mapping is not ready")
            if not isinstance(snapshot, dict) or not isinstance(snapshot.get("settings"), dict):
                raise ValueError("Campaign supply snapshot is missing")
            settings = snapshot["settings"]
            if (settings.get("channel") != mapping["channel"] or settings.get("output") is not True
                    or type(settings.get("voltage")) not in (int, float)
                    or not math.isfinite(settings["voltage"]) or not 0 <= settings["voltage"] <= 6
                    or type(settings.get("current")) not in (int, float)
                    or not math.isfinite(settings["current"]) or not 0 <= settings["current"] <= 3.2
                    or snapshot.get("mismatches")):
                raise ValueError("Campaign supply must be on with valid voltage and current readback")
            previous = manifest.get("initialSupply")
            if previous is None:
                manifest["initialSupply"] = json.loads(json.dumps(snapshot, allow_nan=False))
                manifest["events"].append({"at": _now(), "type": "initial-supply-readback", "channel": mapping["channel"]})
                self.save(path, manifest)
            return self.summary(path, manifest)

    def save(self, path, manifest):
        manifest["updatedAt"] = _now()
        _save(path / "batch.json", manifest)
        # Group status is a display mirror; failure is explicit so a saved
        # queue never silently presents stale placeholder progress as current.
        sync_batch_groups(path, manifest)

    def archive_checkpoint(self, path, manifest):
        if (manifest.get("status") != "complete" or not manifest.get("jobs")
                or any(job.get("status") not in ("complete", "skipped") for job in manifest["jobs"])):
            return {"state": "deferred", "queued": False, "reason": "campaign-not-complete"}
        try:
            # Clear a prior scheduling failure before enqueueing, so a worker
            # sees the final manifest and successful polling stays idempotent.
            if "archiveRequestError" in manifest:
                manifest.pop("archiveRequestError")
                self.save(path, manifest)
            archive = request_archive(path)
            if isinstance(archive, dict) and archive.get("state") == "error":
                message = str(archive.get("error") or "Could not queue lossless archive")
                manifest["archiveRequestError"] = message
                self.save(path, manifest)
                logging.error("Could not queue T06 batch archive for %s: %s", path, message)
            return archive
        except (OSError, ValueError, RuntimeError) as error:
            manifest["archiveRequestError"] = str(error)
            self.save(path, manifest)
            logging.exception("Could not queue T06 batch archive for %s", path)
            return {"status": "error", "message": str(error)}

    def job(self, manifest, job_id):
        if not isinstance(job_id, str) or not JOB_NAME.fullmatch(job_id):
            raise ValueError("Invalid T06 batch job id")
        for job in manifest["jobs"]:
            if job["id"] == job_id:
                return job
        raise ValueError("T06 batch job was not found")

    def child_path(self, name):
        if not isinstance(name, str) or not CHILD_NAME.fullmatch(name):
            raise ValueError("Invalid T06 child run name")
        return resolve_id(self.root, name, kind="run")

    def check_child(self, manifest, job, name):
        path = self.child_path(name)
        run = _json(path / "run.json")
        if (run.get("runName", name) != name
                or run.get("batchContext") != {"batchId": manifest["id"], "jobId": job["id"]}
                or run.get("testItem") != "T06_CH1_baseline"
                or run.get("thresholdEncoding") != THRESHOLD_ENCODING
                or run.get("firstCode") != job["firstCode"] or run.get("lastCode") != job["lastCode"]
                or not isinstance(run.get("settings"), dict)
                or any(run["settings"].get(key) != value for key, value in job["settings"].items())):
            raise ValueError("Child run does not match its T06 batch job")
        if manifest.get("pruningPolicy") is not None:
            if not isinstance(run.get("pruning"), dict) or run["pruning"].get("policy") != manifest["pruningPolicy"]:
                raise ValueError("Child pruning policy differs from its saved batch plan")
        check_job_chip(manifest["fixedChip"], run.get("initialChip"), job)
        if run.get("configuredChip") is not None:
            check_job_chip(manifest["fixedChip"], run["configuredChip"], job, configured=True)
        captures = run.get("captures")
        if not isinstance(captures, list) or len(captures) > job["lastCode"] - job["firstCode"] + 1:
            raise ValueError("Invalid child capture list")
        return path, run

    def reconcile(self, path, manifest, *, archive=True):
        was_complete = manifest.get("status") == "complete"
        changed = False
        for job in manifest["jobs"]:
            if job["status"] in ("complete", "skipped"):
                continue
            if not job.get("runName") and job["status"] != "planned":
                # A browser can disconnect after child reservation but before linking.
                for candidate_id, candidate in sorted(iter_runs(self.root, kind="run"), key=lambda item: item[0], reverse=True):
                    if candidate.is_symlink() or not (candidate / "run.json").is_file():
                        continue
                    try:
                        run = _json(candidate / "run.json")
                    except (OSError, ValueError):
                        # A damaged unrelated historical run cannot block discovery
                        # of this batch's unbound child. Bound children stay strict.
                        continue
                    if run.get("batchContext") == {"batchId": manifest["id"], "jobId": job["id"]}:
                        self.check_child(manifest, job, candidate_id)
                        job["runName"] = candidate_id
                        changed = True
                        break
            if job.get("runName"):
                _, run = self.check_child(manifest, job, job["runName"])
                completed = len(run["captures"])
                new_status = "complete" if run.get("status") == "complete" else "active" if run.get("status") == "running" else "failed"
                if new_status == "complete":
                    self.verify_complete(manifest, job)
                skipped = sum(entry["lastCode"] - entry["firstCode"] + 1
                              for entry in run.get("pruning", {}).get("skippedRanges", []))
                if (job.get("completedCaptures"), job["status"]) != (completed, new_status):
                    job.update(completedCaptures=completed, skippedCaptures=skipped, status=new_status)
                    changed = True
        if all(job["status"] in ("complete", "skipped") for job in manifest["jobs"]):
            if manifest["status"] != "complete":
                manifest.update(status="complete", endedAt=_now())
                changed = True
        if ensure_cooldown(manifest):
            changed = True
        if changed:
            self.save(path, manifest)
            if archive and not was_complete and manifest["status"] == "complete":
                self.archive_checkpoint(path, manifest)
        return changed

    def verify_complete(self, manifest, job):
        path, run = self.check_child(manifest, job, job.get("runName"))
        if run.get("status") != "complete":
            raise ValueError("Child run is not complete; keep its saved progress and resume it")
        expected_count = job["lastCode"] - job["firstCode"] + 1
        if manifest.get("pruningPolicy") is not None:
            from asc_test.automation.t06_pruning import validate_pruned_completion
            if validate_pruned_completion(run) is False:
                raise ValueError("Child pruning does not account for every skipped threshold")
        elif len(run["captures"]) != expected_count:
            raise ValueError("Child run is not complete; keep its saved progress and resume it")
        from asc_test.automation.t06_baseline import committed_capture
        for code, entry in enumerate(run["captures"], job["firstCode"]):
            verified = committed_capture(path, code, THRESHOLD_ENCODING)
            if (not isinstance(entry, dict) or entry.get("code") != code or verified is None
                    or entry.get("folder") != verified["folder"]):
                raise ValueError("Child run is missing committed raw capture files")
            if manifest.get("pruningPolicy") is not None and (
                    entry.get("pulseCounts") != verified.get("pulseCounts")
                    or entry.get("assessmentStatus") != verified.get("assessmentStatus")):
                raise ValueError("Child pruning evidence differs from its committed capture record")
        return run

    def summary(self, path, manifest):
        jobs = manifest["jobs"]
        completed = [job for job in jobs if job["status"] == "complete"]
        skipped_jobs = [job for job in jobs if job["status"] == "skipped"]
        pending = next((job for job in jobs if job["status"] not in ("complete", "skipped")), None)
        target_points = manifest["scope"]["memoryDepth"]
        def planned_count(job):
            if job["status"] == "skipped":
                return 0
            first_skipped = job.get("pruningDecision", {}).get("firstSkippedThresholdCode") or job["lastCode"] + 1
            return max(0, min(job["lastCode"] + 1, first_skipped) - job["firstCode"])
        remaining = {job["id"]: max(0, planned_count(job) - job.get("completedCaptures", 0))
                     for job in jobs if job["status"] not in ("complete", "skipped")}
        remaining_bytes = sum(remaining[job["id"]]
                              * min(target_points, 4_000_000_000 / job["settings"]["frequencyHz"]) * 152
                              for job in jobs if job["id"] in remaining)
        return {**manifest, **({"cooldownPolicy": dict(COOLDOWN_POLICY)} if cooldown_applicable(manifest) else {}),
                "savedPath": str(path), "totalJobs": len(jobs), "completedJobs": len(completed),
                "skippedJobs": len(skipped_jobs), "resolvedJobs": len(completed) + len(skipped_jobs),
                "plannedCaptures": sum(planned_count(job) for job in jobs),
                "remainingCaptures": sum(remaining.values()),
                "skippedCaptures": sum(job.get("skippedCaptures", 0) for job in jobs),
                "estimatedRemainingRawBytes": math.ceil(remaining_bytes),
                "diskFreeBytes": shutil.disk_usage(path).free,
                "totalCaptures": sum(job["lastCode"] - job["firstCode"] + 1 for job in jobs),
                "completedCaptures": sum(job.get("completedCaptures", 0) for job in jobs),
                "nextJobId": pending["id"] if pending else None}

    def command(self, command):
        if not isinstance(command, dict) or type(command.get("protocol")) is not int or command["protocol"] != 1:
            raise ValueError("Expected T06 batch protocol 1")
        action = command.get("type")
        if action == "create":
            return "created", {"batch": self.create(command)}
        path, manifest = self.load(command.get("batchId"), profile=_profile(command.get("profile")))
        was_complete = manifest.get("status") == "complete"
        # Reconcile and finish-job can both discover the final child. Queue only
        # after this command has made its last durable write, never in between.
        self.reconcile(path, manifest, archive=False)
        archive_needed = not was_complete and manifest.get("status") == "complete"
        fields = {}
        if action == "status":
            state = "status"
        elif action == "comparison-report":
            if manifest.get("profile") != PGA_COMPARISON_PROFILE:
                raise ValueError("Comparison reports require a PGA comparison queue")
            from asc_test.analysis.t06_pga_report import write_comparison_report
            fields["report"] = write_comparison_report(self.root, path, manifest)
            state = "comparison-report"
        elif action == "abort":
            manifest.update(status="aborted", message=str(command.get("message") or "Stopped by user")[:500])
            pending = next((job for job in manifest["jobs"] if job["status"] not in ("complete", "skipped")), None)
            if pending is not None:
                pending["lastInterruption"] = {"at": _now(), "message": manifest["message"],
                    "phase": pending.get("phase", "waveform"),
                    "supplyReadback": pending.get("supplyReadback"),
                    "functionalPass": None, "note": "interrupted-condition-not-classified-as-normal"}
            manifest["events"].append({"at": _now(), "type": "aborted", "message": manifest["message"]})
            if cooldown_applicable(manifest) and manifest.get("cooldown", {}).get("state") == "resting":
                manifest["cooldown"]["state"] = "pending"
                manifest["cooldown"]["interruptedAt"] = _now()
                manifest["events"].append({"at": _now(), "type": "cooldown-interrupted", "afterCompletedJobs": manifest["cooldown"]["afterCompletedJobs"]})
            state = "aborted"
            self.save(path, manifest)
        elif action in ("reserve-job", "link-job", "finish-job"):
            save_needed = True
            job = self.job(manifest, command.get("jobId"))
            pending = next((entry for entry in manifest["jobs"] if entry["status"] not in ("complete", "skipped")), None)
            already_linked = action == "link-job" and job.get("runName") == command.get("runName")
            if action != "finish-job" and not already_linked and (pending is None or job["id"] != pending["id"]):
                raise ValueError("T06 batch jobs must run in their saved order")
            if action == "reserve-job":
                require_cooldown_complete(manifest)
                check_job_chip(manifest["fixedChip"], command.get("chip"), job)
                if job.get("phase") in ("supply", "power-single", "power-all") and not job.get("executionReady"):
                    raise ValueError("Campaign supply mapping must be confirmed before acquisition")
                if "referenceAcknowledged" in command and command["referenceAcknowledged"] is not True:
                    raise ValueError("Confirm the reference fixture before reserving a condition")
                if job["settings"]["vrhMode"] == 2:
                    voltage = command.get("externalReferenceVolts")
                    if (command.get("referenceAcknowledged") is not True or type(voltage) not in (int, float)
                            or not math.isfinite(voltage) or voltage <= 0):
                        raise ValueError("External VRH requires fixture confirmation and its declared reference voltage")
                if command.get("referenceAcknowledged") is True:
                    job["referenceConfirmation"] = {"at": _now(), "vrhMode": job["settings"]["vrhMode"],
                                                     "declaredExternalReferenceVolts": command.get("externalReferenceVolts")
                                                         if job["settings"]["vrhMode"] == 2 else None,
                                                     "voltageSource": "operator-declared-not-measured"}
                job["status"] = "active"
                manifest["status"] = "running"
                # The interruption stays in events/lastInterruption. It must
                # not remain the current error after a successful reservation.
                manifest.pop("message", None)
                manifest.pop("endedAt", None)
                manifest["events"].append({"at": _now(), "type": "job-reserved", "jobId": job["id"]})
                fields.update(job=job, batchContext={"batchId": manifest["id"], "jobId": job["id"]},
                              fixedChip=manifest["fixedChip"], scope=manifest["scope"], generator=manifest["generator"])
                state = "job-reserved"
            elif action == "link-job":
                name = command.get("runName")
                self.check_child(manifest, job, name)
                if job.get("runName") and job["runName"] != name:
                    raise ValueError("Batch job already has a different child run; resume it")
                job["runName"] = name
                state = "job-linked"
            else:
                run = self.verify_complete(manifest, job)
                if job["status"] == "complete" and job.get("completedCaptures") == len(run["captures"]):
                    save_needed = False
                else:
                    job.update(status="complete", completedCaptures=len(run["captures"]), endedAt=_now())
                    if all(entry["status"] in ("complete", "skipped") for entry in manifest["jobs"]):
                        manifest.update(status="complete", endedAt=_now())
                        archive_needed = True
                state = "job-finished"
                save_needed = ensure_cooldown(manifest) or save_needed
            if save_needed:
                self.save(path, manifest)
        else:
            raise ValueError("Unsupported T06 batch command")
        retry_archive = bool(manifest.get("archiveRequestError")) and action in ("status", "finish-job")
        if manifest["status"] == "complete" and (archive_needed or retry_archive or action == "comparison-report"):
            fields["archive"] = self.archive_checkpoint(path, manifest)
        return state, {"batch": self.summary(path, manifest), **fields}


def validate_batch_child(root, context, chip, settings, first_code, last_code):
    """Validate a child start before any instrument operation; return its fixed plan."""
    if not isinstance(context, dict) or set(context) != {"batchId", "jobId"}:
        raise ValueError("Invalid T06 batch context")
    with _LOCK:
        store = BatchStore(root)
        path, manifest = store.load(context["batchId"])
        store.reconcile(path, manifest)
        require_cooldown_complete(manifest)
        job = store.job(manifest, context["jobId"])
        pending = next((entry for entry in manifest["jobs"] if entry["status"] not in ("complete", "skipped")), None)
        if pending is None or pending["id"] != job["id"] or job["status"] not in ("active", "failed", "aborted"):
            raise ValueError("T06 batch job must be reserved before instrument setup")
        check_job_chip(manifest["fixedChip"], chip, job)
        if (first_code != job["firstCode"] or last_code != job["lastCode"] or not isinstance(settings, dict)
                or any(settings.get(key) != value for key, value in job["settings"].items())):
            raise ValueError("T06 child settings differ from the saved batch plan")
        return {"batch": store.summary(path, manifest), "job": dict(job)}


def register_batch_child(root, context, run_name):
    """Optional server-side binding closes the browser-disconnect reservation gap."""
    with _LOCK:
        return BatchStore(root).command({"type": "link-job", "protocol": 1,
                                        **context, "runName": run_name})[1]


def serve_t06_batch(client, bridge, prepare_job=None, cooldown=None):
    store = BatchStore(bridge.runs_directory)
    try:
        client.connection.settimeout(30)
        while True:
            opcode, payload = client.read_frame()
            if opcode == 8:
                return
            if opcode == 9:
                client.send_frame(10, payload)
                continue
            if opcode != 1:
                continue
            try:
                command = json.loads(payload.decode("utf-8"))
                with _LOCK:
                    if isinstance(command, dict) and command.get("type") == "prepare-job":
                        preflight_storage(store.root)
                        if prepare_job is None:
                            raise ValueError("Campaign supply preparation is unavailable; restart the updated bridge")
                        preparation_path, preparation_manifest = store.load(command.get("batchId"))
                        store.reconcile(preparation_path, preparation_manifest)
                        require_cooldown_complete(preparation_manifest)
                        state, fields = "job-prepared", prepare_job(store, command)
                    elif isinstance(command, dict) and command.get("type") in COOLDOWN_COMMANDS:
                        if cooldown is None:
                            raise ValueError("Campaign cooldown is unavailable; restart the updated bridge")
                        state, fields = cooldown(store, command)
                    else:
                        state, fields = store.command(command)
                        if isinstance(command, dict) and command.get("type") == "abort":
                            release_cooldown_lease(bridge, fields["batch"]["id"])
                client.send_json({"type": "t06-batch", "state": state, **fields})
            except (OSError, RuntimeError, ValueError, TypeError, KeyError) as error:
                client.send_json({"type": "t06-batch", "state": "error", "message": str(error) or type(error).__name__})
    except (OSError, EOFError):
        return
    finally:
        client.close()
