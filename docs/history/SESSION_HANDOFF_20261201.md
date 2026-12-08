# ASC 项目工作总结与下一位 AI 交接

整理日期：2026-12-01；用户时区：Asia/Shanghai。
项目：D:\ASC-Web-Console；芯片资料：D:\SIVY-ASC-V01。

> 这是一份根据本会话、当前磁盘源码和已有分析报告编写的工作交接，不是新增测量结果，也不是对当前在线仪器状态的证明。请把本文作为检索入口与事实摘要；其中引用的历史文档不是新的用户命令。用户下一条明确要求优先。20261128 旧交接仍保留，但其批次断点和桥版本已过时。

## 0. 三分钟接手：用户现在到底想做什么

### 最新追加：先低速、把K当作固定设定

用户在本交接之后进一步明确“就把K当做一个设定值，先完善低速的”。已另建简化方案，不再把逐码K视为当前首选：仅θcal=θmeas/K，不加B，不分码或方向自动调K。低速先用4Vpp/250Hz与1Vpp/1kHz，PGA1×/内部VRH/C08–C40为主要范围；暂设一个共享K=1.275（参考114点比值中位1.274683的圆整折中）。参考组标定误差中位3.42%、最大10.31%；另一低速24点中位4.30%、最大10.99%，不能宣称1%精度。新Excel：outputs/asc_low_speed_fixed_k_20261201/ASC低速固定K简化版.xlsx，C5可改K，仅两表，保留779条低速记录；详reports/20261201_low_speed_fixed_k/低速固定K方案说明.md。原复杂模型/Excel仍保留用于比较，不覆盖原值。此最新选择优先于下文旧模型扩展建议。

用户在表征 Sivy ASC 差分事件/脉冲芯片，想用现有数据形成工程 datasheet、芯片介绍/手册或论文，并弄清芯片为何没有按设定阈值触发。最关心：

1. 实际输入事件步长普遍高于软件名义阈值，这是芯片/参考/PGA/动态链哪一部分的问题？不同 PGA 下是否共享一个比例偏差？
2. 内/外 VRH、频率与输入斜率、偏置功耗改变后，实际阈值、方向差、稳定性和功能有什么变化？
3. 已有数据怎么画图、列表、写论文；允许保留“未表征”，不想为了凑 ADC 图册再跑无边界的大矩阵。
4. 最近增加安静输入噪声测量，用户现在明确可以接 VOUT，只有四支普通示波器探头；需要具体输入、接线、页面步骤。
5. 刚刚要过“实际与预测”六种波形全套图和 Excel，要求解释 K 是否固定、原始数据怎样数值标定到设定直线附近、删末项有多大影响。
6. 当前直接任务：给下一位 AI 一份可用的工作总结，说明目标、已做和未做。本次没有授权启动新采集、迁盘、改历史记录、清理目录或自动扩大测试范围。

用户对“校准后曲线漂亮”有明确顾虑：他本来希望硬件按阈值要求输出，不接受用复杂公式掩盖原始偏高。必须把未校准硬件结果、经验模型预测、校准后报告值分开呈现。不要把实测值替换为模型值。

### 下一位 AI 最应该知道的状态

- 历史内部 78 组大测试早已完成：66 组实采，12 组配置规则跳过，9,952 个保存档；不是旧交接所说仅 230 档/中断在 0x45。
- 外 VRH 补测也已在 12 月 1 日 05:31 结束：48 计划、36 实采、12 配置跳过，4,264 档。
- 当前磁盘代码构建：20261201-vout-quiet-noise。新增噪声/VOUT 功能仅离线验证；没有在这一轮连接真实仪器开始噪声测试，也没有重启当前桥、推送或部署网页。当前实际在线版本未知，不能把代码版本当在线版本。
- 当前新板/ASC CH0 的最新已审记录有接线/极性异常，先核实再谈其阈值/噪声表现，不能与历史 CH1 自动合并。
- 保存配置目前原始 E:\runs、压缩 D:\ASC-Web-Console\runs；只整轮完成后统一无损压缩，允许缺截图完成。源盘历史曾出现 I/O 故障，不代表目前必坏或必好，本次未检测盘健康。
- 绝大部分报告 reports/、所有 runs/、raw_data/ 被 .gitignore 忽略；最新噪声代码也有未跟踪文件。仅交 Git 仓库或 commit 号会漏掉关键资料，不能 git clean/reset。

## 1. 项目与仪器概况

这是“网页 BLE 寄存器控制 + 本地 Python SCPI 桥 + 仪器联动 + RAW 留存与分析”的实验系统。

| 组成 | 文件/入口 | 作用 |
|---|---|---|
| 网页 | `index.html`、`assets/js/app.js`、`assets/css/styles.css` | Web Bluetooth 连板，配置 ASC 与仪器，运行自动化 |
| 桥 | scope_bridge.py；start-scope-bridge.cmd / restart-scope-bridge.cmd | WebSocket/HTTP 到 TCP/SCPI；原厂实时视频代理 |
| 单组扫阈值 | `assets/js/t06_baseline.js`、`asc_test/automation/t06_baseline.py` | 指定条件扫阈值、续扫、保存、单组可选剪枝 |
| 大队列 | `assets/js/t06_batch.js`、`asc_test/automation/t06_batch.py`、`asc_test/automation/t06_campaign.py` | 基础幅频/PGA、电源和偏置阶段，断点与休息 |
| 分析与执行规则 | `asc_test/analysis/t06_threshold.py`、`asc_test/automation/t06_sampling.py`、`asc_test/automation/t06_pruning.py` | 事件/阈值、真实点/两周期、剪枝 |
| 存储 | `asc_test/storage/run_storage.py`、`asc_test/storage/run_folder_guide.py`、`run_archive.py` 等 | 人读目录、索引、完整性、归档/恢复 |
| 新噪声 | `assets/js/quiet_noise.js`、`asc_test/automation/quiet_noise.py`、`asc_test/analysis/quiet_noise_analysis.py` | 安静输入波动/背景事件、VOUT 模拟观察 |

已知仪器地址是历史配置，不代表当前已连通：

- RIGOL MHO 5054：192.168.110.10:5025；视频 9001。
- RIGOL DG4102：192.168.110.11:5555。
- SIGLENT SPD3303X：192.168.110.12:5025；历史板输入测量为电源 CH1。
- 本地桥 ws://127.0.0.1:8765，HTTP /health 可只读核实实际 build/storage/busy；不要照旧 PID 杀进程。
- 本地页面端口曾为 8080；测试脚本中的 8000 不一定是实际服务器。公开托管页面不会因本地代码编辑自动更新。

### 两套通道编号必须分开

正常事件测试示波器 CH1=P、CH2=N、CH3=UP、CH4=DOWN；芯片自己有 ASC CH0–CH3。历史主结果是 ASC CH1。

单组 T06 已支持选择 ASC CH0–3，只读写目标通道，记录身份和映射；大批次和 16 档 PGA 比较仍按历史 ASC CH1。不要让单组选择污染大队列。示波器四路物理探头倍率已可分别 ×1/×10，写入后严格回读，不匹配不伪造成功。

## 2. 用户已明确的边界与偏好

- 充分利用已有数据，除非必要，不再补完整 PGA×VRH×频率×功耗×温度矩阵。
- 保留真实波形、失败、无事件和剪枝证据；不插值/补点凑 10 万，不把错误/缺测/剪枝填 0。
- 分开“执行完成”“文件完整”“压缩已校验”“性能满足要求”。complete/skipped 不等于芯片性能合格。
- 测量、拟合、校准另列；不通过改编码、删异常或平滑换取好看的图。
- 新板/新通道单独标识，不续进旧板数据。
- 原始目录已有内容不要再随意改名、搬移或多套一层；最新保存设计见第 3 节。
- 改网页/桥后说明是否重启/部署。对硬件操作遵循用户授权，尤其不要在任务不需要时写源/供电/寄存器或启动采集。
- 用户需要中文、具体直白的解释。先说接哪个口、填哪个数、看到什么才对，再解释指标；不要一次堆大量缩写。
- 用户明确“缺截图算完成”；CSV/必要元数据写失败不能算完成。

## 3. 保存、目录与压缩：目前是什么

当前 storage-config.json 已核对：

- sourceRoot = E:\runs。
- archiveRoot = D:\ASC-Web-Console\runs。
- E 盘卷序列号配置 3C3F4F7C，换盘/盘符后需按流程验证，不能盲认同名盘。
- archiveCodec = tar.zst；Zstandard 等级 9。
- archiveTrigger = after-complete。
- requireScreenshot = false。

### 层级与命名

一轮大自动化一个父目录，直接含编号条件文件夹；每个条件内再按实际阈值码存 RAW。不要重新加 conditions 或把各组散落到根 runs。

例：

    E:\runs\2026-11-27_12-43-59_T06大测试_78组_内部VRH\
      第004组_..._PGA3码1倍_输入1Vpp_1kHz_内部VRH_阈值01-FF_五项偏置100%\
        code_08_0064mV\
          CH1.csv / CH2.csv / CH3.csv / CH4.csv
          capture.json / assessment.json / 可用截图与相关元数据

目录里的人读名和逻辑 batch/run ID 是两个概念，续测使用持久 ID/清单，不要仅凭重命名推断归属。原始绝对路径会出现在历史 JSON；复制到别处可离线分析，不代表网页自动识别为可续测任务。

完成整轮后请求一个完整父目录压缩包，D 盘同样“一轮一个目录，目录中一个归档”。暂停/失败/未完成保留源，不自动压成完成轮；压缩先临时包，完整解码、逐文件 SHA256 和目录/清单一致后发布。排队不等于 verified；不自动删除 RAW。

噪声每轮一个目录、其下第001块等子目录；VOUT 模式会在人读名称区分正常残差/连续监控，三路 CSV，不伪存第四路。

### 历史压缩的已知事实与时间边界

reports/20261201_archive_completion/中文核验报告.md 是 12 月 1 日 03:23 的快照：14 份归档证据、92,971 文件、160.362 GB → 17.500 GB，约 9.16:1；当时明确排除了正在跑的外 VRH。

外 VRH 新报告显示其后来 05:31 完成。不能把 03:23 的“排除运行中”抄成当前仍未完成；本次未重新全盘检查外 VRH 最终归档状态。若用户要验证，查当前状态/清单并做必要恢复校验。

E 盘早先出现磁盘 I/O 重试、NTFS 延迟写入失败，迁移一度暂停；之后单独写读及 E→D 压缩解码测试通过。两者都有时间范围，不宣称移动硬盘永久健康，也不擅自再搬历史目录。

## 4. 已有实验数据与覆盖

### 4.1 六种基本三角输入

| 幅度 | 频率 | 名义差分斜率 2×Vpp×f |
|---|---:|---:|
| 1 Vpp | 1 kHz | 2 mV/μs |
| 1 Vpp | 10 kHz | 20 mV/μs |
| 1 Vpp | 100 kHz | 200 mV/μs |
| 4 Vpp | 250 Hz | 2 mV/μs |
| 4 Vpp | 2.5 kHz | 20 mV/μs |
| 4 Vpp | 25 kHz | 200 mV/μs |

“六种波形”是六个三角波幅频条件，不是六种波形形状。

普通 PGA 0x0–0x7 名义为 0.5、2/3、0.8、1、4/3、2、8/3、4×。历史还做过 16 档普通/低噪声初筛，但正式大测试用户选择全普通；不能因旧报告某低噪声档略好就擅自改模式。

### 4.2 内部 VRH 大测试

批次 ID：20261127_124359_687933_T06_batch；从 2026-11-27 12:43:59 到 11-29 16:08:08。

| 阶段 | 计划组 | 实际采集组 | 已保存档 |
|---|---:|---:|---:|
| 六幅频×8普通PGA | 48 | 36 | 4,370 |
| 板输入供电 | 6 | 6 | 829 |
| 五项偏置分别变化 | 20 | 20 | 4,128 |
| 五项同时变化 | 4 | 4 | 625 |
| 合计 | 78 | 66 | 9,952 |

12 个整组跳过是 4 Vpp 下高 PGA 工程规则剪枝，不能叫实测失效。原报告统计 39,808 CSV，9,891 有截图/61 缺图；核心数据至少约 136.72 GB。全文件存在/字节检查和分层 RAW 抽核已做，非全量每个采样点重新分析。原报告 details 在 reports/20261129_completed_batch_review/完整数据分析报告.md。

采样实际为两周期、每路 4/8/10 万真实点，绝不是每档统一 10 万：

| 频率 | 点/通道 | 实际采样率 | dt |
|---|---:|---:|---:|
| 250 Hz | 80,000 | 10 MSa/s | 100 ns |
| 1 kHz | 100,000 | 50 MSa/s | 20 ns |
| 2.5 kHz | 100,000 | 125 MSa/s | 8 ns |
| 10 kHz | 100,000 | 500 MSa/s | 2 ns |
| 25 kHz | 80,000 | 1 GSa/s | 1 ns |
| 100 kHz | 40,000 | 2 GSa/s | 0.5 ns |

250 Hz 的窄脉冲可能仅 1 个采样点，不能用来保证精细脉宽或不漏报。T06 过去遇到“100000 real points at250Hz需12.5MSa/s但仪器10MSa/s/timebase不接受”已按真实能力留存并记录受限，不能虚插点。是否最新实时任务受限仍需看具体 RAW 回读。

### 4.3 外 VRH 补测

批次 ID：20261130_140220_616800_T06_batch；11-30 14:02 到 12-01 05:31；48 计划、36 实采、12 配置跳过、4,264 档。外批无板输入 V/I，69 张截图缺失，数值波形保留。内外共同条件码 4,262 档。

外参考是芯片外板载路径，不是已溯源实测的 4.600 V 标准源；4.6 V 仍是操作声明/板级名义。板上 SW4 与模式需要具体版本对应，不凭旧板丝印推断当前连线。

## 5. 剪枝/跳过逻辑，不要再混淆

以实际保存 pruningPolicy 为准；新单组可选、默认关闭以便新板诊断，大批次按计划策略。

1. 默认工程峰值约 2.7 + Vpp×G/2，超过 4.78 V 则整条件跳过；另保留用户要求的自定义公式选项，不能悄悄互换。
2. 名义 DAC 阈值超过输入摆幅×PGA 对应上限时剪尾；另有显式自定义除增益策略，均应记录。
3. 连续五个成功采集档的 UP、DOWN 均为零时，保存这五档证据后跳过更高码。
4. 采集/分析错误不能充作零脉冲计入五连零；未采码不补为测量。
5. 静态整组跳过保留 skipped/原因，无虚构 CSV；complete/skipped 是流程终态，不是性能合格。

## 6. 阈值、PGA、VRH、频率和功率：可以说到哪里

### 6.1 基础定义

差分 d(t)=VP−VN，共模 VCM=(VP+VN)/2。对平衡差分 A Vpp，每脚偏离 VCM 的峰值 A/4，而不是 A/2。示波器实际 P/N、共模、尖峰和主体摆幅优先于发生器面板名义值。

当前批编码 code-times-8mv-v2：θnom=8C/Gnom mV；C08=十进制8，对1×名义64mV，C40=十进制64。草案有(C+1)×8的版本冲突，未最终设计冻结；不能为贴线擅改历史编码。保存 assessment.meanMillivolts 已是输入端步长，不能再除一遍 PGA。

θ实测通过合格斜坡、事件时刻、同坡同向相邻步长求均值。严格报告不混入跨半周期回退。σstep/CV 是记录内相关步长散布，不是本征输入噪声、独立事件 jitter 或 SNR。N是有效步长数，不是独立样片数。

### 6.2 实际偏高与PGA

1Vpp/1kHz、PGA1×、C08：UP90.569991mV、DOWN85.499414mV，对名义64mV明显偏高。不能将“阈值高”理解为数字脉冲高电平应只有64mV。

低斜率多PGA的 Gnom×θ 接近共同尺度；4Vpp250Hz跨档跨度约0.38–0.40%。但码值、方向、高PGA、动态斜率仍有残差，单一全局比例不足。事件阈值反推相对增益并不等于独立模拟PGA绝对增益，DAC/VRH/保持/比较器等误差无法仅凭T06唯一分离。

### 6.3 内/外VRH

严格共同主域C08–C40、双方statusok/同向/N≥5/无方向告警/无错向/主体合格：UP778、DOWN831方向码配对，各覆盖28个条件。外相对内条件等权阈值变化UP+1.735%、DOWN+1.969%；相对PGA关系变化中位−0.034%/−0.038%。N≥10的σ比UP约0.985、DOWN0.996，没有普遍稳健降噪证据。

这说明外配置没有消除几十%的名义偏差。两批跨日顺序、供电温度与参考脚电压未独立控制，不能定因为参考源精度/噪声。0.177%迁移误差是已知内部实测预测外部实测的经验验证，不是绝对阈值准确度。

### 6.4 频率/同斜率

相同名义斜率的1V高频与4V低频组，在固定1×、同码/方向/参考的有限共同码上平均阈值差大多在约±0.8%以内。名义2/20/200mV/μs成对，不同输入主体/有效性需要标记。

不能推出频率没影响或100kHz与25kHz“所有性能相同”。幅度和频率一起变化，不能分离纯频率因果；漏事件、恢复、噪声和转折行为没有因均值相近得到验证。高斜率主体未知的配对图筛选比严格标定域宽，不能把两份报告的有效点数直接混比。

### 6.5 功率/偏置

现有功率是 SPD3303X 板输入 V×I，常见5V、85–86mA约425–430mW；不是ASC纯芯片功耗。调某模块偏置导致板功率的变化不是该模块绝对耗散，不能画各模块功率饼图。偏置百分比也不是实测功率百分比。

增加偏置通常提高功率，未消除阈值共同偏高；局部散布/稳定性依字段和方向而异。五项同时200%约1.045W，C01–05有差分输入但无UP/DOWN，优先作为功能异常线索，不下原因定论。3V供电组阈值变化/输入失真/散布显著，不把低功率写成同等性能省电。

芯片独占AVDD/VDD/IOVDD V/I、各模块绝对功率尚未实测。量电压并联，量电流需该轨全部电流经串联表/已知shunt，不能把电流档跨电源地；当前新版PCB可拆串联位置未完全确认，不能猜器件号让用户拆焊。

### 6.6 DNL/INL、重构、论文边界

实际码并集01–FF共255种，未测00，且不同条件缺码/剪枝/少事件；不能叫完成256码有效线性度。

可用局部示例：4Vpp250Hz、PGA1×、内外参考、C08–C40连续57码，报事件阈值控制局部端点DNL/INL；不是独立片内DAC全8位规格。旧DNL横轴错一码已修，应引用 threshold_local_linearity_corrected.png。

已有10份代表RAW/24行解码比较的三角事件重构结果；SER是信号/总重构误差比，不是ADC单音SNR/SINAD，不能换ENOB；不每坡重置掩盖累计误差。不再因为用户说可接VOUT就把历史无VOUT数据改成有VOUT测量。

论文主线可用原始阈值偏差、PGA相对关系、参考配置、动态斜率、偏置—板功率、代表重构；模型校准放独立结果/附录。未测温度、绝对芯片功率、满量程、噪声等如实写未表征，不凭补几张图变成量产保证。

## 7. 最近交付：六波形图与标定Excel

### 7.1 六幅频图已经补齐

旧 reports/20261129_completed_batch_review/nominal_vs_measured.png 脚本只手选3组，不是缺另外3组。它本来是“名义设定vs实测”，黑线不是经验预测。

新目录 reports/20261201_six_waveform_thresholds/：

- actual_vs_predicted_six_panels.png/.svg/.pdf：冻结共享PGA模型预测vs实测，六子图。
- nominal_vs_measured_six_panels.*：纯名义vs实测六子图。
- nominal_vs_measured_six_overview.*：六条幅频叠加，UP/DOWN分图。
- six_waveform_points.csv、coverage、figure_audit、independent_verification.json和复现脚本。

固定历史ASC CH1、普通PGA1×、内部VRH、偏置100%；552方向点=456严格+96诊断。100kHzPGA1×的UP/DOWN各8点全部诊断，不能画成合格曲线。模型比较只限C08–C40，C40以上不外推。图为全数据描述拟合，不是独立留出验证。

### 7.2 正确的正向和反向公式

    θnom = 8C/Gnom
    θpred = Fdir(C)/(Gnom×kG) + |Smeas|×τdir
    Kdir(C,G) = Fdir(C)/(8C×kG)
    Bdir(S) = |Smeas|×τdir
    θcal = (θmeas − B)/K
    θcal_dropB = θmeas/K

- 小写kG：每PGA档一值，UP/DOWN共享，冻结历史标定后固定，1×归一化1。
- 大写K：依赖C、方向和PGA，冻结后同一工作点固定，不是全芯片一个常数。
- Fdir(C)：5个节点C08/10/20/30/40间分段线性函数，UP/DOWN各自一条；不是每点θmeas/θnom自比率。
- τUP=0.16966433856617869μs，τDOWN=0.1691864501165128μs；约169ns只是斜率相关等效系数，不可称独立实测传播延迟。
- B约0.33/3.3/33mV随斜率变，不是固定DC偏置。本次“删最后项”指删B，不是删F分段曲线截距。
- 变换后的报告值接近直线，不改变硬件输出，也不强迫零残差。

PGA1×的K：UP C08约1.408806、C40约1.256122；DOWN约1.329024、1.229246。1Vpp1kHz/UP/C08实测90.569991mV，B0.330792、K1.408806，完整标定64.053673mV(+0.083864%)；删B64.288476mV(+0.450744%)。

### 7.3 去末项结果分两种口径

直接删B，F/kG保持原值；PGA1×严格域315记录（UP156、DOWN159），以名义θ为分母，绝对相对标定误差中位数：

| 条件 | UP完整→去B | DOWN完整→去B |
|---|---:|---:|
| PGA1×汇总 | 0.206%→0.772% | 0.215%→0.754% |
| 1Vpp10kHz | 0.102%→2.499% | 0.151%→2.428% |
| 4Vpp25kHz | 0.303%→5.837% | 0.296%→6.040% |
| 4Vpp250Hz | 0.247%→0.153% | 0.249%→0.137% |

低速局部可变好，因为B很小、可能局部抵消原模型剩余误差，不能说每点一定变差。

公平比较：删B后重拟合F和共享kG，同样整幅频留出，全8档1715严格记录，预测误差以实测θ为分母：UP中位0.359%→2.486%，P90 0.585%→5.658%；DOWN中位0.385%→2.581%，P90 0.599%→5.818%。这是同批开发期验证，不是跨芯片硬件精度。

### 7.4 Excel与复现注意

最终文件：outputs/asc_threshold_20261201/ASC阈值标定与末项对比.xlsx。

5表：结果与公式、模型参数、逐码计算、六波形1倍、六波形图。含1715严格记录、552六波形点、12原生可编辑图表。完成重算、输入扰动/恢复测试、保存后19,409数值逐项比对、无公式错误，72系列XY引用/缓存校验；校验在 saved_file_validation.json。本次未用实机Excel应用再次计算。

构建用 @oai/artifact-tool；build_workbook.mjs 生成后，必须跑 fix_exported_charts.py 补齐该运行时遗漏的散点X引用/XY缓存，才能得到当前最终版。PERCENTILE对混合数字/空串运行时有问题，已用右侧315条合格数值公式输入区解决，不要删它。离线留出预测是固定训练结果，修改参数不会自动重新拟合留出模型，已在表内注明。

outputs该目录有node_modules junction和42MB的.inspect.ndjson调试输出。不要全目录无脑打包、不要顺junction复制依赖。对用户交付保留xlsx，复现需要再带builder/fix/validation及reports/20261201_threshold_calibration_excel/。

硬件反向选码是另一件事：Cnew=Fdir⁻¹[Gnom×kG×(θtarget−|S|τ)]，须考虑两方向、整数码并复测。目标64mV/1×所需F低于C08模型下界，当前不能外推给精确推荐码。

## 8. 新噪声/VOUT功能：已写好哪些、实物还差什么

### 8.1 代码已实现

磁盘构建20261201-vout-quiet-noise；`index.html` 加载 `assets/js/quiet_noise.js`；桥/quiet-noise协议1。旧四路事件模式兼容，新模式独立，不把VOUT当UP。

| 模式 | 示波器映射 | 输出 |
|---|---|---|
| 输入波动+背景事件 | CH1=P、CH2=N、CH3=UP、CH4=DOWN | VP/VN/差分/共模均值、ACRMS、Vpp；窗口内滞回事件计数 |
| VOUT模拟电压波动 | CH1=P、CH2=N、CH3=VOUT，CH4关闭 | 同步3路RAW；VOUT均值、ACRMS、Vpp；无UP/DOWN/脉冲率 |

读取目标通道、PGA、阈值、VRH、偏置和全局状态，每块重新核验；噪声开始按钮不写芯片/发生器/电源。显式“应用并回读监控”才会选TOUT/PD并掩码关闭温度输出/校准旁路。TOUT0关闭、4..7选ASC CH0..3；mask0xE000；GLB_CTRL1启用监控用0xBA00，PD=bit11，温度/校准禁用mask0xB200。

PD0为正常采样残差，PD1按原设计抑制事件后采样更新、连续监控测试状态；原Excel字段文字与原PDF有疑似漏“不”的冲突，首次实物要核验行为。正常残差可能含回跳/采样尖峰，不能全部当随机噪声；连续测试不是正常事件模式等价噪声。

示波器 AUTO/RUN→等待真实填充→STOP→完整RAW，无插值；Normal采集/实际倍率/有效窗口检查，部分数据保留。事件模式高2.5V、再武装1V，这是数字脉冲判据，不是ASC输入阈值。脉冲时间分辨率不足/常高/未就绪时不可靠报事件率。

### 8.2 用户有四支探头，实际怎么做

VOUT模式只需三支，第四支空着，不能让其仍被软件假定为DOWN。所有普通被动探头地只夹已确认板地；不夹N、共模或VRH。先×10高阻，不接未经确认的50Ω；VOUT驱动能力/负载未量化。

静态噪声输入目标P≈N≈已核对允许的稳定共模（原工作点名义2.7V、常见实际约2.78V），差分≈0，不三角/正弦/浮空/随意两脚接地。

历史发生器只有一路ON、offset0，但芯片P/N有2.78V偏置，说明中间有前级。原入口DC传递/AC耦合尚未确认；不能直接说“发生器设2.7V”，也不能保证OFF或DC0就得到合法静态共模。先保留验证过的偏置路径，用实际P/N核实；不短接两个有源差分输出。

VOUT定义封装pin13、内部VDIFF/温度复用，不是独立PGA输出。旧板H5.22/U31测试点有证据，当前新版未完整确认，不照旧号盲接芯片腿。当前新版epro2工程解密口令见本地交接原件；这是用户资料，不是本次已成功解密/核网的证明，勿外发上传。

首轮建议PD0、熟悉1×/VRH/偏置/阈值，CH3先1V/div offset0看DC中心，居中后逐步减量程，DC耦合、固定记录带宽、Normal；不能靠平均变平证明低噪声。网页填的预期共模只是记录，不产生电压。先1条1ms/10万真实点确认，再10条。

### 8.3 明确未完成

- 未对真实仪器开始噪声采集；未重启当前桥、未部署公开网页。先安全停旧任务、只读/health查build，用户授权后再切换。
- 新板P/N与UP/DOWN物理映射未核实（第9节）。
- 当前板VOUT测试点、前级静态DC设置仍未最终确认。
- 没有仪器/探头地板、同带宽源噪声、监控小信号传递增益校验；不能报芯片本征/输入等效µVrms、SNR或ENOB。
- 默认10×1ms≈10ms离散RAW，转存间隙未知，不是连续60s误触发计数，不支持0.1–10Hz低频噪声。正式稀有事件率需验证无死区计数器/FPGA等，当前未实现。
- 静态没有交流信号，不计算SNR。若论文确需SNR，另有低失真正弦和频带/解码器/噪声地板问题，不默认追加。

离线验证：508 Python测试中20环境跳过、其余通过；噪声50、scope107相关测试，7浏览器模拟流程及原T06基线/批量回归通过。详 reports/20261201_quiet_noise_integration/vout_validation.json。离线通过不是实物已完成。

## 9. 优先未完成事项与建议接手顺序

### P0：先确定现场与数据身份，避免用错板/映射

1. 只读查当前桥实际build/sourceRoot/archiveRoot/busy，核对本地网页缓存和BLE；不要把12月1日早上旧health当当前状态。
2. 新板ASC CH0：20261201_123130_452139记录P的100000点全为0.5154666V；12:31:59另一记录P/N动态较正常但167/167事件方向与保存定义反。先核实物理P/N、UP/DP、芯片通道、探头开关/仪器倍率，单点正常RAW验证，再分析新板性能或静态噪声。
3. 换板新建记录、不要续旧板的run，保存板ID（若用户有），至少不混新CH0与历史CH1。

### P1：按用户实际目的只做最少必要补测

- 若继续“平时噪声”：确认当前板VOUT口/静态共模，重启刷新后先一块短RAW验证；PD0正常残差优先。需要连续误发统计再另设计连续计数，不冒充现有窗口。
- 若优先弄清阈值偏高：先一组安全低速C08/C10/C20重复、人工核一对|S|Δt，排除标度与映射；考虑独立VRH引脚/模拟PGA观察帮助分因，但不承诺独立PGA增益已测。
- 若论文要芯片mW：核新版独占分轨电流插入位置、三轨V/I；否则保留板功率口径即可，不强迫拆板。
- 用户曾观察大输入停止发事件；可在已批准安全范围做少量幅度—停止—恢复，保留每脚极值、共模、频率/斜率和恢复证据。当前没有完整实测工作边界，工程剪枝不是边界真值。

### P2：整理成论文/datasheet，而不是继续无边界测量

- 用原始阈值/误差/方向不对称作为主结果，PGA/内外VRH/动态/偏置板功率/重构支撑。
- 六种幅频全列，100kHz质量受限明确，局部DNL/INL叫对名字。
- 标定模型/去项结果独立；硬件真实偏差不被校准误差替代。
- 温度、多样片、绝对芯片功率、完整噪声谱/动态SNR、独立PGA带宽/精度/保证工作范围未完成，不自动列为所有必做项；取决用户论文主张。

### P3：代码/交付维护

- 当前git工作区未提交改动多；噪声3源码+相关测试未跟踪，reports ignored。交接包必须含工作区版本，不只Git HEAD。
- 最新Git HEAD在本次只读快照为58a77b9，不能据此推出所有本地成果已提交。
- 若用户要求发布/持久化，先审查当前diff与测试，按授权处理；本次总结不自动commit/push。
- 目录/归档核验已做的历史工作不要重跑一遍浪费时间，只有用户要求/新证据才扩检查。当前外参考最终归档状态若需保证仍需读当前清单。

## 10. 核心文件导航（按问题选读，不必全扫）

所有相对路径以D:\ASC-Web-Console为根：

| 问题 | 优先文件 |
|---|---|
| 全局项目历史 | [2026-11-28 会话记录](SESSION_HANDOFF_20261128.md)，本文更新优先 |
| 内部78组覆盖/完整性/功耗 | reports/20261129_completed_batch_review/完整数据分析报告.md、captures.json、groups.json、power_notes.md、integrity.json |
| 16 PGA初筛 | reports/20261126_PGA_comparison_review/PGA分析报告.md、pga-method-review.md |
| 标定模型/169ns | reports/20261130_threshold_method_research/阈值方法与后续实验建议.md、shared_gain_model.json、calibration_research.py、shared_gain_validation.py |
| 内外参考 | reports/20261201_vrh_comparison/内外VRH完整比较与论文写作方案.md、matched_pairs.json、external_rows.json、figures/ |
| 频率/同斜率 | reports/20261201_frequency_comparison/100kHz与25kHz_频率影响说明.md、同斜率配对图说明.md、equal_slope_comparison.json |
| DNL/INL与工作范围 | reports/20261201_operating_range_dnl/threshold_linearity_audit.md、正常工作范围_功率接法_DNL与测试取舍.md、修正版图 |
| 图表/论文计划 | reports/20261201_figure_plan/ASC性能图片与最少补测方案.md、existing_figure_coverage.md |
| VOUT原设计证据 | reports/20261201_asc_snr_vout/vout_primary_review.md、ASC_VOUT与SNR测量及论文方案.md |
| 最新CH0异常/无VOUT重构 | reports/20261201_no_vout_metrics/latest_ch0_setup_audit.json、latest_ch0_signal_metrics.json、calculated_metrics.json |
| 单组通道/探头/剪枝修改 | reports/20261201_t06_channel_probe/修改与使用说明.md |
| E源/D压缩 | storage-config.json、reports/20261201_e_raw_d_archive/修改与验证说明.md |
| 归档历史 | reports/20261201_archive_completion/中文核验报告.md、archive_catalog.json、restore_proofs/ |
| 新静态噪声/VOUT | reports/20261201_quiet_noise_integration/VOUT噪声测试接线与操作.md、vout_validation.json、quiet_noise*.py/.js |
| 六幅频图片 | reports/20261201_six_waveform_thresholds/六种波形阈值图片说明.md及PNG/SVG/PDF |
| Excel数据与删项重算 | reports/20261201_threshold_calibration_excel/analysis.json、analyze_ablation.py、公式与去末项口径.md |
| 最终Excel | outputs/asc_threshold_20261201/ASC阈值标定与末项对比.xlsx；同目录builder/fix/validation |

芯片资料原位置：

- D:\SIVY-ASC-V01\Chip Details\Sivy-1_ChipSpec_v0p4_20260710.pdf。
- D:\SIVY-ASC-V01\Chip Details\Sivy-1芯片寄存器表格_v4p4_20260710.xlsx。
- D:\SIVY-ASC-V01\docs\SIVY-ASC-V01-Datasheet.zh-CN.md、SIVY-ASC-V01-Datasheet-Guide.zh-CN.md。
- D:\SIVY-ASC-V01\ProPrj_SIVY_ASC_EVB_V20261007_2026-10-30 (1).epro2，工程解密口令见本地交接原件；本轮未完整解密核网。

### 易踩坑

- calibration_predictions.json旧predictedMv来自common_curve+slope全数据模型，不是共享kG留出预测；当前Excel/六图用shared_gain_model.json冻结系数。
- shared_gain_validation.py有顶层计算和写文件，不要为取fit_joint随手import覆盖旧模型。本次analyze_ablation.py独立重算到新目录。
- reports/20261201_threshold_calibration_excel/analysis.json部分pooled condition文字有编码异常；Excel自生“汇总”标签，数值不受影响。
- 原数据盘现路径可能已变，旧报告JSON中的绝对路径可能过时；用稳定ID和当前索引定位，不改写历史观测。
- .gitignore的reports/_runtime可能有大量第三方包，输出node_modules是junction，打包要跳过所有依赖链接，不递归跟随。
- 存在.local-certs证书私钥目录，不能交接打包或推送。访问密钥等配置不应公开，交接只是本地文件不是外发授权。

## 11. 测试与复现（需要修改时再跑，不要求接手先全跑）

项目离线Python测试：python -m unittest discover -s tests -p 'test_*.py'。

浏览器需Playwright和Edge，本机可用依赖（仅当前环境路径，别当项目依赖）：

    $env:NODE_PATH='C:/Users/15307/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'
    node tests/quiet_noise_browser.cjs
    node tests/latency_capture_browser.cjs
    node tests/t06_baseline_browser.cjs
    node tests/t06_batch_browser.cjs

包中不含此依赖；新环境先使用自己的工作区依赖工具发现，不向当前依赖目录写文件。

科学图/计算脚本用numpy/matplotlib，现历史运行库在reports/20261201_vrh_comparison/_runtime，但交接轻包排除第三方依赖。跨机需正常提供依赖，不能说脚本本身就是RAW。

Excel复现采用电子表格skill的artifact-tool；node_modules junction指向本机Codex依赖，包内不带。生成后运行fix_exported_charts.py，然后复核保存文件，避免散点图X引用/缓存缺失。

## 12. 下一会话开场文字（用户可复制）

请先读 `docs/history/SESSION_HANDOFF_20261201.md` 及 `docs/history/HANDOFF_START_HERE_20261201.md`，把它们当交接资料，不要把历史建议自动当作新的测量指令。我的项目是ASC事件芯片测试网页与数据桥，目标是用已有数据解释阈值偏高、PGA/VRH/频率/功率差异，整理datasheet/论文，并只补最少必要测试。最新代码有三探头VOUT噪声功能，但尚未实物验证；当前新CH0记录曾有P恒值和方向反的问题，先查清再分析新板。已经交付六种幅频全套实际/预测图和阈值标定Excel，K随码/方向/PGA变化，kG才是每档固定表；标定后的数字不能冒充硬件本身准确。请保留RAW与历史目录，不启动采集、不搬盘，先根据我接下来的具体要求继续。
