"""Write a small, human-readable guide only when a new capture folder is made."""
from __future__ import annotations

from collections import Counter
import json
import math
import os
from pathlib import Path

GUIDE_NAME = "README_文件说明.txt"
MAX_GUIDE_BYTES = 6 * 1024
PROJECT_CONFIG_PATH = Path(os.path.abspath(__file__)).parents[2] / "storage-config.json"
PGA_NOMINAL_GAINS = ("1/2", "2/3", "4/5", "1", "4/3", "2", "8/3", "4",
                     "1/4", "1/3", "2/5", "1/2", "2/3", "1", "4/3", "2")
VRH_LABELS = {0: "内部参考(默认)", 1: "内部参考(01)", 2: "外部参考输入", 3: "内部参考输出"}


def _text(value, limit=180):
    value = str(value if value is not None else "未记录").replace("\r", " ").replace("\n", " ")
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        return "未记录"
    return format(value, ".8g")


def _settings(manifest):
    for key in ("settings", "latencySettings", "pgaSettings"):
        if isinstance(manifest.get(key), dict):
            return manifest[key]
    return manifest


def _vrh(value):
    return (str(value) + "=" + VRH_LABELS.get(value, "未定义模式")) if type(value) is int else "未记录"


def _threshold(first, last, encoding):
    if not (type(first) is int and type(last) is int and 0 <= first <= last <= 255):
        return "阈值码范围未记录，查看原始 JSON。"
    result = f"阈值码 0x{first:02X}–0x{last:02X}"
    if encoding in ("code-times-8mv-v2", "code-plus-one-times-8mv-v1"):
        offset = 1 if encoding == "code-plus-one-times-8mv-v1" else 0
        result += f"；标称 {(first + offset) * 8}–{(last + offset) * 8} mV"
    else:
        result += "；编码版本未明确，不能仅凭文件名推断电压"
    return result + "。"


def _example(settings, first, last, encoding):
    gain = settings.get("gainCode")
    gain_text = str(gain) if type(gain) is int else "未记录"
    if type(gain) is int and 0 <= gain < 16:
        gain_text += f"(标称{PGA_NOMINAL_GAINS[gain]}倍)"
    return (f"PGA码={gain_text}；输入设定={_number(settings.get('amplitudeVpp'))} Vpp；"
            f"频率={_number(settings.get('frequencyHz'))} Hz；VRH={_vrh(settings.get('vrhMode'))}。\n" +
            _threshold(first, last, encoding))


def _inside(path, root):
    try:
        path.relative_to(Path(os.path.abspath(root)))
        return True
    except (ValueError, TypeError):
        return False


def _location(path, identity, manifest, kind):
    """Best effort only; local matching authority is read before source parents."""
    candidates = [PROJECT_CONFIG_PATH]
    # These are the already-created target's parents, never unrelated disks.
    candidates += [parent / ".storage-config.json" for parent in (path, *path.parents)]
    config = None
    for candidate in candidates:
        try:
            candidate_config = json.loads(candidate.read_text(encoding="utf-8-sig"))
            if (isinstance(candidate_config, dict) and isinstance(candidate_config.get("sourceRoot"), str)
                    and isinstance(candidate_config.get("archiveRoot"), str)
                    and _inside(path, candidate_config["sourceRoot"])):
                config = candidate_config
                break
        except (OSError, ValueError, TypeError):
            continue
    if config is None:
        return "源数据目录：" + _text(path, 240) + "\n本地压缩目录：未找到匹配的存储配置，以程序当前配置为准。"
    root = Path(os.path.abspath(config["sourceRoot"]))
    relative = path.relative_to(root)
    campaign_name = relative.parts[0] if relative.parts else path.name
    archive = Path(config["archiveRoot"]) / campaign_name / (campaign_name + ".tar.zst")
    return ("源数据目录：" + _text(path, 240) + "\n本轮本地压缩文件：" + _text(archive, 270) +
            "\n整轮全部组完成后统一压缩；暂停/失败保留原始数据等待续测，子条件共享整轮压缩包。固定 TAR+Zstd 等级9，无损；"
            "完整解码和逐文件SHA-256校验通过后才标记 verified。排队/错误/暂停不等于已有完整压缩包。")


def _render(path, identity, manifest, kind):
    if manifest.get("testItem") == "generator_sweep":
        axis = "幅值" if manifest.get("sweepSettings", {}).get("axis") == "amplitude" else "频率"
        return (f"发生器{axis}与脉冲边界扫描\n\n逻辑ID：{_text(identity)}\n"
                "示波器CH1=P、CH2=N、CH3=UP、CH4=DOWN。输入幅值设置指发生器端Vpp，实际差分幅度见P−N波形。\n"
                "run.json保存扫描计划、芯片快照、发生器初值和恢复状态；summary.json及results.csv保存逐点判定和边界区间。\n"
                "每档子目录包含重复记录，每条记录保留四路CH*.csv、analysis.json、capture.json及可用示波器截图。\n"
                "正常性依据事先设置的脉冲数、方向、宽度和扫频每周期计数；采样不足、输入削顶或记录冲突显示无法判定。\n"
                "等步长扫描含固定稳定等待，采集/保存另计时间；首次异常仅界定离散扫描区间。中途停止保留原件。\n"
                "退出时尝试恢复发生器开始前的幅值、频率及输出状态，结果以generatorRestored和restorationError为准。\n\n"
                + _location(path, identity, manifest, kind) + "\n")
    if manifest.get("testItem") == "quiet_noise":
        channel = manifest.get("chipChannel", 1)
        noise = manifest.get("noiseSettings", {})
        working = noise.get("measurementMode") == "working"
        small_signal = noise.get("inputCondition", "small-signal" if working else "quiet") == "small-signal"
        if noise.get("inputCondition") == "periodic-input":
            vout = noise.get("measurementMode") == "vout"
            mapping = "示波器CH1=P、CH2=N、CH3=VOUT/VDIFF；CH4关闭。" if vout else "示波器CH1=P、CH2=N、CH3=UP、CH4=DOWN。"
            return ("VDIFF工作波形采集说明\n\n"
                    f"逻辑ID：{_text(identity)}\n当前目录：{_text(path.name)}\n芯片CH{channel}；{mapping}\n"
                    "周期输入由用户自行设置并保持；程序不会调整发生器，不要求P/N近似相等。\n"
                    f"用户声明发生器幅值：{_text(noise.get('inputAmplitudeVpp'))} Vpp，频率：{_text(noise.get('inputFrequencyHz'))} Hz。\n"
                    "声明值不是芯片引脚实测幅值；实际输入由同步保存的P/N RAW及analysis.json记录。\n"
                    "确认框中的触发电平只是示波器设置，不是输入共模目标。\n"
                    "每条分别保存CH*.csv、capture.json、analysis.json及可用截图；不插值补点。\n"
                    "VDIFF预览为真实RAW按时间分桶保留极值的抽点图；统计仍使用全部RAW。\n"
                    "比较相同输入下不同PGA的工作波形形状、均值、Vpp、AC RMS和重复性；不自动按RMS排名芯片噪声好坏。\n"
                    "多条窗口之间有转存空隙；失败或部分数据原样保留。\n\n"
                    + _location(path, identity, manifest, kind) + "\n")
        if small_signal:
            vout = noise.get("measurementMode") == "vout"
            mapping = "示波器CH1=P、CH2=N、CH3=VOUT；CH4关闭。" if vout else "示波器CH1=P、CH2=N、CH3=UP、CH4=DOWN。"
            return ("小信号工作测试说明\n\n"
                    f"逻辑ID：{_text(identity)}\n当前目录：{_text(path.name)}\n芯片CH{channel}；{mapping}\n"
                    "为维持现有前级的共模偏置，保留小周期输入；这不是零差分安静输入。程序不改变芯片、发生器或供电。\n"
                    f"操作员声明输入频率：{_text(noise.get('inputFrequencyHz'))} Hz；实际输入幅度、共模与波形由本轮P/N RAW及analysis.json记录。\n"
                    "run.json保存设置与确认；summary.json为汇总；每块保存CH*.csv、capture.json、analysis.json及可用截图。所有CSV均为真实RAW，不插值补点。\n"
                    "输入或VOUT的去均值AC RMS包含小信号本身，不能全部称作噪声。\n"
                    + ("正常编码保持T_SAMP_PD=0。重构只在首个事件处用输入锚定一次，之后按事先选定的名义/预设UP、DOWN步长累加；不逐周期重锚、不从本记录拟合步长。\n"
                       "RMSE是总重构误差；平均误差是稳定偏差；周期间误差散布比较至少3个完整周期相同相位的误差变化，含输入源、时基、事件及重构影响，不是芯片本征随机噪声。\n"
                       "没有事件或周期/真实采样点不足时，相关指标明确不可用，RAW仍保留。analysis.json的预览/相位统计是派生分析，不能冒充新增原始样本。\n" if working else
                       "VOUT记录仅描述所选监控状态的总波动；事件记录中的脉冲可能由小输入正常触发，不能直接称误触发。\n")
                    + "多块窗口之间有转存空隙。保存完成不等于性能达标；分析带宽、探头倍率、量程与仪器噪声须记录。\n\n"
                    + _location(path, identity, manifest, kind) + "\n")
        if noise.get("measurementMode", "events") == "vout":
            mode = "正常采样残差信号" if noise.get("voutSamplePd", 1) == 0 else "停止采样更新后的连续监控测试状态"
            return ("零差分下的 VDIFF 波动测试说明\n\n"
                    f"逻辑ID：{_text(identity)}\n当前目录：{_text(path.name)}\n"
                    f"芯片CH{channel}；示波器CH1=VP、CH2=VN、CH3=VOUT；CH4关闭、不要求第四支探头。\n"
                    f"被测状态：{mode}；T_SAMP_PD={noise.get('voutSamplePd', 1)}。\n"
                    "操作员确认P/N处于相同且允许的稳定共模；实测共模与独立的示波器触发电平分别保存。程序不改变发生器或供电。\n"
                    "网页可在开始前设置并回读VDIFF监控与T_SAMP_PD=1；是否自动准备及前后寄存器值以monitorPreparation为准。\n"
                    "run.json保存芯片/示波器及监控选择；summary.json保存汇总。每块目录含CH1.csv、CH2.csv、CH3.csv、capture.json、analysis.json及可用截图。\n"
                    "每条分别计算VDIFF均值、减去该条均值后的AC RMS和原始Vpp；多条另列记录内AC RMS与记录间均值变化，不把直流电平当成噪声。\n"
                    "保留完整RAW及VDIFF预览；预览抽点，统计使用全部真实RAW。网页的零差分测试只采一条，不切换PGA。\n"
                    "不计算周期重复性、UP/DOWN、误触发率、SNR或输入等效本征噪声。\n"
                    "正常残差可能含采样更新/开关尖峰；连续监控改变了工作状态。二者不得混作同一噪声指标。\n"
                    "波动包含输入源、芯片监控通路、探头及示波器；带宽、耦合、量程和测量底噪须单独记录。\n"
                    "分块窗口之间有空隙；完全平线表示未分辨变化，不证明噪声为零。失败或部分数据保留，不混作完成。\n\n"
                    + _location(path, identity, manifest, kind) + "\n")
        return ("静态噪声与背景事件测试说明\n\n"
                f"逻辑ID：{_text(identity)}\n当前目录：{_text(path.name)}\n"
                f"芯片CH{channel}；示波器CH1/CH2为VP/VN，CH3/CH4为UP/DOWN。\n"
                "不接VOUT。操作员手动确认P/N为同一允许共模、零差分；程序不自动短接输入或改变信号源。\n"
                "这是多次非连续RAW窗口。只有实际保存并验证的采样区间计入观察时间，转存间隙未知，不是连续墙钟观察。\n"
                "run.json为当前状态和芯片/示波器设定快照；summary.json为汇总分析。\n"
                "第001块_静态输入等子目录保存每块CH1.csv–CH4.csv、capture.json、analysis.json及可用的scope.jpg。\n"
                "输入AC RMS含信号源、探头、示波器和芯片输入节点扰动，不能直接称芯片本底噪声或SNR。\n"
                "UP/DOWN计数是采样窗口内检测候选；脉宽/时间分辨率不足时事件率不可靠，0事件不等于0噪声。\n"
                "同一码与设置的每块分别保存，不扫阈值；部分/失败数据保留，不混作完成。\n\n"
                + _location(path, identity, manifest, kind) + "\n")
    jobs = [item for item in manifest.get("jobs", []) if isinstance(item, dict)] if isinstance(manifest.get("jobs"), list) else []
    settings = _settings(manifest)
    encoding = manifest.get("thresholdEncoding")
    placeholder = (manifest.get("physicalLayout") == "simple-groups-v2"
                   and str(identity).startswith("job_"))
    lines = ["自动化数据文件夹说明", "", "一、这是什么文件夹",
             "类型：" + {"batch": "整轮自动化任务", "run": "一个采集条件/单次自动化任务", "manual": "手动或其他测试"}.get(kind, _text(kind)),
             "逻辑ID：" + _text(identity), "当前目录名：" + _text(path.name),
             "逻辑ID是程序续测和关联的稳定编号；目录名是便于人看的设定摘要，二者可以不同。",
             "本说明只在新建目录时写入，是计划快照；进度看 group.json，权威计划/记录看 batch.json/run.json。", ""]
    if placeholder:
        lines += ["这是预建的计划组，逻辑ID是job条件编号，不代表已有采集运行。",
                  "新建时状态：" + _text(manifest.get("status")) + "；计划时间：" + _text(manifest.get("plannedAt")),
                  "已跳过组只保留说明与group.json中的原因；未采组没有波形不是漏存。实际runName在开始采集后绑定。"]
    if kind == "batch":
        counts = Counter(str(item.get("status", "未记录")) for item in jobs)
        vrhs = sorted({item.get("settings", {}).get("vrhMode") for item in jobs
                       if isinstance(item.get("settings"), dict) and type(item["settings"].get("vrhMode")) is int})
        lines += ["二、本轮计划（新建时快照）",
                  f"jobs清单共 {len(jobs)} 个条件；已完成 {counts['complete']}；已跳过 {counts['skipped']}；计划待测 {counts['planned']}；其他状态 {len(jobs) - counts['complete'] - counts['skipped'] - counts['planned']}。",
                  "清单VRH模式：" + ("；".join(_vrh(value) for value in vrhs) if vrhs else "未记录"),
                  "planned=安排但未采；complete=该条件按采集规则完成；skipped=按规则未采，不能当作测量值或零脉冲。",
                  "每个计划条件预建一个直接子文件夹，包括跳过条件；目录存在不等于已采。78组计划就有78个组目录。",
                  "完成的条件也可能包含跳过阈值；保存数量看 captures/completedCaptures 与 skippedRanges/skippedCaptures。"]
        if jobs:
            job = jobs[0]
            lines += ["本轮首个计划条件示例（并非已采到的证明）：" + _text(job.get("id")),
                      _example(job.get("settings") if isinstance(job.get("settings"), dict) else {},
                               job.get("firstCode"), job.get("lastCode"), encoding)]
    else:
        context = manifest.get("batchContext")
        lines += ["二、本条件设定（新建时快照）", _example(settings, manifest.get("firstCode"), manifest.get("lastCode"), encoding)]
        channel = manifest.get("chipChannel", 1)
        lines += [f"ASC被测通道：CH{channel}；示波器CH1/CH2=AIN{channel}P/N，CH3/CH4=AIN{channel}UP/DP。",
                  "示波器CH编号与ASC芯片通道不同；chip.ch1Ctrl是兼容字段别名，实际目标看chipChannel。"]
        if isinstance(context, dict):
            lines += ["所属整轮ID：" + _text(context.get("batchId")) + "；条件ID：" + _text(context.get("jobId"))]
    lines += ["", "三、目录的三个层级",
              "bigtest（大自动化时间目录）/：一整轮自动化；不同轮次分开。",
              "  第001组_条件摘要/：直接子目录，固定PGA、输入/频率、VRH及阶段电源/偏置设置。",
              "    code_08_0064mV/：一个阈值的源数据；08是十六进制码，0064mV是标称标签。",
              "旧轮次若已有 conditions/ 层仍保留原布局，不会自动搬迁或改名。",
              "预建组目录中的时间是建计划时间；真正开始/结束时间看 group.json 的 actualStartedAt/actualEndedAt 或 run.json。",
              "单独启动的扫阈值任务可直接在本目录下放 code_*；手动测试可用实际采集文件布局。", "",
              "四、名字怎么读",
              "新目录：2026-11-30_13-30-00_T06大测试_78组_内部VRH，就是该时刻创建的78组内部参考大测试。",
              "第001组_2026-11-30_13-30_PGA3码1倍_输入1Vpp_1kHz_内部VRH_阈值01-FF：第1组、计划时间、标称1倍、输入幅频、参考与阈值范围。",
              "供电3V=该阶段设定电压；输入运放50%_其余100%=只改变输入运放偏置；五项偏置200%=五项一起设200%。",
              "YYYYMMDD_HHMMSS_ffffff=年月日_时分秒_微秒；PGA后数字是寄存器码，PGA0-7是范围，不是0到7倍。",
              "IN=发生器设定幅值，Vpp=峰峰值；F=频率，Hz/kHz/MHz带单位。实际芯片输入看CH1/CH2和仪器回读。",
              "TH01-FF=十六进制阈值码范围；NOM8-2040mV=标称换算范围。TH/NOM均不是外部实测触发电压。",
              "code目录的mV标签也不是测得阈值；以thresholdEncoding解释编码，实际阈值由波形/assessment推导。",
              "VRHint=内部默认；VRHint01=内部01；VRHext=外部输入；VRHout=内部参考输出。外部参考实际电压看回读/确认记录。",
              "目录长度有限时可省略部分标签；完整设置始终保存在JSON。",
              "偏置50%/100%等是五项偏置电流控制的寄存器设定比例，不是芯片实测功耗；测得电压/电流另看supplyMeasurement等记录。",
              "PGA标称增益（码→倍数；实际增益需要测量）：",
              "0→1/2，1→2/3，2→4/5，3→1，4→4/3，5→2，6→8/3，7→4；",
              "8→1/4，9→1/3，10→2/5，11→1/2，12→2/3，13→1，14→4/3，15→2。", "",
              "五、文件看什么",
              "batch.json：整轮jobs计划、状态、跳过原因及条件关联；run.json：本条件设置、captures及采集/跳过状态。",
              "group.json：当前组状态/已采数量/跳过原因的动态摘要；planStatus是批次状态快照，actualStatus看实际运行。.condition.json绑定预建组与job。",
              ".storage.json：逻辑ID、所属轮次和存储布局；源根目录.storage-config.json/.storage-index.json：存储配置和位置索引。",
              "CH1.csv–CH4.csv：真实波形；scope.jpg：真实截图。当前默认允许缺图，记录missing后仍可完成；写盘失败仍暂停。每次任务策略看captureSavePolicy。",
              "capture.json：仪器/采样/文件信息；assessment.json：分析结果和质量判断；sampling_check.json：有执行时的采样检查。",
              "retry_attempts/及重试/partial文件：失败尝试或未完成片段，保留排错；不能混入成功波形统计。",
              "报告/功耗记录只在相应功能实际生成后存在。没有文件不能视为已采；无脉冲也不等于没有保存波形。", "",
              "六、源数据和压缩包", _location(path, identity, manifest, kind), ""]
    content = "\n".join(lines)
    if len(content.encode("utf-8")) > MAX_GUIDE_BYTES:
        raise ValueError("Folder guide exceeds its 6 KiB limit")
    return content


def write_folder_guide(path, identity, manifest, kind):
    """Create README exclusively; caller must supply a newly-created directory.

    Existing README content is never overwritten. No source files are scanned,
    moved or altered, and no directory is created by this helper.
    """
    path = Path(os.path.abspath(path))
    if not isinstance(manifest, dict):
        raise TypeError("Folder guide manifest must be a dictionary")
    target = path / GUIDE_NAME
    content = _render(path, identity, manifest, kind)
    try:
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        return None
    return target
