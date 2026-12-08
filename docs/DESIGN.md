# Sivy ASC 寄存器控制台设计与实现说明

## 目标

Web Console 面向板级 bring-up 和现场调试，目标是替代一部分 UART shell 人工操作：

1. 可视化读取电源、BLE、LED、ADC/DAC/I2C 诊断计数。
2. 读写 DAC A/B/C/D 目标电压和输入模式。
3. 通过 BLE 触发 DAC apply、DAC probe、POWER_EN、强制 ADC 采样和 reset。
4. 通过本地桥接入 RIGOL MHO 5054 的 H.264 屏幕流，并使用浏览器 WebCodecs 在 canvas 中解码显示。
5. 读取本地 OTA 镜像，并通过标准 MCUmgr SMP over BLE 上传、测试启动和复位。
6. 支持可配置 BLE 选择策略，避免固件广播名变化后网页无法检索设备。
7. 对 `firmware/sivy_asc_test` 的 Sivy-1 I2C 默认值快照进行设备侧和网页侧双重校验，避免旧固件参考值误导测试结论。
8. 用独立配置控件计算 `CH0..CH3` 的字段移位和掩码更新值，写入后自动读回并反解对应通道控件。
9. 提供带前置条件锁定的自动 bring-up 流程：Sivy BLE 连接、I2C 参考测试、仅 CH1 的 32 mV 配置与回读。
10. 在同一个页面通过 WebCodecs 解码显示 RIGOL H.264 实时画面。

本目录从正式 `tools/asc_web_console` 复制而来，但测试专用协议只适用于
`Sivy_ASC_Test`。正式 `Sivy_ASC_V0` 固件不实现该协议，必须使用正式网页。

## 页面结构

静态页面从项目根目录加载以下文件。各自动化面板脚本也位于 `assets/js/`。

| 文件 | 作用 |
| --- | --- |
| `index.html` | 页面结构和控件。 |
| `assets/css/styles.css` | 偏 Apple 的浅色、磨砂、低噪声界面风格。 |
| `assets/js/app.js` | Web Bluetooth、ASC GATT、SMP OTA、ZIP 解析和 canvas 绘图逻辑。 |

不引入 npm、打包器或远程 CDN，避免调试现场受网络状态影响。

四通道寄存器配置整体位于仪器配置区之后、通用状态与测试区之前，便于调整各通道
VTH。移动原有区块，不复制输入框或改变寄存器计算、读写与确认逻辑。

## BLE 设备选择

Web Bluetooth 的设备发现必须由用户手势触发，并由浏览器原生选择器完成授权。因此页面不做后台持续扫描列表，而是在 `Connect` 前提供扫描范围设置：

| 模式 | requestDevice 配置 | 适用场景 |
| --- | --- | --- |
| 名称前缀 | `filters: [{ namePrefix }]` | 默认模式，当前前缀为 `Sivy_ASC`。 |
| ASC 服务 | `filters: [{ services: [ASC service UUID] }]` | 固件广播名变化，但 advertising data 仍包含 ASC service UUID。 |
| 全部设备 | `acceptAllDevices: true` + `optionalServices` | 最宽松排查模式，用于广播名和 service filter 都不确定时手动选择。 |

无论使用哪种模式，连接后都会调用 `getPrimaryService(ASC service UUID)` 做二次校验；如果用户选错设备，页面会断开连接并提示重新选择。

自动测试按钮固定以 `namePrefix: "Sivy"` 打开浏览器原生选择器，并在连接前再次
校验设备名。Web Bluetooth 通常不把蓝牙 MAC 地址暴露给页面，`requestDevice()`
的 filter 也不支持 MAC 地址；如果某浏览器的 `device.id` 确实以标准 MAC 格式
返回，页面会再与 `C3:09:E1:7D:0D:08` 比对。无法取得地址时，目标地址只显示给
操作员在浏览器选择器中核对，不能在纯网页中自动锁定。该限制不允许通过脚本绕过。

## 自动 bring-up 状态机

自动流程只在一个按钮点击后编排现有 BLE/寄存器函数，不新增固件协议：

| 步骤 | 进入下一步条件 | 中止条件 |
| --- | --- | --- |
| 连接 | 浏览器返回的设备名以 `Sivy` 开头，GATT 服务就绪。 | 用户取消、连接错误、服务缺失或名称不符。 |
| I2C 参考测试 | 收到 29 项汇总，I2C 错误为 0，网页与固件参考表一致。 | I2C 错误、结果不完整、未知状态或参考表版本不一致。 |
| CH1 配置 | 确认位已勾选，VTH 为 `32 mV`，四个寄存器写入及可写位回读全部通过。 | 任一项写入失败或回读位域不匹配。 |

只有实际寄存器数值不同而桥接通信正常时，第二步骤显示警告并继续；这是因为当前
需求明确允许数值差异。参考表不一致不是普通数值差异，不能被当作可忽略警告。前序
失败后，后续步骤标记为锁定且不发送写请求。流程结束后在顶部保留每步状态和最终
汇总，同时继续使用下方原有结果表和事件日志。

## 实时波形接入

实时面板默认复用 `ADC_DATA` notification 的 CH0/CH1 BLE 采样，不伪装成示波器。
外部示波器目标为 RIGOL MHO 5054，默认 IP 为 `192.168.110.10`，MAC
`00:19:AF:AD:06:A4` 只用于人工核对。浏览器没有原始 TCP、VXI-11/HiSLIP 或 SCPI
客户端，因此随项目提供 `scope_bridge.py` 在本机连接示波器实际开放的 SCPI 端口 `5025`，
每周期执行 `:DISPlay:DATA? JPG`，解析 TMC 二进制块并把截图通过
`ws://127.0.0.1:8765/scope` 推送到网页。网页同时支持 JSON 波形帧，便于后续增加
原始通道数据。

实时画面连接本身只读取屏幕。示波器设置通过独立的 `/scope-control` WebSocket
发送，支持 CH1–CH4 各自的垂直量程和有符号电压偏移，以及所有通道共享的主时基。
主时基不能伪装为各通道独立设置。界面提供 mV/V、ns/µs/ms/s 单位换算；只有点击
对应应用按钮才写入，读取全部设置不会写入。控制连接不要求视频先连接，也不加入
一键自动测试。网页提供独立的“放大画面 / 恢复大小”按钮，通过 CSS 类把示波器面板
移到工作流首行、铺满页面宽度，画面高度适配浏览器视口；不锁定页面滚动，其他控件
仍可正常使用，恢复时回到原双栏布局。仅改变显示布局，不发送仪器命令或重连视频。
保留一帧已解码 VideoFrame 用于放大、恢复和窗口缩放时重绘，暂停画面无需等待新帧；
替换帧、清空或关闭视频时释放。原有 Fullscreen API 全屏显示仍独立保留。

桥使用 `:CHANnel<n>:SCALe`、`:CHANnel<n>:OFFSet` 和 `:TIMebase:MAIN:SCALe`
执行设置，等待 `*OPC?` 后查询实际值；仪器限幅或档位取整时显示警告并以回读值
更新界面。量程和时基要求正的有限数值，偏移允许正负有限数值，通道严格限制为
1–4。截图采集与设置操作共用互斥锁，H.264 转发保持独立。CH2–CH4 按用户要求
预填固定默认值：CH2 100 mV/div、−2.7 V；CH3 1 V/div、−250 mV；
CH4 1 V/div、−2.6 V。先设置默认值与单位再绑定单位换算，保证首次切换单位正确。
CH1 与主时基仍留空；页面明确提示预填值尚未写入，只有点击应用才发指令。读取
设置用实际值覆盖表单，刷新恢复默认值；发生网络错误后可重新读取确认仪器状态。

采集控制提供 Run/Stop、Single 与读取状态按钮，走同一鉴权 `/scope-control` 端点
及示波器互斥锁。先验证 MHO5054 身份并查询实际触发状态；Run/Stop 在 STOP 时发
`:RUN`，否则发 `:STOP`，再回读确认。Single 发送 `:SINGle` 并验证
`:TRIGger:SWEep?`，不等待触发完成、不发送强制触发。立即返回 STOP 也可能是
快速触发已完成。状态为操作时快照；不在打开页面、切换语言或连接视频时发送指令。
保存期间禁用采集与发生器操作，防止导出时意外恢复采集或更改测试信号。

RIGOL Web Control 使用 H.264 WebSocket 屏幕共享端口 `9001`。本地桥把该二进制的
Annex-B 视频帧转发到 `/video`，网页使用 Chromium 原生 WebCodecs `VideoDecoder`
解码并绘制到现有 canvas，因此无需打开原厂页面即可保持接近原厂帧率。JPEG
截图路径保留在桥程序中，但不在默认界面展示。页面不再订阅 ASC `ADC_DATA` BLE 通知，避免无用采样占用
蓝牙链路带宽；BLE 只保留状态、配置和寄存器测试所需特征。

长连接修复：原先上游握手的 8 秒超时一直作用于视频读取，静止画面可能因此断线；
原先把仪器 Ping 的 Pong 发给浏览器，上游收不到心跳应答；网页关闭连接后也没有
重连。现在握手成功后移除空闲读取超时并启用 TCP keepalive，仪器 Ping 原路应答；
分片视频中穿插的控制帧也独立处理。桥端同时读取浏览器消息，浏览器明确断开后立即
shutdown 上游 socket，解除阻塞读线程并释放流。浏览器每 2 秒做全链路心跳，
连续 5 秒无应答立即发起新连接，不等待旧连接关闭握手。连接失败按 1/2/4/5 秒
退避持续重试，握手等待同样限制 5 秒。connectionWanted
与单个 socket 分离，手动断开、关闭页面和统一关闭均取消心跳、重连及等待中的定时器。

画面健康独立于 socket 与心跳：只有已绘制帧才标记视频更新；5 秒未绘制帧时，
立即重连视频，即使心跳正常也不例外；同时通过鉴权 `/scope-control` 的只读
`screen-read` 获取截图，成功后恢复期间约每 2 秒刷新，标记为兼容截图。
每 250 ms 检查期限，不增加重连退避等待；设置/保存期间延后视频停更重连。
截图结果按用户连接会话校验，可跨自动重连显示，但手动断开/重新连接或已有新视频
帧时不接收过期结果；截图读取不延迟视频重连，也不能重置视频 5 秒停更计时。
截图读取使用同一示波器锁；设置、保存和统一关闭等待在途截图完成，期间不再发起截图。
SPS/PPS 分别缓存，收到关键帧时一并提交；关键帧入队后允许后续 delta，不能等待
首个解码输出才接收 delta，以免解码器缓冲首帧时卡住。旧连接异步消息不写回新连接。
保存支持初始 STOP，不依赖视频或 BLE；EOF 返回阶段化错误，不再静默关控制连接，
默认目录预留后立即报告路径，失败保留 INCOMPLETE，未完整成功不提示已保存。

## 仪器输出与采集控制

顶部“一键关闭输出并暂停”按钮通过鉴权 `/instruments` 发送 shutdown，桥按现有锁并行处理三台网络仪器，
单台离线不阻塞其他设备尝试；锁忙直接报告，不排队延迟关闭。DG4102 验证身份，
先向两路都发 OFF，再分别回读；SPD3303X 先关闭两个定时器，再关闭 CH1/CH2/CH3，
不受普通参数设置的独立模式/定时器前置条件限制，不改电压电流。状态寄存器只能
确认 CH1/CH2 与定时器，CH3 明确标记需面板确认。示波器使用幂等 STOP，禁止切换式
Run/Stop，并断开视频及停止重连。已连 BLE 的 ASC 发送 POWER_OFF，8 秒内回读后
断开；未连接或超时则报告未确认。每项返回实际结果，不把断开通信等同于成功断电。
普通仪器操作、完整保存或自动测试进行中时禁用统一关闭，防止交错写入后意外恢复输出。
功能关闭输出/采集，不会切断三台仪器的交流供电。真正断电需要增加可控插座或网络 PDU；
当前尚无供电控制硬件，未配置相关接口，页面明确提示此限制。

数据桥支持 `--access-key` 或 `SIVY_BRIDGE_KEY` 共享密钥；网页的连接参数会附加到
`/video`、`/scope`、`/scope-control`、`/generator` 和 `/supply` WebSocket URL。对公网部署，桥应只监听
`127.0.0.1`，由具备有效证书的 HTTPS 反向代理暴露 `wss://`，页面同时填写 WSS
地址和密钥。直接监听非回环地址时，程序默认拒绝无密钥或无 TLS 的配置。共享密钥
只是基础门槛，生产环境仍应叠加 VPN、IP 白名单或完整账户认证。

## 阈值测试暂停保存

示波器控制区提供空白的阈值/码值与可选次数输入、目录选择和暂停保存按钮。
默认通过数据桥写入 `scope_bridge.py` 所在目录的 `runs`（本机为
`D:\时维\ASC-Web-Console\runs`），不要求浏览器选择目录。可用“使用默认 runs
文件夹”切回；仍保留 File System Access API 选择其他本地目录的入口。
默认目录自动创建并由 Git 忽略，可用桥参数 `--runs-dir` 更改；网页不提交任意路径。
命名按同阈值最大编号+1，
手动次数冲突则拒绝。每次使用独立目录，先写 INCOMPLETE.txt，全部 CSV/JPEG/JSON
关闭成功后移除标记；失败保留目录与编号。阈值仅用于命名，不写芯片或示波器。

`/scope-control` 的 `capture-save` 动作共用示波器控制锁：检查型号、读取触发状态，
需要时执行 STOP 并验证；查询当前实际内存深度、采样率和采集模式，以 RAW/ASCII
读取已打开模拟通道的完整当前采集记录，不截取屏幕 1000 点，不修改采集深度或
启动新的采集。电压保留仪器返回文本，时间由全局采样序号和前导参数重建。
每块最多 10000 点。默认协议版本 3（destination=bridge）在桥端验证标签和次数，
独占创建测试子目录、写未完成标记；逐块写 CSV，并保存 JPEG 与参数 JSON。CSV、
JPEG、JSON 均关闭并 fsync 成功后移除未完成标记才返回完整路径和成功状态；
保存过程只向浏览器发送小型进度，不传整个 CSV。共享示波器锁并使用独占 mkdir/open
避免覆盖已有结果。写盘失败、数据短缺或断线均保留未完成目录及编号。
自选目录继续通过协议版本 2 的 capture-start/channel/chunk 消息传输；浏览器
成功写盘后返回带序号的 capture-ack，桥收到确认后才读下一块，避免深存储数据
在两端全量堆积。逐块验证起止地址和点数，累计点数与采集深度一致才完成记录。
JSON 记录各通道前导信息、点数、采样率、采集模式和内存深度；截图独立保留。
暂停确认后，按网页发生器 IP 只读查询 DG4102 两个通道，将身份、地址、查询起止
时间、波形、幅值及实际单位、频率、偏置、输出状态、负载、适用的对称度/占空比
写入同一 JSON 的 `generator`。默认和自选目录共用桥端回读，不能把未应用的表单
当作实际配置。查询与发生器写操作共用互斥锁，单次读取设总超时；失败不丢弃
已取得的示波器记录，记录 `status: error`、错误原因及 warnings，并在页面告警。
导出保留当前采集模式的数据（平均/高分辨率模式也保留其结果），不包含历史帧、
数字通道、未处理 ADC 码或厂商 WFM 容器。总预算 24 小时、单次 SCPI I/O 30 秒、
写盘确认 90 秒、浏览器无进展超时 120 秒。期间请勿操作仪器或关闭页面。
不在后续执行 RUN。恢复远程波形读取设置，恢复失败附警告。已暂停时不重复 STOP；
拒绝 RAW、深度/地址回读不一致、采集中恢复运行、短块或断线均不得报告保存成功。

## 信号发生器 DG4102

信号发生器使用同一本地桥的 `/generator` WebSocket 端点，桥程序通过 DG4102 的
LAN SCPI 端口 `5555` 建立独立 TCP 连接。网页默认地址 `192.168.110.11`、CH1、RAMP 50% 对称度（三角波）、
1 Vpp、1 kHz、高阻负载，并支持切换到 CH2、正弦、方波和脉冲。写入顺序为负载、
波形、幅值单位、幅值、零偏置、频率和波形附加参数；随后查询 `*OPC?`
以及波形、幅值、频率、输出和负载。波形使用
`:SOURce<n>:FUNCtion:SHAPe RAMP/SINusoid/SQUare/PULSe` 选择；
不能把 `:FUNCtion:RAMP` 当作切换三角波的命令。三角波还需回读
`:SOURce<n>:FUNCtion:RAMP:SYMMetry?` 并确认 50%。先校验波形、三角波对称度、
幅值与频率，全部通过才发送请求的输出状态并验证。失败时不发送开启输出命令，
也不自动关闭原先已开启的输出。

方波和脉冲的占空比固定为 50%，三角波对称度固定为 50%，输出偏置固定为 0 V。
该区域只提供“应用并打开输出”“读取当前设置”和“关闭当前通道”，不参与现有
一键自动测试流程。

## 直流电源 SPD3303X

信号发生器下方的折叠入口提供电源 IP、CH1/CH2、设定电压和最大电流，
以及读取、应用参数、开启/关闭所选通道输出按钮和实际输出状态。通过 `/supply`
复用数据桥、来源限制和访问密钥，使用 LAN
端口 5025；无新增依赖。桥先确认 `*IDN?` 为 SPD3303X，写入前检查独立模式和
对应通道定时器状态，然后先写 `CH<n>:CURRent` 并回读确认，限流未按要求生效
则停止，不再写电压；确认后写 `CH<n>:VOLTage` 并回读。
应用参数不更改输出开关、跟踪模式和定时器。独立的 `output` 动作只接受布尔
`enabled`，发送 `OUTPut CH<n>,ON/OFF`，不应用表单值或更改另一通道。
操作前同样检查独立模式和该通道定时器；通过 `SYSTem:STATus?` 位 4/5 回读
CH1/CH2 输出，最多查询 5 次等待状态生效，回读不同则警告而不虚报成功。
同时检查另一通道状态变化，异常时报错；命令不自动重发。所有电源动作共用锁。
切换通道/IP 清除旧输入及输出状态；断线将输出状态标为未知。页面加载不改变输出。
电源和示波器设置的总操作预算分别为 10 秒和 12 秒；锁等待最多 1 秒，仪器忙时
直接返回错误，避免请求长时间排队后执行。写入后断线提示可能部分生效，要求先读取。

## BLE 协议

ASC 自定义 service 使用一个固定 128-bit UUID 前缀：

```text
415343xx-7a6d-4ef9-9c6b-5c5940000001
```

| xx | Characteristic | 属性 | 用途 |
| --- | --- | --- | --- |
| `00` | ASC service | service | 自定义服务根 UUID。 |
| `01` | STATUS | read/notify | 二进制状态包。 |
| `02` | CTRL_CMD | write | 二进制控制命令。 |
| `03` | CONFIG | read/write | DAC 和采样通知配置。 |
| `04` | ADC_DATA | notify | ADC 采样数据流。 |
| `05` | REG_REQ | write | 上位机发起 ASC/DAC/MCU/诊断/profile 寄存器访问请求。 |
| `06` | REG_RSP | notify | 固件返回 REG_REQ 的异步响应，使用 seq 匹配。 |
| `07` | SIVY_TEST_CTRL | write | 启动 Sivy-1 默认值快照或显式默认值写回。 |
| `08` | SIVY_TEST_RESULT | notify | 逐项返回 16-bit 寄存器结果并发送最终汇总。 |

所有二进制字段均为 little-endian，和 nRF54L15 原生端序一致。

### complete-app-features 扩展

`complete-app-features` 分支把网页从 DAC/采样/OTA 调试页扩展为完整 bring-up console：

- STATUS 继续兼容旧 48-byte 基础包；新固件在尾部追加 app state、profile flags、sample queue depth、BLE congested、sample drop、REG_REQ、profile 和 settings 诊断计数。
- CONFIG 从旧 16-byte 扩展为 44-byte。前 16 bytes 保持原格式，后 28 bytes 保存 ASC profile enable/verify、entry count、enabled mask、8 个 register address 和 8 个 16-bit value。
- REG_REQ/REG_RSP 使用固定 10-byte 小包，不做任意内存访问，只访问白名单 target。
- ASC profile 默认关闭，网页必须同时打开全局 enable 和单条 entry enable，固件才会在 `APPLY_CONFIG`、`START_ARM` 或 `APPLY_PROFILE` 时写入 ASC I2C。
- 采样曲线消费 `ADC_DATA` notification；固件侧有 16 帧缓冲，所以网页短暂未订阅时可以看到最近样本，但不承诺长期离线记录。
- `ASC Register Test` 面板复用同一条 `REG_REQ/REG_RSP` 链路；只读测试批量发送 target `0x01` / width `16-bit` 的 read 请求，写校验使用 `UPDATE_BITS`，并在 finally 流程中按原值恢复 masked bits。

REG target 约定：

| Target | 名称 | 访问规则 |
| --- | --- | --- |
| `0x01` | ASC I2C | 16-bit read/write/update_bits，地址 `0x00..0x7f`。 |
| `0x03` | DAC Config | 读写 CONFIG 中的 DAC A/B/C/D mV shadow，不直接输出，输出需再执行 APPLY_DAC/APPLY_CONFIG。 |
| `0x04` | MCU Status | 只读 app state、flags、queue depth、profile flags、settings support。 |
| `0x05` | Diagnostics | 只读 32-bit 诊断计数，`REG_RSP.mask` 为高 16 bit，`value` 为低 16 bit。 |
| `0x06` | ASC Profile | `addr=0` 读写 profile flags；`addr=1..8` 读写 profile entries。 |

CTRL_CMD 新增 opcode：

| Opcode | 名称 | 行为 |
| --- | --- | --- |
| `0x0a` | START_ARM | 打开外部电源，应用 CONFIG DAC，若 profile enabled 则应用 ASC profile，状态切到 ARMED。 |
| `0x0b` | STOP_ARM | 退出 ARMED；`arg0 != 0` 时同时关闭外部电源。 |
| `0x0c` | ENTER_LOW_POWER | 关闭外部电源，状态切到 LOW_POWER。 |
| `0x0d` | SAVE_SETTINGS | 当前分区表没有 storage_partition，因此返回不支持并增加 settings error。 |
| `0x0e` | APPLY_PROFILE | 只应用当前 ASC profile，不改 DAC。 |

## ASC Register Test

回片寄存器测试面板只在 Web 侧编排测试流程，不扩展固件协议：

| 流程 | REG_REQ 行为 | 记录 |
| --- | --- | --- |
| `Run Reads` | 对 `Read Registers` 中的地址逐个发送 `target=ASC I2C, op=READ, width=16-bit`。 | 表格记录地址、读值和 REG_RSP status。 |
| `Write Verify` | 先读原值，再发送 `UPDATE_BITS(value=test_value, mask=mask)`，回读比较 masked bits。 | 表格记录原值、期望值、读回值和 pass/fail。 |
| `Restore` | 写校验后发送 `UPDATE_BITS(value=original, mask=mask)` 并回读。 | 表格记录 masked bits 是否恢复。 |
| `Export CSV` | 不访问设备，只导出当前浏览器内存中的结果表。 | CSV 用于芯片编号/板卡编号归档。 |

默认 `Mask=0x0000`，因此写校验必须由测试人员显式填写非零 mask 后才能运行。网页不判断寄存器是否安全可写，安全寄存器和 mask 必须来自 `Sivy-1芯片寄存器表格_v4p4_20260710.xlsx`、设计报告或芯片设计确认。

## Sivy I2C Reference Test

测试专用 BLE 协议由 `firmware/sivy_asc_test` 实现，并使用以下 UUID：

```text
SIVY_TEST_CTRL   41534307-7a6d-4ef9-9c6b-5c5940000001
SIVY_TEST_RESULT 41534308-7a6d-4ef9-9c6b-5c5940000001
```

控制包固定为 2 bytes：`u8 seq`、`u8 opcode`。`0x01` 读取 29 个可读
寄存器并比较默认值；`0x02` 只在用户勾选确认后写入并回读
`PW_CTRL[0x38]=0x36DB`。Excel 定义的 `GLB_RST[0x08]` 是只写软复位，
因此不属于 29 项快照。

结果通知固定为 16 bytes little-endian：`seq`、`type`、`status`、`index`、
`reg`、reserved、`expected`、`actual`、`match_count`、`mismatch_count`、
`io_error_count`。网页不只显示固件上报的 `expected`：它还内置 Excel v4p4
的 29 项参考值。若设备仍上报旧的 `0x38=0x0000`，表格显示“固件期望值不一致”，
最终汇总为失败，CSV 同时保留网页期望值和固件期望值以便追溯。

## 四通道位域配置

四通道面板复用已存在的 `REG_REQ/REG_RSP` 特征（UUID 后缀 `05/06`），不新增
固件协议，也不修改 `tools/sivy_asc_test_console`。所有寄存器访问使用
`target=ASC I2C`、`width=16-bit`，写入使用 `UPDATE_BITS`：

| 通道 | `CTRL` | `FEAT` | `AVG_WORKWIN` | `AVG_WAITWIN` |
| --- | --- | --- | --- | --- |
| CH0 | `0x0E` | `0x10` | `0x12` | `0x14` |
| CH1 | `0x16` | `0x18` | `0x1A` | `0x1C` |
| CH2 | `0x1E` | `0x20` | `0x22` | `0x24` |
| CH3 | `0x26` | `0x28` | `0x2A` | `0x2C` |

每个通道使用相同的计算式和掩码：

| 寄存器类型 | value 计算 | mask |
| --- | --- | --- |
| `CHx_CTRL` | `CH_EN << 0 | PGA_GAIN << 2 | VTH << 8` | `0xFF3D` |
| `CHx_FEAT` | `FEAT_SEL << 0 | AVG_TRG_EN << 1 | AVG_TRG_HA << 2` | `0x000F` |
| `CHx_AVG_WORKWIN` | `WORK_WINDOW` | `0x0FFF` |
| `CHx_AVG_WAITWIN` | `WAIT_WINDOW` | `0x0FFF` |

页面实时展示 value、mask 与字段变量。写入流程必须先由用户确认，然后可选打开
ASC 外部电源，依次发送四个 `UPDATE_BITS` 请求，最后按相同地址读取。比较时仅
比较 mask 内的可写位；保留位不参与通过/失败判定。每个通道维护独立的控件、确认
开关、结果表和 CSV 数据。该通道全部四项读取成功时，页面只把实际位域反解回对应
通道控件。`AVG_TRG_HA=0b11` 是保留值，读回时显示带通道号的警告且不会被当作
可配置边沿写入。

按用户提供的后续设计修订，`VTH[15:8]` 正常档位为 `0x01..0xFF` 对应
`8..2040 mV`。本地旧 Excel / D0.14 文档仍是旧定义。页面使用精确换算：

```text
VTH_code = VTH_mV / 8
VTH_mV   = VTH_code * 8
```

因此正常设置范围为 `8..2040 mV`，且必须为 `8 mV` 的整数档；不会静默取整。
新版 `0x00` 硬件行为待确认，不纳入正常扫档。新记录保存
`thresholdEncoding=code-times-8mv-v2`。无版本的历史 T06 记录采用旧
`code-plus-one-times-8mv-v1` 标签；续扫直接写原始码，不改已完成采集及原始 CSV。
波形实测 UP/DOWN 阈值计算独立于名义码值。

## 时钟与频率位域控制

时钟与频率面板根据 Excel v4p4 提取 6 个寄存器中的相关字段，并继续复用
`REG_REQ/REG_RSP`、`target=ASC I2C`、`width=16-bit` 与 `UPDATE_BITS`：

| 寄存器 | 地址 | 控制字段 | mask |
| --- | --- | --- | --- |
| `GLB_CTRL0` | `0x00` | `CLK_SEL`、`SAMP_CTRL`、`CC_SEL` | `0x061D` |
| `GLB_CTRL1` | `0x02` | `CLK_IN_SEL`、`MC_SEL`、`SAMPSW_SEL`、`PLL_CLK_SEL` | `0x45FF` |
| `PLL_CTRL` | `0x04` | `PLL_EN`、`PLL_DICP`、`RES_PLL_CTR`、`PLL_DM/DN/DP`、`PLL_BYPASS`、`PLL_PW` | `0xFFFF` |
| `HSI_CTRL` | `0x06` | `HSI_EN`、`HSI_SEL`、`HSI_TRIM` | `0x1FFF` |
| `QSPI_CTRL` | `0x0A` | `SCLK_FRQ` | `0x0060` |
| `CO_CTRL` | `0x3A` | `COSEL` | `0x0038` |

`SAMP_CTRL=0..7` 分别映射 `1/2/3/4/5/6/10/20 MC` 的输出脉宽。
`MC_SEL` 只接受 `0`（不分频）或 `2..254` 的偶数分频值。`HSI_TRIM[10:0]`
拆成 5-bit 粗调和 6-bit 细调显示，同时保留合成 raw code 预览。

为避免先把主时钟切到尚未配置的源，写入顺序固定为：

```text
HSI_CTRL -> PLL_CTRL -> QSPI_CTRL -> CO_CTRL -> GLB_CTRL0 -> GLB_CTRL1
```

写 `HSI_CTRL` 后至少等待 `1 us`，再继续后续寄存器。全部写入完成后读取 6 个
寄存器，只比较各自 mask 内的位；读取操作也会把硬件值逐字段反解回控件。

PLL 区额外提供预计输出频率计算。选择 HSI 时使用 `HSI_SEL` 对应的 48/72 MHz
标称值（不估算 `HSI_TRIM` 偏移）；选择 ECLK/HSE 时使用用户填写、且不会写入
寄存器的外部输入 MHz 值。正常模式计算 `Fout = Fin * N / M / P`，旁路模式计算
`Fout = Fin`。

## PW_CTRL 功耗挡位控制

功耗控制面板同样复用 `REG_REQ/REG_RSP`，不新增 BLE 特征，也不修改
`tools/sivy_asc_test_console` 或 `firmware/sivy_asc_test`。Excel v4p4 定义的
`PW_CTRL`（旧名称 `CPW_CTRL`）位域如下：

| 字段 | 位段 | shift |
| --- | --- | --- |
| `PWR_CTL` | `[2:0]` | 0 |
| `PW_AMPIN` | `[5:3]` | 3 |
| `PW_PGA` | `[8:6]` | 6 |
| `PW_SAMPAMP` | `[11:9]` | 9 |
| `PW_COMP` | `[14:12]` | 12 |

网页给五个字段各提供一个独立 `level`（`0..7`）滑块：

```text
value = (pwr_ctl << 0) | (pw_ampin << 3) | (pw_pga << 6)
      | (pw_sampamp << 9) | (pw_comp << 12)
mask  = 0x7FFF
```

`level=0..7` 分别代表 `25%`、`50%`、`75%`、`100%`、`125%`、`150%`、`175%` 和
`200%` 的模拟功耗比例。`level=3` 的值为 `0x36DB`，也是 Excel 的默认值。写入请求
使用 `UPDATE_BITS`，因此保留的 bit 15 不变；写后读取 `0x38` 并只比较 `mask` 内的
位。读取时每个字段只更新对应滑块；页面不会再把不同挡位同步为一个共享值。

## OTA 设计

OTA 不重新定义 ASC 私有协议，而是直接使用 Zephyr/NCS 标准 MCUmgr SMP over BLE：

- SMP service UUID：`8d53dc1d-1db7-4cd3-868b-8a527460aa84`
- SMP characteristic UUID：`da2e7828-fbce-4e01-ae9e-261174997c48`
- image group：`1`
- image upload command：`1`
- image state command：`0`
- OS reset group/command：`0/5`

页面实现了最小 CBOR 编解码、SMP 8-byte header、notification 分包重组和 image upload 流程。上传完成后使用 `hash + confirm=false` 设置 test boot，再由用户触发 reset。

## 安全边界

当前工具是 bring-up 调试工具，不是量产上位机：

- 不做用户登录。
- 不保存 OTA 文件。
- 不把数据发出浏览器本地环境。
- 依赖固件端的 BLE SMP 权限配置；当前 `CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW=y` 只适合调试。
- 量产前应加入 BLE pairing/bonding、SMP 认证、私有 signing key 和固定分区表。

## 发布边界

本仓库的 GitHub Pages workflow 会从 `main` 部署该控制台。部署页面连接的是
`Sivy_ASC_Test` 测试固件，包含四通道、`PW_CTRL` 写入和 BLE OTA，因此仅限受控
bring-up 环境使用，不是生产设备管理后台。

Web Bluetooth 仍要求浏览器用户主动选择和授权设备，但公开部署前必须审查 BLE
写权限、OTA 权限和寄存器参考资料的发布范围。量产系统需要独立实现 pairing/bonding、
SMP 认证、私有签名密钥和固定分区表。
