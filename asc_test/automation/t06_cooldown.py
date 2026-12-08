"""Recorded, nonblocking generator-off rests between ordinary T06 conditions."""

import math
import threading
import time
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone


POLICY = {"version": 1, "everyCompletedJobs": 5, "durationSeconds": 120}
COMMANDS = {"cooldown-start", "cooldown-status", "cooldown-finish"}
LEASE_GRACE_SECONDS = 60


def applicable(manifest):
    return manifest.get("testItem") == "T06_batch" and manifest.get("profile") is None


def validate_cooldown(manifest):
    policy = manifest.get("cooldownPolicy")
    if not applicable(manifest):
        if policy is not None or manifest.get("cooldown") is not None:
            raise ValueError("PGA comparison does not use campaign cooldowns")
        return
    if policy is not None and (policy != POLICY or any(type(policy.get(k)) is not int for k in POLICY)):
        raise ValueError("Campaign cooldown policy is fixed at five conditions and 120 seconds")
    rest = manifest.get("cooldown")
    if rest is None:
        return
    if (not isinstance(rest, dict) or rest.get("state") not in ("pending", "resting", "complete")
            or type(rest.get("afterCompletedJobs")) is not int
            or rest["afterCompletedJobs"] <= 0 or rest["afterCompletedJobs"] % 5
            or rest["afterCompletedJobs"] > sum(j.get("status") == "complete" for j in manifest["jobs"])):
        raise ValueError("Invalid campaign cooldown state")
    if rest["state"] in ("resting", "complete"):
        first, last = rest.get("startedAtUnixSeconds"), rest.get("readyAtUnixSeconds")
        if (type(first) not in (int, float) or type(last) not in (int, float)
                or not math.isfinite(first) or not math.isfinite(last)
                or not math.isclose(last - first, 120, rel_tol=0, abs_tol=1e-6)):
            raise ValueError("Invalid campaign cooldown deadline")


def due_count(manifest):
    if not applicable(manifest) or not any(j.get("status") not in ("complete", "skipped") for j in manifest["jobs"]):
        return 0
    complete = sum(j.get("status") == "complete" for j in manifest["jobs"])
    return complete // 5 * 5


def ensure_cooldown(manifest):
    """Materialize an owed boundary when reconciling or mutating a batch."""
    if not applicable(manifest):
        return False
    due = due_count(manifest)
    rest = manifest.get("cooldown")
    if not due or rest and rest["afterCompletedJobs"] >= due:
        return False
    manifest["cooldownPolicy"] = dict(POLICY)
    manifest["cooldown"] = {"afterCompletedJobs": due, "state": "pending"}
    manifest.setdefault("events", []).append({"at": _now(), "type": "cooldown-pending", "afterCompletedJobs": due})
    return True


def require_cooldown_complete(manifest):
    if not applicable(manifest):
        return
    due = due_count(manifest)
    rest = manifest.get("cooldown")
    if due and (not rest or rest["afterCompletedJobs"] < due or rest["state"] != "complete"):
        raise ValueError("Campaign cooldown required: disable the generator and rest for 120 seconds before the next condition")


def cooldown_status(manifest, bridge=None):
    rest = manifest.get("cooldown")
    now = time.time()
    remaining = max(0, math.ceil(rest["readyAtUnixSeconds"] - now)) if rest and rest["state"] == "resting" else 120 if rest and rest["state"] == "pending" else 0
    lease = _leases(bridge).get(manifest["id"]) if bridge is not None else None
    resting = bool(rest and rest["state"] == "resting")
    if resting and lease:
        remaining = max(remaining, math.ceil(max(0, 120 - (time.monotonic() - lease["startedMonotonic"]))))
    return {"serverTimeUnixSeconds": now, "remainingSeconds": remaining, "cooldown": rest,
            "continuityUnverified": resting and lease is None}


def _now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def _leases(bridge):
    if not hasattr(bridge, "t06_cooldown_leases"):
        bridge.t06_cooldown_leases = {}
    return bridge.t06_cooldown_leases


def release_cooldown_lease(bridge, batch_id):
    lease = _leases(bridge).pop(batch_id, None)
    if lease:
        lease["timer"].cancel()
        lease["locks"].close()


def _acquire(bridge):
    locks = ExitStack()
    try:
        for lock in (bridge.scope_control_lock, bridge.generator_control_lock):
            if not lock.acquire(timeout=1):
                raise RuntimeError("Oscilloscope or generator is busy; cooldown cannot start")
            locks.callback(lock.release)
    except BaseException:
        locks.close()
        raise
    return locks


def _install_lease(bridge, batch_id, locks):
    lease = {"locks": locks, "startedMonotonic": time.monotonic()}
    # An abandoned browser cannot lock the instrument controls indefinitely.
    def expire():
        # Serialize timer expiry with endpoint mutations and do not expire a
        # replacement lease created by a later resume of this same batch.
        from asc_test.automation.t06_batch import _LOCK
        with _LOCK:
            if _leases(bridge).get(batch_id) is lease:
                release_cooldown_lease(bridge, batch_id)
    timer = threading.Timer(POLICY["durationSeconds"] + LEASE_GRACE_SECONDS, expire)
    timer.daemon = True
    lease["timer"] = timer
    _leases(bridge)[batch_id] = lease
    timer.start()
    return lease


def cooldown_command(bridge, store, command, generator_class):
    action = command.get("type")
    if type(command.get("protocol")) is not int or command["protocol"] != 1 or action not in COMMANDS:
        raise ValueError("Expected campaign cooldown protocol 1")
    path, manifest = store.load(command.get("batchId"))
    if not applicable(manifest):
        raise ValueError("Cooldown applies only to the large T06 campaign")
    store.reconcile(path, manifest)
    if action == "cooldown-status":
        return "cooldown-status", {"batch": store.summary(path, manifest), "cooldownStatus": cooldown_status(manifest, bridge)}
    rest = manifest.get("cooldown")
    if rest and rest["state"] == "complete":
        return ("cooldown-started" if action == "cooldown-start" else "cooldown-finished"), {
            "batch": store.summary(path, manifest), "cooldownStatus": cooldown_status(manifest, bridge)}
    if not rest:
        raise ValueError("No campaign cooldown is pending")
    lease = _leases(bridge).get(manifest["id"])
    had_lease = lease is not None
    locks = None
    try:
        if not lease:
            locks = _acquire(bridge)
        config = manifest["generator"]
        with closing(generator_class(config["ip"], config["port"])) as generator:
            previous = generator.query(f":OUTPut{config['channel']}:STATe?").upper() if had_lease else None
            if action == "cooldown-finish":
                if not had_lease or rest["state"] != "resting":
                    raise ValueError("Cooldown continuity is unverified; start a fresh confirmed 120-second rest")
                if previous not in ("OFF", "0"):
                    generator.set_output(config["channel"], False)
                    raise RuntimeError("Generator was enabled during cooldown; restart the 120-second rest")
                if time.time() < rest["readyAtUnixSeconds"] or time.monotonic() - lease["startedMonotonic"] < 120:
                    raise ValueError("Campaign cooldown has not completed its full 120 seconds")
                rest.update(state="complete", completedAt=_now(), outputReadback="OFF")
                manifest["events"].append({"at": _now(), "type": "cooldown-complete", "afterCompletedJobs": rest["afterCompletedJobs"], "outputReadback": "OFF"})
                store.save(path, manifest)
                release_cooldown_lease(bridge, manifest["id"])
                return "cooldown-finished", {"batch": store.summary(path, manifest), "cooldownStatus": cooldown_status(manifest, bridge)}
            if generator.set_output(config["channel"], False).upper() not in ("OFF", "0"):
                raise RuntimeError("Generator did not confirm output OFF; cooldown has not started")
        if had_lease and rest["state"] == "resting" and previous in ("OFF", "0"):
            rest["lastOffVerifiedAt"] = _now()
        else:
            if had_lease:
                lease["timer"].cancel()
                locks = lease["locks"]
                _leases(bridge).pop(manifest["id"], None)
            now = time.time()
            rest.update(state="resting", startedAt=_now(), startedAtUnixSeconds=now, readyAtUnixSeconds=now + 120, outputReadback="OFF")
            lease = _install_lease(bridge, manifest["id"], locks)
            locks = None
            manifest["events"].append({"at": _now(), "type": "cooldown-started", "afterCompletedJobs": rest["afterCompletedJobs"], "outputReadback": "OFF", "durationSeconds": 120, "restarted": bool(previous) or had_lease})
        store.save(path, manifest)
        return "cooldown-started", {"batch": store.summary(path, manifest), "cooldownStatus": cooldown_status(manifest, bridge)}
    except (OSError, RuntimeError, ValueError) as error:
        # An early finish is a harmless query, keeping the existing rest lease.
        early = action == "cooldown-finish" and isinstance(error, ValueError) and "full 120 seconds" in str(error)
        if not early:
            release_cooldown_lease(bridge, manifest["id"])
            rest["state"] = "pending"
        manifest["events"].append({"at": _now(), "type": "cooldown-error", "action": action, "message": str(error), "afterCompletedJobs": rest["afterCompletedJobs"]})
        store.save(path, manifest)
        raise
    finally:
        if locks is not None:
            locks.close()
