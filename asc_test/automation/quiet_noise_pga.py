"""Sixteen-gain VOUT campaigns; BLE gain writes remain browser-owned.

Only a complete sweep plus verified original-chip readback permits archiving.
Loss of the browser cannot restore BLE registers, and is recorded honestly.
"""
from __future__ import annotations

import csv
import io
import math
import os
from pathlib import Path
import time

from asc_test.automation.quiet_noise import (CAPABILITIES, PROTOCOL, QUIET_TIMEZONE, SESSION_TIMEOUT_SECONDS,
                         QuietNoiseRun, _chip, _derived_settings, _interpretation, _now, _input_stimulus, _monitor_metadata,
                         _requested_timebase, _verify_timebase_readback)
from datetime import datetime
from asc_test.storage.run_storage import create_run_path, request_archive
from asc_test.automation.t06_baseline import PGA_GAINS, receive, write_json

GAIN_MASK = 0x003c


def validate_pga_sweep(value, settings):
    if settings.get("measurementMode") != "vout":
        raise ValueError("PGA sweep supports VOUT measurements only")
    if not isinstance(value, dict):
        raise ValueError("Missing PGA sweep settings")
    codes = value.get("gainCodes")
    if (not isinstance(codes, list) or len(codes) != 16
            or any(type(code) is not int for code in codes) or codes != list(range(16))):
        raise ValueError("PGA sweep gainCodes must be the ordered codes 0 through 15")
    settle = value.get("settleSeconds", 1)
    if type(settle) not in (int, float) or not math.isfinite(settle) or not 0 <= settle <= 30:
        raise ValueError("PGA settling seconds must be finite in 0..30")
    return {"gainCodes": list(codes), "settleSeconds": float(settle)}


def _gain_chip(value, original, settings, gain_code):
    actual = _chip(value, original["chipChannel"], settings)
    expected = {**original, "ch1Ctrl": (original["ch1Ctrl"] & ~GAIN_MASK) | (gain_code << 2)}
    if actual != expected:
        raise ValueError("PGA readback differs from the planned gain or another chip setting changed")
    return actual


def _restoration(value, original, settings):
    if not isinstance(value, dict):
        return {"status": "unknown", "message": "No original-PGA restoration proof received"}
    status = value.get("status")
    if status == "restored":
        if _chip(value.get("chip"), original["chipChannel"], settings) != original:
            raise ValueError("Restored chip readback does not match the original configuration")
        return {"status": "restored", "chip": dict(original), "verifiedAt": _now(),
                "verificationSource": "browser BLE register readback"}
    if status not in ("failed", "disconnected", "unknown", "not-attempted"):
        raise ValueError("Invalid PGA restoration status")
    return {"status": status, "message": str(value.get("message", ""))[:2000]}


class PgaNoiseCampaign:
    def __init__(self, root, command, chip, settings, bridge_build):
        self.original = dict(chip)
        self.settings = settings
        self.plan = validate_pga_sweep(command["pgaSweep"], settings)
        self.command = command
        self.build = bridge_build
        self.child = None
        self.root = Path(root)
        self.run_name = datetime.now(QUIET_TIMEZONE).strftime("%Y%m%d_%H%M%S_%f") + "_PGA16_VDIFF"
        self.manifest = {"version": 1, "testItem": "quiet_noise_pga", "protocol": PROTOCOL,
            "runName": self.run_name, "startedAt": _now(), "status": "running",
            "chipChannel": chip["chipChannel"], "initialChip": self.original,
            "settings": _derived_settings(chip), "noiseSettings": settings,
            "measurementMode": "vout", "measurementInterpretation": _interpretation(settings),
            "inputStimulus": _input_stimulus(settings),
            "requestedScope": command["scope"], "operatorConfirmation": command["operatorConfirmation"],
            "webBuild": str(command.get("webBuild", ""))[:100], "bridgeBuild": bridge_build,
            "pgaSweep": {**self.plan, "completedGains": 0, "totalGains": 16, "currentGainCode": None,
                         "results": [], "restoration": {"status": "not-attempted"}, "status": "running"},
            "chipWriteAttempted": False, "chipModified": False,
            "chipModificationMeaning": "Historical gain-write verification; null means a browser-side write may have occurred before proof reached the bridge",
            "generatorModified": False, "supplyModified": False,
            "continuousObservation": False, "unknownBetweenWindows": True,
            "comparisonNote": "VDIFF waveform comparison under the same user-supplied periodic input. Compare waveform shape and repeated records; use matched nominal gains for ordinary/low-noise mode comparisons. No intrinsic-noise ranking inferred"}
        self.manifest.update(_monitor_metadata(command))
        if "monitorPreparation" in self.manifest:
            self.manifest["initialChipBeforeMonitor"] = self.manifest["monitorPreparation"]["initialChip"]
            self.manifest["initialChipMeaning"] = "Prepared monitor baseline; PGA restoration keeps TOUT and T_SAMP_PD=1 enabled"
        self.path = create_run_path(root, self.run_name, self.manifest)
        self.marker = self.path / "INCOMPLETE.txt"
        self.marker.write_text("PGA VOUT campaign incomplete or original PGA restoration unverified; see run.json.\n", encoding="utf-8")
        (self.path / "README_文件说明.txt").write_text(
            "16档PGA VDIFF工作波形自动采集\n\n"
            "输入由用户自行设置并保持，例如发生器1 Vpp、1 kHz；程序不会调整信号源。\n"
            "填写的发生器幅值和频率是用户声明，芯片实际输入以保存的P/N波形为准。\n"
            "示波器CH1=P、CH2=N、CH3=VOUT。芯片通道见run.json。\n"
            "网页可在开始前设置并回读VDIFF监控与T_SAMP_PD=1；具体前后值见monitorPreparation。\n"
            "采集期间只切换所选通道PGA_GAIN位；输入源、阈值、供电保持原值。\n"
            "结束后恢复原PGA；自动准备的监控模式保持开启，不恢复为T_SAMP_PD=0。\n"
            "每档一个子目录，各条记录保存三路完整RAW、分析、设置与可用截图。\n"
            "每档按设置次数重复采集（网页默认3次），保留每次VDIFF波形和对应统计，不合并成单次采集。\n"
            "summary.csv逐档列出VDIFF均值、总AC RMS、记录内AC RMS、记录间均值变化和周期重复性。\n"
            "RMS描述工作波形变化；不自动把不同增益按数值大小排名，不把结果标成芯片本底噪声。\n"
            "必须16档全部完成且原PGA恢复回读验证后才排队整轮归档；子组不单独归档。\n"
            "停止、失败、网页断连均保留已有原件；断连时后端无法自行恢复芯片BLE寄存器。\n", encoding="utf-8")
        self.save()

    @property
    def sweep(self):
        return self.manifest["pgaSweep"]

    def save(self):
        write_json(self.path / "run.json", self.manifest)
        write_json(self.path / "summary.json", {"runName": self.run_name, "status": self.manifest["status"],
                   "measurementMode": "vout", "noiseSettings": self.settings, "pgaSweep": self.sweep,
                   "inputStimulus": self.manifest["inputStimulus"],
                   **({"monitorPreparation": self.manifest["monitorPreparation"],
                       "monitorConfiguredBeforeCapture": True} if "monitorPreparation" in self.manifest else {}),
                   "comparisonNote": self.manifest["comparisonNote"]})
        rows = self.sweep["results"]
        output = io.StringIO(newline="")
        fields = ["gainCode", "nominalGain", "status", "completedBlocks", "meanVolts", "acRmsVolts",
                  "withinBlockAcRmsVolts", "betweenBlockMeanRmsVolts", "rawVppVolts", "withinPhaseRmsVolts",
                  "scopeModeNormal", "folder"]
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
        writer.writeheader(); writer.writerows(rows)
        temporary = self.path / "summary.csv.tmp"
        with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
            stream.write(output.getvalue()); stream.flush(); os.fsync(stream.fileno())
        temporary.replace(self.path / "summary.csv")

    def start_gain(self, code, chip):
        completed = self.sweep["completedGains"]
        if self.child is not None or completed >= 16:
            raise ValueError("Finish the active PGA group before starting the next")
        if type(code) is not int or code != self.plan["gainCodes"][completed]:
            raise ValueError("PGA groups must follow the planned code order without skipping or replay")
        actual = _gain_chip(chip, self.original, self.settings, code)
        folder = self.path / (f"第{completed + 1:03d}档_PGA{code:02X}_{PGA_GAINS[code]:.6g}倍")
        context = {"runName": self.run_name, "gainCode": code, "ordinal": completed + 1,
                   "totalGains": 16, "archivePolicy": "parent-only-after-all-gains-and-restoration"}
        self.child = QuietNoiseRun(self.root, self.command, actual, self.settings, self.build,
                                   path=folder, batch_context=context)
        self.child.manifest.update(scopeReadback=self.manifest["scopeReadback"],
                                   scopeSetup=self.manifest["scopeSetup"],
                                   scopeMeasurementPolicy=self.manifest["scopeMeasurementPolicy"])
        self.child.save()
        self.sweep["currentGainCode"] = code
        self.manifest["chipWriteAttempted"] = True
        self.manifest["chipModified"] = True
        self.save()

    def finish_gain(self):
        if self.child is None:
            raise ValueError("No active PGA group")
        self.child.end("complete", queue_archive=False)
        summary = self.child.manifest["summary"]
        voltage = summary["signals"]["vout"]
        code = self.sweep["currentGainCode"]
        row = {"gainCode": code, "nominalGain": PGA_GAINS[code], "status": "complete",
               "folder": self.child.path.name, "completedBlocks": len(self.child.manifest["captures"]),
               "summary": summary, "scopeModeNormal": summary.get("scopeModeNormal"),
               "withinPhaseRmsVolts": summary.get("voutRepeatability", {}).get("withinPhaseRmsVolts"),
               **{key: voltage.get(key) for key in ("meanVolts", "acRmsVolts", "withinBlockAcRmsVolts",
                                                    "betweenBlockMeanRmsVolts", "rawVppVolts")}}
        row["blockResults"] = [{"index": index, "meanVolts": analysis["signals"]["vout"]["meanVolts"],
             "acRmsVolts": analysis["signals"]["vout"]["acRmsVolts"],
             "rawVppVolts": analysis["signals"]["vout"]["rawVppVolts"],
             "preview": analysis["vdiffPreview"]} for index, analysis in enumerate(self.child.analyses, 1)]
        row["previews"] = [{"index": item["index"], **item["preview"]} for item in row["blockResults"]]
        self.sweep["results"].append(row)
        self.sweep["completedGains"] += 1
        self.sweep["currentGainCode"] = None
        self.child = None
        self.save()

    def end(self, status, restoration=None, message=None):
        proof = _restoration(restoration, self.original, self.settings)
        if status == "complete" and (self.child is not None or self.sweep["completedGains"] != 16
                                     or proof["status"] != "restored"):
            raise ValueError("PGA campaign requires all16 complete groups and verified original configuration restoration")
        if self.child is not None and self.child.manifest["status"] == "running":
            self.child.end("aborted" if status == "aborted" else "failed", message, queue_archive=False)
        # The browser writes before gain-start. Failure in that first write or
        # readback can therefore reach abort without a verified group. A restore
        # report proves an attempt, not that the earlier gain actually changed.
        if proof["status"] in ("restored", "failed", "disconnected"):
            self.manifest["chipWriteAttempted"] = True
        elif proof["status"] == "unknown" and self.manifest["chipWriteAttempted"] is False:
            self.manifest["chipWriteAttempted"] = None
        if proof["status"] != "not-attempted" and self.manifest["chipModified"] is False:
            self.manifest["chipModified"] = None
        self.manifest["finalChipState"] = "original-verified" if proof["status"] == "restored" else "unverified"
        self.sweep.update(status=status, restoration=proof)
        self.manifest.update(status=status, endedAt=_now())
        if message:
            self.manifest["message"] = str(message)[:2000]
        self.save()
        if status != "complete":
            return
        self.marker.unlink(missing_ok=True)
        try:
            archive = request_archive(self.path)
            if isinstance(archive, dict) and archive.get("state", archive.get("status")) in ("error", "suspended", "deferred"):
                self.manifest["archiveRequestError"] = str(archive.get("error") or archive.get("message") or archive.get("state") or archive.get("status"))[:2000]
                self.save()
        except Exception as error:
            self.manifest["archiveRequestError"] = str(error)[:2000]
            self.save()


def serve_pga_noise(client, bridge, scope_class, bridge_build, command, chip, settings, channels, trigger, ip, port):
    campaign = scope = None
    operation = "prepare PGA campaign"

    def reply(state, **extra):
        child = campaign.child if campaign else None
        saved = ({"runName": campaign.run_name, "savedPath": str(campaign.path), "chipChannel": chip["chipChannel"],
                  "completed": len(child.manifest["captures"]) if child else 0, "total": settings["blocks"],
                  "settings": settings, "pgaSweep": campaign.sweep,
                  "summary": child.manifest.get("summary") if child else None,
                  "archiveRequestError": campaign.manifest.get("archiveRequestError")} if campaign else {})
        client.send_json({"type": "quiet-noise", "state": state, **CAPABILITIES, **saved, **extra})

    try:
        campaign = PgaNoiseCampaign(bridge.runs_directory, command, chip, settings, bridge_build)
        scope = scope_class(ip, port)
        operation = "configure and verify PGA VOUT scope"
        scale, timebase_source = _requested_timebase(command["scope"], settings)
        setup = {"type": "t06-setup", "channels": channels, "trigger": trigger,
                 "timebaseSeconds": scale, "enabledChannels": [1, 2, 3]}
        result = scope.configure(setup, t06=True)
        if result.get("mismatches") or result.get("settings", {}).get("enabledChannels") != [1, 2, 3]:
            raise ValueError("PGA VOUT scope readback mismatch: " + " | ".join(result.get("mismatches", [])))
        _verify_timebase_readback(result["settings"], scale)
        campaign.manifest.update(scopeReadback=result["settings"], scopeSetup=setup,
            scopeMeasurementPolicy={"sweep": "AUTO", "fullRawRecords": True, "requestedTimebaseSeconds": scale,
                "requestedTimebaseSource": timebase_source,
                "recordsDisjoint": True, "durationSource": "sum of actual RAW timestamp spans, not wall time or requested time"})
        campaign.save()
        reply("ready", scopeReadback=result["settings"])
        while not bridge.stopping.is_set():
            client.connection.settimeout(SESSION_TIMEOUT_SECONDS)
            message = receive(client)
            action = message.get("type")
            if action == "gain-start":
                operation = "verify and settle PGA group"
                campaign.start_gain(message.get("gainCode"), message.get("chip"))
                reply("progress", stage="settling", gainCode=campaign.sweep["currentGainCode"])
                time.sleep(campaign.plan["settleSeconds"])
                reply("gain-ready", gainCode=campaign.sweep["currentGainCode"])
            elif action == "capture":
                if campaign.child is None or type(message.get("index")) is not int:
                    raise ValueError("Start a PGA group before capture(index,chip)")
                operation = f"capture PGA {campaign.sweep['currentGainCode']} block {message['index']}"
                fresh = _gain_chip(message.get("chip"), chip, settings, campaign.sweep["currentGainCode"])
                entry = campaign.child.capture(scope, message["index"], fresh,
                    lambda stage, **extra: reply("progress", stage=stage, **extra))
                reply("block-saved", index=entry["index"], block=entry)
            elif action == "gain-finish":
                operation = "finish PGA group"
                campaign.finish_gain()
                reply("gain-complete")
            elif action == "finish":
                operation = "verify restoration and finish PGA campaign"
                campaign.end("complete", message.get("restoration"))
                reply("complete")
                return
            elif action == "abort":
                operation = "stop PGA campaign"
                campaign.end("aborted", message.get("restoration"), message.get("reason") or "Stopped by user")
                reply("aborted", message=campaign.manifest["message"])
                return
            else:
                raise ValueError("Expected gain-start, capture, gain-finish, finish, or abort")
        raise RuntimeError("Bridge stopping; partial PGA campaign preserved")
    except Exception as error:
        detail = str(error) or type(error).__name__
        if campaign is not None and campaign.manifest["status"] == "running":
            campaign.end("failed", {"status": "unknown", "message": "No verified original-PGA restoration received before failure"}, detail)
        try:
            reply("error", message=detail, operation=operation, rawDataPreserved=campaign is not None)
        except (OSError, ValueError):
            pass
    finally:
        if scope is not None:
            try:
                scope.acquisition({"type": "stop"})
            except Exception:
                pass
