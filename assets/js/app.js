'use strict';

const WEB_CONSOLE_BUILD = '20261202-working-noise';
const DEFAULT_SCOPE_CAPTURE_FOLDER = 'E:\\runs（原始数据）；D:\\ASC-Web-Console\\runs（整轮完成后无损归档）';

const UUIDS = {
  ascService: '41534300-7a6d-4ef9-9c6b-5c5940000001',
  status: '41534301-7a6d-4ef9-9c6b-5c5940000001',
  ctrl: '41534302-7a6d-4ef9-9c6b-5c5940000001',
  config: '41534303-7a6d-4ef9-9c6b-5c5940000001',
  adcData: '41534304-7a6d-4ef9-9c6b-5c5940000001',
  regReq: '41534305-7a6d-4ef9-9c6b-5c5940000001',
  regRsp: '41534306-7a6d-4ef9-9c6b-5c5940000001',
  sivyTestCtrl: '41534307-7a6d-4ef9-9c6b-5c5940000001',
  sivyTestResult: '41534308-7a6d-4ef9-9c6b-5c5940000001',
  smpService: '8d53dc1d-1db7-4cd3-868b-8a527460aa84',
  smpChar: 'da2e7828-fbce-4e01-ae9e-261174997c48',
};

const DEFAULT_NAME_PREFIX = 'Sivy_ASC_Test';
const DEFAULT_DEVICE_NAME = 'Sivy_ASC_Test';
const DEFAULT_FILTER_MODE = 'allDevices';
const AUTOMATION_DEVICE_NAME_PREFIX = 'Sivy';
const AUTOMATION_TARGET_ADDRESS = 'C3:09:E1:7D:0D:08';
const AUTOMATION_SIVY_TIMEOUT_MS = 30000;
const DEFAULT_SCOPE_IP = '192.168.110.10';
const DEFAULT_SCOPE_MAC = '00:19:AF:AD:06:A4';
const DEFAULT_SCOPE_PORT = 5025;
const SCOPE_STREAM_IDLE_MS = 5000;
const SCOPE_STREAM_WATCHDOG_MS = 250;
const SCOPE_HEARTBEAT_INTERVAL_MS = 2000;
const DEFAULT_SCOPE_CHANNEL_SETTINGS = Object.freeze({
  1: Object.freeze({ scale: 100, scaleUnit: '0.001', offset: -2.7, offsetUnit: '1' }),
  2: Object.freeze({ scale: 100, scaleUnit: '0.001', offset: -2.7, offsetUnit: '1' }),
  3: Object.freeze({ scale: 1, scaleUnit: '1', offset: -250, offsetUnit: '0.001' }),
  4: Object.freeze({ scale: 1, scaleUnit: '1', offset: -2.6, offsetUnit: '1' }),
});
const DEFAULT_GENERATOR_IP = '192.168.110.11';
const DEFAULT_GENERATOR_PORT = 5555;
const DEFAULT_SCOPE_BRIDGE_URL = 'ws://127.0.0.1:8765';
const SCOPE_SETTINGS_STORAGE_KEY = 'sivy-rigol-scope-settings';
const SCOPE_ACCESS_KEY_STORAGE_KEY = 'sivy-rigol-bridge-access-key';
const GENERATOR_SETTINGS_STORAGE_KEY = 'sivy-rigol-generator-settings';
const SUPPLY_SETTINGS_STORAGE_KEY = 'sivy-spd3303x-settings';

const CTRL = {
  POWER_OFF: 0x01,
  POWER_ON: 0x02,
  APPLY_DAC: 0x03,
  APPLY_CONFIG: 0x04,
  FORCE_SAMPLE: 0x05,
  RESET_EXT: 0x06,
  CLEAR_DIAG: 0x07,
  DAC_DEFAULT: 0x08,
  DAC_PROBE: 0x09,
  START_ARM: 0x0a,
  STOP_ARM: 0x0b,
  ENTER_LOW_POWER: 0x0c,
  SAVE_SETTINGS: 0x0d,
  APPLY_PROFILE: 0x0e,
};

const REG = {
  READ: 0x01,
  WRITE: 0x02,
  UPDATE_BITS: 0x03,
  OK: 0x00,
};

const REG_STATUS_NAMES = [
  '正常',
  '参数无效',
  '状态无效',
  '不支持',
  'I2C 错误',
  '拒绝执行',
];

const SIVY_TEST = {
  SNAPSHOT: 0x01,
  SELECTED_INIT_WRITE: 0x02,
  RESULT_REGISTER: 0x01,
  RESULT_INIT_WRITE: 0x02,
  RESULT_SUMMARY: 0x03,
  PASS: 0x00,
  MISMATCH: 0x01,
  IO_ERROR: 0x02,
};

const SIVY_REGISTER_NAMES = new Map([
  [0x00, 'GLB_CTRL0'], [0x02, 'GLB_CTRL1'], [0x04, 'PLL_CTRL'], [0x06, 'HSI_CTRL'],
  [0x0a, 'QSPI_CTRL'], [0x0c, 'MULTI_CHIP_CTRL'], [0x0e, 'CH0_CTRL'], [0x10, 'CH0_FEAT'],
  [0x12, 'CH0_AVG_WORKWIN'], [0x14, 'CH0_AVG_WAITWIN'], [0x16, 'CH1_CTRL'], [0x18, 'CH1_FEAT'],
  [0x1a, 'CH1_AVG_WORKWIN'], [0x1c, 'CH1_AVG_WAITWIN'], [0x1e, 'CH2_CTRL'], [0x20, 'CH2_FEAT'],
  [0x22, 'CH2_AVG_WORKWIN'], [0x24, 'CH2_AVG_WAITWIN'], [0x26, 'CH3_CTRL'], [0x28, 'CH3_FEAT'],
  [0x2a, 'CH3_AVG_WORKWIN'], [0x2c, 'CH3_AVG_WAITWIN'], [0x2e, 'COMP0_TRIM'], [0x30, 'COMP1_TRIM'],
  [0x32, 'COMP2_TRIM'], [0x34, 'COMP3_TRIM'], [0x36, 'SAMP_AMP_TRIM'], [0x38, 'PW_CTRL（CPW_CTRL）'],
  [0x3a, 'CO_CTRL'],
]);

const SIVY_REGISTER_EXPECTED = new Map([
  [0x00, 0x000c], [0x02, 0x0000], [0x04, 0x4021], [0x06, 0x1001],
  [0x0a, 0x0000], [0x0c, 0x0000], [0x0e, 0x000d], [0x10, 0x0000],
  [0x12, 0x0000], [0x14, 0x0000], [0x16, 0x000d], [0x18, 0x0000],
  [0x1a, 0x0000], [0x1c, 0x0000], [0x1e, 0x000d], [0x20, 0x0000],
  [0x22, 0x0000], [0x24, 0x0000], [0x26, 0x000d], [0x28, 0x0000],
  [0x2a, 0x0000], [0x2c, 0x0000], [0x2e, 0x0077], [0x30, 0x0077],
  [0x32, 0x0077], [0x34, 0x0077], [0x36, 0x8888], [0x38, 0x36db],
  [0x3a, 0x0000],
]);

const CHANNEL_COUNT = 4;
const CHANNEL_REGISTERS = Object.freeze(Array.from({ length: CHANNEL_COUNT }, (_, channel) => {
  const baseAddress = 0x0e + (channel * 0x08);
  return Object.freeze([
    { key: 'ctrl', name: `CH${channel}_CTRL`, addr: baseAddress, mask: 0xff3d, formula: 'CH_EN[0] | PGA_GAIN[5:2] | VTH[15:8]' },
    { key: 'feature', name: `CH${channel}_FEAT`, addr: baseAddress + 0x02, mask: 0x000f, formula: 'FEAT_SEL[0] | AVG_TRG_EN[1] | AVG_TRG_HA[3:2]' },
    { key: 'workWindow', name: `CH${channel}_AVG_WORKWIN`, addr: baseAddress + 0x04, mask: 0x0fff, formula: 'WORK_WINDOW[11:0]' },
    { key: 'waitWindow', name: `CH${channel}_AVG_WAITWIN`, addr: baseAddress + 0x06, mask: 0x0fff, formula: 'WAIT_WINDOW[11:0]' },
  ]);
}));

const CHANNEL_VTH = Object.freeze({
  minimumMillivolts: 8,
  maximumMillivolts: 2040,
  stepMillivolts: 8,
  encoding: 'code-times-8mv-v2',
});
const ANALOG_MONITOR_REGISTERS = Object.freeze([
  { name: 'GLB_CTRL0', addr: 0x00, mask: 0xe000 }, // TOUT_SEL [15:13]
  { name: 'GLB_CTRL1', addr: 0x02, mask: 0x0800 }, // T_SAMP_PD [11]
]);

const FREQUENCY_REGISTERS = Object.freeze([
  { key: 'glbCtrl0', name: 'GLB_CTRL0', addr: 0x00, mask: 0x061d },
  { key: 'glbCtrl1', name: 'GLB_CTRL1', addr: 0x02, mask: 0x45ff },
  { key: 'pllCtrl', name: 'PLL_CTRL', addr: 0x04, mask: 0xffff },
  { key: 'hsiCtrl', name: 'HSI_CTRL', addr: 0x06, mask: 0x1fff },
  { key: 'qspiCtrl', name: 'QSPI_CTRL', addr: 0x0a, mask: 0x0060 },
  { key: 'coCtrl', name: 'CO_CTRL', addr: 0x3a, mask: 0x0038 },
]);

const FREQUENCY_WRITE_ORDER = Object.freeze([0x06, 0x04, 0x0a, 0x3a, 0x00, 0x02]);
const PULSE_WIDTH_CYCLES = Object.freeze([1, 2, 3, 4, 5, 6, 10, 20]);
const PLL_INPUT_DIVISORS = Object.freeze([1, 2, 3, 4]);
const PLL_VCO_MULTIPLIERS = Object.freeze([32, 48, 64, 80, 96, 112, 128, 144]);
const PLL_OUTPUT_DIVISORS = Object.freeze([1, 2, 4, 8]);

const POWER_CONTROL_REGISTER = Object.freeze({
  name: 'PW_CTRL（CPW_CTRL）',
  addr: 0x38,
  mask: 0x7fff,
  fields: Object.freeze([
    { key: 'pwrCtl', name: 'PWR_CTL', label: '全局', shift: 0, element: 'PwrCtl', bits: '2:0' },
    { key: 'ampIn', name: 'PW_AMPIN', label: '输入运放', shift: 3, element: 'AmpIn', bits: '5:3' },
    { key: 'pga', name: 'PW_PGA', label: 'PGA', shift: 6, element: 'Pga', bits: '8:6' },
    { key: 'sampAmp', name: 'PW_SAMPAMP', label: '采样运放', shift: 9, element: 'SampAmp', bits: '11:9' },
    { key: 'comp', name: 'PW_COMP', label: '比较器', shift: 12, element: 'Comp', bits: '14:12' },
  ]),
});

const POWER_LEVELS = Object.freeze([
  { percent: 25, binary: '0b000' }, { percent: 50, binary: '0b001' },
  { percent: 75, binary: '0b010' }, { percent: 100, binary: '0b011' },
  { percent: 125, binary: '0b100' }, { percent: 150, binary: '0b101' },
  { percent: 175, binary: '0b110' }, { percent: 200, binary: '0b111' },
]);

const ASC_REG_TEST_PRESETS = {
  basic: [0x00, 0x08, 0x10, 0x11, 0x12, 0x13, 0x20, 0x21],
};

const SMP = {
  OP_READ: 0,
  OP_WRITE: 2,
  GROUP_OS: 0,
  GROUP_IMAGE: 1,
  IMG_STATE: 0,
  IMG_UPLOAD: 1,
  OS_RESET: 5,
};

const SMP_RC_NAMES = {
  1: '未知错误',
  2: '内存不足',
  3: '参数无效',
  4: '超时',
  5: '不存在',
  6: '状态错误',
  7: '响应过大',
  8: '不支持',
  9: '数据损坏',
  10: '忙',
  11: '访问被拒绝',
};

const state = {
  instrumentsOffBusy: false,
  instrumentsOffStatus: null,
  device: null,
  server: null,
  chars: {},
  smp: null,
  ctrlSeq: 0,
  regSeq: 0,
  sivyTestSeq: 0,
  sivyTestActiveSeq: null,
  pendingReg: new Map(),
  config: {
    version: 1,
    inputMode: 0,
    notify: true,
    sampleLog: true,
    dac: [1750, 1550, 1650, 1650],
    sampleIntervalMs: 0,
    profile: {
      enable: false,
      verify: true,
      entries: Array.from({ length: 8 }, (_, index) => ({
        enabled: false,
        reg: [0x00, 0x08, 0x10, 0x11, 0x12, 0x13, 0x20, 0x21][index],
        value: 0,
      })),
    },
  },
  samples: [],
  ascRegTestRows: [],
  sivyTestRows: [],
  channelRows: Array.from({ length: CHANNEL_COUNT }, () => []),
  frequencyRows: [],
  powerRows: [],
  sivyTestReferenceOutOfSync: false,
  sivyTestCompletion: null,
  otaBytes: null,
  otaName: '',
  otaInfo: null,
  otaSourceModifiedMs: 0,
  bluetoothReady: false,
  bleKeepConnected: false,
  bleReconnectTimer: 0,
  bleReconnectAttempt: 0,
  autoTest: {
    running: false,
    currentStep: null,
  },
  supply: { busy: false, status: null, output: null, measurement: null },
  scope: {
    source: 'video',
    connectionWanted: false,
    connectionSession: 0,
    reconnectTimer: null,
    reconnectAttempts: 0,
    heartbeatTimer: null,
    lastMessageAt: 0,
    streamOpenedAt: 0,
    lastHeartbeatAt: 0,
    lastFrameAt: null,
    videoNeedsKeyFrame: true,
    streamError: '',
    previewRequest: null,
    previewActive: false,
    lastPreviewAt: null,
    lastPreviewAttemptAt: -Infinity,
    videoParameterSets: {},
    settingsBusy: false,
    captureBusy: false,
    thresholdBusy: false,
    analogBusy: false,
    captureDirectory: null,
    captureStatus: null,
    socket: null,
    frame: null,
    screenshot: null,
    frameCount: 0,
    videoDecoder: null,
    videoGeneration: 0,
    videoQueue: [],
    videoPumping: false,
    videoFrameCount: 0,
    videoFpsCounter: { startedAt: performance.now(), frames: 0, fps: 0 },
    pendingVideoFrame: null,
    lastVideoFrame: null,
    videoFrameRequest: 0,
  },
};

const $ = (id) => document.getElementById(id);
const logView = $('logView');
const canvas = $('sampleCanvas');
const ctx = canvas.getContext('2d');
const scopeCanvas = $('scopeCanvas');
const scopeCtx = scopeCanvas.getContext('2d');

const LANGUAGE_STORAGE_KEY = 'sivy-asc-console-language';
const LANGUAGE_TEXT_EN = Object.freeze({
  '仪器输出与采集控制': 'Instrument output and acquisition control',
  '一键关闭输出并暂停': 'Disable outputs and stop acquisition',
  '关闭 DG4102 两路输出、SPD3303X 三路输出与定时器，暂停并断开示波器；已连接的 ASC 发送断电指令后断开 BLE。此操作不会切断三台仪器的交流供电；真正断电需要可控插座或网络 PDU，当前尚未配置。': 'Disable both DG4102 outputs and all SPD3303X outputs and timers; stop and disconnect the scope. Send power-off to a connected ASC, then disconnect BLE. This does not disconnect AC power to the three instruments. AC power control requires a controllable outlet or network PDU; none is configured.',
  '连接中断 · 自动重连中': 'Connection lost · Reconnecting',
  '画面连接已打开 · 等待首帧': 'Screen connection open · Waiting for first frame',
  '示波器在线 · 视频更新中': 'Scope online · Video updating',
  '示波器在线 · 截图更新中': 'Scope online · Screenshots updating',
  '实时截图更新中 · 视频恢复中': 'Live screenshots · Recovering video',
  '画面连接异常 · 正在恢复': 'Screen connection error · Recovering',
  '画面未更新 · 正在恢复': 'Screen not updating · Recovering',
  '等待 H.264 视频流': 'Waiting for H.264 video',
  '视频解码失败': 'Video decoding failed',
  '视频数据错误': 'Invalid video data',
  '示波器连接失败': 'Scope connection failed',
  'RIGOL 待连接': 'RIGOL disconnected',
  '示波器已断开': 'Scope disconnected',
  '尚无数据帧': 'No data frames',
  '示波器采集控制': 'Scope acquisition control',
  '运行 / 暂停（Run/Stop）': 'Run / Stop',
  '单次触发（Single）': 'Single',
  '读取采集状态': 'Read acquisition status',
  '后续采集点数（每通道）': 'Points per channel for new acquisitions',
  '1 万点（默认，脉冲有无测试）': '10,000 (default, pulse presence tests)',
  '10 万点（较多波形细节）': '100,000 (more waveform detail)',
  '100 万点（精细波形）': '1,000,000 (fine waveform detail)',
  '保持仪器设置': 'Keep instrument setting',
  '点数在本页启动新采集或 Single 前写入并回读；切换选项不会立即操作仪器。暂停和保存保留当前记录的全部原始点。1 万点适合当前约 120 ns 主脉冲的有无判断，不适合精确测宽或数纳秒尖峰；改变时基或脉冲变窄后需重新确认。':
    'Points are set and verified before starting a new acquisition or Single from this page. Changing this option does not operate the instrument immediately. Stop and save preserve every original point in the current record. 10,000 points suit presence tests for the current roughly 120 ns main pulses, not precise width measurements or few-nanosecond spikes. Recheck after changing the timebase or testing narrower pulses.',
  '每次暂停后回读信号发生器 CH1、CH2 的实际配置，写入同一 JSON 测试记录；读取失败会记录原因并提示，示波器数据仍保存。': 'After stopping, read back actual generator settings for CH1 and CH2 into the same JSON record. A failed readback is recorded and reported; scope data is still saved.',
  'Run/Stop 按仪器当前状态切换；Single 等待一次触发后停止，不会强制触发。状态为点击时回读。': 'Run/Stop toggles the actual instrument state. Single waits for one trigger and then stops. Status is sampled when clicked.',
  'Sivy ASC 寄存器控制台': 'Sivy ASC Register Console',
  'Sivy ASC 寄存器位域配置': 'Sivy ASC Register Bitfield Configuration',
  'ASC 寄存器控制台': 'ASC Register Console',
  'Sivy ASC CH0 寄存器控制台': 'Sivy ASC CH0 Test Console',
  'Sivy ASC CH0 位域配置': 'Sivy ASC CH0 Bitfield Configuration',
  '通道零寄存器控制台': 'Channel 0 Register Console',
  '未连接': 'Disconnected', '已连接': 'Connected', '扫描范围': 'Scan scope', '全部设备': 'All devices',
  '名称前缀': 'Name prefix', '目标服务': 'Target service', '前缀': 'Prefix', '连接设备': 'Connect device',
  '断开': 'Disconnect', '运行环境': 'Runtime environment', '页面来源': 'Page origin', '安全上下文': 'Secure context',
  '网页蓝牙': 'Web Bluetooth', '蓝牙适配器': 'Bluetooth adapter', '本机蓝牙': 'Local Bluetooth',
  '网页蓝牙不可用：请通过 HTTPS 或 http://localhost 提供此目录，不要直接打开 index.html。': 'Web Bluetooth unavailable: serve this directory over HTTPS or http://localhost instead of opening index.html directly.',
  '网页蓝牙不可用：请通过 HTTPS 或本地主机打开此页面。': 'Web Bluetooth unavailable: open this page over HTTPS or from localhost.',
  '网页蓝牙不可用：iPhone/iPad 的 Safari 和 iOS Chrome 不提供网页蓝牙。请使用 Android Chrome/Edge/Samsung Internet 或桌面版 Chrome/Edge。': 'Web Bluetooth is unavailable in Safari and Chrome on iPhone/iPad. Use Android Chrome, Edge, Samsung Internet, or desktop Chrome/Edge.',
  '网页蓝牙不可用：请使用带本机蓝牙适配器的 Android Chrome/Edge/Samsung Internet 或桌面版 Chrome/Edge。': 'Web Bluetooth unavailable: use Android Chrome, Edge, Samsung Internet, or desktop Chrome/Edge on a device with a Bluetooth adapter.',
  '状态': 'Status', '刷新状态': 'Refresh status', '电源': 'Power', '蓝牙': 'Bluetooth', '指示灯': 'LED',
  '采样通知': 'Sample notifications', 'ADC 成功': 'ADC OK', 'ADC 错误': 'ADC errors', 'DAC 成功': 'DAC OK',
  'I2C 错误': 'I2C errors', '应用状态': 'Application state', '配置档': 'Profile', '队列': 'Queue',
  '蓝牙丢弃': 'Bluetooth drops', '打开电源': 'Power on', '关闭电源': 'Power off', '开始布防': 'Start arm',
  '停止布防': 'Stop arm', '低功耗': 'Low power', '探测 DAC': 'Probe DAC', '清计数': 'Clear counters',
  '参数': 'Configuration', '读取': 'Read', '输入模式': 'Input mode', '双极性': 'Bipolar', '单边': 'Single-ended',
  'ADC 数据通知': 'ADC data notifications', 'UART 采样日志': 'UART sample log', 'A 脉冲下阈值': 'A pulse low threshold',
  'B 脉冲上阈值': 'B pulse high threshold', 'C 偏置': 'C bias', 'D 差分': 'D differential',
  '写入配置': 'Write configuration', '应用 DAC': 'Apply DAC', '应用配置': 'Apply configuration', '默认值': 'Defaults',
  'ASC 配置档': 'ASC profile', '应用配置档': 'Apply profile', '启用寄存器配置档': 'Enable register profile',
  '写入后校验': 'Verify after write', '寄存器': 'Register', '目标': 'Target', 'DAC 配置': 'DAC configuration',
  'MCU 状态': 'MCU status', '诊断计数': 'Diagnostics', '数据宽度': 'Data width', '16 位': '16-bit',
  '32 位': '32-bit', '8 位': '8-bit', '地址': 'Address', '数值': 'Value', '掩码': 'Mask',
  '写入': 'Write', '更新位': 'Update bits', 'ASC 寄存器测试': 'ASC Register Test', '导出 CSV': 'Export CSV',
  '清空': 'Clear', '预设': 'Preset', '基础读取': 'Basic reads', '当前配置档': 'Current profile', '自定义': 'Custom',
  '读取寄存器': 'Registers to read', '执行读取': 'Run reads', '执行完整流程': 'Run full flow',
  '启用写入校验': 'Enable write verification', '安全寄存器': 'Safe register', '测试值': 'Test value',
  '写入校验': 'Write verification', '步骤': 'Step', '操作': 'Operation', '期望值': 'Expected', '实际值': 'Actual',
  '说明': 'Notes', 'Sivy I2C 参考测试': 'Sivy I2C Reference Test',
  '由固件读取参考文件中的全部 29 个寄存器并在设备侧比较；网页显示逐项通知和最终通过/失败汇总。': 'The firmware reads all 29 reference registers and compares them on the device. This page shows each result notification and the final pass/fail summary.',
  '执行只读快照': 'Run read-only snapshot', '允许写 PW_CTRL（CPW_CTRL）[0x38] = 0x36DB': 'Allow PW_CTRL (CPW_CTRL) [0x38] = 0x36DB write',
  '请先确认允许写入 PW_CTRL（CPW_CTRL）[0x38] = 0x36DB': 'Confirm that writing PW_CTRL (CPW_CTRL) [0x38] = 0x36DB is allowed first.',
  '执行选定的初始化写入': 'Run selected initialization write', '等待固件测试结果': 'Waiting for firmware test results',
  '序号': 'Index', '名称': 'Name', '结果': 'Result', '匹配/不匹配/I2C 错误': 'Match / mismatch / I2C errors',
  'ASC 四通道寄存器配置': 'ASC Four-Channel Register Configuration',
  'CH0 至 CH3 使用相同的使能、PGA、阈值和特征提取位域；每个通道独立计算、掩码写入、回读反解和导出结果。': 'CH0 through CH3 use the same enable, PGA, threshold, and feature-extraction bitfields. Each channel calculates, writes masked bits, decodes readback, and exports results independently.',
  '确认写入当前通道可写位': 'Confirm writable-bit changes for this channel',
  'CH0 寄存器配置': 'CH0 Register Configuration', '读取 CH0 并反解': 'Read and decode CH0',
  '写入并回读校验': 'Write and verify readback', '清空结果': 'Clear results',
  '控件只覆盖 CH0 的可写位：CH0_CTRL[0x0E]、CH0_FEAT[0x10]、CH0_AVG_WORKWIN[0x12]、CH0_AVG_WAITWIN[0x14]。 页面实时计算位域值，并使用掩码更新保留位不变。': 'Controls cover only CH0 writable bits: CH0_CTRL[0x0E], CH0_FEAT[0x10], CH0_AVG_WORKWIN[0x12], and CH0_AVG_WAITWIN[0x14]. Values are calculated live and masked updates preserve reserved bits.',
  '阈值电压 VTH（mV，bits 15:8）': 'VTH threshold voltage (mV, bits 15:8)',
  '仅支持 8 mV 整数档；页面会自动换算 VTH 原始码': '8–2040 mV in 8 mV steps; 0x01 = 8 mV and 0xFF = 2040 mV.',
  '特征模式（FEAT_SEL，bit 0）': 'Feature mode (FEAT_SEL, bit 0)', '脉冲时间戳': 'Pulse timestamp',
  '窗口内周期均值': 'In-window periodic average', '均值触发（AVG_TRG_EN，bit 1）': 'Average trigger (AVG_TRG_EN, bit 1)',
  '均值触发边沿（AVG_TRG_HA，bits 3:2）': 'Average trigger edge (AVG_TRG_HA, bits 3:2)',
  '上升沿': 'Rising edge', '下降沿': 'Falling edge', '上升沿或下降沿': 'Rising or falling edge',
  '工作窗口（bits 11:0）': 'Work window (bits 11:0)', '等待窗口（bits 11:0）': 'Wait window (bits 11:0)',
  '读写前打开 ASC 外部电源': 'Power ASC externally before read/write', '确认写入 CH0 可写位': 'Confirm CH0 writable-bit write',
  '可写掩码': 'Writable mask', '计算值': 'Calculated value', '位域计算': 'Bitfield calculation',
  '调整控件后会实时显示计算寄存器值；写入前需要勾选确认。': 'Adjust controls to calculate register values live; confirmation is required before writing.',
  'ASC 时钟与频率控制': 'ASC Clock and Frequency Control',
  '控件来自寄存器表 v4p4，覆盖系统时钟、PLL/HSI、MC 分频、输出脉宽、输入带宽、QSPI 分频和 CO 时钟输出。 页面只更新对应位域，其他控制位与保留位保持不变。': 'Controls are based on register table v4p4 and cover the system clock, PLL/HSI, MC divider, output pulse width, input bandwidth, QSPI divider, and CO clock output. Only the listed bitfields are updated; all other control and reserved bits are preserved.',
  '系统时钟与输出脉冲': 'System clock and output pulse',
  '工作频率（CLK_SEL，bit 0）': 'Operating frequency (CLK_SEL, bit 0)',
  '主时钟来源（CLK_IN_SEL，bit 0）': 'Main clock source (CLK_IN_SEL, bit 0)',
  'HSI 内部振荡器': 'HSI internal oscillator',
  'MC 输入分频（MC_SEL，bits 8:1）': 'MC input divider (MC_SEL, bits 8:1)',
  '0：不分频；2 至 254：偶数分频': '0: no division; 2 to 254: even-number divisors',
  '输出脉宽（SAMP_CTRL，bits 4:2）': 'Output pulse width (SAMP_CTRL, bits 4:2)',
  '4 MC（默认）': '4 MC (default)',
  '通道输入带宽（CC_SEL，bits 10:9）': 'Channel input bandwidth (CC_SEL, bits 10:9)',
  '> 2 MHz（默认）': '> 2 MHz (default)', '1 MHz 至 2 MHz': '1 MHz to 2 MHz',
  '800 kHz 至 1 MHz': '800 kHz to 1 MHz',
  '采样开关（SAMPSW_SEL，bit 10）': 'Sampling switch (SAMPSW_SEL, bit 10)',
  '低速开关（默认）': 'Low-speed switch (default)', '高速开关（输入 > 1 MHz）': 'High-speed switch (input > 1 MHz)',
  'PLL 输入与调节': 'PLL input and tuning',
  'PLL 输入来源（PLL_CLK_SEL，bit 14）': 'PLL input source (PLL_CLK_SEL, bit 14)',
  'ECLK / HSE 外部晶振': 'ECLK / HSE external crystal',
  '外部输入频率（MHz，仅用于预计）': 'External input frequency (MHz, estimate only)',
  '选择 ECLK/HSE 时填写；不会写入寄存器': 'Required for ECLK/HSE; this value is not written to a register',
  'PLL 预计输出频率：--': 'Estimated PLL output frequency: --',
  'PLL 使能（PLL_EN，bit 0）': 'PLL enable (PLL_EN, bit 0)',
  '电荷泵增益（PLL_DICP，bit 1）': 'Charge-pump gain (PLL_DICP, bit 1)', '0（默认）': '0 (default)',
  'KVCO 调节（RES_PLL_CTR，bits 5:2）': 'KVCO tuning (RES_PLL_CTR, bits 5:2)',
  '0：频率较大；8：默认；15：频率较小': '0: higher frequency; 8: default; 15: lower frequency',
  '输入分频 M（PLL_DM，bits 7:6）': 'Input divider M (PLL_DM, bits 7:6)',
  'VCO 倍频 N（PLL_DN，bits 10:8）': 'VCO multiplier N (PLL_DN, bits 10:8)',
  '输出分频 P（PLL_DP，bits 12:11）': 'Output divider P (PLL_DP, bits 12:11)',
  'PLL 旁路（PLL_BYPASS，bit 13）': 'PLL bypass (PLL_BYPASS, bit 13)',
  'PLL 功耗（PLL_PW，bits 15:14）': 'PLL power (PLL_PW, bits 15:14)', '100%（默认）': '100% (default)',
  'HSI 使能（HSI_EN，bit 0）': 'HSI enable (HSI_EN, bit 0)',
  'HSI 标称频率（HSI_SEL，bit 1）': 'HSI nominal frequency (HSI_SEL, bit 1)',
  '48 MHz（默认）': '48 MHz (default)',
  'HSI 粗调（HSI_TRIM[10:6]）': 'HSI coarse trim (HSI_TRIM[10:6])',
  'HSI 细调（HSI_TRIM[5:0]）': 'HSI fine trim (HSI_TRIM[5:0])',
  '接口与时钟输出': 'Interface and clock output',
  'QSPI 主模式时钟分频（SCLK_FRQ，bits 6:5）': 'QSPI master clock divider (SCLK_FRQ, bits 6:5)',
  '不分频': 'No division',
  'CO 时钟输出（COSEL，bits 5:3）': 'CO clock output (COSEL, bits 5:3)',
  '关闭': 'Disabled', 'ECLK 外部晶振': 'ECLK external crystal', '系统时钟': 'System clock',
  '保留值 0b101': 'Reserved value 0b101', '保留值 0b110': 'Reserved value 0b110', '保留值 0b111': 'Reserved value 0b111',
  '确认写入时钟与频率位域': 'Confirm clock and frequency bitfield write',
  '调整控件后会实时显示频率相关寄存器值；写入前需要勾选确认。': 'Adjust controls to calculate frequency-related registers live; confirmation is required before writing.',
  'ASC 功耗控制器': 'ASC Power Controller', '读取并反解': 'Read and decode', '应用挡位并回读': 'Apply level and read back',
  '写入，不修改保留的 bit 15。': 'to write without changing reserved bit 15.',
  'bits 2:0 · 全局': 'bits 2:0 · Global', 'bits 5:3 · 输入运放': 'bits 5:3 · Input amplifier',
  'bits 11:9 · 采样运放': 'bits 11:9 · Sampling amplifier', 'bits 14:12 · 比较器': 'bits 14:12 · Comparator',
  '五个滑块分别配置 PW_CTRL（旧名 CPW_CTRL）[0x38] 的全局、输入运放、PGA、采样运放和比较器功耗。 每个字段可独立选择 25% 至 200%；页面通过 UPDATE_BITS 掩码 0x7FFF 写入，不修改保留的 bit 15。': 'Five sliders independently configure global, input-amplifier, PGA, sampling-amplifier, and comparator power in PW_CTRL (formerly CPW_CTRL) [0x38]. Each field can be set from 25% to 200%. UPDATE_BITS uses mask 0x7FFF and preserves bit 15.',
  '五个滑块分别配置 PW_CTRL（旧名 CPW_CTRL）[0x38] 的全局、输入运放、PGA、采样运放和比较器功耗。 每个字段可独立选择 25% 至 200%；页面通过 UPDATE_BITS 掩码': 'Five sliders independently configure global, input-amplifier, PGA, sampling-amplifier, and comparator power in PW_CTRL (formerly CPW_CTRL) [0x38]. Each field can be set from 25% to 200%. UPDATE_BITS uses mask',
  '确认写入 PW_CTRL 的五个独立功耗字段': 'Confirm the five independent PW_CTRL power fields',
  '五个滑块可独立调整；写入前需要勾选确认。': 'The five sliders can be adjusted independently; confirmation is required before writing.',
  '采样': 'Sampling', '清图': 'Clear plot', '0 个采样': '0 samples', '最新值：--': 'Latest: --',
  '镜像状态': 'Image state', '未选择文件': 'No file selected', '空闲': 'Idle', '上传并测试': 'Upload and test',
  '选择 OTA 文件': 'Choose OTA file',
  '重启': 'Restart', '事件': 'Events', '0x3：1x（默认）': '0x3: 1x (default)',
  '一键自动测试': 'One-Click Automatic Test', '一键连接并测试': 'Connect and run all tests',
  '依次连接 Sivy 蓝牙设备、执行 I²C 参考测试，并只配置 CH1 的 32 mV 阈值。 浏览器出于安全限制要求在选择器中人工点选一次 Sivy 设备，其余步骤自动完成。':
    'Connect to the Sivy Bluetooth device, run the I²C reference test, and configure only CH1 with a 32 mV threshold. Browser security requires selecting the Sivy device once in the picker; all remaining steps run automatically.',
  '连接目标蓝牙设备': 'Connect target Bluetooth device', '待执行': 'Pending',
  '名称以 Sivy 开头；目标地址 C3:09:E1:7D:0D:08': 'Name starts with Sivy; target address C3:09:E1:7D:0D:08',
  '等待上一步': 'Waiting for previous step', 'Sivy I²C 参考测试': 'Sivy I²C Reference Test',
  '仅数值不匹配时给出警告并继续；I²C 通信错误会中止流程。':
    'Value-only mismatches produce a warning and continue; I²C communication errors stop the workflow.',
  '配置 CH1 并回读校验': 'Configure CH1 and verify readback',
  '勾选可写位确认，设置阈值 32 mV，执行掩码写入和四项寄存器回读。':
    'Confirm writable bits, set the threshold to 32 mV, then perform masked writes and readback verification for four registers.',
  '实时波形监视': 'Live Waveform Monitor', 'BLE 待连接': 'BLE disconnected', '等待 RIGOL 实时画面': 'Waiting for the RIGOL live view',
  '连接示波器后直接显示原厂 H.264 图像流。': 'Connect the oscilloscope to show its native H.264 stream directly.',
  '数据源：ASC BLE ADC': 'Source: ASC BLE ADC', '尚无数据帧': 'No data frames',
  '显示源': 'Display source', 'RIGOL 高帧率实时画面': 'RIGOL high-frame-rate live view',
  'RIGOL 截图兼容模式': 'RIGOL screenshot compatibility mode',
  '示波器 IP': 'Oscilloscope IP', '截图刷新间隔': 'Screenshot interval', '数据桥地址': 'Data bridge URL',
  '示波器量程与偏移': 'Oscilloscope scale and offset', '读取全部设置': 'Read all settings',
  '阈值测试记录': 'Threshold test recording', '芯片 CH1 阈值': 'Chip CH1 threshold',
  '读取当前阈值': 'Read current threshold', '设置 CH1 阈值': 'Set CH1 threshold',
  'CH1–CH4 已填入默认值（CH1 与 CH2 相同），尚未写入仪器。点击应用通道才会生效。':
    'CH1–CH4 show page defaults (CH1 matches CH2); click Apply channel to send them to the scope.',
  '保存前自动回读芯片 CH1 阈值并按其 mV 值命名；次数可留空自动编号。判定读取 CH1−CH2 实测差分及 CH3/CH4 脉冲；缺少有效 CH1 波形则不判通过。':
    'Each save reads the actual chip CH1 threshold and names the run in mV; blank trial numbers auto-increment. Assessment uses measured CH1−CH2 and CH3/CH4 pulses. Invalid CH1 data cannot pass.',
  '下一个阈值（+8 mV）': 'Next threshold (+8 mV)',
  '连接芯片后读取实际 CH1 阈值；写入只修改 VTH 位并回读确认。': 'Connect the chip to read its actual CH1 threshold. Writes change VTH bits only and verify readback.',
  '连接芯片后保存；每次保存自动回读 CH1 阈值，次数可留空。': 'Connect the chip before saving. Each save reads the actual CH1 threshold; trial number may be blank.',
  '保存前通过 BLE 回读芯片 CH1 实际阈值并据此命名；回读失败则不保存。运行中会先暂停；已暂停也可直接保存。保存已开启模拟通道的完整采集内存数据 CSV、截图和测试信息，保存后保持暂停。次数留空按同阈值最大编号加一；已有记录不会覆盖。保存与判定分开操作；保存完成后可点击“判定最新记录”。判定时 CH3 或 CH4 均可先触发；按 CH2 三角波上升、下降半周期分组，每半周期最多两个同类候选，出现三个或混合两种输出判异常。每组选一个后，相邻差分电压变化相对目标的上、下两个方向的平均绝对偏差均需不超过 30%；多种选法都满足时显示“待复核”。':
    'Before saving, read the actual chip CH1 threshold over BLE and use it for the folder name; a failed read prevents saving. Stop acquisition if needed, then export complete CSVs, screenshot and metadata. Leave the trial blank for automatic numbering. Saving and assessment are separate. Assessment groups CH3/CH4 pulses by CH2 triangle half-cycle, allows at most two same-output candidates per half-cycle, and checks whether the mean absolute error for each direction is at most 30%. Multiple valid selections require review.',
  '测试次数 x': 'Trial number x', '选择保存文件夹': 'Choose save folder',
  '使用默认 runs 文件夹': 'Use default runs folder', '选择其他保存文件夹': 'Choose another save folder',
  '暂停并保存当前数据': 'Stop and save current data', '暂停、保存并判定': 'Stop, save and assess', '尚未选择保存文件夹': 'No save folder selected',
  '暂停并保存数据': 'Stop and save data', '按记录名判定': 'Assess named run', '判定最新记录': 'Assess latest run',
  '已保存记录名': 'Saved run name', '重新判定已有 CSV': 'Reassess saved CSVs',
  '判定指定数据：在“已保存记录名”填默认 runs 下的文件夹名（例如 32_1），点击“按记录名判定”；也可直接点击“判定最新记录”，自动选取最近保存的完整可判定记录。目标取文件夹名末尾 _次数 之前的 mV 数值（32_1 → 32 mV），不读取上方输入框；只读取 CH2、CH3、CH4 CSV，不访问仪器，也不改原始文件。':
    'Enter a folder name under the default runs directory (such as 32_1) and click Assess named run, or click Assess latest run to select the newest complete assessable capture. The target comes from the folder name, not the input above. Assessment reads CH2/CH3/CH4 CSVs without contacting instruments or changing source files.',
  '点击判定后显示脉冲数量及全部相邻差分电压变化。': 'Assessment displays pulse count and every adjacent differential voltage step.',
  '运行中会先暂停；已暂停也可直接保存，无需先连接 BLE 或实时画面。保存已开启模拟通道的完整采集内存数据 CSV、截图和测试信息，保存后保持暂停。数据量大时会分块写入并显示进度，请勿操作示波器或关闭页面。次数留空按同阈值最大编号加一；已有记录不会覆盖。保存与判定分开操作；保存完成后可点击“判定最新记录”。判定时 CH3 或 CH4 均可先触发；按 CH2 三角波上升、下降半周期分组，每半周期最多两个同类候选，出现三个或混合两种输出判异常。每组选一个后，相邻差分电压变化相对目标的上、下两个方向的平均绝对偏差均需不超过 30%；多种选法都满足时显示“待复核”。':
    'Saving stops the scope and exports CSVs, screenshot and metadata without assessing. Then assess by name or select the newest complete run. CH3 or CH4 can pulse first; each CH2 triangle half-cycle allows up to two same-output candidates. Three pulses or mixed output types in one half-cycle fail. Mean absolute error in each direction must be at most 30%; multiple valid choices require review.',
  '要复查旧数据，在“已保存记录名”填默认 runs 下的文件夹名（例如 32_1），点击“重新判定已有 CSV”。判定目标直接取文件夹名末尾 _次数 之前的 mV 数值（32_1 → 32 mV），不读取上方输入框；只读取 CH2、CH3、CH4 CSV，不访问仪器，也不改原始文件。':
    'To reassess an earlier run, enter its default-runs folder name (for example 32_1) and click Reassess saved CSVs. The mV target comes from the folder prefix before the final trial suffix (32_1 means 32 mV), not the input above. This only reads CH2, CH3 and CH4 CSVs and does not contact instruments or change source files.',
  '保存后显示脉冲数量及全部相邻阈值差判定。': 'After saving, show pulse count and all consecutive threshold differences.',
  '填写阈值后保存；阈值与次数均无默认值。': 'Enter a threshold to save. Threshold and trial number have no defaults.',
  '运行中会先暂停；已暂停也可直接保存，无需先连接 BLE 或实时画面。保存已开启模拟通道的完整采集内存数据 CSV、截图和测试信息，保存后保持暂停。数据量大时会分块写入并显示进度，请勿操作示波器或关闭页面。次数留空按同阈值最大编号加一；已有记录不会覆盖。阈值仅用于命名。':
    'Stops acquisition if running; an already stopped scope can be saved directly without BLE or live video. Saves the full acquired memory of enabled analog channels as CSV, with a screenshot and test metadata. The scope remains stopped. Large records stream to disk with progress; keep this page open and do not operate the scope. Blank trial uses the highest number for the same threshold plus one. Existing records are not overwritten. The threshold is a label only.',
  '运行中会先暂停；已暂停也可直接保存，无需先连接 BLE 或实时画面。保存已开启模拟通道的完整采集内存数据 CSV、截图和测试信息，保存后保持暂停。数据量大时会分块写入并显示进度，请勿操作示波器或关闭页面。次数留空按同阈值最大编号加一；已有记录不会覆盖。默认 runs 模式下，输入正数 mV 阈值（如 32 或 32mV）会自动判定：CH3 或 CH4 均可先触发；按 CH2 三角波上升、下降半周期分组，每半周期最多两个同类候选，出现三个或混合两种输出判异常。每组选一个后，相邻电压差相对目标的上、下两个方向的平均绝对偏差均需不超过 30%；多种选法都满足时显示“待复核”。其他码值仅作文件名，不判定。':
    'Saving stops the scope and exports full CSVs, screenshot and metadata. In the default runs folder, a positive mV target accepts either CH3 or CH4 first. Events are grouped by rising and falling CH2 triangle half-cycles. Each half-cycle may have up to two same-output candidates; three or mixed output types are a fault. One event is chosen per group. Mean absolute error in each direction must be at most 30%. Multiple valid choices require review. Other labels are filenames only.',
  'CH1–CH4 的垂直量程与偏移独立；主时基由所有通道共用，无法按通道分别设置。':
    'CH1–CH4 have independent vertical scales and offsets. The main timebase is shared by all channels and cannot be set separately for each channel.',
  '通道': 'Channel', '垂直量程（每格）': 'Vertical scale (per division)',
  '垂直偏移（可正可负）': 'Vertical offset (signed)', '操作': 'Actions',
  '应用通道': 'Apply channel', '主时基（所有通道，时间/格）': 'Main timebase (all channels, time/div)',
  '应用主时基': 'Apply timebase',
  '偏移单位为电压，0 为零偏移，正负方向与仪器面板一致。仅点击应用才会写入，并回读实际值；可设置范围取决于探头倍率和输入阻抗。':
    'Offset is a voltage; 0 means zero offset and the sign follows the instrument panel. Settings are written only when you click Apply, then read back. Available ranges depend on probe attenuation and input impedance.',
  'CH2–CH4 已填入固定默认值，尚未写入仪器。点击应用通道才会生效；读取全部设置会显示仪器实际值。':
    'CH2–CH4 show fixed defaults that have not been sent to the instrument. Click Apply channel to write them; Read all settings displays actual instrument values.',
  '访问密钥': 'Access key', '本机桥可留空': 'Leave empty for the local bridge',
  '本机使用保持 ws://127.0.0.1:8765；公网桥应填写 wss:// 地址和访问密钥。使用前请手动运行 start-scope-bridge.cmd。':
    'Keep ws://127.0.0.1:8765 locally. A public bridge requires a wss:// URL and access key. Run start-scope-bridge.cmd manually before use.',
  'BLE 数据已接入': 'BLE data ready', '原厂高帧率画面': 'Native high-frame-rate view',
  '全屏显示': 'Fullscreen', '退出全屏': 'Exit fullscreen',
  '放大画面': 'Enlarge view', '恢复大小': 'Restore size',
  '连接数据源': 'Connect data source', '断开数据源': 'Disconnect data source',
  'RIGOL MHO 5054 · 192.168.110.10': 'RIGOL MHO 5054 · 192.168.110.10',
  '默认播放 H.264 实时画面。画面停更时尝试截图回退并恢复视频连接；状态区分画面更新与仅连接打开。MAC 仅用于核对，连接使用 IP。':
    'Plays H.264 live video by default. If frames stop, attempts screenshot fallback and video recovery. Status distinguishes updating frames from an open connection. MAC is for identification only; the IP is used to connect.',
  '信号发生器 RIGOL DG4102': 'RIGOL DG4102 Signal Generator',
  '直流电源 SIGLENT SPD3303X': 'SIGLENT SPD3303X DC Power Supply',
  '展开控制': 'Controls',
  '设置供给被测设备的电压与最大电流，并控制所选通道的输出。': 'Set voltage/current-limit setpoints, read actual output voltage/current, and control the selected channel.',
  '电源 IP': 'Power supply IP', '请输入仪器 IP': 'Enter instrument IP',
  '电源通道': 'Power channel', '电压设定值（V）': 'Voltage setpoint (V)', '限流设定值（A）': 'Current-limit setpoint (A)',
  '先读取或输入': 'Read or enter a value', '应用电压与最大电流': 'Apply voltage and current limit',
  '读取会分别显示电压／限流设定值与电源端实际输出电压／电流。': 'Read shows voltage/current-limit setpoints separately from actual supply-terminal output voltage/current.',
  '开启当前通道输出': 'Enable selected channel output', '关闭当前通道输出': 'Disable selected channel output',
  '输出状态尚未读取。': 'Output state has not been read.',
  '共用现有数据桥。应用参数保持输出开关状态；开启或关闭输出仅操作所选通道，使用仪器中已生效的参数。修改参数后请先应用。请使用独立模式并关闭该通道定时器。':
    'Shares the existing bridge. Applying setpoints preserves output state. Output controls affect only the selected channel and use the setpoints already stored on the instrument. Apply edited setpoints first. Use independent mode with that channel timer off.',
  '默认 CH1、三角波、1 Vpp、1 kHz。调整后点击一次即可写入并打开输出。':
    'Defaults to CH1, triangle, 1 Vpp, 1 kHz. Click once to apply the settings and enable the output.',
  '信号发生器 IP': 'Signal-generator IP', '输出通道': 'Output channel', '波形': 'Waveform',
  '三角波': 'Triangle', '正弦波': 'Sine', '方波': 'Square', '脉冲': 'Pulse',
  '幅值（Vpp）': 'Amplitude (Vpp)', '频率（Hz）': 'Frequency (Hz)', '输出负载': 'Output load',
  '高阻（High-Z）': 'High-Z', '应用并打开输出': 'Apply and enable output',
  '读取设定与实测值': 'Read setpoints and measured output', '关闭当前通道': 'Disable current channel',
  '方波和脉冲默认使用 50% 占空比；三角波使用固定 50% 对称度。该操作不会加入一键自动测试。':
    'Square and pulse use 50% duty by default; triangle uses 50% symmetry. This operation is not part of the one-click workflow.',
  '0x8：0.25x（低噪声档）': '0x8: 0.25x (low-noise)', '0x9：0.333x（低噪声档）': '0x9: 0.333x (low-noise)',
  '0xA：0.4x（低噪声档）': '0xA: 0.4x (low-noise)', '0xB：0.5x（低噪声档）': '0xB: 0.5x (low-noise)',
  '0xC：0.667x（低噪声档）': '0xC: 0.667x (low-noise)', '0xD：1x（低噪声档）': '0xD: 1x (low-noise)',
  '0xE：1.333x（低噪声档）': '0xE: 1.333x (low-noise)', '0xF：2x（低噪声档）': '0xF: 2x (low-noise)',
});

const LANGUAGE_FRAGMENT_EN = Object.freeze([
  ['自动测试正在执行', 'Automated test is running'],
  ['自动测试已完成', 'Automated test completed'],
  ['自动测试已中止', 'Automated test stopped'],
  ['蓝牙连接步骤', 'Bluetooth connection step'],
  ['正在打开 Sivy 设备选择器', 'Opening the Sivy device picker'],
  ['浏览器选择器中，请选择名称以 Sivy 开头的设备', 'In the browser picker, select the device whose name starts with Sivy'],
  ['浏览器不提供蓝牙 MAC 地址，选择时请核对目标地址', 'Browsers do not expose the Bluetooth MAC address; verify the target address in the picker'],
  ['当前连接不是 Sivy 设备', 'The current connection is not a Sivy device'],
  ['正在执行 Sivy I²C 参考测试', 'Running the Sivy I²C reference test'],
  ['参考测试完成', 'Reference test completed'],
  ['数值不匹配，按流程继续', 'Value mismatches found; continuing as configured'],
  ['I²C 通信错误，流程已停止', 'I²C communication errors found; workflow stopped'],
  ['参考表不一致，流程已停止', 'Reference table mismatch; workflow stopped'],
  ['测试结果不完整，流程已停止', 'Incomplete test results; workflow stopped'],
  ['正在配置 CH1', 'Configuring CH1'],
  ['阈值 32 mV，准备掩码写入', 'Threshold is 32 mV; preparing masked writes'],
  ['CH1 已写入并回读校验通过', 'CH1 writes and readback verification passed'],
  ['CH1 回读校验失败，流程已停止', 'CH1 readback verification failed; workflow stopped'],
  ['后续步骤已锁定', 'Remaining steps are blocked'],
  ['已完成全部自动步骤，可以查看下方波形', 'All automated steps completed; review the waveform below'],
  ['连接数据源失败', 'Unable to connect data source'],
  ['外部示波器数据源已连接', 'External oscilloscope data source connected'],
  ['外部示波器数据源已断开', 'External oscilloscope data source disconnected'],
  ['外部示波器数据格式无效', 'Invalid external oscilloscope data format'],
  ['收到波形帧', 'Waveform frame received'],
  ['收到示波器截图', 'Oscilloscope screenshot received'],
  ['等待外部示波器数据', 'Waiting for external oscilloscope data'],
  ['正在显示 ASC BLE 实时采样', 'Showing ASC BLE live samples'],
  ['尚无波形数据', 'No waveform data yet'],
  ['数据源地址必须使用 ws:// 或 wss://', 'The data-source URL must use ws:// or wss://'],
  ['固定 MAC 地址无法由网页直接校验', 'The web page cannot directly verify the fixed MAC address'],
  ['设备名称', 'Device name'], ['设备标识', 'Device ID'], ['匹配', 'match'], ['不匹配', 'mismatch'],
  ['I²C 错误', 'I²C errors'], ['自动流程', 'Automated workflow'], ['配置 CH1', 'Configure CH1'],
  ['正在读取频率相关寄存器并反解位域', 'Reading frequency-related registers and decoding bitfields'],
  ['正在按安全顺序写入时钟与频率位域', 'Writing clock and frequency bitfields in source-safe order'],
  ['全部频率相关寄存器均已写入并回读校验通过。', 'All frequency-related registers passed write and readback verification.'],
  ['已读取六个频率相关寄存器，并已反解到配置控件。', 'Read six frequency-related registers and decoded them into the controls.'],
  ['调整控件后会实时显示频率相关寄存器值', 'Adjust controls to calculate frequency-related register values live'],
  ['频率寄存器计算失败', 'Frequency register calculation failed'],
  ['当前时钟链路依赖 HSI，但 HSI_EN 已关闭', 'The current clock path depends on HSI, but HSI_EN is disabled'],
  ['主时钟已选择 PLL，但 PLL_EN 已关闭且未旁路', 'PLL is selected as the main clock, but PLL_EN is disabled and bypass is off'],
  ['频率位域与计算值一致', 'Frequency bitfields match the calculated value'],
  ['个寄存器的频率位域与计算值不匹配', ' frequency register bitfields differ from the calculated values'],
  ['非目标位不参与比较', 'Non-target bits are excluded from comparison'],
  ['确认允许写入时钟与频率位域', 'Confirm that writing clock and frequency bitfields is allowed'],
  ['MC_SEL 只能为 0 或 2 至 254 的偶数', 'MC_SEL must be 0 or an even divisor from 2 to 254'],
  ['是保留值，请选择 0 至 4', 'is reserved; select a value from 0 through 4'],
  ['PLL 输出跟随', 'PLL output follows'], ['未计 HSI_TRIM 偏移', 'excluding HSI_TRIM offset'],
  ['PLL 预计输出频率：请输入 ECLK/HSE 输入频率。', 'Estimated PLL output frequency: enter the ECLK/HSE input frequency.'],
  ['PLL 预计输出频率：', 'Estimated PLL output frequency: '], ['请输入输入频率', 'enter the input frequency'],
  ['旁路', 'bypass'], ['必须是大于 0 的有效频率', 'must be a valid frequency greater than 0'],
  ['不参与输出频率', 'do not affect the output frequency'],
  ['按寄存器分频定义', 'Using the register divider definitions'], ['PLL 输出', 'PLL output'], ['倍率', 'ratio'],
  ['粗调码', 'coarse code'], ['细调码', 'fine code'],
  ['切换或调节频率后芯片至少需要 1 µs 稳定时间', 'The device needs at least 1 µs to settle after switching or tuning the frequency'],
  ['粗调', 'coarse trim'], ['细调', 'fine trim'], ['不分频', 'no division'], ['系统时钟', 'system clock'], ['关闭', 'Disabled'],
  ['频率控制 CSV 未导出：没有读写结果', 'Frequency-control CSV not exported: there are no results'],
  ['频率控制 CSV 已导出：', 'Frequency-control CSV exported: '],
  ['五个独立功耗字段已回读校验', 'Five independent power fields passed readback verification'],
  ['PW_CTRL 的五个独立功耗字段已写入并回读校验通过。', 'The five independent PW_CTRL power fields passed write and readback verification.'],
  ['PW_CTRL 回读值与所选独立功耗挡位不一致。', 'PW_CTRL readback differs from the selected independent power levels.'],
  ['已读取 PW_CTRL，并已反解到五个独立滑块。', 'Read PW_CTRL and decoded it into five independent sliders.'],
  ['已反解到五个独立滑块', 'Decoded into five independent sliders'],
  ['正在写入五个独立功耗字段', 'Writing five independent power fields'],
  ['确认允许写入 PW_CTRL 的五个独立功耗字段', 'Confirm that writing the five independent PW_CTRL power fields is allowed'],
  ['五路独立', 'Five independent fields'], ['功耗挡位', 'power level'], ['档位', 'level'],
  ['五个滑块分别配置', 'Five sliders independently configure'],
  ['每个字段可独立选择', 'Each field can independently select'],
  ['目标 PW_CTRL', 'Target PW_CTRL'], ['bit 15 保留', 'bit 15 is preserved'],
  ['将通过本机扫描附近设备', 'will scan nearby devices using the local Bluetooth adapter'],
  ['设备扫描附近设备', 'device to scan nearby devices'], ['移动', 'mobile'], ['本地主机', 'localhost'],
  ['网页测试控制台版本', 'Web test console version'], ['网页蓝牙不可用', 'Web Bluetooth unavailable'],
  ['网页蓝牙已就绪', 'Web Bluetooth is ready'], ['当前页面不是安全上下文', 'The current page is not a secure context'],
  ['固件期望值不一致', 'Firmware reference mismatch'], ['固件参考值与 Excel 不一致', 'Firmware reference differs from Excel'],
  ['等待固件测试结果', 'Waiting for firmware test results'], ['正在执行测试并回传结果', 'The firmware is running the test and returning results'],
  ['初始化写入', 'Initialization write'], ['数值不匹配', 'Value mismatch'], ['已读取并等待反解', 'Read; waiting for decode'],
  ['已读取并反解到配置控件', 'Read and decoded into controls'],
  ['正在读取 CH0 寄存器并反解位域', 'Reading CH0 registers and decoding bitfields'],
  ['正在读取 CH1 寄存器并反解位域', 'Reading CH1 registers and decoding bitfields'],
  ['正在读取 CH2 寄存器并反解位域', 'Reading CH2 registers and decoding bitfields'],
  ['正在读取 CH3 寄存器并反解位域', 'Reading CH3 registers and decoding bitfields'],
  ['正在按位域掩码写入 CH0 寄存器', 'Writing CH0 registers with bitfield masks'],
  ['正在按位域掩码写入 CH1 寄存器', 'Writing CH1 registers with bitfield masks'],
  ['正在按位域掩码写入 CH2 寄存器', 'Writing CH2 registers with bitfield masks'],
  ['正在按位域掩码写入 CH3 寄存器', 'Writing CH3 registers with bitfield masks'],
  ['正在读取 PW_CTRL 并反解五个功耗字段', 'Reading PW_CTRL and decoding five power fields'],
  ['写入后的四个 CH0 寄存器均已回读校验通过。', 'All four CH0 registers passed readback verification.'],
  ['写入后的四个 CH1 寄存器均已回读校验通过。', 'All four CH1 registers passed readback verification.'],
  ['写入后的四个 CH2 寄存器均已回读校验通过。', 'All four CH2 registers passed readback verification.'],
  ['写入后的四个 CH3 寄存器均已回读校验通过。', 'All four CH3 registers passed readback verification.'],
  ['已读取四个 CH0 寄存器，并已反解到配置控件。', 'Read four CH0 registers and decoded them into the controls.'],
  ['已读取四个 CH1 寄存器，并已反解到配置控件。', 'Read four CH1 registers and decoded them into the controls.'],
  ['已读取四个 CH2 寄存器，并已反解到配置控件。', 'Read four CH2 registers and decoded them into the controls.'],
  ['已读取四个 CH3 寄存器，并已反解到配置控件。', 'Read four CH3 registers and decoded them into the controls.'],
  ['请先确认允许写入 CH0 的可写位', 'Confirm CH0 writable-bit changes first'],
  ['请先确认允许写入 CH1 的可写位', 'Confirm CH1 writable-bit changes first'],
  ['请先确认允许写入 CH2 的可写位', 'Confirm CH2 writable-bit changes first'],
  ['请先确认允许写入 CH3 的可写位', 'Confirm CH3 writable-bit changes first'],
  ['读回保留值 0b11；控件保留为上升沿，写入前请确认芯片状态。', 'read back reserved value 0b11; the control remains on rising edge, so verify the device state before writing.'],
  ['CSV 未导出：没有读写结果', 'CSV not exported: there are no read/write results'],
  ['读写 CSV 已导出：', 'read/write CSV exported: '], [' 行', ' rows'],
  ['REG_REQ 读取失败', 'REG_REQ read failed'], ['REG_REQ 更新失败', 'REG_REQ update failed'], ['等待 REG_RSP 响应超时', 'Timed out waiting for REG_RSP'],
  ['请先确认允许写入', 'Confirm that writing is allowed first'], ['写入前需要勾选确认', 'confirmation is required before writing'],
  ['可写位与计算值一致', 'Writable bits match the calculated value'], ['保留位未参与比较', 'Reserved bits are excluded from comparison'],
  ['掩码位匹配', 'Masked bits match'], ['掩码位不匹配', 'Masked bits do not match'], ['掩码位已恢复', 'Masked bits restored'],
  ['恢复值不匹配', 'Restored value mismatch'], ['读取完成：', 'Read complete: '], ['写入失败', 'Write failed'],
  ['读取失败', 'Read failed'], ['回读值与所选功耗挡位不一致', 'Readback differs from selected power level'],
  ['功耗字段不匹配', 'Power fields do not match'], ['位域不匹配', 'Bitfields do not match'], ['I2C/REG 错误', 'I2C/REG errors'],
  ['通过', 'Pass'], ['已接受', 'Accepted'], ['已跳过', 'Skipped'], ['跳过', 'Skip'], ['掩码写入', 'Masked write'], ['校验', 'Verify'], ['恢复', 'Restore'],
  ['读取原值', 'Read original'], ['更新位', 'Update bits'], ['恢复原值', 'Restore original'], ['回读', 'Readback'],
  ['寄存器操作失败', 'Register operation failed'], ['寄存器计算失败', 'Register calculation failed'], ['功耗寄存器计算失败', 'Power register calculation failed'],
  ['功耗挡位必须是', 'Power level must be'], ['必须是', 'must be'], ['整数', 'an integer'], ['数值不能为空', 'Value is required'],
  ['数值格式无效', 'Invalid numeric format'], ['寄存器超出范围', 'Register is out of range'], ['范围格式无效', 'Invalid range format'],
  ['寄存器列表不能为空', 'Register list is required'], ['寄存器数量不能超过', 'Register count cannot exceed'],
  ['设备已断开连接', 'Device disconnected'], ['所选设备没有 ASC GATT 服务', 'The selected device does not provide the ASC GATT service'],
  ['正在打开蓝牙设备选择器', 'Opening Bluetooth device chooser'], ['已选择蓝牙设备', 'Selected Bluetooth device'], ['已连接到', 'Connected to'],
  ['已读取状态', 'Status read'], ['已读取配置', 'Configuration read'], ['已写入配置', 'Configuration written'],
  ['SMP OTA 服务已就绪', 'SMP OTA service ready'], ['SMP OTA 不可用', 'SMP OTA unavailable'],
  ['正在上传', 'Uploading'], ['上传后的镜像状态', 'Image state after upload'], ['正在读取镜像状态', 'Reading image state'],
  ['正在计算镜像哈希', 'Calculating image hash'], ['正在发送分块', 'Sending chunk'], ['已完成：', 'Complete: '],
  ['失败：', 'Failed: '], ['已就绪：', 'Ready: '], ['加载失败：', 'Load failed: '], ['错误：', 'Error: '],
  ['本地文件', 'Local file'], ['本地主机', 'Localhost'], ['可用', 'Available'], ['不可用', 'Unavailable'],
  ['已打开', 'On'], ['已关闭', 'Off'], ['正在广播', 'Advertising'], ['安全启动', 'Boot safe'], ['已连接空闲', 'Connected idle'],
  ['已布防', 'Armed'], ['正在采集', 'Capturing'], ['未知状态', 'Unknown status'], ['未知错误', 'Unknown error'],
  ['内存不足', 'Out of memory'], ['参数无效', 'Invalid parameter'], ['状态无效', 'Invalid state'], ['状态错误', 'Invalid state'],
  ['不支持', 'Unsupported'], ['超时', 'Timeout'], ['不存在', 'Not found'], ['响应过大', 'Response too large'],
  ['数据损坏', 'Data corrupted'], ['访问被拒绝', 'Access denied'], ['忙', 'Busy'], ['正常', 'OK'], ['拒绝执行', 'Denied'],
]);

const languageOriginalText = new WeakMap();
let activeLanguage = 'en';
let languageObserver = null;

function normalizeLanguageText(value) {
  return String(value ?? '').replace(/\s+/g, ' ').trim();
}

function englishText(value) {
  const leading = String(value ?? '').match(/^\s*/)?.[0] || '';
  const trailing = String(value ?? '').match(/\s*$/)?.[0] || '';
  const normalized = normalizeLanguageText(value);
  if (!normalized) return value;
  if (LANGUAGE_TEXT_EN[normalized]) return `${leading}${LANGUAGE_TEXT_EN[normalized]}${trailing}`;

  let translated = normalized;
  for (const [source, target] of LANGUAGE_FRAGMENT_EN) {
    translated = translated.replaceAll(source, target);
  }
  return /[\p{Script=Han}]/u.test(translated) ? `${leading}Status updated${trailing}` : `${leading}${translated}${trailing}`;
}

function textNodeCanBeLocalized(node) {
  const tagName = node.parentElement?.tagName;
  // These fields render their own bilingual status; paths and labels are data
  // and must retain Chinese characters even when the UI language is English.
  if (node.parentElement?.closest('#scopeCaptureFolder, #scopeCaptureStatus, #scopeChipThresholdStatus, #scopeAcquisitionStatus, #instrumentsOffStatus, #scopeConnectionStatus, #t06Baseline, #t06PgaCompare, #quietNoisePanel, #generatorSweepPanel, [data-noise-en], [data-sweep-en]')) return false;
  return tagName !== 'SCRIPT' && tagName !== 'STYLE' && tagName !== 'PRE';
}

function localizeTextNode(node) {
  if (!textNodeCanBeLocalized(node)) return;
  if (!languageOriginalText.has(node)) languageOriginalText.set(node, node.nodeValue);
  const original = languageOriginalText.get(node);
  const next = activeLanguage === 'en' ? englishText(original) : original;
  if (node.nodeValue !== next) node.nodeValue = next;
}

function localizeDocumentText() {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) localizeTextNode(node);
}

function localizeAttributes() {
  document.documentElement.lang = activeLanguage === 'en' ? 'en' : 'zh-CN';
  localizeScopeSettingsAttributes();
  localizeSupplyControls();
  localizeScopeCapture();
  localizeInstrumentsOff();
  document.title = activeLanguage === 'en' ? 'Sivy ASC Register Console' : 'Sivy ASC 寄存器控制台';
  document.querySelector('.brand-logo').alt = activeLanguage === 'en' ? 'Sivy logo' : 'Sivy 标志';
  $('refreshBtn').title = activeLanguage === 'en' ? 'Refresh status' : '刷新状态';
  for (let channel = 0; channel < CHANNEL_COUNT; channel += 1) {
    $(channelElementId(channel, 'VthMv')).title = activeLanguage === 'en'
      ? '8–2040 mV in 8 mV steps; 0x01 = 8 mV and 0xFF = 2040 mV.'
      : '8–2040 mV，步进 8 mV；0x01 = 8 mV，0xFF = 2040 mV。';
  }
  $('frequencyExternalClockMHz').placeholder = activeLanguage === 'en' ? 'e.g. 50' : '例如 50';
  $('languageLabel').textContent = activeLanguage === 'en' ? 'Language' : '语言';
  $('languageSelect').setAttribute('aria-label', activeLanguage === 'en' ? 'Language' : '语言');
  $('languageSelect').options[0].textContent = activeLanguage === 'en' ? 'English' : '英文';
  $('languageSelect').options[1].textContent = activeLanguage === 'en' ? 'Chinese' : '中文';
  for (const field of POWER_CONTROL_REGISTER.fields) {
    $(`power${field.element}Level`).setAttribute(
      'aria-label',
      activeLanguage === 'en' ? `${field.name} power level` : `${field.name} 功耗挡位`,
    );
  }
}

function localizeOtaPanel() {
  const english = activeLanguage === 'en';
  $('imageStateBtn').textContent = english ? 'Image state' : '镜像状态';
  $('otaChooseFileBtn').textContent = english ? 'Choose OTA file' : '选择 OTA 文件';
  $('otaUploadBtn').textContent = english ? 'Upload and test' : '上传并测试';
  $('resetBtn').textContent = english ? 'Restart' : '重启';
  if (!$('otaFile').files?.length) $('otaFileName').textContent = english ? 'No file selected' : '未选择文件';
  if (normalizeLanguageText($('otaProgressText').textContent) === (english ? '空闲' : 'Idle')) {
    $('otaProgressText').textContent = english ? 'Idle' : '空闲';
  }
}

function applyLanguage(language, persist = true) {
  activeLanguage = language === 'zh' ? 'zh' : 'en';
  localizeAttributes();
  localizeDocumentText();
  localizeOtaPanel();
  updateScopeExpandButton();
  if (state.scope.socket?.readyState === WebSocket.OPEN) updateScopeStreamHealth();
  if (persist) {
    try {
      localStorage.setItem(LANGUAGE_STORAGE_KEY, activeLanguage);
    } catch (_) {
      return;
    }
  }
}

function initLanguageControl() {
  const selector = $('languageSelect');
  let savedLanguage = 'en';
  try {
    savedLanguage = localStorage.getItem(LANGUAGE_STORAGE_KEY) || 'en';
  } catch (_) {
    savedLanguage = 'en';
  }
  selector.value = savedLanguage === 'zh' ? 'zh' : 'en';
  languageObserver = new MutationObserver((records) => {
    if (activeLanguage !== 'en') return;
    for (const record of records) {
      if (record.type === 'characterData') localizeTextNode(record.target);
      for (const node of record.addedNodes) {
        if (node.nodeType === Node.TEXT_NODE) localizeTextNode(node);
        if (node.nodeType === Node.ELEMENT_NODE) {
          const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
          while (walker.nextNode()) localizeTextNode(walker.currentNode);
        }
      }
    }
  });
  languageObserver.observe(document.body, { childList: true, characterData: true, subtree: true });
  selector.addEventListener('change', () => applyLanguage(selector.value));
  applyLanguage(selector.value, false);
}

function log(message) {
  const localizedMessage = activeLanguage === 'en' ? englishText(message) : message;
  const line = `[${new Date().toLocaleTimeString()}] ${localizedMessage}`;
  logView.textContent = `${line}\n${logView.textContent}`.slice(0, 12000);
}

function setConnected(connected) {
  $('connectionDot').classList.toggle('connected', connected);
  $('connectionText').textContent = connected ? '已连接' : '未连接';
  const alwaysEnabled = new Set([
    'clearLogBtn',
    'ascTestClearBtn',
    'ascTestExportBtn',
    'sivyTestClearBtn',
    'sivyTestExportBtn',
    'frequencyClearBtn',
    'frequencyExportBtn',
    'powerClearBtn',
    'powerExportBtn',
    'scopeSourceOption',
    'scopeStreamUrl',
    'scopeConnectBtn',
    'scopeClearBtn',
    'scopeFullscreenBtn',
    'scopeExpandBtn',
    'generatorApplyBtn',
    'generatorReadBtn',
    'generatorOutputOffBtn',
    'instrumentsOffBtn',
  ]);
  for (const button of document.querySelectorAll('button')) {
    if (button.id === 'autoRunBtn') continue;
    if (button.id !== 'connectBtn') {
      button.disabled = !connected && !alwaysEnabled.has(button.id);
    }
  }
  $('connectBtn').disabled = connected || !state.bluetoothReady;
  syncAutomationControls();
  syncScopeControls();
  syncSupplyControls();
  syncInstrumentsOffControls();
  syncChipThresholdControls();
  syncScopeCaptureControls();
  window.t06BatchControls?.syncControls?.();
  window.t06PgaCompareControls?.syncControls?.();
  window.quietNoiseControls?.syncControls?.();
  window.generatorSweepControls?.syncControls?.();
  if (!connected) setChipThresholdStatus('芯片 BLE 未连接；保存前需连接并回读 CH1 实际阈值。',
    'Chip BLE disconnected; connect and read the actual CH1 threshold before saving.');
}

function setRuntimeItem(id, value, level = 'ok') {
  const valueEl = $(id);
  const item = valueEl?.closest('.runtime-item');
  if (!valueEl || !item) return;
  valueEl.textContent = value;
  item.classList.remove('ok', 'warn', 'error');
  item.classList.add(level);
}

function runtimeOriginLabel() {
  if (location.protocol === 'file:') return '本地文件';
  if (location.hostname === 'localhost' || location.hostname === '127.0.0.1' || location.hostname === '::1') return '本地主机';
  if (location.protocol === 'https:') return 'HTTPS';
  if (location.protocol === 'http:') return 'HTTP';
  return location.protocol.replace(':', '') || '--';
}

function detectClientPlatform() {
  const ua = navigator.userAgent || '';
  const platform = navigator.platform || '';
  const isIPadOS = platform === 'MacIntel' && navigator.maxTouchPoints > 1;
  const isIOS = /iPad|iPhone|iPod/.test(ua) || isIPadOS;
  const isAndroid = /Android/i.test(ua);
  const isMobile = isIOS || isAndroid || /Mobile|Tablet/i.test(ua);
  const isSamsung = /SamsungBrowser/i.test(ua);
  const isEdge = /EdgA|EdgiOS|Edg\//i.test(ua);
  const isChrome = /Chrome|CriOS|Chromium/i.test(ua) && !isEdge && !isSamsung;

  return { isIOS, isAndroid, isMobile, isSamsung, isEdge, isChrome };
}

function updateRuntimeEnvironment() {
  const secure = window.isSecureContext === true;
  const hasBluetooth = !!navigator.bluetooth;
  const origin = runtimeOriginLabel();
  const insecureHttp = location.protocol === 'http:' && origin !== 'localhost';
  const localFile = location.protocol === 'file:';
  const platform = detectClientPlatform();

  state.bluetoothReady = secure && hasBluetooth && !localFile;
  setRuntimeItem('runtimeOrigin', origin, insecureHttp || localFile ? 'warn' : 'ok');
  setRuntimeItem('runtimeSecurity', secure && !localFile ? '可用' : '不可用', secure && !localFile ? 'ok' : 'error');
  setRuntimeItem('runtimeBluetooth', hasBluetooth ? '可用' : '不可用', hasBluetooth ? 'ok' : 'error');
  setRuntimeItem(
    'runtimeAdapter',
    platform.isIOS && !hasBluetooth ? 'iOS 不支持' : platform.isAndroid ? 'Android 本机蓝牙' : '本机蓝牙',
    platform.isIOS && !hasBluetooth ? 'error' : 'ok',
  );

  if (localFile) {
    log('网页蓝牙不可用：请通过 HTTPS 或 http://localhost 提供此目录，不要直接打开 index.html。');
  } else if (!secure) {
    log('网页蓝牙不可用：请通过 HTTPS 或本地主机打开此页面。');
  } else if (platform.isIOS && !hasBluetooth) {
    log('网页蓝牙不可用：iPhone/iPad 的 Safari 和 iOS Chrome 不提供网页蓝牙。请使用 Android Chrome/Edge/Samsung Internet 或桌面版 Chrome/Edge。');
  } else if (!hasBluetooth) {
    log('网页蓝牙不可用：请使用带本机蓝牙适配器的 Android Chrome/Edge/Samsung Internet 或桌面版 Chrome/Edge。');
  } else if (platform.isMobile) {
    log(`网页蓝牙已就绪：将通过此${platform.isAndroid ? ' Android' : '移动'}设备扫描附近设备（${origin}）。`);
  } else {
    log(`网页蓝牙已就绪：将通过本机扫描附近设备（${origin}）。`);
  }
}

function clampMv(value) {
  const n = Number.parseInt(value, 10);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(3300, n));
}

function parseNumber(value, fallback = 0) {
  const text = String(value ?? '').trim();
  if (!text) return fallback;
  const n = Number.parseInt(text, text.toLowerCase().startsWith('0x') ? 16 : 10);
  return Number.isFinite(n) ? n : fallback;
}

function hex(value, width = 4) {
  return `0x${Number(value >>> 0).toString(16).padStart(width, '0')}`;
}

function parseNumberStrict(value) {
  const text = String(value ?? '').trim();
  if (!text) throw new Error('数值不能为空');
  if (/^0x[0-9a-f]+$/i.test(text)) return Number.parseInt(text, 16);
  if (/^[0-9]+$/.test(text)) return Number.parseInt(text, 10);
  throw new Error(`数值格式无效：${text}`);
}

function parseRegisterList(text) {
  const regs = [];
  const seen = new Set();
  const tokens = String(text ?? '').split(/[\s,;]+/).filter(Boolean);

  for (const token of tokens) {
    const range = token.split('-');
    if (range.length === 1) {
      const reg = parseNumberStrict(range[0]);
      if (reg > 0x7f) throw new Error(`寄存器超出范围：${hex(reg, 2)}`);
      if (!seen.has(reg)) {
        seen.add(reg);
        regs.push(reg);
      }
      continue;
    }

    if (range.length !== 2) throw new Error(`范围格式无效：${token}`);
    const start = parseNumberStrict(range[0]);
    const end = parseNumberStrict(range[1]);
    if (start > end || end > 0x7f || (end - start) > 31) {
      throw new Error(`范围格式无效：${token}`);
    }
    for (let reg = start; reg <= end; reg += 1) {
      if (!seen.has(reg)) {
        seen.add(reg);
        regs.push(reg);
      }
    }
  }

  if (regs.length === 0) throw new Error('寄存器列表不能为空');
  if (regs.length > 64) throw new Error('寄存器数量不能超过 64 个');
  return regs;
}

function regStatusName(status) {
  return REG_STATUS_NAMES[status] || `未知状态_${status}`;
}

function getDeviceFilterMode() {
  return $('deviceFilterMode')?.value || DEFAULT_FILTER_MODE;
}

function getDeviceNamePrefix() {
  return ($('deviceNamePrefix')?.value || DEFAULT_NAME_PREFIX).trim() || DEFAULT_NAME_PREFIX;
}

function buildBluetoothRequestOptions() {
  const mode = getDeviceFilterMode();
  const optionalServices = [UUIDS.ascService, UUIDS.smpService];

  if (mode === 'ascService') {
    return {
      filters: [
        { services: [UUIDS.ascService] },
        { services: [UUIDS.smpService] },
        { name: DEFAULT_DEVICE_NAME },
        { namePrefix: getDeviceNamePrefix() },
      ],
      optionalServices,
    };
  }

  if (mode === 'allDevices') {
    return {
      acceptAllDevices: true,
      optionalServices,
    };
  }

  return {
    filters: [{ namePrefix: getDeviceNamePrefix() }],
    optionalServices,
  };
}

function describeDeviceFilter() {
  const mode = getDeviceFilterMode();
  if (mode === 'ascService') return `目标服务/名称（${UUIDS.ascService}、SMP、${getDeviceNamePrefix()}）`;
  if (mode === 'allDevices') return '附近的全部蓝牙设备';
  return `名称前缀“${getDeviceNamePrefix()}”`;
}

function isSivyDeviceName(name) {
  return typeof name === 'string' && name.startsWith(AUTOMATION_DEVICE_NAME_PREFIX);
}

function exposedBluetoothAddress(device) {
  const addressPattern = /^(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}$/i;
  return [device?.id, device?.name].find((value) => addressPattern.test(String(value || ''))) || null;
}

function normalizeBluetoothAddress(address) {
  return String(address || '').replace(/[:-]/g, '').toUpperCase();
}

function buildAutomationBluetoothRequestOptions() {
  return {
    filters: [{ namePrefix: AUTOMATION_DEVICE_NAME_PREFIX }],
    optionalServices: [UUIDS.ascService, UUIDS.smpService],
  };
}

function updateDeviceFilterUi() {
  const prefixMode = getDeviceFilterMode() === 'namePrefix';
  $('deviceNamePrefix').disabled = !prefixMode;
  $('namePrefixLabel').classList.toggle('muted-control', !prefixMode);
}

function webBluetoothHint(error) {
  const name = error?.name || '';
  const message = error?.message || String(error);

  if (!window.isSecureContext) {
    return `${message}。网页蓝牙需要 http://localhost 或 HTTPS，请不要直接双击 index.html 打开。`;
  }

  if (name === 'NotFoundError') {
    return `${message}。如果弹窗里没有 Sivy_ASC_Test，请确认板子正在广播、没有被手机/nRF Connect 占用连接，并保持“全部设备”模式重试。`;
  }

  if (name === 'SecurityError') {
    return `${message}。浏览器拒绝了蓝牙权限，请用 Chrome/Edge 打开 http://localhost:8080，并允许蓝牙访问。`;
  }

  if (name === 'NetworkError') {
    return `${message}。GATT 连接失败，通常是设备已被其他 central 连接、刚复位未重新广播，或 BLE 链路仍不稳定。`;
  }

  return message;
}

function ensureProfileEntries() {
  const host = $('profileEntries');
  if (host.children.length > 0) return;

  for (let i = 0; i < 8; i += 1) {
    const row = document.createElement('div');
    row.className = 'profile-entry';
    row.innerHTML = `
      <label class="toggle"><span>#${i + 1}</span><input id="profileEn${i}" type="checkbox"></label>
      <label>寄存器<input id="profileReg${i}" type="text" value="0x00"></label>
      <label>数值<input id="profileVal${i}" type="text" value="0x0000"></label>
    `;
    host.appendChild(row);
  }
}

function setMode(mode) {
  state.config.inputMode = Number(mode);
  for (const button of document.querySelectorAll('.segment')) {
    button.classList.toggle('active', Number(button.dataset.mode) === state.config.inputMode);
  }
}

function configFromForm() {
  ensureProfileEntries();
  state.config.notify = $('notifyToggle').checked;
  state.config.sampleLog = $('sampleLogToggle').checked;
  state.config.dac = [
    clampMv($('dacA').value),
    clampMv($('dacB').value),
    clampMv($('dacC').value),
    clampMv($('dacD').value),
  ];
  state.config.profile.enable = $('profileEnableToggle').checked;
  state.config.profile.verify = $('profileVerifyToggle').checked;
  state.config.profile.entries = Array.from({ length: 8 }, (_, i) => ({
    enabled: $(`profileEn${i}`).checked,
    reg: parseNumber($(`profileReg${i}`).value) & 0xff,
    value: parseNumber($(`profileVal${i}`).value) & 0xffff,
  }));
  return state.config;
}

function applyConfigToForm(config) {
  ensureProfileEntries();
  setMode(config.inputMode);
  $('notifyToggle').checked = !!config.notify;
  $('sampleLogToggle').checked = config.sampleLog !== false;
  [$('dacA'), $('dacB'), $('dacC'), $('dacD')].forEach((input, index) => {
    input.value = config.dac[index];
  });
  $('profileEnableToggle').checked = !!config.profile?.enable;
  $('profileVerifyToggle').checked = config.profile?.verify !== false;
  const entries = config.profile?.entries || [];
  for (let i = 0; i < 8; i += 1) {
    const entry = entries[i] || { enabled: false, reg: 0, value: 0 };
    $(`profileEn${i}`).checked = !!entry.enabled;
    $(`profileReg${i}`).value = hex(entry.reg, 2);
    $(`profileVal${i}`).value = hex(entry.value, 4);
  }
}

function packConfig(config) {
  const profile = config.profile || {};
  const entries = profile.entries || [];
  const buffer = new ArrayBuffer(44);
  const view = new DataView(buffer);
  view.setUint8(0, 1);
  view.setUint8(1, config.inputMode);
  view.setUint8(2, config.notify ? 1 : 0);
  view.setUint8(3, config.sampleLog === false ? 0 : 1);
  for (let i = 0; i < 4; i += 1) {
    view.setUint16(4 + i * 2, config.dac[i], true);
  }
  view.setUint16(12, config.sampleIntervalMs || 0, true);
  view.setUint8(16, profile.enable ? 1 : 0);
  view.setUint8(17, profile.verify === false ? 0 : 1);
  view.setUint8(18, 8);
  let enabledMask = 0;
  for (let i = 0; i < 8; i += 1) {
    const entry = entries[i] || { enabled: false, reg: 0, value: 0 };
    if (entry.enabled) enabledMask |= (1 << i);
    view.setUint8(20 + i, entry.reg & 0xff);
    view.setUint16(28 + i * 2, entry.value & 0xffff, true);
  }
  view.setUint8(19, enabledMask);
  return buffer;
}

function parseConfig(value) {
  const view = value instanceof DataView ? value : new DataView(value.buffer || value);
  const config = {
    version: view.getUint8(0),
    inputMode: view.getUint8(1),
    notify: view.getUint8(2) !== 0,
    sampleLog: view.byteLength > 3 ? view.getUint8(3) !== 0 : true,
    dac: [
      view.getUint16(4, true),
      view.getUint16(6, true),
      view.getUint16(8, true),
      view.getUint16(10, true),
    ],
    sampleIntervalMs: view.getUint16(12, true),
    profile: {
      enable: false,
      verify: true,
      entries: Array.from({ length: 8 }, () => ({ enabled: false, reg: 0, value: 0 })),
    },
  };
  if (view.byteLength >= 44) {
    const enabledMask = view.getUint8(19);
    config.profile.enable = view.getUint8(16) !== 0;
    config.profile.verify = view.getUint8(17) !== 0;
    config.profile.entries = Array.from({ length: 8 }, (_, i) => ({
      enabled: (enabledMask & (1 << i)) !== 0,
      reg: view.getUint8(20 + i),
      value: view.getUint16(28 + i * 2, true),
    }));
  }
  return config;
}

function parseStatus(value) {
  const view = value instanceof DataView ? value : new DataView(value.buffer || value);
  const status = {
    version: view.getUint8(0),
    flags: view.getUint8(1),
    ledMode: view.getUint8(2),
    inputMode: view.getUint8(3),
    dac: [
      view.getUint16(4, true),
      view.getUint16(6, true),
      view.getUint16(8, true),
      view.getUint16(10, true),
    ],
    trigger0: view.getUint32(12, true),
    trigger1: view.getUint32(16, true),
    triggerDrop: view.getUint32(20, true),
    adcOk: view.getUint32(24, true),
    adcErr: view.getUint32(28, true),
    dacProbeOk: view.getUint32(32, true),
    dacWriteOk: view.getUint32(36, true),
    dacI2cErr: view.getUint32(40, true),
    ascI2cErr: view.getUint32(44, true),
    appState: 0xff,
    profileFlags: 0,
    sampleQueue: 0,
    bleCongested: 0,
    sampleDrop: 0,
    regReqOk: 0,
    regReqErr: 0,
    profileOk: 0,
    profileErr: 0,
    settingsSave: 0,
    settingsErr: 0,
  };
  if (view.byteLength >= 84) {
    status.appState = view.getUint8(48);
    status.profileFlags = view.getUint8(49);
    status.sampleQueue = view.getUint16(50, true);
    status.bleCongested = view.getUint32(52, true);
    status.sampleDrop = view.getUint32(56, true);
    status.regReqOk = view.getUint32(60, true);
    status.regReqErr = view.getUint32(64, true);
    status.profileOk = view.getUint32(68, true);
    status.profileErr = view.getUint32(72, true);
    status.settingsSave = view.getUint32(76, true);
    status.settingsErr = view.getUint32(80, true);
  }
  return status;
}

function parseSample(value) {
  const view = value instanceof DataView ? value : new DataView(value.buffer || value);
  return {
    version: view.getUint8(0),
    seq: view.getUint8(1),
    channel: view.getUint8(2),
    source: view.getUint8(3),
    flags: view.getUint8(4),
    raw: view.getInt16(6, true),
    timestampUs: view.getUint32(8, true),
    mv: view.getInt32(12, true),
    adcOk: view.getUint32(16, true),
  };
}

function describeSample(sample) {
  const mvText = (sample.flags & 0x01) ? `${sample.mv} mV` : '仅原始值';
  return `序号=${sample.seq} 通道=${sample.channel} 原始值=${sample.raw} ${mvText}`;
}

function updateStatus(status) {
  const power = (status.flags & 0x01) !== 0;
  const connected = (status.flags & 0x02) !== 0;
  const advertising = (status.flags & 0x04) !== 0;
  const notify = (status.flags & 0x08) !== 0;
  const ledNames = ['安全', '电源已打开', 'DAC 正常', 'DAC 错误'];
  const appStateNames = [
    '安全启动',
    '正在广播',
    '已连接空闲',
    '已布防',
    '正在采集',
    '低功耗',
    '错误',
  ];

  $('powerValue').textContent = power ? '已打开' : '已关闭';
  $('bleValue').textContent = connected ? '已连接' : (advertising ? '正在广播' : '空闲');
  $('ledValue').textContent = ledNames[status.ledMode] || `模式 ${status.ledMode}`;
  $('notifyValue').textContent = notify ? '已启用' : '已关闭';
  $('adcOkValue').textContent = status.adcOk;
  $('adcErrValue').textContent = status.adcErr;
  $('dacOkValue').textContent = `${status.dacProbeOk}/${status.dacWriteOk}`;
  $('i2cErrValue').textContent = `${status.dacI2cErr}/${status.ascI2cErr}`;
  $('appStateValue').textContent = appStateNames[status.appState] || '--';
  $('profileValue').textContent = `${(status.profileFlags & 0x01) ? '已启用' : '已关闭'}/${(status.profileFlags & 0x02) ? '校验' : '不校验'}`;
  $('queueValue').textContent = status.sampleQueue;
  $('bleDropValue').textContent = `${status.bleCongested}/${status.sampleDrop}`;
}

async function connect({ requestOptions = null, requireSivyName = false, deviceOverride = null } = {}) {
  if (!state.bluetoothReady) {
    throw new Error('网页蓝牙需要使用桌面版 Chrome/Edge 的 HTTPS 或本地主机页面');
  }

  if (!window.isSecureContext) {
    throw new Error('当前页面不是安全上下文：请通过 http://localhost:8080 打开测试控制台');
  }

  if (!navigator.bluetooth) {
    throw new Error('当前浏览器不支持网页蓝牙，请使用 Android Chrome/Edge/Samsung Internet 或桌面版 Chrome/Edge');
  }

  let device = deviceOverride;
  if (!device) {
    log(`正在打开蓝牙设备选择器：${requestOptions ? `名称前缀“${AUTOMATION_DEVICE_NAME_PREFIX}”` : describeDeviceFilter()}`);
    if (requireSivyName) {
      log(`浏览器选择器中，请选择名称以 ${AUTOMATION_DEVICE_NAME_PREFIX} 开头的设备；浏览器不提供 MAC 地址，选择时请核对目标地址 ${AUTOMATION_TARGET_ADDRESS}。`);
    } else {
      log('如果目标设备不出现：先确认手机/nRF Connect 已断开，再保持“全部设备”模式重新点击连接。');
    }
    device = await navigator.bluetooth.requestDevice(requestOptions || buildBluetoothRequestOptions());
  }
  if (requireSivyName && !isSivyDeviceName(device.name)) {
    throw new Error(`当前连接不是 Sivy 设备：${device.name || '未命名设备'}。请重新选择名称以 Sivy 开头的目标板。`);
  }
  if (requireSivyName) {
    const exposedAddress = exposedBluetoothAddress(device);
    if (exposedAddress && normalizeBluetoothAddress(exposedAddress) !== normalizeBluetoothAddress(AUTOMATION_TARGET_ADDRESS)) {
      throw new Error(`所选设备地址 ${exposedAddress} 与目标地址 ${AUTOMATION_TARGET_ADDRESS} 不一致`);
    }
  }
  state.bleKeepConnected = true;
  log(`已选择蓝牙设备：${device.name || '未命名'} / ${device.id || '无标识'}`);

  if (state.device !== device) {
    device.addEventListener('gattserverdisconnected', onDisconnected);
  }
  const server = await device.gatt.connect();
  let ascService;
  try {
    ascService = await server.getPrimaryService(UUIDS.ascService);
  } catch (error) {
    device.gatt.disconnect();
    throw new Error('所选设备没有 ASC GATT 服务，请重新选择正确设备');
  }

  state.device = device;
  state.server = server;
  state.chars.status = await ascService.getCharacteristic(UUIDS.status);
  state.chars.config = await ascService.getCharacteristic(UUIDS.config);
  state.chars.ctrl = await ascService.getCharacteristic(UUIDS.ctrl);
  state.chars.regReq = await ascService.getCharacteristic(UUIDS.regReq);
  state.chars.regRsp = await ascService.getCharacteristic(UUIDS.regRsp);
  state.chars.sivyTestCtrl = await ascService.getCharacteristic(UUIDS.sivyTestCtrl);
  state.chars.sivyTestResult = await ascService.getCharacteristic(UUIDS.sivyTestResult);

  await state.chars.status.startNotifications();
  state.chars.status.addEventListener('characteristicvaluechanged', (event) => {
    updateStatus(parseStatus(event.target.value));
  });

  await state.chars.regRsp.startNotifications();
  state.chars.regRsp.addEventListener('characteristicvaluechanged', (event) => {
    onRegRsp(parseRegRsp(event.target.value));
  });

  await state.chars.sivyTestResult.startNotifications();
  state.chars.sivyTestResult.addEventListener('characteristicvaluechanged', (event) => {
    onSivyTestResult(parseSivyTestResult(event.target.value));
  });

  try {
    const smpService = await server.getPrimaryService(UUIDS.smpService);
    const smpChar = await smpService.getCharacteristic(UUIDS.smpChar);
    state.smp = new SmpClient(smpChar);
    await state.smp.init();
    log('SMP OTA 服务已就绪');
  } catch (error) {
    state.smp = null;
    log(`SMP OTA 不可用：${error.message}`);
  }

  setConnected(true);
  state.bleReconnectAttempt = 0;
  log(`已连接到 ${device.name || device.id || '未命名蓝牙设备'}`);
  await readConfig();
  await readStatus();
  return device;
}

function onDisconnected() {
  setConnected(false);
  state.server = null;
  state.chars = {};
  state.smp = null;
  state.sivyTestActiveSeq = null;
  if (state.sivyTestCompletion) {
    clearTimeout(state.sivyTestCompletion.timer);
    state.sivyTestCompletion.reject(new Error('设备已断开连接'));
    state.sivyTestCompletion = null;
  }
  for (const pending of state.pendingReg.values()) {
    pending.reject(new Error('设备已断开连接'));
  }
  state.pendingReg.clear();
  log('设备已断开连接');
  if (state.bleKeepConnected && state.device) scheduleBleReconnect();
}

function scheduleBleReconnect() {
  if (!state.bleKeepConnected || !state.device || state.bleReconnectTimer) return;
  const attempt = state.bleReconnectAttempt + 1;
  state.bleReconnectAttempt = attempt;
  const delayMs = Math.min(10000, 1000 * (2 ** Math.min(attempt - 1, 3)));
  log(`设备连接已中断，将在 ${Math.round(delayMs / 1000)} 秒后自动重连（第 ${attempt} 次）`);
  state.bleReconnectTimer = window.setTimeout(async () => {
    state.bleReconnectTimer = 0;
    if (!state.bleKeepConnected || !state.device) return;
    try {
      await connect({ deviceOverride: state.device });
      log('设备已自动重连');
    } catch (error) {
      log(`设备自动重连失败：${error.message}`);
      scheduleBleReconnect();
    }
  }, delayMs);
}

async function disconnect() {
  state.bleKeepConnected = false;
  state.bleReconnectAttempt = 0;
  if (state.bleReconnectTimer) {
    clearTimeout(state.bleReconnectTimer);
    state.bleReconnectTimer = 0;
  }
  if (state.device?.gatt?.connected) {
    state.device.gatt.disconnect();
  }
}

function setAutoStep(step, level, statusText, detailText = null) {
  const element = $(`autoStep${step[0].toUpperCase()}${step.slice(1)}`);
  if (!element) return;
  element.classList.remove('pending', 'running', 'pass', 'warn', 'fail');
  element.classList.add(level);
  const status = $(`auto${step[0].toUpperCase()}${step.slice(1)}Status`);
  if (status) {
    status.textContent = statusText;
    status.classList.remove('pending', 'running', 'pass', 'warn', 'fail', 'blocked');
    status.classList.add(level);
  }
  const detail = $(`auto${step[0].toUpperCase()}${step.slice(1)}Detail`);
  if (detail && detailText !== null) detail.textContent = detailText;
}

function setAutoOverall(level, text) {
  const status = $('autoOverallStatus');
  status.textContent = text;
  status.classList.remove('idle', 'running', 'pass', 'warn', 'fail');
  status.classList.add(level);
}

function resetAutomationUi() {
  $('autoProgress').value = 0;
  setAutoStep('connect', 'pending', '待执行', `名称以 Sivy 开头；目标地址 ${AUTOMATION_TARGET_ADDRESS}`);
  setAutoStep('iic', 'pending', '等待上一步', '仅数值不匹配时给出警告并继续；I²C 通信错误会中止流程。');
  setAutoStep('ch1', 'pending', '等待上一步', '勾选可写位确认，设置阈值 32 mV，执行掩码写入和四项寄存器回读。');
  setAutoOverall('idle', '待执行。蓝牙连接、测试结果和 CH1 回读会依次显示在这里。');
}

function syncAutomationControls() {
  const button = $('autoRunBtn');
  if (!button) return;
  button.disabled = !state.bluetoothReady || state.autoTest.running || state.scope.captureBusy || state.scope.analogBusy
    || state.scope.thresholdBusy || state.instrumentsOffBusy;
  syncInstrumentsOffControls();
  button.textContent = state.autoTest.running
    ? '自动执行中…'
    : state.device?.gatt?.connected
      ? '重新执行自动测试'
      : '一键连接并测试';
}

function blockAutoStepsAfter(step) {
  const order = ['connect', 'iic', 'ch1'];
  const start = order.indexOf(step);
  for (let i = start + 1; i < order.length; i += 1) {
    setAutoStep(order[i], 'pending', '已锁定', '前序步骤未完成，本步骤未执行。');
    const status = $(`auto${order[i][0].toUpperCase()}${order[i].slice(1)}Status`);
    status?.classList.add('blocked');
  }
}

async function runAutomatedWorkflow() {
  if (state.autoTest.running || state.scope.captureBusy || state.scope.thresholdBusy || state.scope.analogBusy) return;
  if (!state.bluetoothReady) {
    throw new Error('网页蓝牙不可用：请通过 HTTPS 或 localhost 使用 Chrome/Edge 打开页面');
  }

  state.autoTest.running = true;
  syncScopeSettingsControls();
  state.autoTest.currentStep = 'connect';
  resetAutomationUi();
  syncAutomationControls();
  setAutoOverall('running', '自动测试正在执行：连接设备并校验目标名称。');
  log('自动测试已开始：Sivy 蓝牙连接 → I²C 参考测试 → CH1 32 mV 配置。');
  let iicHadValueDifferences = false;

  try {
    setAutoStep('connect', 'running', '连接中', '正在打开 Sivy 设备选择器；请在浏览器窗口中点选目标板。');
    let device = state.device;
    if (!device?.gatt?.connected) {
      device = await connect({
        requestOptions: buildAutomationBluetoothRequestOptions(),
        requireSivyName: true,
      });
    } else if (!isSivyDeviceName(device.name)) {
      log(`当前连接设备“${device.name || '未命名'}”不是 Sivy，自动断开后重新选择。`);
      await disconnect();
      await delay(250);
      device = await connect({
        requestOptions: buildAutomationBluetoothRequestOptions(),
        requireSivyName: true,
      });
    }
    $('autoProgress').value = 1;
    const exposedAddress = exposedBluetoothAddress(device);
    setAutoStep(
      'connect',
      'pass',
      '已连接',
      exposedAddress
        ? `设备：${device.name || 'Sivy'}；浏览器提供地址 ${exposedAddress}，已与目标地址匹配。`
        : `设备：${device.name || 'Sivy'}；浏览器未提供 MAC 地址，选择器中需自行核对 ${AUTOMATION_TARGET_ADDRESS}。`,
    );
    setAutoOverall('running', '蓝牙连接完成。正在执行 Sivy I²C 29 项参考测试。');

    state.autoTest.currentStep = 'iic';
    setAutoStep('iic', 'running', '测试中', '正在等待固件逐项回传 29 个寄存器结果和最终汇总。');
    const sivyResult = await runSivySnapshot();
    if (sivyResult.totalCount !== SIVY_REGISTER_EXPECTED.size) {
      throw new Error(`测试结果不完整：收到 ${sivyResult.totalCount}/${SIVY_REGISTER_EXPECTED.size} 项`);
    }
    if (sivyResult.ioErrorCount > 0 || sivyResult.status === SIVY_TEST.IO_ERROR) {
      throw new Error(`I²C 通信错误 ${sivyResult.ioErrorCount} 项，不能进入 CH1 配置`);
    }
    if (sivyResult.referenceOutOfSync) {
      throw new Error('固件参考表与网页参考表不一致，不能把该差异视为单纯的测试数值差异');
    }

    $('autoProgress').value = 2;
    if (sivyResult.mismatchCount > 0 || sivyResult.status !== SIVY_TEST.PASS) {
      iicHadValueDifferences = true;
      setAutoStep(
        'iic',
        'warn',
        '数值差异，已继续',
        `匹配 ${sivyResult.matchCount} 项，数值不匹配 ${sivyResult.mismatchCount} 项，I²C 错误 0 项；按规则继续 CH1。`,
      );
      setAutoOverall('warn', 'I²C 参考测试只有数值差异，已按设定继续。正在配置 CH1 32 mV。');
    } else {
      setAutoStep('iic', 'pass', '通过', `29 项寄存器全部匹配，I²C 错误 0 项。`);
      setAutoOverall('running', 'I²C 参考测试通过。正在配置 CH1 32 mV。');
    }

    state.autoTest.currentStep = 'ch1';
    $('ch1PgaGain').value = '3'; // PGA 1x, even after readback changed the selection.
    $('ch1VthMv').value = '32';
    $('ch1WriteConfirm').checked = true;
    $('ch1PowerOn').checked = true;
    renderChannelRegisterPlan(1);
    setAutoStep('ch1', 'running', '写入中', '阈值 32 mV，确认位已勾选；正在写入 CH1 四项寄存器并回读。');
    const channelResult = await writeChannelRegisters(1);
    if (!channelResult?.submitted || channelResult.ioErrors > 0 || channelResult.mismatches > 0) {
      const ioErrors = channelResult?.ioErrors ?? 0;
      const mismatches = channelResult?.mismatches ?? 0;
      throw new Error(`CH1 写入或回读校验失败：I/O 错误 ${ioErrors} 项，位域不匹配 ${mismatches} 项`);
    }

    $('autoProgress').value = 3;
    setAutoStep('ch1', 'pass', '通过', 'CH1_CTRL、FEAT、WORKWIN、WAITWIN 已写入，可写位回读全部通过。');
    setAutoOverall(
      iicHadValueDifferences ? 'warn' : 'pass',
      `${iicHadValueDifferences ? '自动测试已完成，但 I²C 存在数值差异。' : '自动测试已完成：'}Sivy 已连接，CH1 阈值 32 mV 写入并回读通过。可以查看下方实时波形。`,
    );
    log(`自动测试已完成${iicHadValueDifferences ? '（I²C 有数值差异）' : ''}：Sivy 已连接，CH1 32 mV 写入并回读通过。`);
  } catch (error) {
    const step = state.autoTest.currentStep || 'connect';
    const friendly = webBluetoothHint(error);
    setAutoStep(step, 'fail', '失败', friendly);
    blockAutoStepsAfter(step);
    setAutoOverall('fail', `自动测试已中止：${friendly}`);
    log(`自动测试已中止（${step}）：${friendly}`);
  } finally {
    state.autoTest.running = false;
    state.autoTest.currentStep = null;
    syncAutomationControls();
    syncScopeSettingsControls();
  }
}

function setScopeStatus(text, level = 'pending') {
  const status = $('scopeConnectionStatus');
  status.textContent = activeLanguage === 'en' ? englishText(text) : text;
  status.classList.remove('pending', 'running', 'pass', 'warn', 'fail', 'blocked');
  status.classList.add(level);
}

function normalizedScopeIp() {
  const value = $('scopeInstrumentIp').value.trim();
  const parts = value.split('.');
  const valid = parts.length === 4 && parts.every((part) => (
    /^\d{1,3}$/.test(part) && Number(part) >= 0 && Number(part) <= 255
  ));
  if (!valid) throw new Error('请输入有效的示波器 IPv4 地址');
  return parts.map((part) => String(Number(part))).join('.');
}

function scopeSettingsText(zh, en) {
  return activeLanguage === 'en' ? en : zh;
}

function initializeScopeSettings() {
  $('scopeAcquisitionPoints').addEventListener('change', saveScopeSettings);
  $('scopeRunStopBtn').addEventListener('click', () => { void updateScopeAcquisition('run-stop'); });
  $('scopeSingleBtn').addEventListener('click', () => { void updateScopeAcquisition('single'); });
  $('scopeAcquisitionReadBtn').addEventListener('click', () => { void updateScopeAcquisition('acquisition-read'); });
  const tbody = $('scopeChannelSettings');
  for (let channel = 1; channel <= 4; channel += 1) {
    const row = document.createElement('tr');
    row.innerHTML = `
      <th scope="row">CH${channel}</th>
      <td><div class="scope-setting-value">
        <input id="scopeCh${channel}Scale" type="number" min="0" step="any" inputmode="decimal" data-scope-channel="${channel}" data-scope-kind="scale" placeholder="先读取">
        <select id="scopeCh${channel}ScaleUnit" data-scope-channel="${channel}" data-scope-kind="scaleUnit"><option value="0.001" selected>mV/div</option><option value="1">V/div</option></select>
      </div></td>
      <td><div class="scope-setting-value">
        <input id="scopeCh${channel}Offset" type="number" step="any" inputmode="text" data-scope-channel="${channel}" data-scope-kind="offset" placeholder="先读取">
        <select id="scopeCh${channel}OffsetUnit" data-scope-channel="${channel}" data-scope-kind="offsetUnit"><option value="0.001" selected>mV</option><option value="1">V</option></select>
      </div></td>
      <td class="scope-channel-actions"><button id="scopeCh${channel}ApplyBtn" type="button">应用通道</button></td>`;
    tbody.appendChild(row);
    const defaults = DEFAULT_SCOPE_CHANNEL_SETTINGS[channel];
    if (defaults) {
      $(`scopeCh${channel}Scale`).value = String(defaults.scale);
      $(`scopeCh${channel}ScaleUnit`).value = defaults.scaleUnit;
      $(`scopeCh${channel}Offset`).value = String(defaults.offset);
      $(`scopeCh${channel}OffsetUnit`).value = defaults.offsetUnit;
    }
    $(`scopeCh${channel}ApplyBtn`).addEventListener('click', () => run(() => updateScopeSettings('apply', channel)));
    bindScopeUnitChange(`scopeCh${channel}Scale`, `scopeCh${channel}ScaleUnit`);
    bindScopeUnitChange(`scopeCh${channel}Offset`, `scopeCh${channel}OffsetUnit`);
  }
  bindScopeUnitChange('scopeTimebase', 'scopeTimebaseUnit');
  $('scopeSettingsReadBtn').addEventListener('click', () => run(() => updateScopeSettings('read')));
  $('scopeTimebaseApplyBtn').addEventListener('click', () => run(() => updateScopeSettings('timebase')));
}

function bindScopeUnitChange(valueId, unitId) {
  const unit = $(unitId);
  unit.dataset.previousUnit = unit.value;
  unit.addEventListener('change', () => {
    const input = $(valueId);
    if (input.value.trim() && Number.isFinite(input.valueAsNumber)) {
      const converted = input.valueAsNumber * Number(unit.dataset.previousUnit) / Number(unit.value);
      if (Number.isFinite(converted)) input.value = String(Number(converted.toPrecision(12)));
    }
    unit.dataset.previousUnit = unit.value;
  });
}

function localizeScopeSettingsAttributes() {
  if (state.scope.acquisitionStatus) {
    const { zh, en, level } = state.scope.acquisitionStatus;
    setScopeAcquisitionStatus(zh, en, level);
  } else {
    setScopeAcquisitionStatus('采集状态尚未读取。', 'Acquisition status has not been read.', 'idle');
  }
  for (let channel = 1; channel <= 4; channel += 1) {
    for (const [suffix, zh, en] of [
      ['Scale', '垂直量程', 'vertical scale'], ['ScaleUnit', '量程单位', 'scale unit'],
      ['Offset', '垂直偏移', 'vertical offset'], ['OffsetUnit', '偏移单位', 'offset unit'],
    ]) {
      const input = $(`scopeCh${channel}${suffix}`);
      input.setAttribute('aria-label', `CH${channel} ${scopeSettingsText(zh, en)}`);
      if (input.tagName === 'INPUT') input.placeholder = scopeSettingsText('先读取', 'Read first');
    }
    $(`scopeCh${channel}ApplyBtn`).setAttribute('aria-label', scopeSettingsText(`应用 CH${channel} 设置`, `Apply CH${channel} settings`));
  }
  $('scopeTimebase').placeholder = scopeSettingsText('先读取', 'Read first');
  $('scopeTimebaseUnit').setAttribute('aria-label', scopeSettingsText('时基单位', 'Timebase unit'));
  if (state.scope.settingsStatus) {
    const { zh, en, level } = state.scope.settingsStatus;
    setScopeSettingsStatus(zh, en, level);
  }
}

function syncScopeSettingsControls() {
  const busy = state.scope.settingsBusy || state.scope.captureBusy || state.scope.thresholdBusy || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy;
  for (const control of $('scopeSettings').querySelectorAll('button, input, select')) control.disabled = busy;
  $('scopeSettings').setAttribute('aria-busy', String(busy));
  for (const control of $('scopeAcquisition').querySelectorAll('button, input, select')) control.disabled = busy;
  $('scopeAcquisition').setAttribute('aria-busy', String(busy));
  for (const control of document.querySelectorAll('.generator-panel input, .generator-panel select, .generator-panel button')) {
    control.disabled = state.scope.captureBusy || state.instrumentsOffBusy;
  }
  const socketReady = state.scope.connectionWanted;
  for (const id of ['scopeInstrumentIp', 'scopeStreamUrl', 'scopeAccessKey']) $(id).disabled = busy || Boolean(socketReady);
  $('scopeConnectBtn').disabled = busy || !['video', 'websocket'].includes(state.scope.source);
  syncScopeCaptureControls();
  syncChipThresholdControls();
  syncInstrumentsOffControls();
}

function setScopeSettingsStatus(zh, en, level) {
  state.scope.settingsStatus = { zh, en, level };
  const status = $('scopeSettingsStatus');
  status.textContent = scopeSettingsText(zh, en);
  status.className = `scope-settings-status ${level}`;
}

function setScopeAcquisitionStatus(zh, en, level = 'idle') {
  state.scope.acquisitionStatus = { zh, en, level };
  const status = $('scopeAcquisitionStatus');
  status.textContent = scopeSettingsText(zh, en);
  status.className = `scope-settings-status ${level}`;
}

async function updateScopeAcquisition(action) {
  if (state.scope.settingsBusy || state.scope.captureBusy || state.instrumentsOffBusy) return;
  try {
    const command = { type: action, ip: normalizedScopeIp(), port: DEFAULT_SCOPE_PORT };
    if (['run-stop', 'single'].includes(action)) {
      const points = $('scopeAcquisitionPoints').value;
      if (points === 'four-cycles') {
        command.fourCycleCapture = true;
      } else if (points === 'sample-rate-50m') {
        command.exactSampleRate = 50000000;
      } else if (points !== 'preserve') {
        if (!['10000', '100000', '1000000'].includes(points)) throw new Error('Invalid acquisition point count');
        command.memoryDepth = Number(points);
      }
    }
    saveScopeSettings();
    state.scope.settingsBusy = true;
    syncScopeSettingsControls();
    setScopeAcquisitionStatus('正在操作并回读采集状态…', 'Controlling acquisition and reading back status…', 'running');
    const response = await sendScopeSettingsCommand(command);
    const acquisition = response.acquisition;
    const status = acquisition?.triggerStatus;
    if (!['TD', 'WAIT', 'RUN', 'AUTO', 'STOP'].includes(status)
        || response.action !== action || (action === 'single' && acquisition.command !== ':SINGle')
        || (action === 'run-stop' && ![':RUN', ':STOP'].includes(acquisition.command))) {
      throw new Error(scopeSettingsText('采集状态回读无效，请更新并重启数据桥。', 'Invalid acquisition readback. Update and restart the bridge.'));
    }
    const started = [':RUN', ':SINGle'].includes(acquisition.command);
    if (started && command.memoryDepth !== undefined && acquisition.memoryDepth !== command.memoryDepth) {
      throw new Error(scopeSettingsText('新采集点数未回读确认，请更新并重启数据桥。', 'New acquisition point count was not verified. Update and restart the bridge.'));
    }
    if (started && command.exactSampleRate && acquisition.sampleRate !== command.exactSampleRate) {
      throw new Error(scopeSettingsText('实际采样率不是严格 50 MSa/s；请检查仪器设置。', 'Actual sample rate is not exactly 50 MSa/s; inspect the scope.'));
    }
    const labels = { STOP: ['已暂停', 'Stopped'], WAIT: ['等待触发', 'Waiting for trigger'],
      RUN: ['正在采集', 'Acquiring'], AUTO: ['自动采集', 'Auto acquiring'], TD: ['已触发', 'Triggered'] };
    const single = action === 'single';
    const rateZh = Number.isFinite(acquisition.sampleRate) ? '实际采样率 ' + (acquisition.sampleRate / 1e6).toFixed(1) + ' MSa/s。' : '';
    const rateEn = Number.isFinite(acquisition.sampleRate) ? 'Actual sample rate ' + (acquisition.sampleRate / 1e6).toFixed(1) + ' MSa/s. ' : '';
    setScopeAcquisitionStatus(
      `${single ? 'Single 单次触发已设置；' : ''}当前回读：${labels[status][0]}（${status}）。${started && acquisition.memoryDepth ? `新采集每通道 ${acquisition.memoryDepth} 点，已回读确认。` : ''}${single && status !== 'STOP' ? '等待满足触发条件后自动停止，可点击读取采集状态刷新。' : '状态为本次回读结果，可点击读取采集状态刷新。'}`,
      `${single ? 'Single trigger armed; ' : ''}readback: ${labels[status][1]} (${status}). ${started && acquisition.memoryDepth ? `Verified ${acquisition.memoryDepth} points per channel for the new acquisition. ` : ''}${single && status !== 'STOP' ? 'Stops after the trigger condition is met. Read status to refresh.' : 'This is a status sample. Read status to refresh.'}`, 'pass',
    );
    setScopeAcquisitionStatus(state.scope.acquisitionStatus.zh + rateZh,
      state.scope.acquisitionStatus.en + rateEn, 'pass');
    log(`Scope acquisition ${action}: ${status}`);
  } catch (error) {
    setScopeAcquisitionStatus(
      `示波器采集控制失败：${error.message}。指令可能已生效，请读取采集状态确认，避免重复切换。`,
      `Scope acquisition control failed: ${error.message}. The command may have taken effect. Read status before retrying.`, 'fail',
    );
  } finally {
    state.scope.settingsBusy = false;
    syncScopeSettingsControls();
  }
}

function scopeSettingValue(valueId, unitId, label, positive) {
  const input = $(valueId);
  const value = input.value.trim() ? input.valueAsNumber * Number($(unitId).value) : NaN;
  if (!Number.isFinite(value) || (positive && value <= 0)) {
    input.focus();
    throw new Error(scopeSettingsText(
      `${label}：请输入${positive ? '大于零的' : '有效的'}有限数值`,
      `${label}: enter a finite ${positive ? 'positive ' : ''}number`,
    ));
  }
  return value;
}

function setScopeSettingValue(valueId, unitId, value) {
  const unit = $(unitId);
  const options = Array.from(unit.options);
  const magnitude = Math.abs(value);
  const selected = magnitude > 0
    ? options.filter((option) => Number(option.value) <= magnitude).at(-1) || options[0]
    : options.find((option) => option.defaultSelected) || options[0];
  unit.value = selected.value;
  unit.dataset.previousUnit = unit.value;
  $(valueId).value = String(Number((value / Number(unit.value)).toPrecision(12)));
}

function applyScopeSettingsReadback(settings) {
  if (!settings || !Number.isFinite(settings.timebaseSeconds) || settings.timebaseSeconds <= 0
      || !Array.isArray(settings.channels)) {
    throw new Error(scopeSettingsText('示波器回读数据无效', 'Invalid oscilloscope readback'));
  }
  for (const entry of settings.channels) {
    if (!Number.isInteger(entry.channel) || entry.channel < 1 || entry.channel > 4
        || !Number.isFinite(entry.scaleVolts) || entry.scaleVolts <= 0 || !Number.isFinite(entry.offsetVolts)) {
      throw new Error(scopeSettingsText('示波器通道回读数据无效', 'Invalid oscilloscope channel readback'));
    }
  }
  for (const entry of settings.channels) {
    setScopeSettingValue(`scopeCh${entry.channel}Scale`, `scopeCh${entry.channel}ScaleUnit`, entry.scaleVolts);
    setScopeSettingValue(`scopeCh${entry.channel}Offset`, `scopeCh${entry.channel}OffsetUnit`, entry.offsetVolts);
  }
  setScopeSettingValue('scopeTimebase', 'scopeTimebaseUnit', settings.timebaseSeconds);
}

async function sendScopeSettingsCommand(command, onCapture) {
  // A read-only fallback screenshot must finish before a save or setting write.
  if (command.type !== 'screen-read' && state.scope.previewRequest) await state.scope.previewRequest;
  let url;
  try { url = new URL($('scopeStreamUrl').value.trim()); } catch (_) {
    return Promise.reject(new Error(scopeSettingsText('数据桥地址无效', 'Invalid bridge URL')));
  }
  if (!['ws:', 'wss:'].includes(url.protocol)) {
    return Promise.reject(new Error(scopeSettingsText('数据桥地址必须使用 ws:// 或 wss://', 'Bridge URL must use ws:// or wss://')));
  }
  url.pathname = '/scope-control';
  url.search = '';
  url.hash = '';
  const accessKey = $('scopeAccessKey').value;
  if (accessKey) url.searchParams.set('key', accessKey);
  const socket = new WebSocket(url.href);
  return new Promise((resolve, reject) => {
    let settled = false;
    let timer;
    let sequence = 0;
    const finish = (callback, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      socket.close();
      callback(value);
    };
    const armTimeout = () => {
      clearTimeout(timer);
      timer = setTimeout(() => finish(reject, new Error(command.type === 'capture-save' ? scopeSettingsText(
        '完整数据传输超时，记录未完成；示波器可能已暂停，请检查连接及数据桥版本。',
        'Full-memory transfer timed out. The record is incomplete and the scope may be stopped. Check the connection and bridge version.',
      ) : scopeSettingsText(
      '示波器设置操作超时；写入可能已生效，请读取全部设置确认，并检查 IP、网络和桥程序版本',
      'Scope settings timed out; a write may have taken effect. Read all settings to confirm and check the IP, network, and bridge version.',
      ))), command.type === 'capture-save' || command.type === 'capture-assess' ? 120000 : 20000);
    };
    armTimeout();
    socket.addEventListener('open', () => socket.send(JSON.stringify(command)));
    socket.addEventListener('message', async (event) => {
      if (settled) return;
      try {
        const message = JSON.parse(String(event.data));
        if (message.type !== 'scope-control') return;
        if (message.state === 'capture-progress') {
          if (command.type !== 'capture-save' || command.protocol !== 3 || !onCapture) throw new Error('Invalid local capture progress');
          armTimeout();
          await onCapture(message);
          return;
        }
        if (['capture-start', 'capture-channel', 'capture-chunk'].includes(message.state)) {
          if (command.type !== 'capture-save' || !onCapture || message.sequence !== sequence + 1) {
            throw new Error('Invalid full-memory capture stream; update and restart the bridge.');
          }
          armTimeout();
          await onCapture(message);
          if (settled) return;
          sequence = message.sequence;
          socket.send(JSON.stringify({ type: 'capture-ack', sequence }));
          armTimeout();
          return;
        }
        if (message.state === 'ok' || message.state === 'warning') finish(resolve, message);
        else {
          const error = new Error(message.message || scopeSettingsText('示波器操作失败', 'Scope operation failed'));
          error.savedPath = message.savedPath;
          finish(reject, error);
        }
      } catch (error) { finish(reject, error); }
    });
    socket.addEventListener('error', () => finish(reject, new Error(scopeSettingsText(
      '无法连接示波器控制桥，请检查桥程序、地址和访问密钥，并确认桥程序已更新',
      'Cannot connect to the scope control bridge. Check the bridge, URL, access key, and bridge version.',
    ))));
    socket.addEventListener('close', () => finish(reject, new Error(scopeSettingsText(
      '示波器控制连接已关闭；请确认桥程序已更新并重启',
      'Scope control connection closed. Ensure the bridge has been updated and restarted.',
    ))));
  });
}

async function updateScopeSettings(action, channel) {
  if (state.scope.settingsBusy || state.scope.captureBusy || state.instrumentsOffBusy) return;
  const writes = action !== 'read';
  try {
    const command = { type: action, ip: normalizedScopeIp(), port: DEFAULT_SCOPE_PORT };
    if (action === 'apply') {
      command.channel = channel;
      command.scaleVolts = scopeSettingValue(`scopeCh${channel}Scale`, `scopeCh${channel}ScaleUnit`, `CH${channel} V/div`, true);
      command.offsetVolts = scopeSettingValue(`scopeCh${channel}Offset`, `scopeCh${channel}OffsetUnit`, `CH${channel} offset`, false);
    } else if (action === 'timebase') {
      command.timebaseSeconds = scopeSettingValue('scopeTimebase', 'scopeTimebaseUnit', 'Time/div', true);
    }
    saveScopeSettings();
    state.scope.settingsBusy = true;
    syncScopeSettingsControls();
    setScopeSettingsStatus('正在连接示波器并回读设置…', 'Connecting to the scope and reading back settings…', 'running');
    const response = await sendScopeSettingsCommand(command);
    const channels = response.settings?.channels;
    if (!Array.isArray(channels)
        || (action === 'read' && (channels.length !== 4 || [1, 2, 3, 4].some((number) => !channels.some((entry) => entry.channel === number))))
        || (action === 'apply' && (channels.length !== 1 || channels[0].channel !== channel))) {
      throw new Error(scopeSettingsText('示波器通道回读不完整', 'Incomplete oscilloscope channel readback'));
    }
    applyScopeSettingsReadback(response.settings);
    const warning = response.state === 'warning';
    let zh;
    let en;
    if (warning) {
      zh = '仪器实际值与请求不同，界面已更新为回读值。请检查探头倍率、输入阻抗和可用档位。';
      en = 'The actual settings differ from the request. Fields now show readback values. Check probe attenuation, input impedance, and supported settings.';
      if (Array.isArray(response.mismatches)) {
        const details = ` ${response.mismatches.join('; ')}`;
        zh += details;
        en += details;
      }
    } else if (action === 'read') {
      zh = '已读取 CH1–CH4 的量程、偏移和共享主时基。';
      en = 'Read scales and offsets for CH1–CH4 and the shared main timebase.';
    } else if (action === 'apply') {
      const entry = response.settings.channels[0];
      zh = `CH${channel} 已应用并回读：${entry.scaleVolts} V/div · 偏移 ${entry.offsetVolts} V`;
      en = `CH${channel} applied and read back: ${entry.scaleVolts} V/div · ${entry.offsetVolts} V offset`;
    } else {
      zh = `共享主时基已应用并回读：${response.settings.timebaseSeconds} s/div`;
      en = `Shared main timebase applied and read back: ${response.settings.timebaseSeconds} s/div`;
    }
    setScopeSettingsStatus(zh, en, warning ? 'warn' : 'pass');
    log(scopeSettingsText('示波器设置：', 'Scope settings: ') + scopeSettingsText(zh, en));
  } catch (error) {
    const zh = '示波器设置失败：' + error.message
      + (writes ? ' 若已发送，请读取全部设置确认仪器实际状态。' : '');
    const en = 'Scope settings failed: ' + error.message
      + (writes ? ' If sent, read all settings to confirm the actual instrument state.' : '');
    setScopeSettingsStatus(zh, en, 'fail');
    log(scopeSettingsText(zh, en));
  } finally {
    state.scope.settingsBusy = false;
    syncScopeSettingsControls();
  }
}

function localizeScopeCapture() {
  $('scopeReanalyzeName').placeholder = scopeSettingsText('例如 32_1', 'e.g. 32_1');
  $('scopeCaptureTrial').placeholder = scopeSettingsText('留空自动编号', 'Blank = automatic');
  if (state.scope.captureDirectory) {
    $('scopeCaptureFolder').textContent = scopeSettingsText('保存文件夹：', 'Save folder: ') + state.scope.captureDirectory.name;
  } else {
    $('scopeCaptureFolder').textContent = scopeSettingsText('默认保存文件夹（数据桥所在电脑）：', 'Default save folder (bridge PC): ') + DEFAULT_SCOPE_CAPTURE_FOLDER;
  }
  if (state.scope.captureStatus) {
    const { zh, en, level } = state.scope.captureStatus;
    $('scopeCaptureStatus').textContent = scopeSettingsText(zh, en);
    $('scopeCaptureStatus').className = `scope-settings-status ${level}`;
  }
  const assessment = state.scope.lastPulseAssessment;
  if (assessment) showPulseAssessment(assessment);
  updateScopeCaptureType();
}

function updateScopeCaptureType() {
  const type = $('scopeCaptureType').value;
  const locked = state.scope.captureBusy || state.scope.settingsBusy || state.scope.thresholdBusy || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy;
  if (['latency', 'pga'].includes(type) && state.scope.captureDirectory) {
    state.scope.captureDirectory = null;
    $('scopeCaptureFolder').textContent = scopeSettingsText('默认保存文件夹（数据桥所在电脑）：', 'Default save folder (bridge PC): ') + DEFAULT_SCOPE_CAPTURE_FOLDER;
  }
  $('scopeCaptureFolderBtn').disabled = true;
  $('scopeLatencyOptions').hidden = type !== 'latency';
  $('scopePulseVerdict').hidden = type !== 'threshold';
  $('scopeLatencyResult').hidden = type !== 'latency';
  $('scopeAssessLatestBtn').hidden = type !== 'threshold';
  $('scopeReanalyzeBtn').hidden = type === 'demo' || type === 'pga';
  $('scopeReanalyzeBtn').textContent = type === 'latency'
    ? scopeSettingsText('按记录名计算延时', 'Analyze latency by run name')
    : scopeSettingsText('按记录名判定', 'Assess by run name');
  $('scopeReanalyzeName').disabled = type === 'demo' || type === 'pga' || locked;
  $('scopeReanalyzeName').placeholder = type === 'latency' ? '例如 latency_2p5MHz_2Vpp_1248mV_1' : type === 'threshold' ? '例如 32_1' : '此模式无需判定';
  $('scopeCaptureHelp').textContent = type === 'threshold'
    ? scopeSettingsText('阈值测试按“阈值mV_次数”命名，例如 32_1；延时记录包含频率、幅值和下降幅度门槛。保存前回读芯片 CH1 阈值，判定使用 CH1−CH2 差分与 CH3/CH4 脉冲。',
        'Threshold mode reads chip CH1 threshold, names the run mV_trial, and assesses CH1−CH2 and CH3/CH4 pulses.')
    : type === 'pga'
      ? scopeSettingsText('PGA 观察保存前回读芯片 CH1 增益、TOUT_SEL=101b 和 T_SAMP_PD=1；文件夹按 pga_CH1_G档位_频率_幅值_次数 命名，例如 pga_CH1_G3_0p01MHz_0p1Vpp_1。频率和幅值取发生器实际回读，保存示波器已开启通道的完整波形；VOUT 为 VDIFF 监控节点，不自动计算绝对增益。',
          'PGA capture reads back chip CH1 gain, TOUT_SEL=101b and T_SAMP_PD=1. Folder names include gain code, actual generator frequency/Vpp and trial, e.g. pga_CH1_G3_0p01MHz_0p1Vpp_1. Saves enabled scope channels; VOUT is a VDIFF monitor, not a calibrated PGA output.')
    : type === 'demo'
      ? scopeSettingsText('输出演示按 demo_次数命名，例如 demo_1；保存所有已启用通道和信号发生器实际设置，不作阈值或延时合格判定。',
          'Output demo saves enabled channels and actual generator settings without a pass/fail verdict.')
      : scopeSettingsText('延时记录按 latency_次数命名，例如 latency_2p5MHz_2Vpp_1248mV_1；四路文件为 latency_1_CH1.csv 至 CH4.csv，与阈值记录分开。CH1/CH2 为输入差分正/负，CH3/CH4 为输出差分脉冲正/负。保存四路完整 CSV、设定值和发生器回读值；CH1−CH2 相对稳定高电平下降达到所设幅度门槛开始计时，CH3−CH4 达到相对脉冲前基线的稳定峰值 50% 结束。2.5 MHz 周期 400 ns，须先设置足够高的采样率（算法至少要求 100 MSa/s）并采满 5 周期；四周期 10 MSa/s 预设不适用。保存本身不改变采集设置；无合格限。',
          'Latency folders include frequency, Vpp and threshold, e.g. latency_2p5MHz_2Vpp_1248mV_1. CH1/CH2 input differential +/−; CH3/CH4 output pulse differential +/−. Saves full four-channel CSVs, entered settings, and generator readback. Time from CH1−CH2 falling by the set amplitude to 50% of stable CH3−CH4 pulse level relative to baseline. At 2.5 MHz, use at least 100 MSa/s and capture five cycles; the 10 MSa/s preset is insufficient. Save does not change acquisition settings. No pass/fail limit.');
}

function showLatencyAnalysis(analysis) {
  const node = $('scopeLatencyResult');
  if (!analysis || analysis.status !== 'measured') {
    if (analysis?.reason === 'Input differential falling swing does not reach the set amplitude threshold'
        && Number.isFinite(analysis.inputLowVolts) && Number.isFinite(analysis.inputHighVolts)) {
      const threshold = analysis.latencySettings?.thresholdMillivolts;
      const low = analysis.inputLowVolts.toFixed(3);
      const high = analysis.inputHighVolts.toFixed(3);
      const rate = Number.isFinite(analysis.recordedSampleRate)
        ? (analysis.recordedSampleRate / 1e9).toFixed(3) + ' GSa/s' : 'unknown';
      node.textContent = scopeSettingsText(
        '四路波形已保存，实际采样率 ' + rate + '。CH1−CH2 稳定低/高电平约 ' + low + '/' + high
          + ' V；下降幅度约 ' + ((analysis.inputHighVolts - analysis.inputLowVolts) * 1000).toFixed(0)
          + ' mV，未可靠达到设定的 ' + threshold + ' mV 幅度门槛。请核对波形、接线和探头。',
        'Four traces saved at ' + rate + '. CH1−CH2 stable low/high levels are about ' + low + '/' + high
          + ' V; falling swing is about ' + ((analysis.inputHighVolts - analysis.inputLowVolts) * 1000).toFixed(0)
          + ' mV and does not reliably reach the ' + threshold + ' mV amplitude threshold. Check wiring and probes.',
      );
    } else {
      node.textContent = scopeSettingsText('延时数据不足：', 'Latency insufficient: ') + (analysis?.reason || 'unknown');
    }
    node.className = 'scope-settings-status warn';
    return;
  }
  const settings = analysis.latencySettings;
  const actual = analysis.generatorChannel;
  const delayNs = (analysis.medianSeconds * 1e9).toFixed(2);
  const intervalNs = (analysis.sampleIntervalSeconds * 1e9).toFixed(2);
  const events = analysis.events || [];
  const inputHigh = events.length ? (events.reduce((sum, event) => sum + event.inputHighLevelVolts, 0) / events.length).toFixed(3) : '—';
  const outputStable = events.length ? (events.reduce((sum, event) => sum + event.outputStableVolts, 0) / events.length).toFixed(3) : '—';
  node.textContent = scopeSettingsText(
    `延时中位数 ${delayNs} ns（${analysis.matchedPulses}/${analysis.inputFallingCrossings} 次）；CH1−CH2 从持续稳定高平台下降 ${settings.thresholdMillivolts} mV（忽略尖峰） → CH3−CH4 持续稳定脉冲平台的 50%。本次输入稳定高平台均值 ${inputHigh} V、输出稳定平台均值 ${outputStable} V。设定 ${settings.frequencyHz / 1e6} MHz、${settings.amplitudeVpp} Vpp；发生器回读 ${actual.frequencyHz / 1e6} MHz、${actual.amplitudeVpp} Vpp；采样间隔 ${intervalNs} ns。探头/线缆偏差未校准。`,
    `Median delay ${delayNs} ns (${analysis.matchedPulses}/${analysis.inputFallingCrossings} pulses); CH1−CH2 falls by ${settings.thresholdMillivolts} mV from its sustained high plateau, excluding spikes → CH3−CH4 reaches 50% sustained pulse plateau. Mean input high plateau ${inputHigh} V and output stable plateau ${outputStable} V. Set ${settings.frequencyHz / 1e6} MHz, ${settings.amplitudeVpp} Vpp; generator readback ${actual.frequencyHz / 1e6} MHz, ${actual.amplitudeVpp} Vpp; sample interval ${intervalNs} ns. Probe/cable skew uncalibrated.`
  );
  node.className = 'scope-settings-status idle';
}
function setScopeCaptureStatus(zh, en, level = 'idle') {
  state.scope.captureStatus = { zh, en, level };
  localizeScopeCapture();
}

function showPulseAssessment(assessment) {
  state.scope.lastPulseAssessment = assessment;
  const node = $('scopePulseVerdict');
  if (!assessment) {
    node.textContent = scopeSettingsText('未收到脉冲判定；请更新并重启数据桥。', 'No pulse assessment returned; update and restart the bridge.');
    node.className = 'scope-settings-status warn';
    return;
  }
  const status = assessment.status === 'pass' ? 'OK' : assessment.status === 'fail' ? 'FAIL' : '待复核';
  const averages = assessment.triggerAverages;
  const upper = averages?.upper;
  const lower = averages?.lower;
  const count = assessment.status === 'pass' && Array.isArray(assessment.selectedEvents)
    ? assessment.selectedEvents.length : assessment.assessedEventCount ?? 0;
  const directional = assessment.directionalSteps || {};
  const thresholdStep = (item) => {
    const value = directional['CH' + item?.channel]?.meanStepMillivolts;
    return Number.isFinite(value) ? value.toFixed(2) + ' mV' : '—';
  };
  const stepCount = (item) => directional['CH' + item?.channel]?.count ?? 0;
  const overall = Number.isFinite(assessment.meanStepMillivolts)
    ? assessment.meanStepMillivolts.toFixed(2) + ' mV' : '—';
  const upperError = directional['CH' + upper?.channel]?.meanAbsoluteErrorPercent;
  const lowerError = directional['CH' + lower?.channel]?.meanAbsoluteErrorPercent;
  const errorZh = Number.isFinite(upperError) && Number.isFinite(lowerError)
    ? '原因：上平均偏差 ' + upperError.toFixed(1) + '%，下平均偏差 ' + lowerError.toFixed(1) + '%（各限 30%）。'
    : '原因：' + (assessment.reason || '无法确认触发脉冲。');
  const errorEn = Number.isFinite(upperError) && Number.isFinite(lowerError)
    ? 'Reason: upper mean error ' + upperError.toFixed(1) + '%, lower ' + lowerError.toFixed(1) + '% (30% limit each).'
    : 'Reason: ' + (assessment.reason || 'Could not confirm trigger pulses.');
  const zh = '判定 ' + status + '：共 ' + count + ' 个；上 CH' + (upper?.channel ?? '—')
    + ' ' + (upper?.count ?? 0) + ' 个，所需差分变化平均 ' + thresholdStep(upper)
    + '（' + stepCount(upper) + ' 次可算）'
    + '；下 CH' + (lower?.channel ?? '—') + ' ' + (lower?.count ?? 0)
    + ' 个，所需差分变化平均 ' + thresholdStep(lower)
    + '（' + stepCount(lower) + ' 次可算）；总体平均 ' + overall
    + (assessment.status === 'pass' ? '。' : '。' + errorZh);
  const en = 'Verdict ' + status + ': ' + count + ' pulses; upper CH' + (upper?.channel ?? '—')
    + ' ' + (upper?.count ?? 0) + ', mean differential change ' + thresholdStep(upper)
    + ' (' + stepCount(upper) + ' paired)'
    + '; lower CH' + (lower?.channel ?? '—') + ' ' + (lower?.count ?? 0)
    + ', mean differential change ' + thresholdStep(lower)
    + ' (' + stepCount(lower) + ' paired); overall mean ' + overall
    + (assessment.status === 'pass' ? '.' : '. ' + errorEn);
  node.textContent = scopeSettingsText(zh, en);
  node.className = 'scope-settings-status ' + (assessment.status === 'pass' ? 'pass' : assessment.status === 'fail' ? 'fail' : 'warn');
}

function syncScopeCaptureControls() {
  const busy = state.scope.captureBusy || state.scope.settingsBusy || state.scope.thresholdBusy || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy;
  for (const control of $('scopeCapture').querySelectorAll('button, input, select')) control.disabled = busy;
  $('scopeCaptureSaveBtn').disabled = busy || (['threshold', 'pga'].includes($('scopeCaptureType').value) && (!state.server?.connected || !state.chars.regReq));
  syncScopeAnalogControls();
  if (!busy) updateScopeCaptureType();
  $('scopeCapture').setAttribute('aria-busy', String(state.scope.captureBusy));
}

function syncScopeAnalogControls() {
  const busy = state.scope.captureBusy || state.scope.settingsBusy || state.scope.thresholdBusy
    || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy;
  const enabled = !busy && Boolean(state.server?.connected && state.chars.regReq);
  for (const control of $('scopeAnalogMonitor').querySelectorAll('button, select')) control.disabled = !enabled;
}

async function chooseScopeCaptureDirectory() {
  state.scope.captureDirectory = null;
  localizeScopeCapture();
  setScopeCaptureStatus('原始数据保存到 E:\\runs，整轮采集完成后统一无损压缩到 D:\\ASC-Web-Console\\runs；暂停保留原始数据等待续测。',
    'Raw data saves to E:\\runs; each fully completed automation is archived losslessly under D:\\ASC-Web-Console\\runs. Paused rounds retain RAW for resume.');
  return null;
}

function scopeCaptureNaming(thresholdMillivolts, type = 'threshold') {
  if (type === 'threshold' && (!Number.isInteger(thresholdMillivolts) || thresholdMillivolts < CHANNEL_VTH.minimumMillivolts
      || thresholdMillivolts > CHANNEL_VTH.maximumMillivolts
      || thresholdMillivolts % CHANNEL_VTH.stepMillivolts !== 0)) {
    throw new Error(scopeSettingsText('芯片 CH1 阈值回读无效。', 'Invalid chip CH1 threshold readback.'));
  }
  const text = $('scopeCaptureTrial').value.trim();
  if (text && (!/^\d+$/.test(text) || !Number.isSafeInteger(Number(text)) || Number(text) < 1 || Number(text) > 999999)) {
    throw new Error(scopeSettingsText('测试次数须为 1–999999 的整数，或留空自动编号。', 'Trial number must be an integer from 1 to 999999, or blank for automatic numbering.'));
  }
  return { threshold: type === 'threshold' ? String(thresholdMillivolts) : type, trial: text ? Number(text) : null };
}

function setScopeAnalogStatus(message, level = 'idle') {
  const node = $('scopeAnalogStatus');
  node.textContent = message;
  node.className = `scope-settings-status ${level}`;
}

async function readScopeAnalogMonitor({ internal = false } = {}) {
  if (!state.server?.connected || !state.chars.regReq) throw new Error('请先连接芯片 BLE。');
  if (!internal && (state.scope.captureBusy || state.scope.thresholdBusy || state.scope.settingsBusy || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy)) {
    throw new Error('当前有测试或保存任务，请等待完成。');
  }
  setScopeAnalogStatus('正在读取 GLB_CTRL0 / GLB_CTRL1…', 'running');
  const values = [];
  for (const register of ANALOG_MONITOR_REGISTERS) {
    const response = await sendRegReq({ target: 1, op: REG.READ, width: 2, addr: register.addr, value: 0, mask: 0xffff });
    if (response.status !== REG.OK) throw new Error(`${register.name} 读取失败：${regStatusName(response.status)}`);
    values.push(response.value);
  }
  const tout = (values[0] >>> 13) & 7;
  const samplePd = (values[1] >>> 11) & 1;
  $('scopeToutSelect').value = String(tout);
  $('scopeSamplePd').value = String(samplePd);
  setScopeAnalogStatus(`已回读：TOUT_SEL=${tout.toString(2).padStart(3, '0')}b，T_SAMP_PD=${samplePd}；GLB_CTRL0=${hex(values[0], 4)}，GLB_CTRL1=${hex(values[1], 4)}。`
    + (tout >= 4 ? ` 当前监控 ASC CH${tout - 4}；与示波器通道编号不同。` : ''), 'pass');
  return { tout, samplePd, values };
}

async function readPgaCaptureSettings() {
  if (!state.server?.connected || !state.chars.regReq) {
    throw new Error('PGA 保存前请先连接芯片 BLE。');
  }
  const ctrl = await sendRegReq({ target: 1, op: REG.READ, width: 2,
    addr: CHANNEL_REGISTERS[1][0].addr, value: 0, mask: 0xffff });
  if (ctrl.status !== REG.OK || !Number.isInteger(ctrl.value)) {
    throw new Error('无法回读芯片 CH1_CTRL；未保存 PGA 记录。');
  }
  const gainCode = (ctrl.value >>> 2) & 15;
  const enabled = Boolean(ctrl.value & 1);
  const monitor = await readScopeAnalogMonitor({ internal: true });
  if (!enabled || monitor.tout !== 5 || monitor.samplePd !== 1) {
    throw new Error('PGA 保存要求芯片 CH1 已使能、TOUT_SEL=101b、T_SAMP_PD=1；请先写入并回读。');
  }
  return { chipChannel: 1, gainCode, channelEnabled: enabled,
    toutSelect: monitor.tout, samplePd: monitor.samplePd,
    ch1CtrlReadback: ctrl.value, glbCtrl0Readback: monitor.values[0],
    glbCtrl1Readback: monitor.values[1], readAt: new Date().toISOString(),
    outputNode: 'VOUT/VDIFF monitor',
    note: 'VOUT is an internal VDIFF monitor, not a calibrated PGA output.' };
}

function setScopePgaStatus(message, level = 'idle') {
  $('scopePgaStatus').textContent = message;
  $('scopePgaStatus').className = 'scope-settings-status ' + level;
}

async function readScopePgaGain({ internal = false } = {}) {
  if (!state.server?.connected || !state.chars.regReq) throw new Error('请先连接芯片 BLE。');
  if (!internal && (state.scope.captureBusy || state.scope.settingsBusy || state.scope.thresholdBusy
      || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy)) {
    throw new Error('当前有测试或保存任务，请等待完成。');
  }
  const response = await sendRegReq({ target: 1, op: REG.READ, width: 2,
    addr: CHANNEL_REGISTERS[1][0].addr, value: 0, mask: 0xffff });
  if (response.status !== REG.OK || !Number.isInteger(response.value)) throw new Error('CH1_CTRL 回读失败。');
  const gainCode = (response.value >>> 2) & 15;
  $('scopePgaGainSelect').value = String(gainCode);
  $('ch1PgaGain').value = String(gainCode);
  renderChannelRegisterPlan(1);
  setScopePgaStatus('芯片 CH1 PGA_GAIN 回读：0x' + gainCode.toString(16).toUpperCase()
    + '；CH1_CTRL=' + hex(response.value, 4) + '。', 'pass');
  return gainCode;
}

async function applyScopePgaGain() {
  if (!state.server?.connected || !state.chars.regReq) throw new Error('请先连接芯片 BLE。');
  if (state.scope.captureBusy || state.scope.settingsBusy || state.scope.thresholdBusy
      || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy) {
    throw new Error('当前有测试或保存任务，请等待完成。');
  }
  const code = Number($('scopePgaGainSelect').value);
  if (!Number.isInteger(code) || code < 0 || code > 15) throw new Error('无效的 PGA_GAIN 档位。');
  state.scope.analogBusy = true;
  syncScopeSettingsControls();
  syncAutomationControls();
  syncChipThresholdControls();
  setScopePgaStatus('正在仅写入 CH1_CTRL[5:2] 并回读…', 'running');
  try {
    const response = await sendRegReq({ target: 1, op: REG.UPDATE_BITS, width: 2,
      addr: CHANNEL_REGISTERS[1][0].addr, value: code << 2, mask: 0x003c });
    if (response.status !== REG.OK) throw new Error('CH1 PGA_GAIN 写入失败：' + regStatusName(response.status));
    const actual = await readScopePgaGain({ internal: true });
    if (actual !== code) throw new Error('CH1 PGA_GAIN 回读不一致。');
    setScopePgaStatus('已应用并验证 CH1 PGA_GAIN=0x' + code.toString(16).toUpperCase()
      + '。示波器 VOUT 波形需根据实际输入和监控模式观察。', 'pass');
  } catch (error) {
    setScopePgaStatus('CH1 PGA 设置失败：' + error.message, 'fail');
    throw error;
  } finally {
    state.scope.analogBusy = false;
    syncScopeSettingsControls();
    syncAutomationControls();
    syncChipThresholdControls();
  }
}

async function applyScopeAnalogMonitor({ tout = Number($('scopeToutSelect').value), samplePd = Number($('scopeSamplePd').value), normalOperation = false } = {}) {
  if (!state.server?.connected || !state.chars.regReq) throw new Error('请先连接芯片 BLE。');
  if (state.scope.captureBusy || state.scope.thresholdBusy || state.scope.settingsBusy || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy) {
    throw new Error('当前有测试或保存任务，请等待完成。');
  }
  if (![0, 4, 5, 6, 7].includes(tout) || ![0, 1].includes(samplePd)) throw new Error('无效的模拟监控模式。');
  if (normalOperation && samplePd !== 0) throw new Error('正常工作设置要求正常采样0。');
  const clearTestPaths = tout >= 4 || normalOperation;
  state.scope.analogBusy = true;
  syncScopeSettingsControls();
  syncAutomationControls();
  syncChipThresholdControls();
  setScopeAnalogStatus('正在掩码写入并回读两项位域…', 'running');
  try {
    for (const [register, value] of [
      [ANALOG_MONITOR_REGISTERS[0], tout << 13],
      [{ ...ANALOG_MONITOR_REGISTERS[1], mask: clearTestPaths ? 0xba00 : 0x0800 }, samplePd << 11],
    ]) {
      const response = await sendRegReq({ target: 1, op: REG.UPDATE_BITS, width: 2, addr: register.addr, value, mask: register.mask });
      if (response.status !== REG.OK) throw new Error(`${register.name} 写入失败：${regStatusName(response.status)}；请重新读取实际状态。`);
    }
    const actual = await readScopeAnalogMonitor({ internal: true });
    if (actual.tout !== tout || actual.samplePd !== samplePd) throw new Error('模拟监控位域回读不一致。');
    if (clearTestPaths && (actual.values[1] & 0xb200)) throw new Error('温度输出或校准旁路未关闭；请读取实际寄存器后重试。');
    setScopeAnalogStatus(`已应用并验证：TOUT_SEL=${tout.toString(2).padStart(3, '0')}b，T_SAMP_PD=${samplePd}。`
      + (tout >= 4 ? ` VOUT 监控 ASC CH${tout - 4}，温度输出及校准旁路已关闭。` : '')
      + (samplePd ? ' VOUT 可连续观察输入变化，正常采样被抑制。' : ' 已恢复正常采样。'), 'pass');
  } catch (error) {
    setScopeAnalogStatus(`监控模式设置失败：${error.message} 请重新读取实际状态。`, 'fail');
    throw error;
  } finally {
    state.scope.analogBusy = false;
    syncScopeSettingsControls();
    syncAutomationControls();
    syncChipThresholdControls();
  }
}

async function reassessSavedScopeCsv(latest = false) {
  if (state.scope.captureBusy || state.scope.settingsBusy || state.instrumentsOffBusy) return;
  const baseName = $('scopeReanalyzeName').value.trim();
  const latency = $('scopeCaptureType').value === 'latency';
  if (latency && latest) return;
  if (!latest && (!/^[A-Za-z0-9._-]{1,90}$/.test(baseName) || baseName === '.' || baseName === '..')) {
    setScopeCaptureStatus('请填写已保存的记录名，例如 32_1。', 'Enter a saved run name, e.g. 32_1.', 'fail');
    return;
  }
  try {
    state.scope.captureBusy = true;
    state.scope.lastPulseAssessment = null;
    $('scopePulseVerdict').textContent = scopeSettingsText('正在重新判定…', 'Reassessing…');
    $('scopePulseVerdict').className = 'scope-settings-status running';
    syncScopeCaptureControls();
    setScopeCaptureStatus('正在读取已保存 CSV 并重新判定…', 'Reading saved CSVs and reassessing…', 'running');
    const response = await sendScopeSettingsCommand(latency
      ? { type: 'latency-assess', protocol: 1, baseName }
      : latest
      ? { type: 'capture-assess', protocol: 1, latest: true }
      : { type: 'capture-assess', protocol: 1, baseName });
    $('scopeReanalyzeName').value = response.baseName;
    if (latency) showLatencyAnalysis(response.latencyAnalysis);
    else showPulseAssessment(response.assessment);
    setScopeCaptureStatus(latency ? '已计算记录 ' + response.baseName + '。' : '已判定记录 ' + response.baseName + '。',
      latency ? 'Analyzed saved run ' + response.baseName + '.' : 'Assessed saved run ' + response.baseName + '.',
      latency && response.latencyAnalysis?.status !== 'measured' ? 'warn' : 'pass');
  } catch (error) {
    const resultNode = latency ? $('scopeLatencyResult') : $('scopePulseVerdict');
    resultNode.textContent = scopeSettingsText('已有 CSV 重新计算失败。', 'Saved CSV analysis failed.');
    resultNode.className = 'scope-settings-status warn';
    setScopeCaptureStatus('重新判定失败：' + error.message, 'Reassessment failed: ' + error.message, 'fail');
  } finally {
    state.scope.captureBusy = false;
    syncScopeCaptureControls();
  }
}

async function nextScopeCaptureName(directory, threshold, requestedTrial) {
  const prefix = `${threshold}_`.toLocaleLowerCase();
  let maximum = 0;
  const names = new Set();
  for await (const [name] of directory.entries()) {
    const normalized = name.toLocaleLowerCase();
    names.add(normalized);
    if (!normalized.startsWith(prefix)) continue;
    const match = normalized.slice(prefix.length).match(/^(\d+)(?:$|[_.])/);
    if (match && Number.isSafeInteger(Number(match[1]))) maximum = Math.max(maximum, Number(match[1]));
  }
  const trial = requestedTrial ?? maximum + 1;
  if (trial > 999999) throw new Error(scopeSettingsText('当前阈值的测试编号已超出范围。', 'Trial numbers for this threshold are exhausted.'));
  const baseName = `${threshold}_${trial}`;
  const lower = baseName.toLocaleLowerCase();
  if ([...names].some((name) => name === lower || name.startsWith(`${lower}.`) || name.startsWith(`${lower}_`))) {
    throw new Error(scopeSettingsText('该阈值与次数的记录已存在，请换一个次数或留空自动编号。', 'A record already exists for this threshold and trial. Use another trial number or leave it blank.'));
  }
  return { baseName, trial };
}

function validateScopeCapture(capture) {
  if (!capture || capture.mode !== 'raw'
      || !Number.isFinite(capture.capturedAt) || !Number.isFinite(capture.timebaseSeconds) || capture.timebaseSeconds <= 0
      || !Number.isInteger(capture.memoryDepth) || capture.memoryDepth < 1 || capture.memoryDepth > 500000000
      || !Number.isFinite(capture.sampleRate) || capture.sampleRate <= 0
      || !Array.isArray(capture.enabledChannels) || capture.enabledChannels.length < 1 || capture.enabledChannels.length > 4
      || new Set(capture.enabledChannels).size !== capture.enabledChannels.length
      || !capture.enabledChannels.every((channel) => Number.isInteger(channel) && channel >= 1 && channel <= 4)) {
    throw new Error(scopeSettingsText('完整采集数据无效，请更新并重启数据桥。', 'Invalid full-memory capture. Update and restart the bridge.'));
  }
  if (capture.screenshotJpeg == null) {
    if (capture.screenshotStatus !== 'missing') throw new Error('Missing screenshot status');
    return null;
  }
  if (typeof capture.screenshotJpeg !== 'string') throw new Error('Invalid capture JPEG');
  const image = Uint8Array.from(atob(capture.screenshotJpeg), (character) => character.charCodeAt(0));
  if (image[0] !== 0xff || image[1] !== 0xd8 || image[2] !== 0xff) throw new Error('Invalid capture JPEG');
  return image;
}

async function writeScopeCaptureFile(directory, name, contents) {
  try {
    await directory.getFileHandle(name);
    throw new Error(`File already exists: ${name}`);
  } catch (error) {
    if (error.name !== 'NotFoundError') throw error;
  }
  const handle = await directory.getFileHandle(name, { create: true });
  const writer = await handle.createWritable();
  try { await writer.write(contents); await writer.close(); } catch (error) {
    try { await writer.abort(); } catch (_) { /* The write may already be closed. */ }
    throw error;
  }
}

async function saveStoppedScopeCapture() {
  if (state.scope.captureBusy || state.scope.settingsBusy || state.scope.thresholdBusy || state.autoTest.running || state.instrumentsOffBusy) return;
  let reserved = null;
  let activeWriter = null;
  let captureStarted = false;
  try {
    const ip = normalizedScopeIp();
    const testType = $('scopeCaptureType').value;
    let latencySettings = null;
    if (testType === 'latency') {
      const frequencyMHz = Number($('scopeLatencyFrequencyMHz').value);
      const amplitudeVpp = Number($('scopeLatencyAmplitudeVpp').value);
      const thresholdMillivolts = Number($('scopeLatencyThresholdMv').value);
      if (!$('scopeLatencyFrequencyMHz').value || !Number.isFinite(frequencyMHz) || frequencyMHz < 0.000001 || frequencyMHz > 50
          || !$('scopeLatencyAmplitudeVpp').value || !Number.isFinite(amplitudeVpp) || amplitudeVpp < 0.001 || amplitudeVpp > 20
          || !$('scopeLatencyThresholdMv').value || !Number.isFinite(thresholdMillivolts) || thresholdMillivolts <= 0 || thresholdMillivolts > 20000) {
        throw new Error(scopeSettingsText('请填写有效的频率、Vpp 幅值和正数下降幅度门槛。', 'Enter valid frequency, Vpp amplitude, and a positive falling-amplitude threshold.'));
      }
      latencySettings = { frequencyHz: frequencyMHz * 1e6, amplitudeVpp, thresholdMillivolts };
    }
    const generator = { ip: $('generatorIp').value.trim(), port: DEFAULT_GENERATOR_PORT,
      selectedChannel: Number($('generatorChannel').value) };
    state.scope.captureBusy = true;
    syncScopeSettingsControls();
    syncAutomationControls();
    syncChipThresholdControls();
    setScopeCaptureStatus(testType === 'threshold' ? '正在回读芯片 CH1 实际阈值…' : '正在准备保存记录…',
      testType === 'threshold' ? 'Reading actual chip CH1 threshold…' : 'Preparing capture…', 'running');
    let thresholdMillivolts;
    let pgaSettings = null;
    if (testType === 'threshold') {
      try {
        thresholdMillivolts = await readChipCh1Threshold();
      } catch (error) {
        setChipThresholdStatus(`本次保存无法回读 CH1 阈值：${error.message}`,
          `Cannot read chip CH1 threshold for this save: ${error.message}`, 'fail');
        throw error;
      }
    }
    if (testType === 'pga') pgaSettings = await readPgaCaptureSettings();
    const naming = scopeCaptureNaming(thresholdMillivolts, testType);
    if (testType === 'latency') {
      $('scopeLatencyResult').textContent = scopeSettingsText('正在采集并计算延时…', 'Capturing and analyzing latency…');
      $('scopeLatencyResult').className = 'scope-settings-status running';
    }
    if (testType === 'threshold') setChipThresholdStatus(`本次保存回读 CH1 阈值：${naming.threshold} mV。`,
      `CH1 threshold read for this save: ${naming.threshold} mV.`, 'pass');
    // All source measurements use the bridge-managed local data directory.
    state.scope.captureDirectory = null;
    let directory = null;
    if (!directory) {
      state.scope.lastPulseAssessment = null;
      $('scopePulseVerdict').textContent = scopeSettingsText('保存完成后点击“判定最新记录”。', 'After saving, click Assess latest run.');
      $('scopePulseVerdict').className = 'scope-settings-status idle';
      let progressHeader = null;
      const counts = new Map();
      let savedPath = '';
      setScopeCaptureStatus('正在暂停并保存到 D 盘源数据文件夹…', 'Stopping and saving to the D: source data folder…', 'running');
      captureStarted = true;
      const response = await sendScopeSettingsCommand({
        type: 'capture-save', protocol: 3, destination: 'bridge', ip, port: DEFAULT_SCOPE_PORT,
        threshold: naming.threshold, trial: naming.trial, build: WEB_CONSOLE_BUILD,
        generator, testType, latencySettings, pgaSettings, chipThresholdMillivolts: thresholdMillivolts ?? null,
        thresholdEncoding: CHANNEL_VTH.encoding,
        chipThresholdCode: thresholdMillivolts == null ? null : thresholdMillivolts / CHANNEL_VTH.stepMillivolts,
      }, (message) => {
        savedPath = message.savedPath || savedPath;
        if (message.event === 'capture-start') progressHeader = message.capture;
        if (message.event === 'capture-chunk') counts.set(message.channel, message.start - 1 + message.points);
        const total = progressHeader?.memoryDepth * progressHeader?.enabledChannels?.length;
        const completed = [...counts.values()].reduce((sum, value) => sum + value, 0);
        const percent = Number.isFinite(total) && total > 0 ? ` ${Math.min(100, 100 * completed / total).toFixed(1)}%` : '';
        setScopeCaptureStatus(
          `正在保存 ${message.baseName || ''}${percent}：${savedPath}。请勿操作示波器或关闭页面。`,
          `Saving ${message.baseName || ''}${percent}: ${savedPath}. Keep the page open and do not operate the scope.`, 'running',
        );
      });
      const capture = response.capture;
      if (!capture || capture.mode !== 'raw' || typeof capture.savedPath !== 'string' || !capture.savedPath
          || !Number.isInteger(capture.memoryDepth) || capture.memoryDepth < 1
          || !Array.isArray(capture.channels) || capture.channels.length < 1
          || (testType === 'latency' && capture.channels.length !== 4)
          || !capture.channels.every((channel) => channel.points === capture.memoryDepth)) {
        throw new Error(scopeSettingsText('本地保存未确认完成，请更新并重启数据桥。', 'Local save was not confirmed. Update and restart the bridge.'));
      }
      const archiveError = capture.archive?.state === 'error' ? capture.archive.error || 'Archive request failed' : '';
      const warning = Boolean(archiveError) || (Array.isArray(capture.warnings) && capture.warnings.length > 0)
        || (testType === 'latency' && capture.latencyAnalysis?.status !== 'measured');
      if (!capture.generator || !['ok', 'error'].includes(capture.generator.status)) {
        throw new Error(scopeSettingsText('记录缺少信号发生器配置，请更新并重启数据桥。', 'The record lacks generator configuration. Update and restart the bridge.'));
      }
      if (testType !== 'threshold' && capture.testType !== testType) {
        throw new Error(scopeSettingsText('数据桥版本不支持所选测试类型，请更新并重启。', 'Bridge does not support this capture type; update and restart it.'));
      }
      if (testType === 'latency') showLatencyAnalysis(capture.latencyAnalysis);
      setScopeAcquisitionStatus('保存结束，示波器已暂停（STOP）。', 'Save finished; scope is stopped (STOP).', 'pass');
      if (typeof capture.baseName === 'string') $('scopeReanalyzeName').value = capture.baseName;
      const details = [Array.isArray(capture.warnings) ? capture.warnings.join('; ') : '',
        archiveError ? scopeSettingsText(`源数据已保存，但本地无损归档待重试：${archiveError}`,
          `Source data saved; local lossless archive needs retry: ${archiveError}`) : ''].filter(Boolean).join(' ');
      setScopeCaptureStatus(
        `已保存到 ${capture.savedPath}：${capture.channels.length} 个通道完整采集数据（每通道 ${capture.memoryDepth} 点）、测试信息。示波器保持暂停。${details}`,
        `Saved to ${capture.savedPath}: full acquired data for ${capture.channels.length} channels (${capture.memoryDepth} points each), test metadata. Scope remains stopped.${details}`,
        warning ? 'warn' : 'pass',
      );
      log(`Scope capture saved: ${capture.savedPath}`);
      return;
    }
    $('scopePulseVerdict').textContent = scopeSettingsText('自定义文件夹记录不在数据桥默认 runs 中，无法使用网页判定。', 'Custom-folder captures cannot be assessed by the bridge.');
    state.scope.lastPulseAssessment = null;
    $('scopePulseVerdict').className = 'scope-settings-status warn';
    if (directory.requestPermission && await directory.requestPermission({ mode: 'readwrite' }) !== 'granted') {
      throw new Error(scopeSettingsText('没有文件夹写入权限。', 'Folder write permission was not granted.'));
    }
    const perform = async () => {
      const { baseName, trial } = await nextScopeCaptureName(directory, naming.threshold, naming.trial);
      reserved = await directory.getDirectoryHandle(baseName, { create: true });
      for await (const _ of reserved.entries()) throw new Error(`Capture directory is not empty: ${baseName}`);
      await writeScopeCaptureFile(reserved, 'INCOMPLETE.txt', 'Capture in progress. A capture is complete only after this marker is removed.\r\n');
      setScopeCaptureStatus(`正在暂停并保存 ${baseName}…`, `Stopping and saving ${baseName}…`, 'running');
      const files = [];
      const screenshotFile = `${baseName}.jpg`;
      let header = null;
      let activeChannel = null;
      const received = new Map();
      const closeChannel = async () => {
        if (!activeWriter) return;
        if (received.get(activeChannel.channel).points !== activeChannel.points) throw new Error('Incomplete channel memory data');
        await activeWriter.close();
        activeWriter = null;
      };
      captureStarted = true;
      const response = await sendScopeSettingsCommand({
        type: 'capture-save', protocol: 2, ip, port: DEFAULT_SCOPE_PORT, generator,
        threshold: naming.threshold, trial, build: WEB_CONSOLE_BUILD, testType, latencySettings, pgaSettings,
        chipThresholdMillivolts: thresholdMillivolts ?? null,
        thresholdEncoding: CHANNEL_VTH.encoding,
        chipThresholdCode: thresholdMillivolts == null ? null : thresholdMillivolts / CHANNEL_VTH.stepMillivolts,
      }, async (message) => {
        if (message.state === 'capture-start') {
          if (header) throw new Error('Duplicate capture header');
          const image = validateScopeCapture(message.capture);
          header = message.capture;
          if (image) {
            await writeScopeCaptureFile(reserved, screenshotFile, image);
            files.push(screenshotFile);
          }
          return;
        }
        if (!header) throw new Error('Missing full-memory capture header');
        if (message.state === 'capture-channel') {
          await closeChannel();
          const channel = message.channel;
          if (!channel || !header.enabledChannels.includes(channel.channel) || received.has(channel.channel)
              || channel.points !== header.memoryDepth || !Number.isFinite(channel.xIncrement) || channel.xIncrement <= 0
              || !Number.isFinite(channel.xOrigin) || !Number.isFinite(channel.xReference)
              || !Array.isArray(channel.preamble) || channel.preamble.length !== 10
              || !channel.preamble.every(Number.isFinite) || channel.preamble[0] !== 2 || channel.preamble[1] !== 2
              || channel.preamble[2] !== header.memoryDepth) throw new Error('Invalid full-memory channel metadata');
          const filename = `${baseName}_CH${channel.channel}.csv`;
          await writeScopeCaptureFile(reserved, filename, 'time_s,voltage_V\r\n');
          activeWriter = await (await reserved.getFileHandle(filename)).createWritable({ keepExistingData: true });
          await activeWriter.seek(new TextEncoder().encode('time_s,voltage_V\r\n').length);
          activeChannel = channel;
          received.set(channel.channel, { points: 0, info: channel });
          files.push(filename);
          return;
        }
        const progress = activeChannel && received.get(activeChannel.channel);
        if (!activeWriter || message.channel !== activeChannel.channel || message.start !== progress.points + 1
            || !Number.isInteger(message.points) || message.points < 1 || message.points > 10000
            || progress.points + message.points > activeChannel.points || typeof message.csv !== 'string'
            || message.csv.length > 2 * 1024 * 1024 || !message.csv.endsWith('\r\n')
            || message.csv.split('\n').length - 1 !== message.points) throw new Error('Incomplete or out-of-order memory chunk');
        await activeWriter.write(message.csv);
        progress.points += message.points;
        const completed = [...received.values()].reduce((sum, item) => sum + item.points, 0);
        const percent = (100 * completed / (header.memoryDepth * header.enabledChannels.length)).toFixed(1);
        setScopeCaptureStatus(
          `正在保存 ${baseName}：CH${message.channel} ${progress.points}/${header.memoryDepth} 点，总进度 ${percent}%… 请勿操作示波器或关闭页面。`,
          `Saving ${baseName}: CH${message.channel} ${progress.points}/${header.memoryDepth} points, ${percent}% total… Keep the page open and do not operate the scope.`,
          'running',
        );
      });
      const capture = response.capture;
      if (!header || !capture || capture.mode !== 'raw' || capture.memoryDepth !== header.memoryDepth
          || !Array.isArray(capture.channels) || capture.channels.length !== header.enabledChannels.length
          || received.size !== header.enabledChannels.length
          || new Set(capture.channels.map((channel) => channel.channel)).size !== received.size
          || !capture.channels.every((channel) => {
            const entry = received.get(channel.channel);
            return entry && entry.points === header.memoryDepth && JSON.stringify(entry.info) === JSON.stringify(channel);
          })) throw new Error(scopeSettingsText('完整内存数据未传输完成，请确认数据桥已更新。', 'Full memory transfer did not complete. Ensure the bridge is updated.'));
      if (testType === 'latency' && received.size !== 4) throw new Error('延时测试要求示波器 CH1–CH4 全部开启。');
      await closeChannel();
      if (!capture.generator || !['ok', 'error'].includes(capture.generator.status)) {
        throw new Error(scopeSettingsText('记录缺少信号发生器配置，请更新并重启数据桥。', 'The record lacks generator configuration. Update and restart the bridge.'));
      }
      const metadata = {
        schemaVersion: 2, complete: true, threshold: naming.threshold, trial, build: WEB_CONSOLE_BUILD,
        testType, latencySettings, pgaSettings, chipThresholdMillivolts: thresholdMillivolts ?? null,
        thresholdEncoding: CHANNEL_VTH.encoding,
        chipThresholdCode: thresholdMillivolts == null ? null : thresholdMillivolts / CHANNEL_VTH.stepMillivolts,
        captureTime: new Date(capture.capturedAt * 1000).toISOString(), savedTime: new Date().toISOString(),
        ...capture,
        files: [...files],
      };
      delete metadata.screenshotJpeg;
      await writeScopeCaptureFile(reserved, `${baseName}.json`, JSON.stringify(metadata, null, 2));
      if (testType === 'latency') {
        $('scopeLatencyResult').textContent = scopeSettingsText('自定义文件夹已保存原始 CSV；智能计算请将记录保存到默认 runs 文件夹。',
          'Raw CSVs saved to custom folder; use the default runs folder for automatic analysis.');
        $('scopeLatencyResult').className = 'scope-settings-status warn';
      }
      await reserved.removeEntry('INCOMPLETE.txt');
      setScopeAcquisitionStatus('保存结束，示波器已暂停（STOP）。', 'Save finished; scope is stopped (STOP).', 'pass');
      const warning = Array.isArray(capture.warnings) && capture.warnings.length > 0;
      const details = warning ? ` ${capture.warnings.join('; ')}` : '';
      setScopeCaptureStatus(
        `已保存到 ${directory.name}/${baseName}：${capture.channels.length} 个通道完整采集数据（每通道 ${capture.memoryDepth} 点）、测试信息。示波器保持暂停。${details}`,
        `Saved to ${directory.name}/${baseName}: full acquired data for ${capture.channels.length} channels (${capture.memoryDepth} points each), test metadata. Scope remains stopped.${details}`,
        warning ? 'warn' : 'pass',
      );
      log(`Scope capture saved: ${baseName}`);
    };
    if (navigator.locks?.request) await navigator.locks.request('sivy-scope-capture-save', perform);
    else await perform();
  } catch (error) {
    if (error.name === 'AbortError' && !reserved) return;
    state.scope.lastPulseAssessment = null;
    $('scopePulseVerdict').textContent = scopeSettingsText('保存失败；请检查记录后再判定。', 'Save failed; check the record before assessing.');
    $('scopePulseVerdict').className = 'scope-settings-status warn';
    if ($('scopeCaptureType').value === 'latency') {
      $('scopeLatencyResult').textContent = scopeSettingsText('延时保存或计算失败：', 'Latency capture or analysis failed: ') + error.message;
      $('scopeLatencyResult').className = 'scope-settings-status fail';
    }
    const note = reserved || captureStarted ? scopeSettingsText(' 示波器可能已暂停；若留下未完成目录，请勿当作成功记录。', ' The scope may be stopped. Do not treat any incomplete directory as a successful capture.') : '';
    const path = error.savedPath ? ` ${error.savedPath}` : '';
    const checkZh = $('scopeCaptureType').value === 'threshold' ? '请检查芯片 BLE 连接、数据桥和示波器状态。' : '请检查数据桥、发生器和示波器状态。';
    const checkEn = $('scopeCaptureType').value === 'threshold' ? 'Check the chip BLE connection, bridge, and scope state.' : 'Check the bridge, generator, and scope state.';
    setScopeCaptureStatus(`保存失败：${error.message}${path}${note} ${checkZh}`,
      `Save failed: ${error.message}${path}${note} ${checkEn}`, 'fail');
    log(scopeSettingsText(`示波器保存失败：${error.message}${path}`, `Scope save failed: ${error.message}${path}`));
  } finally {
    if (activeWriter) { try { await activeWriter.abort(); } catch (_) { /* Keep the incomplete marker. */ } }
    state.scope.captureBusy = false;
    syncScopeSettingsControls();
    syncAutomationControls();
    syncChipThresholdControls();
  }
}

function initializeScopeCapture() {
  // Never restore trial number from storage; the threshold is read from the chip for every save.
  $('scopeCaptureTrial').value = '';
  $('scopeReanalyzeName').value = '';
  $('scopePulseVerdict').textContent = scopeSettingsText('点击判定后显示上下脉冲数量与平均触发电压。', 'Assessment shows upper/lower pulse counts and mean trigger voltages.');
  $('scopeCaptureType').addEventListener('change', syncScopeCaptureControls);
  $('scopeAnalogReadBtn').addEventListener('click', () => run(async () => {
    try { await readScopeAnalogMonitor(); }
    catch (error) { setScopeAnalogStatus(`读取监控模式失败：${error.message}`, 'fail'); throw error; }
  }));
  $('scopeAnalogApplyBtn').addEventListener('click', () => run(applyScopeAnalogMonitor));
  $('scopePgaReadBtn').addEventListener('click', () => run(async () => {
    try { await readScopePgaGain(); }
    catch (error) { setScopePgaStatus('读取 CH1 PGA 失败：' + error.message, 'fail'); throw error; }
  }));
  $('scopePgaApplyBtn').addEventListener('click', () => run(applyScopePgaGain));
  $('scopePgaGainSelect').addEventListener('change', () =>
    setScopePgaStatus('PGA 档位选择已修改，尚未写入芯片；点击“应用 CH1 PGA 并回读”。'));
  for (const id of ['scopeToutSelect', 'scopeSamplePd']) {
    $(id).addEventListener('change', () => setScopeAnalogStatus('模式选择已修改，尚未写入芯片；点击“应用并回读”。', 'idle'));
  }
  updateScopeCaptureType();
  $('scopeCaptureDefaultBtn').addEventListener('click', () => {
    if (state.scope.captureBusy) return;
    state.scope.captureDirectory = null;
    setScopeCaptureStatus('原始数据保存到 E:\\runs；整轮完成后统一压缩到 D:\\ASC-Web-Console\\runs，暂停或失败不自动压缩。', 'Raw data saves to E:\\runs; a lossless campaign archive is created on D: after all groups finish. Paused or failed rounds are not automatically compressed.');
  });
  $('scopeCaptureFolderBtn').addEventListener('click', () => {
    if (state.scope.captureBusy) return;
    void chooseScopeCaptureDirectory().catch((error) => {
      if (error.name !== 'AbortError') setScopeCaptureStatus(`选择文件夹失败：${error.message}`, `Folder selection failed: ${error.message}`, 'fail');
    });
  });
  $('scopeCaptureSaveBtn').addEventListener('click', () => { void saveStoppedScopeCapture(); });
  $('scopeReanalyzeBtn').addEventListener('click', () => { void reassessSavedScopeCsv(); });
  $('scopeAssessLatestBtn').addEventListener('click', () => { void reassessSavedScopeCsv(true); });
}

function restoreScopeSettings() {
  // Start each page in the four-cycle preset, independent of stale preferences.
  $('scopeAcquisitionPoints').value = 'four-cycles';
  try {
    const saved = JSON.parse(localStorage.getItem(SCOPE_SETTINGS_STORAGE_KEY) || '{}');
    if (saved.ip) $('scopeInstrumentIp').value = saved.ip;
    if (saved.intervalMs) $('scopeRefreshInterval').value = String(saved.intervalMs);
    if (saved.bridgeUrl) {
      const bridgeUrl = new URL(saved.bridgeUrl);
      if (bridgeUrl.pathname === '/scope' || bridgeUrl.pathname === '/video') {
        bridgeUrl.pathname = '/';
      }
      $('scopeStreamUrl').value = bridgeUrl.href.replace(/\/$/, '');
    }
    $('scopeAccessKey').value = sessionStorage.getItem(SCOPE_ACCESS_KEY_STORAGE_KEY) || '';
  } catch (_) {
    $('scopeInstrumentIp').value = DEFAULT_SCOPE_IP;
    $('scopeStreamUrl').value = DEFAULT_SCOPE_BRIDGE_URL.replace(/\/scope$/, '');
  }
}

function saveScopeSettings() {
  try {
    localStorage.setItem(SCOPE_SETTINGS_STORAGE_KEY, JSON.stringify({
      ip: $('scopeInstrumentIp').value.trim(),
      intervalMs: Number($('scopeRefreshInterval').value),
      bridgeUrl: $('scopeStreamUrl').value.trim(),
    }));
    sessionStorage.setItem(SCOPE_ACCESS_KEY_STORAGE_KEY, $('scopeAccessKey').value);
  } catch (_) {
    // Local storage can be disabled; the current form values still work.
  }
}

function syncScopeControls() {
  const external = state.scope.source === 'video' || state.scope.source === 'websocket';
  const socketReady = state.scope.connectionWanted;
  const videoMode = state.scope.source === 'video';
  const sourceOption = $('scopeSourceOption');
  if (!sourceOption) return;

  $('scopeInstrumentIp').disabled = Boolean(socketReady);
  $('scopeAccessKey').disabled = Boolean(socketReady);
  $('scopeRefreshInterval').disabled = Boolean(socketReady) || videoMode;
  $('scopeRefreshLabel').classList.toggle('muted-control', videoMode);
  $('scopeStreamUrl').disabled = Boolean(socketReady);
  $('scopeConnectBtn').disabled = !external;
  $('scopeSourceLabel').textContent = external
    ? `数据源：RIGOL MHO 5054 · ${$('scopeInstrumentIp').value.trim() || DEFAULT_SCOPE_IP}`
    : '数据源：ASC BLE ADC';
  syncScopeSettingsControls();

  if (!external) {
    $('scopeConnectBtn').textContent = '连接示波器';
    setScopeStatus('RIGOL 待连接', 'pending');
    return;
  }

  if (socketReady) {
    $('scopeConnectBtn').textContent = '断开示波器';
    if (state.scope.socket?.readyState === WebSocket.OPEN) {
      updateScopeStreamHealth();
    } else if (state.scope.reconnectTimer) {
      setScopeStatus('连接中断 · 自动重连中', 'running');
    } else {
      setScopeStatus('连接中', 'running');
    }
  } else {
    $('scopeConnectBtn').textContent = '连接示波器';
    setScopeStatus('RIGOL 待连接', 'pending');
  }
}

function updateScopeBleStatus() {
  if (state.scope.source !== 'ble') return;
  if (!state.device?.gatt?.connected) {
    setScopeStatus('BLE 待连接', 'pending');
    $('scopeFrameInfo').textContent = '尚无数据帧';
    return;
  }
  const count = state.samples.length;
  setScopeStatus(count > 0 ? `${count} 个采样 · 实时` : 'BLE 已连接 · 等待采样', count > 0 ? 'pass' : 'running');
  $('scopeFrameInfo').textContent = count > 0
    ? `ASC BLE 最近 ${Math.min(300, count)} 个采样`
    : 'BLE 已连接，等待 ADC_DATA';
}

function setScopeSource(source) {
  if (source !== 'video' && source !== 'websocket') return;
  if (state.scope.connectionWanted || state.scope.socket) disconnectScopeStream();
  closeVideoDecoder();
  state.scope.source = source;
  state.scope.frame = null;
  state.scope.screenshot = null;
  state.scope.frameCount = 0;
  $('scopeFrameInfo').textContent = '尚无数据帧';
  setScopeStatus('RIGOL 待连接', 'pending');
  syncScopeControls();
  drawScopeMonitor();
}

function disconnectScopeStream() {
  state.scope.connectionSession += 1;
  state.scope.connectionWanted = false;
  clearTimeout(state.scope.reconnectTimer);
  state.scope.reconnectTimer = null;
  clearInterval(state.scope.heartbeatTimer);
  state.scope.heartbeatTimer = null;
  state.scope.reconnectAttempts = 0;
  const socket = state.scope.socket;
  state.scope.socket = null;
  if (socket && socket.readyState < WebSocket.CLOSING) {
    socket.close(1000, 'User disconnected');
  }
  state.scope.frame = null;
  state.scope.screenshot = null;
  state.scope.frameCount = 0;
  state.scope.previewActive = false;
  state.scope.lastPreviewAt = null;
  state.scope.lastFrameAt = null;
  state.scope.streamError = '';
  closeVideoDecoder();
  $('scopeFrameInfo').textContent = '尚无数据帧';
  setScopeStatus('示波器已断开', 'pending');
  drawScopeMonitor();
  syncScopeControls();
  log('外部示波器数据源已断开');
}

function updateScopeStreamHealth() {
  const scope = state.scope;
  const now = performance.now();
  if (scope.lastFrameAt !== null && now - scope.lastFrameAt < SCOPE_STREAM_IDLE_MS && !scope.streamError) {
    setScopeStatus(scopeSettingsText(scope.source === 'video' ? '示波器在线 · 视频更新中' : '示波器在线 · 截图更新中',
      scope.source === 'video' ? 'Scope online · Video updating' : 'Scope online · Screenshots updating'), 'pass');
  } else if (scope.previewActive && scope.lastPreviewAt !== null && now - scope.lastPreviewAt < SCOPE_STREAM_IDLE_MS) {
    setScopeStatus(scopeSettingsText('实时截图更新中 · 视频恢复中', 'Live screenshots · Recovering video'), 'warn');
  } else if (scope.streamError) {
    setScopeStatus(scopeSettingsText('画面连接异常 · 正在恢复', 'Screen connection error · Recovering'), 'fail');
  } else if (scope.lastFrameAt === null) {
    setScopeStatus(scopeSettingsText('画面连接已打开 · 等待首帧', 'Screen connection open · Waiting for first frame'), 'running');
  } else {
    setScopeStatus(scopeSettingsText('画面未更新 · 正在恢复', 'Screen not updating · Recovering'), 'warn');
  }
}

function requestScopePreview(socket) {
  const scope = state.scope;
  if (scope.previewRequest || scope.captureBusy || scope.settingsBusy || state.instrumentsOffBusy) return;
  if (performance.now() - scope.lastPreviewAttemptAt < 2000) return;
  scope.lastPreviewAttemptAt = performance.now();
  const session = scope.connectionSession;
  scope.previewRequest = (async () => {
    try {
      const response = await sendScopeSettingsCommand({ type: 'screen-read', ip: normalizedScopeIp(), port: DEFAULT_SCOPE_PORT });
      if (scope.connectionSession !== session || !scope.connectionWanted ||
          (scope.lastFrameAt !== null && performance.now() - scope.lastFrameAt < SCOPE_STREAM_IDLE_MS)) return;
      await receiveScopeScreenshot(response.screenshot, socket, true, session);
    } catch (error) {
      if (scope.connectionSession !== session || !scope.connectionWanted ||
          (scope.lastFrameAt !== null && performance.now() - scope.lastFrameAt < SCOPE_STREAM_IDLE_MS)) return;
      scope.streamError = error.message;
      $('scopeFrameInfo').textContent = scopeSettingsText(`画面读取失败：${error.message}。请更新并重启数据桥。`,
        `Screen read failed: ${error.message}. Update and restart the bridge.`);
      updateScopeStreamHealth();
    } finally {
      scope.previewRequest = null;
    }
  })();
}

function scheduleScopeReconnect(immediate = false) {
  if (!state.scope.connectionWanted || state.scope.reconnectTimer) return;
  const delayMs = immediate ? 0 : Math.min(5000, 1000 * 2 ** Math.min(state.scope.reconnectAttempts, 3));
  state.scope.reconnectAttempts += 1;
  state.scope.reconnectTimer = setTimeout(() => {
    state.scope.reconnectTimer = null;
    if (state.scope.connectionWanted) void connectScopeStream().catch((error) => {
      log(`示波器重新连接失败：${error.message}`);
      scheduleScopeReconnect();
    });
  }, delayMs);
  syncScopeControls();
  setScopeStatus('连接中断 · 自动重连中', 'running');
}

function reconnectStalledScope(socket, reason) {
  if (state.scope.socket !== socket || !state.scope.connectionWanted) return;
  clearInterval(state.scope.heartbeatTimer);
  state.scope.heartbeatTimer = null;
  // Start the new connection without waiting for the old close handshake.
  state.scope.socket = null;
  closeVideoDecoder();
  socket.close(4001, reason);
  scheduleScopeReconnect(true);
}

async function connectScopeStream() {
  if (state.scope.socket) return;
  if (state.scope.source !== 'video' && state.scope.source !== 'websocket') return;

  const source = $('scopeStreamUrl').value.trim();
  let url;
  try {
    url = new URL(source);
  } catch (_) {
    throw new Error('请填写有效的外部示波器 WebSocket 数据地址');
  }
  if (url.protocol !== 'ws:' && url.protocol !== 'wss:') {
    throw new Error('数据源地址必须使用 ws:// 或 wss://');
  }

  const scopeIp = normalizedScopeIp();
  const intervalMs = Number($('scopeRefreshInterval').value);
  url.pathname = state.scope.source === 'video' ? '/video' : '/scope';
  url.search = state.scope.source === 'video' ? `?ip=${encodeURIComponent(scopeIp)}` : '';
  const accessKey = $('scopeAccessKey').value;
  if (accessKey) url.searchParams.set('key', accessKey);
  saveScopeSettings();
  if (!state.scope.connectionWanted) state.scope.connectionSession += 1;
  state.scope.connectionWanted = true;
  clearTimeout(state.scope.reconnectTimer);
  state.scope.reconnectTimer = null;
  const socket = new WebSocket(url.href);
  if (state.scope.source === 'video') socket.binaryType = 'arraybuffer';
  state.scope.socket = socket;
  state.scope.frame = null;
  if (!state.scope.previewActive) state.scope.screenshot = null;
  state.scope.frameCount = 0;
  closeVideoDecoder();
  state.scope.lastFrameAt = null;
  state.scope.streamError = '';
  state.scope.videoFrameCount = 0;
  state.scope.videoFpsCounter = { startedAt: performance.now(), frames: 0, fps: 0 };
  setScopeStatus('连接中', 'running');
  syncScopeControls();
  let socketOpened = false;
  const connectTimer = setTimeout(() => {
    if (state.scope.socket === socket && socket.readyState === WebSocket.CONNECTING) reconnectStalledScope(socket, 'Connection timed out');
  }, SCOPE_STREAM_IDLE_MS);

  socket.addEventListener('open', () => {
    if (state.scope.socket !== socket) return;
    socketOpened = true;
    clearTimeout(connectTimer);
    state.scope.streamOpenedAt = performance.now();
    state.scope.lastHeartbeatAt = state.scope.streamOpenedAt;
    state.scope.lastMessageAt = performance.now();
    clearInterval(state.scope.heartbeatTimer);
    state.scope.heartbeatTimer = setInterval(() => {
      if (state.scope.socket !== socket || socket.readyState !== WebSocket.OPEN) return;
      if (document.hidden) return;
      updateScopeStreamHealth();
      const frameAge = performance.now() - (state.scope.lastFrameAt ?? state.scope.streamOpenedAt);
      if (state.scope.source === 'video' && (frameAge >= SCOPE_STREAM_IDLE_MS || state.scope.previewActive)) {
        requestScopePreview(socket);
        if (frameAge >= SCOPE_STREAM_IDLE_MS && !state.scope.captureBusy && !state.scope.settingsBusy) {
          reconnectStalledScope(socket, 'Video frames stalled');
          return;
        }
      }
      if (performance.now() - state.scope.lastMessageAt >= SCOPE_STREAM_IDLE_MS) {
        log('示波器连接无响应，正在重新连接。');
        reconnectStalledScope(socket, 'Heartbeat timed out');
      } else if (performance.now() - state.scope.lastHeartbeatAt >= SCOPE_HEARTBEAT_INTERVAL_MS) {
        state.scope.lastHeartbeatAt = performance.now();
        socket.send(JSON.stringify({ type: 'heartbeat' }));
      }
    }, SCOPE_STREAM_WATCHDOG_MS);
    if (state.scope.source === 'video') {
      setScopeStatus('等待 H.264 视频流', 'running');
      log(`高帧率视频桥已连接：RIGOL MHO 5054 / ${scopeIp}:9001`);
    } else {
      socket.send(JSON.stringify({
        type: 'configure',
        ip: scopeIp,
        port: DEFAULT_SCOPE_PORT,
        intervalMs,
        mode: 'screenshot',
      }));
      setScopeStatus('等待示波器响应', 'running');
      log(`示波器截图桥已连接：RIGOL MHO 5054 / ${scopeIp}:${DEFAULT_SCOPE_PORT}，刷新间隔 ${intervalMs} ms`);
    }
    syncScopeControls();
  });
  socket.addEventListener('message', (event) => {
    if (state.scope.socket !== socket) return;
    state.scope.lastMessageAt = performance.now();
    state.scope.reconnectAttempts = 0;
    if (state.scope.source === 'video') {
      void handleScopeVideoMessage(event.data).catch((error) => {
        setScopeStatus('视频数据错误', 'fail');
        log(`RIGOL H.264 数据错误：${error.message}`);
      });
    } else {
      void handleScopeStreamMessage(event.data).catch((error) => {
        setScopeStatus('数据格式错误', 'fail');
        log(`外部示波器数据格式无效：${error.message}`);
      });
    }
  });
  socket.addEventListener('error', () => {
    if (state.scope.socket !== socket) return;
    setScopeStatus('连接失败', 'fail');
    log(`连接示波器失败：请确认数据桥已启动，访问密钥、示波器 IP 和网络配置正确（${scopeIp}）`);
  });
  socket.addEventListener('close', () => {
    clearTimeout(connectTimer);
    if (state.scope.socket !== socket) return;
    clearInterval(state.scope.heartbeatTimer);
    state.scope.heartbeatTimer = null;
    state.scope.socket = null;
    closeVideoDecoder();
    syncScopeControls();
    if (state.scope.connectionWanted) {
      log(socketOpened ? '示波器连接中断，将自动重新连接。' : '示波器连接失败，将继续重试；请检查数据桥和访问密钥。');
      scheduleScopeReconnect();
    } else if (!socketOpened) {
      setScopeStatus('连接失败 · 请检查数据桥和访问密钥', 'fail');
    } else {
      setScopeStatus('示波器已断开', 'pending');
    }
  });
}

async function receiveScopeScreenshot(message, socket, preview = false, session = state.scope.connectionSession) {
  if (!message || message.type !== 'screenshot') throw new Error('Missing scope screenshot response');
  const dataUrl = typeof message.dataUrl === 'string' ? message.dataUrl
    : typeof message.data === 'string' ? (message.data.startsWith('data:') ? message.data
      : `data:${message.mimeType || 'image/jpeg'};base64,${message.data}`) : '';
  if (!dataUrl.startsWith('data:image/')) throw new Error('Invalid scope screenshot image');
  const image = new Image();
  await new Promise((resolve, reject) => {
    image.onload = resolve;
    image.onerror = () => reject(new Error('Scope screenshot could not be decoded'));
    image.src = dataUrl;
  });
  if (!state.scope.connectionWanted || (preview ? state.scope.connectionSession !== session
      || (state.scope.lastFrameAt !== null && performance.now() - state.scope.lastFrameAt < SCOPE_STREAM_IDLE_MS)
      : state.scope.socket !== socket)) return;
  state.scope.screenshot = image;
  state.scope.frame = null;
  state.scope.frameCount += 1;
  state.scope.streamError = '';
  state.scope.previewActive = preview;
  if (preview) state.scope.lastPreviewAt = performance.now();
  else state.scope.lastFrameAt = performance.now();
  $('scopeFrameInfo').textContent = scopeSettingsText(
    `${preview ? '兼容截图' : '截图'} ${state.scope.frameCount} · ${image.naturalWidth}×${image.naturalHeight} · ${new Date().toLocaleTimeString()}`,
    `${preview ? 'Fallback screenshot' : 'Screenshot'} ${state.scope.frameCount} · ${image.naturalWidth}×${image.naturalHeight} · ${new Date().toLocaleTimeString()}`);
  updateScopeStreamHealth();
  drawScopeMonitor();
}

async function handleScopeStreamMessage(data) {
  const socket = state.scope.socket;
  let text;
  if (typeof data === 'string') {
    text = data;
  } else if (data instanceof Blob) {
    text = await data.text();
  } else if (data instanceof ArrayBuffer) {
    text = new TextDecoder().decode(data);
  } else {
    throw new Error('外部示波器数据格式无效：仅支持 JSON 文本消息');
  }

  let message;
  try {
    message = JSON.parse(text);
  } catch (_) {
    throw new Error('外部示波器数据格式无效：消息不是 JSON');
  }
  if (!message || typeof message !== 'object') {
    throw new Error('外部示波器数据格式无效：消息必须为对象');
  }

  if (message.type === 'status') {
    if (message.state === 'error') {
      setScopeStatus('示波器连接失败', 'fail');
      $('scopeFrameInfo').textContent = String(message.message || '无法读取示波器画面');
      log(`RIGOL MHO 5054 读取失败：${message.message || '未知错误'}`);
    } else if (message.state === 'configured') {
      setScopeStatus('等待示波器画面', 'running');
    } else {
      setScopeStatus('正在连接示波器', 'running');
    }
    return;
  }

  if (message.type === 'waveform') {
    const channels = normalizeScopeChannels(message);
    state.scope.frame = message;
    state.scope.screenshot = null;
    state.scope.frameCount += 1;
    state.scope.lastFrameAt = performance.now();
    state.scope.streamError = '';
    $('scopeFrameInfo').textContent = `波形帧 ${state.scope.frameCount} · ${channels.length} 通道`;
    setScopeStatus('示波器在线 · 实时', 'pass');
    drawScopeMonitor();
    return;
  }

  if (message.type === 'screenshot') {
    await receiveScopeScreenshot(message, socket);
  }
}

function closeVideoDecoder() {
  state.scope.videoGeneration += 1;
  state.scope.videoQueue = [];
  state.scope.videoParameterSets = {};
  state.scope.videoNeedsKeyFrame = true;
  state.scope.videoPumping = false;
  if (state.scope.videoFrameRequest) {
    cancelAnimationFrame(state.scope.videoFrameRequest);
    state.scope.videoFrameRequest = 0;
  }
  try {
    state.scope.pendingVideoFrame?.close();
  } catch (_) {
    // A newly closed VideoFrame can be released by the browser first.
  }
  state.scope.pendingVideoFrame = null;
  try {
    state.scope.lastVideoFrame?.close();
  } catch (_) {
    // Release the retained display frame when the stream is closed.
  }
  state.scope.lastVideoFrame = null;
  try {
    if (state.scope.videoDecoder?.state !== 'closed') {
      state.scope.videoDecoder?.close();
    }
  } catch (_) {
    // Ignore decoder cleanup after a transport failure.
  }
  state.scope.videoDecoder = null;
}

function h264NalInfo(bytes) {
  const nals = [];
  for (let index = 0; index + 3 < bytes.length; index += 1) {
    let headerIndex = -1;
    if (bytes[index] === 0 && bytes[index + 1] === 0 && bytes[index + 2] === 1) {
      headerIndex = index + 3;
    } else if (
      bytes[index] === 0
      && bytes[index + 1] === 0
      && bytes[index + 2] === 0
      && bytes[index + 3] === 1
    ) {
      headerIndex = index + 4;
    }
    if (headerIndex >= 0) {
      nals.push({ start: index, header: headerIndex, type: bytes[headerIndex] & 0x1f });
      index = headerIndex;
    }
  }
  return nals;
}

function h264Codec(bytes) {
  const sps = h264NalInfo(bytes).find((nal) => nal.type === 7);
  if (!sps || sps.header + 3 >= bytes.length) return '';
  const byteHex = (value) => value.toString(16).padStart(2, '0');
  return `avc1.${byteHex(bytes[sps.header + 1])}${byteHex(bytes[sps.header + 2])}${byteHex(bytes[sps.header + 3])}`;
}

function drawVideoFrame(frame) {
  const layout = prepareScopeCanvas();
  scopeCtx.fillStyle = '#0d1726';
  scopeCtx.fillRect(0, 0, layout.width, layout.height);
  const scale = Math.min(layout.width / frame.displayWidth, layout.height / frame.displayHeight);
  const width = frame.displayWidth * scale;
  const height = frame.displayHeight * scale;
  scopeCtx.drawImage(frame, (layout.width - width) / 2, (layout.height - height) / 2, width, height);
  $('scopeEmpty').classList.add('hidden');
}

function renderVideoFrame() {
  state.scope.videoFrameRequest = 0;
  const frame = state.scope.pendingVideoFrame;
  if (!frame) return;
  state.scope.pendingVideoFrame = null;
  try {
    drawVideoFrame(frame);
    // Keep one decoded frame so resizing also works while the scope is paused.
    state.scope.lastVideoFrame?.close();
    state.scope.lastVideoFrame = frame;
    const needsStatus = state.scope.lastFrameAt === null || state.scope.previewActive || state.scope.streamError;
    state.scope.lastFrameAt = performance.now();
    state.scope.reconnectAttempts = 0;
    state.scope.previewActive = false;
    state.scope.screenshot = null;
    state.scope.streamError = '';
    if (needsStatus) updateScopeStreamHealth();
  } finally {
    if (state.scope.lastVideoFrame !== frame) frame.close();
  }
}

async function configureVideoDecoder(bytes, generation) {
  if (typeof VideoDecoder !== 'function' || typeof EncodedVideoChunk !== 'function') {
    throw new Error('当前浏览器不支持 H.264 WebCodecs，请使用最新版 Chrome 或 Edge');
  }
  const codec = h264Codec(bytes);
  if (!codec) throw new Error('没有从 RIGOL 视频流中识别到 H.264 SPS');
  const config = { codec, optimizeForLatency: true };
  const support = await VideoDecoder.isConfigSupported(config);
  if (!support.supported) {
    throw new Error(`当前浏览器不支持示波器视频编码 ${codec}`);
  }
  if (generation !== state.scope.videoGeneration) return false;
  const decoder = new VideoDecoder({
    output(frame) {
      if (generation !== state.scope.videoGeneration) {
        frame.close();
        return;
      }
      try {
        state.scope.pendingVideoFrame?.close();
      } catch (_) {
        // Replacing an unconsumed frame is normal at high input rates.
      }
      state.scope.pendingVideoFrame = frame;
      if (!state.scope.videoFrameRequest) {
        state.scope.videoFrameRequest = requestAnimationFrame(renderVideoFrame);
      }
      state.scope.videoFrameCount += 1;
      if (state.scope.videoFrameCount === 1) {
        $('scopeFrameInfo').textContent =
          scopeSettingsText(`H.264 第 1 帧 · ${frame.displayWidth}×${frame.displayHeight}`,
            `H.264 frame 1 · ${frame.displayWidth}×${frame.displayHeight}`);
      }
      const counter = state.scope.videoFpsCounter;
      counter.frames += 1;
      const now = performance.now();
      const elapsed = now - counter.startedAt;
      if (elapsed >= 1000) {
        counter.fps = counter.frames * 1000 / elapsed;
        counter.frames = 0;
        counter.startedAt = now;
        $('scopeFrameInfo').textContent =
          scopeSettingsText(`H.264 ${state.scope.videoFrameCount} 帧 · ${frame.displayWidth}×${frame.displayHeight} · ${counter.fps.toFixed(1)} 帧/秒`,
            `H.264 ${state.scope.videoFrameCount} frames · ${frame.displayWidth}×${frame.displayHeight} · ${counter.fps.toFixed(1)} fps`);
      }
    },
    error(error) {
      if (generation !== state.scope.videoGeneration) return;
      state.scope.streamError = error.message || 'Video decoder failed';
      setScopeStatus('视频解码失败', 'fail');
      log(`RIGOL H.264 解码失败：${error.message || error}`);
      state.scope.socket?.close(4002, 'Video decode failed');
    },
  });
  decoder.configure(config);
  state.scope.videoDecoder = decoder;
  return true;
}

async function pumpVideoFrames() {
  if (state.scope.videoPumping) return;
  state.scope.videoPumping = true;
  const generation = state.scope.videoGeneration;
  try {
    while (state.scope.videoQueue.length > 0 && generation === state.scope.videoGeneration) {
      const bytes = state.scope.videoQueue.shift();
      const nals = h264NalInfo(bytes);
      const hasIdr = nals.some((nal) => nal.type === 5);
      for (let index = 0; index < nals.length; index += 1) {
        const nal = nals[index];
        if (nal.type === 7 || nal.type === 8) {
          state.scope.videoParameterSets[nal.type] = bytes.slice(nal.start, nals[index + 1]?.start ?? bytes.length);
        }
      }
      if (!nals.some((nal) => nal.type === 1 || nal.type === 5)) continue;
      if (!state.scope.videoDecoder) {
        const parameters = state.scope.videoParameterSets;
        if (!hasIdr || !parameters[7] || !parameters[8]) continue;
        const configured = await configureVideoDecoder(parameters[7], generation);
        if (!configured || generation !== state.scope.videoGeneration) return;
      }
      if (!hasIdr && state.scope.videoNeedsKeyFrame) continue;
      let payload = bytes;
      if (hasIdr) {
        const missing = [7, 8].filter((type) => !nals.some((nal) => nal.type === type));
        for (const type of missing.reverse()) payload = concatBytes(state.scope.videoParameterSets[type], payload);
      }
      state.scope.videoDecoder.decode(new EncodedVideoChunk({
        type: hasIdr ? 'key' : 'delta',
        timestamp: Math.round(performance.now() * 1000),
        data: payload,
      }));
      // Submission is enough to allow deltas; output may be buffered until later.
      if (hasIdr) state.scope.videoNeedsKeyFrame = false;
    }
  } catch (error) {
    if (generation !== state.scope.videoGeneration) return;
    state.scope.streamError = error.message;
    setScopeStatus('视频解码失败', 'fail');
    log(`RIGOL H.264 解码失败：${error.message}`);
    state.scope.socket?.close(4002, 'Video decode failed');
  } finally {
    if (generation === state.scope.videoGeneration) {
      state.scope.videoPumping = false;
      if (state.scope.videoQueue.length > 0) {
        void pumpVideoFrames();
      }
    }
  }
}

async function handleScopeVideoMessage(data) {
  const generation = state.scope.videoGeneration;
  if (typeof data === 'string') {
    try {
      const message = JSON.parse(data);
      if (message.type === 'status' && message.state === 'error') {
        state.scope.streamError = message.message || 'Video stream failed';
        setScopeStatus('示波器连接失败', 'fail');
        $('scopeFrameInfo').textContent = String(message.message || '无法读取 RIGOL 视频流');
        log(`RIGOL 视频流失败：${message.message || '未知错误'}`);
      } else if (message.action === 'init') {
        setScopeStatus('已接收视频流 · 解码中', 'running');
      }
    } catch (_) {
      // Ignore unrelated control text from the RIGOL stream.
    }
    return;
  }
  const buffer = data instanceof Blob ? await data.arrayBuffer() : data;
  if (generation !== state.scope.videoGeneration) return;
  if (!(buffer instanceof ArrayBuffer)) return;
  state.scope.videoQueue.push(new Uint8Array(buffer));
  void pumpVideoFrames();
}

function clearScopeMonitor() {
  state.scope.lastVideoFrame?.close();
  state.scope.lastVideoFrame = null;
  if (state.scope.source === 'ble') {
    state.samples = [];
    $('sampleCount').textContent = '0 个采样';
    $('latestSample').textContent = '最新值：--';
    drawSamples();
  }
  state.scope.frame = null;
  state.scope.screenshot = null;
  state.scope.frameCount = 0;
  $('scopeFrameInfo').textContent = '尚无数据帧';
  if (state.scope.source === 'ble') updateScopeBleStatus();
  drawScopeMonitor();
}

async function toggleScopeStream() {
  if (state.scope.connectionWanted || state.scope.socket) {
    disconnectScopeStream();
  } else {
    await connectScopeStream();
  }
}

function updateScopeExpandButton() {
  const expanded = $('scopeStage').closest('.shell').classList.contains('scope-view-expanded');
  $('scopeExpandBtn').textContent = activeLanguage === 'en'
    ? (expanded ? 'Restore size' : 'Enlarge view')
    : (expanded ? '恢复大小' : '放大画面');
  $('scopeExpandBtn').setAttribute('aria-pressed', String(expanded));
}

function toggleScopeExpandedView() {
  const monitor = $('scopeStage').closest('.live-monitor');
  monitor.closest('.shell').classList.toggle('scope-view-expanded');
  updateScopeExpandButton();
  requestAnimationFrame(() => {
    drawScopeMonitor();
    monitor.scrollIntoView({ block: 'start', behavior: 'instant' });
  });
}

async function toggleScopeFullscreen() {
  const stage = $('scopeStage');
  try {
    if (document.fullscreenElement === stage) {
      await document.exitFullscreen();
    } else {
      await stage.requestFullscreen();
    }
  } catch (error) {
    log(`无法切换全屏：${error.message}`);
  }
}

function updateScopeFullscreenButton() {
  const fullscreen = document.fullscreenElement === $('scopeStage');
  $('scopeFullscreenBtn').textContent = fullscreen ? '退出全屏' : '全屏显示';
  requestAnimationFrame(drawScopeMonitor);
}

function localizeSupplyControls() {
  const english = activeLanguage === 'en';
  const channel = $('supplyChannel').value;
  $('supplyOutputOnBtn').textContent = english ? `Enable CH${channel} output` : `开启 CH${channel} 输出`;
  $('supplyOutputOffBtn').textContent = english ? `Disable CH${channel} output` : `关闭 CH${channel} 输出`;
  const output = state.supply.output;
  $('supplyOutputStatus').textContent = output === null
    ? (english ? `CH${channel} output: unknown — read current settings.` : `CH${channel} 输出：未知，请读取当前设置。`)
    : (english ? `CH${channel} output: ${output ? 'ON' : 'OFF'} (read back)` : `CH${channel} 输出：${output ? '开启' : '关闭'}（仪器回读）`);
  $('supplyOutputStatus').className = `generator-summary ${output === null ? 'idle' : output ? 'pass' : 'idle'}`;
  $('supplyIp').placeholder = english ? 'Enter instrument IP' : '请输入仪器 IP';
  for (const id of ['supplyVoltage', 'supplyCurrent']) {
    $(id).placeholder = english ? 'Read or enter a value' : '先读取或输入';
  }
  if (state.supply.status) {
    const { zh, en } = state.supply.status;
    $('supplySummary').textContent = english ? en : zh;
  }
}

function setSupplyStatus(zh, en, level = 'idle') {
  state.supply.status = { zh, en };
  $('supplySummary').className = `generator-summary ${level}`;
  localizeSupplyControls();
}

function syncSupplyControls() {
  for (const control of $('supplyPanel').querySelectorAll('input, select, button')) {
    control.disabled = state.supply.busy || state.instrumentsOffBusy || Boolean(window.t06BaselineAPI?.batchOwned())
      || Boolean(window.generatorSweepControls?.running?.());
  }
  $('supplyPanel').setAttribute('aria-busy', String(state.supply.busy));
  syncInstrumentsOffControls();
}

function initializeSupplyControls() {
  try {
    const saved = JSON.parse(localStorage.getItem(SUPPLY_SETTINGS_STORAGE_KEY) || '{}');
    if (typeof saved.ip === 'string' && saved.ip.trim()) $('supplyIp').value = saved.ip.trim();
    if (['1', '2'].includes(String(saved.channel))) $('supplyChannel').value = String(saved.channel);
  } catch (_) { /* The form also works without storage. */ }
  for (const id of ['supplyIp', 'supplyChannel']) {
    $(id).addEventListener(id === 'supplyIp' ? 'input' : 'change', () => {
      $('supplyVoltage').value = '';
      $('supplyCurrent').value = '';
      state.supply.output = null;
      state.supply.measurement = null;
      setSupplyStatus('填写或读取当前通道的电压与最大电流。', 'Enter or read voltage and maximum current for this channel.');
      try {
        localStorage.setItem(SUPPLY_SETTINGS_STORAGE_KEY, JSON.stringify({ ip: $('supplyIp').value.trim(), channel: $('supplyChannel').value }));
      } catch (_) { /* Storage is optional. */ }
    });
  }
  for (const id of ['supplyVoltage', 'supplyCurrent']) {
    $(id).addEventListener('input', () => {
      state.supply.measurement = null;
      setSupplyStatus('设定值已修改，点击应用写入电源；实测读数需重新读取。',
        'Setpoints edited. Click Apply to write them; read again for a fresh output measurement.');
    });
  }
  $('supplyReadBtn').addEventListener('click', () => run(() => updateSupply('read')));
  $('supplyApplyBtn').addEventListener('click', () => run(() => updateSupply('apply')));
  $('supplyOutputOnBtn').addEventListener('click', () => run(() => updateSupply('output', true)));
  $('supplyOutputOffBtn').addEventListener('click', () => run(() => updateSupply('output', false)));
}

function sendSupplyCommand(command) {
  const url = new URL($('scopeStreamUrl').value.trim());
  if (!['ws:', 'wss:'].includes(url.protocol)) throw new Error('Bridge URL must use ws:// or wss://');
  url.pathname = '/supply';
  url.search = '';
  url.hash = '';
  if ($('scopeAccessKey').value) url.searchParams.set('key', $('scopeAccessKey').value);
  const socket = new WebSocket(url.href);
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { socket.close(); } catch (_) { /* Connection may already be closed. */ }
      if (error) reject(error); else resolve(value);
    };
    const timer = setTimeout(() => finish(new Error('SPD3303X timeout. Check IP, network, and bridge version; read back before retrying.')), 15000);
    socket.addEventListener('open', () => socket.send(JSON.stringify(command)));
    socket.addEventListener('message', (event) => {
      try {
        const message = JSON.parse(String(event.data));
        if (message.type !== 'supply') return;
        if (['ok', 'warning'].includes(message.state)) finish(null, message);
        else finish(new Error(message.message || 'SPD3303X operation failed'));
      } catch (error) { finish(error); }
    });
    socket.addEventListener('error', () => finish(new Error('Cannot connect to supply bridge. Check bridge URL, access key, and updated scope_bridge.py.')));
    socket.addEventListener('close', () => finish(new Error('Supply bridge disconnected. Update and restart scope_bridge.py.')));
  });
}

async function updateSupply(action, enabled) {
  if (state.supply.busy || state.instrumentsOffBusy) return;
  try {
    const octets = $('supplyIp').value.trim().split('.');
    if (octets.length !== 4 || !octets.every((part) => /^\d{1,3}$/.test(part) && Number(part) <= 255)) {
      throw new Error(scopeSettingsText('请输入有效的电源 IPv4 地址', 'Enter a valid power supply IPv4 address'));
    }
    const command = { type: action, ip: octets.map(Number).join('.'), channel: Number($('supplyChannel').value) };
    if (![1, 2].includes(command.channel)) throw new Error('Select CH1 or CH2');
    if (action === 'output') {
      if (typeof enabled !== 'boolean') throw new Error('Output state must be ON or OFF');
      command.enabled = enabled;
    }
    if (action === 'apply') {
      for (const [key, id, maximum] of [['voltage', 'supplyVoltage', 32], ['current', 'supplyCurrent', 3.2]]) {
        const value = $(id).value.trim() ? $(id).valueAsNumber : NaN;
        if (!Number.isFinite(value) || value < 0 || value > maximum) {
          throw new Error(scopeSettingsText(
            key === 'voltage' ? '电压必须在 0–32 V 之间' : '最大电流必须在 0–3.2 A 之间',
            `${key} must be between 0 and ${maximum} ${key === 'voltage' ? 'V' : 'A'}`,
          ));
        }
        command[key] = value;
      }
    }
    state.supply.busy = true;
    syncSupplyControls();
    setSupplyStatus('正在连接电源…', 'Connecting to the power supply…', 'running');
    const response = await sendSupplyCommand(command);
    const settings = response.settings;
    if (!settings || settings.channel !== command.channel || !Number.isFinite(settings.voltage)
        || settings.voltage < 0 || settings.voltage > 32 || !Number.isFinite(settings.current)
        || settings.current < 0 || settings.current > 3.2 || typeof settings.output !== 'boolean') {
      throw new Error(scopeSettingsText('SPD3303X 回读无效，请更新并重启数据桥。', 'Invalid SPD3303X readback. Update and restart the bridge.'));
    }
    state.supply.output = settings.output;
    let measuredValues = '';
    if (action === 'read') {
      const measurement = response.measurement;
      if (!measurement || measurement.channel !== command.channel ||
          !Number.isFinite(measurement.measuredVoltageVolts) || measurement.measuredVoltageVolts < 0 || measurement.measuredVoltageVolts > 32 ||
          !Number.isFinite(measurement.measuredCurrentAmps) || measurement.measuredCurrentAmps < 0 || measurement.measuredCurrentAmps > 3.2 ||
          measurement.outputEnabled !== settings.output || typeof measurement.measuredAt !== 'string' ||
          measurement.readbackKind !== 'measured-output') {
        throw new Error(scopeSettingsText('未收到有效的电源实际输出测量值，请更新并重启数据桥。',
          'Actual supply output measurement is missing or invalid. Update and restart the bridge.'));
      }
      state.supply.measurement = measurement;
      measuredValues = scopeSettingsText(
        ` · 实测输出 ${measurement.measuredVoltageVolts.toFixed(3)} V / ${measurement.measuredCurrentAmps.toFixed(3)} A`,
        ` · Measured output ${measurement.measuredVoltageVolts.toFixed(3)} V / ${measurement.measuredCurrentAmps.toFixed(3)} A`);
    } else {
      state.supply.measurement = null;
    }
    if (action !== 'output') {
      $('supplyVoltage').value = String(settings.voltage);
      $('supplyCurrent').value = String(settings.current);
    }
    const values = `CH${settings.channel} · ${settings.voltage} V · ${settings.current} A`;
    const outputMismatch = action === 'output' && settings.output !== enabled;
    const warning = response.state === 'warning' || outputMismatch;
    const zh = action === 'output'
      ? `${outputMismatch ? '输出开关未按要求生效，实际' : '已回读确认'} CH${settings.channel} 输出${settings.output ? '开启' : '关闭'}。仪器参数：${values}`
      : response.voltageSkipped ? `最大电流未按要求生效，已停止写入电压。实际设置：${values}`
      : warning ? `仪器设定回读与请求不同：${values}${measuredValues}` : `${action === 'read' ? '已读取设定值' : '已应用并回读设定值'}：${values}${measuredValues}`;
    const en = action === 'output'
      ? `${outputMismatch ? 'Output request was not accepted. Actual' : 'Verified'} CH${settings.channel} output: ${settings.output ? 'ON' : 'OFF'}. Instrument setpoints: ${values}`
      : response.voltageSkipped ? `Current limit was not accepted; voltage was not changed. Actual settings: ${values}`
      : warning ? `Instrument setpoint readback differs from the request: ${values}${measuredValues}` : `${action === 'read' ? 'Read setpoints' : 'Applied and verified setpoints'}: ${values}${measuredValues}`;
    setSupplyStatus(zh, en, warning ? 'warn' : 'pass');
    log(`SPD3303X: setpoints ${values}, output ${settings.output ? 'ON' : 'OFF'}${measuredValues}`);
  } catch (error) {
    state.supply.output = null;
    state.supply.measurement = null;
    const zh = `电源操作失败：${error.message}` + (action !== 'read' ? ' 写入可能已部分生效，请读取当前设置确认输出状态后再操作。' : '');
    const en = `Supply operation failed: ${error.message}` + (action !== 'read' ? ' A partial write may have taken effect. Read current settings to confirm output state before retrying.' : '');
    setSupplyStatus(zh, en, 'fail');
  } finally {
    state.supply.busy = false;
    syncSupplyControls();
  }
}

function syncInstrumentsOffControls() {
  const button = $('instrumentsOffBtn');
  if (!button) return;
  button.disabled = Boolean(state.instrumentsOffBusy || state.scope.settingsBusy || state.scope.captureBusy || state.scope.thresholdBusy
    || state.supply.busy || state.autoTest.running || $('generatorStatus').classList.contains('running'));
  button.setAttribute('aria-busy', String(Boolean(state.instrumentsOffBusy)));
  window.t06BaselineControls?.syncControls();
  window.quietNoiseControls?.syncControls?.();
  window.generatorSweepControls?.syncControls?.();
}

function localizeInstrumentsOff() {
  const status = state.instrumentsOffStatus || {
    zh: '尚未发送关闭输出与暂停指令。正在执行仪器操作时，请等待其结束。',
    en: 'No output-off or acquisition-stop command sent. Wait for any active instrument operation to finish.', level: 'idle',
  };
  $('instrumentsOffStatus').textContent = scopeSettingsText(status.zh, status.en);
  $('instrumentsOffStatus').className = `scope-settings-status ${status.level}`;
}

function setInstrumentsOffStatus(zh, en, level) {
  state.instrumentsOffStatus = { zh, en, level };
  localizeInstrumentsOff();
}

function sendInstrumentsOffCommand(command) {
  const url = new URL($('scopeStreamUrl').value.trim());
  if (!['ws:', 'wss:'].includes(url.protocol)) throw new Error('Bridge URL must use ws:// or wss://');
  url.pathname = '/instruments';
  url.search = '';
  url.hash = '';
  if ($('scopeAccessKey').value) url.searchParams.set('key', $('scopeAccessKey').value);
  const socket = new WebSocket(url.href);
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (callback, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      socket.close();
      callback(value);
    };
    const timer = setTimeout(() => finish(reject, new Error('Shutdown timed out; read instrument states before retrying')), 25000);
    socket.addEventListener('open', () => socket.send(JSON.stringify(command)));
    socket.addEventListener('message', (event) => {
      try {
        const message = JSON.parse(String(event.data));
        if (message.type !== 'instruments') return;
        if (['ok', 'warning'].includes(message.state)) finish(resolve, message);
        else finish(reject, new Error(message.message || 'Instrument shutdown failed'));
      } catch (error) { finish(reject, error); }
    });
    socket.addEventListener('error', () => finish(reject, new Error('Cannot connect to instrument bridge; check its address and access key')));
    socket.addEventListener('close', () => finish(reject, new Error('Bridge closed before shutdown confirmation; update and restart the bridge')));
  });
}

async function shutdownAllInstruments() {
  syncInstrumentsOffControls();
  if ($('instrumentsOffBtn').disabled) return;
  state.instrumentsOffBusy = true;
  disconnectScopeStream();
  syncAutomationControls();
  syncScopeSettingsControls();
  syncSupplyControls();
  setInstrumentsOffStatus('正在逐项关闭仪器输出并停止采集…', 'Disabling instrument outputs and stopping acquisition…', 'running');
  const bleShutdown = async () => {
    if (!state.device?.gatt?.connected) return ['ASC：BLE 未连接，未确认断电。', 'ASC: BLE disconnected; power-off could not be confirmed.', 'warn'];
    let timer;
    try {
      // Queue only the idempotent OFF before the timeout. A late completion
      // must never resume a pending operation or send a new command.
      await Promise.race([
        (async () => {
          await state.chars.ctrl.writeValueWithResponse(packCtrl(CTRL.POWER_OFF, 0, 0));
          const value = await state.chars.status.readValue();
          const actual = parseStatus(value);
          updateStatus(actual);
          if (actual.flags & 1) throw new Error('Power-off readback not confirmed');
        })(),
        new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('ASC power-off timed out')), 8000); }),
      ]);
      return ['ASC：已确认断电并断开 BLE。', 'ASC: power-off confirmed; BLE disconnected.', 'pass'];
    } catch (error) {
      return [`ASC：断电未确认（${error.message}）。`, `ASC: power-off not confirmed (${error.message}).`, 'warn'];
    } finally {
      clearTimeout(timer);
      await disconnect();
    }
  };
  try {
    const command = { type: 'shutdown', generator: { ip: $('generatorIp').value.trim(), port: DEFAULT_GENERATOR_PORT },
      supply: { ip: $('supplyIp').value.trim(), port: 5025 },
      scope: { ip: $('scopeInstrumentIp').value.trim(), port: DEFAULT_SCOPE_PORT } };
    if (state.scope.previewRequest) await state.scope.previewRequest;
    const [remote, ble] = await Promise.allSettled([Promise.resolve().then(() => sendInstrumentsOffCommand(command)), bleShutdown()]);
    const zh = []; const en = [];
    let level = 'pass';
    if (remote.status === 'fulfilled') {
      const results = remote.value.results;
      if (!Array.isArray(results) || ['generator', 'supply', 'scope'].some((name) => results.filter((item) => item.instrument === name).length !== 1)) {
        throw new Error('Incomplete shutdown response; update and restart the bridge');
      }
      for (const result of results) {
        const ok = result.state === 'ok';
        if (!ok) level = result.state === 'error' ? 'fail' : level === 'fail' ? 'fail' : 'warn';
        if (result.instrument === 'generator') {
          zh.push(ok ? 'DG4102：CH1、CH2 输出已关闭。' : `DG4102：输出关闭未确认（${result.message || 'No confirmation'}）。`);
          en.push(ok ? 'DG4102: CH1/CH2 outputs OFF.' : `DG4102: output-off not confirmed (${result.message || 'No confirmation'}).`);
          setGeneratorStatus(ok ? '输出已关闭' : '关闭失败', ok ? 'pass' : 'fail');
          $('generatorSummary').textContent = zh.at(-1);
          $('generatorSummary').className = `generator-summary ${ok ? 'pass' : 'fail'}`;
        } else if (result.instrument === 'supply') {
          const verified = result.state === 'warning' && result.settings?.timersOff === true;
          const z = verified ? 'SPD3303X：CH1/CH2 及定时器已确认关闭；CH3 已发送关闭，需面板确认。' : `SPD3303X：输出关闭未确认（${result.message || 'No confirmation'}）。`;
          const e = verified ? 'SPD3303X: CH1/CH2 and timers OFF confirmed; CH3 OFF sent, verify on its panel.' : `SPD3303X: output-off not confirmed (${result.message || 'No confirmation'}).`;
          zh.push(z); en.push(e);
          state.supply.output = verified ? false : null;
          setSupplyStatus(z, e, verified ? 'warn' : 'fail');
        } else {
          zh.push(ok ? '示波器：已暂停并断开，自动重连已关闭。' : `示波器：画面已断开，暂停未确认（${result.message || 'No confirmation'}）。`);
          en.push(ok ? 'Scope: stopped and disconnected; reconnect disabled.' : `Scope: stream disconnected; STOP not confirmed (${result.message || 'No confirmation'}).`);
          setScopeAcquisitionStatus(zh.at(-1), en.at(-1), ok ? 'pass' : 'fail');
        }
      }
    } else {
      level = 'fail';
      zh.push(`仪器输出关闭与暂停未确认：${remote.reason.message}。`);
      en.push(`Instrument output-off and acquisition stop not confirmed: ${remote.reason.message}.`);
    }
    if (ble.status === 'fulfilled') {
      zh.push(ble.value[0]); en.push(ble.value[1]);
      if (ble.value[2] === 'warn' && level !== 'fail') level = 'warn';
    } else {
      zh.push('ASC 断电未确认。'); en.push('ASC power-off not confirmed.'); level = 'fail';
    }
    setInstrumentsOffStatus(zh.join(' '), en.join(' '), level);
    log(en.join(' '));
  } catch (error) {
    setInstrumentsOffStatus(`关闭输出与暂停未完整确认：${error.message}。请检查各仪器状态。`,
      `Output-off and acquisition stop were not fully confirmed: ${error.message}. Check each instrument.`, 'fail');
  } finally {
    state.instrumentsOffBusy = false;
    syncAutomationControls(); syncScopeSettingsControls(); syncSupplyControls();
  }
}

function setGeneratorStatus(text, level = 'pending') {
  const status = $('generatorStatus');
  status.textContent = text;
  status.classList.remove('pending', 'running', 'pass', 'warn', 'fail', 'blocked');
  status.classList.add(level);
  syncInstrumentsOffControls();
}

function generatorWaveformLabel(waveform) {
  return {
    triangle: '三角波',
    sine: '正弦波',
    square: '方波',
    pulse: '脉冲',
  }[waveform] || waveform;
}

function formatGeneratorFrequency(value) {
  const frequency = Number(value);
  if (!Number.isFinite(frequency)) return '--';
  if (frequency >= 1_000_000) return `${(frequency / 1_000_000).toFixed(6).replace(/\.?0+$/, '')} MHz`;
  if (frequency >= 1000) return `${(frequency / 1000).toFixed(6).replace(/\.?0+$/, '')} kHz`;
  return `${frequency} Hz`;
}

function generatorFormConfig() {
  const ipText = $('generatorIp').value.trim();
  const octets = ipText.split('.');
  if (
    octets.length !== 4
    || !octets.every((part) => /^\d{1,3}$/.test(part) && Number(part) >= 0 && Number(part) <= 255)
  ) {
    throw new Error('请填写有效的 RIGOL DG4102 IPv4 地址');
  }
  const channel = Number($('generatorChannel').value);
  const waveform = $('generatorWaveform').value;
  const amplitudeVpp = Number($('generatorAmplitude').value);
  const frequencyHz = Number($('generatorFrequency').value);
  const load = $('generatorLoad').value;
  if (![1, 2].includes(channel)) throw new Error('输出通道必须是 CH1 或 CH2');
  if (!['triangle', 'sine', 'square', 'pulse'].includes(waveform)) throw new Error('请选择有效波形');
  if (!Number.isFinite(amplitudeVpp) || amplitudeVpp < 0.001 || amplitudeVpp > 20) {
    throw new Error('幅值必须在 0.001 到 20 Vpp 之间');
  }
  if (!Number.isFinite(frequencyHz) || frequencyHz < 0.001 || frequencyHz > 50_000_000) {
    throw new Error('频率必须在 0.001 Hz 到 50 MHz 之间');
  }
  if (!['INF', '50'].includes(load)) throw new Error('请选择有效输出负载');
  return {
    ip: octets.map((part) => String(Number(part))).join('.'),
    port: DEFAULT_GENERATOR_PORT,
    channel,
    waveform,
    amplitudeVpp,
    frequencyHz,
    load,
  };
}

function saveGeneratorSettings() {
  try {
    localStorage.setItem(GENERATOR_SETTINGS_STORAGE_KEY, JSON.stringify({
      ip: $('generatorIp').value.trim(),
      channel: $('generatorChannel').value,
      waveform: $('generatorWaveform').value,
      amplitudeVpp: $('generatorAmplitude').value,
      frequencyHz: $('generatorFrequency').value,
      load: $('generatorLoad').value,
    }));
  } catch (_) {
    // The current form values remain usable when local storage is unavailable.
  }
}

function restoreGeneratorSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(GENERATOR_SETTINGS_STORAGE_KEY) || '{}');
    if (saved.ip) $('generatorIp').value = saved.ip;
    if (saved.channel) $('generatorChannel').value = String(saved.channel);
    if (saved.waveform) $('generatorWaveform').value = saved.waveform;
    if (saved.amplitudeVpp) $('generatorAmplitude').value = String(saved.amplitudeVpp);
    if (saved.frequencyHz) $('generatorFrequency').value = String(saved.frequencyHz);
    if (saved.load) $('generatorLoad').value = saved.load;
  } catch (_) {
    // Defaults are already present in the markup.
  }
}

function renderGeneratorPreview() {
  const channel = $('generatorChannel').value === '2' ? 'CH2' : 'CH1';
  const waveform = generatorWaveformLabel($('generatorWaveform').value);
  const amplitude = $('generatorAmplitude').value || '--';
  const frequency = formatGeneratorFrequency($('generatorFrequency').value);
  const load = $('generatorLoad').value === '50' ? '50 Ω' : '高阻';
  $('generatorSummary').textContent =
    `${channel} · ${waveform} · ${amplitude} Vpp · ${frequency} · ${load}；等待发送。`;
  $('generatorSummary').classList.remove('running', 'pass', 'fail');
  $('generatorSummary').classList.add('idle');
}

function sendGeneratorCommand(command) {
  if (state.scope.captureBusy || state.instrumentsOffBusy) return Promise.reject(new Error(scopeSettingsText(
    '正在保存示波器记录，请等待保存结束后再操作信号发生器。', 'A scope record is being saved. Wait before controlling the generator.',
  )));
  let bridgeUrl;
  try {
    bridgeUrl = new URL($('scopeStreamUrl').value.trim());
  } catch (_) {
    return Promise.reject(new Error('本机数据桥地址无效'));
  }
  if (bridgeUrl.protocol !== 'ws:' && bridgeUrl.protocol !== 'wss:') {
    return Promise.reject(new Error('本机数据桥地址必须使用 ws:// 或 wss://'));
  }
  bridgeUrl.pathname = '/generator';
  bridgeUrl.search = '';
  const accessKey = $('scopeAccessKey').value;
  if (accessKey) bridgeUrl.searchParams.set('key', accessKey);
  const socket = new WebSocket(bridgeUrl.href);
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (callback, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try {
        socket.close();
      } catch (_) {
        // The server may already have closed the socket.
      }
      callback(value);
    };
    const timer = setTimeout(() => finish(reject, new Error('信号发生器操作超时，请检查 IP 和网络')), 12000);
    socket.addEventListener('open', () => socket.send(JSON.stringify(command)));
    socket.addEventListener('message', (event) => {
      try {
        const message = JSON.parse(String(event.data));
        if (message.type !== 'generator') return;
        if (message.state === 'ok') finish(resolve, message);
        else finish(reject, new Error(message.message || '信号发生器操作失败'));
      } catch (error) {
        finish(reject, error);
      }
    });
    socket.addEventListener('error', () => finish(reject, new Error(
      '无法连接信号发生器数据桥，请检查桥程序、数据桥地址和访问密钥',
    )));
    socket.addEventListener('close', () => {
      if (!settled) finish(reject, new Error('信号发生器数据桥已断开'));
    });
  });
}

function describeGeneratorSettings(settings, channel) {
  const waveform = {
    SIN: '正弦波',
    SQU: '方波',
    RAMP: '三角波',
    PULS: '脉冲',
  }[settings.waveform] || settings.waveform;
  const load = String(settings.load).toUpperCase().startsWith('INF') ? '高阻' : `${settings.load} Ω`;
  return `CH${channel} · ${waveform} · ${Number(settings.amplitudeVpp).toFixed(3)} Vpp · ` +
    `${formatGeneratorFrequency(settings.frequencyHz)} · ${load} · 输出 ${settings.output === 'ON' ? '已打开' : '已关闭'}`;
}

async function applyGenerator() {
  const config = generatorFormConfig();
  saveGeneratorSettings();
  setGeneratorStatus('正在发送', 'running');
  $('generatorSummary').textContent = `正在连接 ${config.ip}:${config.port} 并配置 CH${config.channel}…`;
  $('generatorSummary').classList.remove('idle', 'pass', 'fail');
  $('generatorSummary').classList.add('running');
  try {
    const response = await sendGeneratorCommand({ ...config, type: 'apply', output: true });
    setGeneratorStatus('输出已打开', 'pass');
    $('generatorSummary').textContent =
      `已应用并回读：${describeGeneratorSettings(response.settings, config.channel)}`;
    $('generatorSummary').classList.remove('running', 'fail');
    $('generatorSummary').classList.add('pass');
    log(`DG4102 配置成功：${response.settings.identity || config.ip}`);
  } catch (error) {
    setGeneratorStatus('发送失败', 'fail');
    $('generatorSummary').textContent = `信号发生器配置失败：${error.message}`;
    $('generatorSummary').classList.remove('running', 'pass');
    $('generatorSummary').classList.add('fail');
    log(`DG4102 配置失败：${error.message}`);
  }
}

async function readGenerator() {
  const config = generatorFormConfig();
  setGeneratorStatus('正在读取', 'running');
  try {
    const response = await sendGeneratorCommand({ ...config, type: 'read' });
    const settings = response.settings;
    if (settings.waveform?.startsWith('SIN')) $('generatorWaveform').value = 'sine';
    else if (settings.waveform?.startsWith('SQU')) $('generatorWaveform').value = 'square';
    else if (settings.waveform?.startsWith('PULS')) $('generatorWaveform').value = 'pulse';
    else if (settings.waveform?.startsWith('RAMP')) $('generatorWaveform').value = 'triangle';
    $('generatorAmplitude').value = String(settings.amplitudeVpp);
    $('generatorFrequency').value = String(settings.frequencyHz);
    $('generatorLoad').value = String(settings.load).toUpperCase().startsWith('INF') ? 'INF' : '50';
    setGeneratorStatus(settings.output === 'ON' ? '已连接 · 输出开' : '已连接 · 输出关', 'pass');
    $('generatorSummary').textContent = `当前设置：${describeGeneratorSettings(settings, config.channel)}`;
    $('generatorSummary').classList.remove('running', 'idle', 'fail');
    $('generatorSummary').classList.add('pass');
    saveGeneratorSettings();
  } catch (error) {
    setGeneratorStatus('读取失败', 'fail');
    $('generatorSummary').textContent = `读取信号发生器失败：${error.message}`;
    $('generatorSummary').classList.remove('running', 'pass');
    $('generatorSummary').classList.add('fail');
  }
}

async function disableGeneratorOutput() {
  const config = generatorFormConfig();
  setGeneratorStatus('正在关闭输出', 'running');
  try {
    const response = await sendGeneratorCommand({
      type: 'output',
      ip: config.ip,
      port: config.port,
      channel: config.channel,
      enabled: false,
    });
    setGeneratorStatus('输出已关闭', 'pass');
    $('generatorSummary').textContent = `CH${config.channel} 输出已关闭（${config.ip}）`;
    $('generatorSummary').classList.remove('running', 'idle', 'fail');
    $('generatorSummary').classList.add('pass');
    log(`DG4102 CH${config.channel} 输出已关闭：${response.settings.output}`);
  } catch (error) {
    setGeneratorStatus('关闭失败', 'fail');
    $('generatorSummary').textContent = `关闭信号发生器输出失败：${error.message}`;
    $('generatorSummary').classList.remove('running', 'pass');
    $('generatorSummary').classList.add('fail');
  }
}

async function readStatus() {
  const value = await state.chars.status.readValue();
  updateStatus(parseStatus(value));
  log('已读取状态');
}

async function readConfig() {
  const value = await state.chars.config.readValue();
  state.config = parseConfig(value);
  applyConfigToForm(state.config);
  log('已读取配置');
}

async function writeConfig() {
  const config = configFromForm();
  await state.chars.config.writeValueWithResponse(packConfig(config));
  log(`已写入配置，DAC=${config.dac.join('/')}`);
}

function packCtrl(opcode, arg0 = 0, arg1 = 0) {
  const buffer = new ArrayBuffer(8);
  const view = new DataView(buffer);
  view.setUint8(0, state.ctrlSeq++ & 0xff);
  view.setUint8(1, opcode);
  view.setUint16(2, arg0, true);
  view.setUint32(4, arg1, true);
  return buffer;
}

async function ctrl(opcode, arg0 = 0, arg1 = 0) {
  await state.chars.ctrl.writeValueWithResponse(packCtrl(opcode, arg0, arg1));
  await delay(80);
  await readStatus();
}

function parseRegRsp(value) {
  const view = value instanceof DataView ? value : new DataView(value.buffer || value);
  return {
    seq: view.getUint8(0),
    op: view.getUint8(1),
    target: view.getUint8(2),
    status: view.getUint8(3),
    addr: view.getUint16(4, true),
    value: view.getUint16(6, true),
    mask: view.getUint16(8, true),
  };
}

function formatRegRsp(rsp) {
  const full32 = ((rsp.mask << 16) | rsp.value) >>> 0;
  return `序号=${rsp.seq} 目标=${hex(rsp.target, 2)} 操作=${hex(rsp.op, 2)} 状态=${regStatusName(rsp.status)} ` +
    `地址=${hex(rsp.addr, 4)} 数值=${hex(rsp.value, 4)} 掩码=${hex(rsp.mask, 4)} 32位=${hex(full32, 8)}`;
}

function onRegRsp(rsp) {
  const pending = state.pendingReg.get(rsp.seq);
  if (pending) {
    clearTimeout(pending.timer);
    state.pendingReg.delete(rsp.seq);
    pending.resolve(rsp);
  }

  $('regResult').textContent = formatRegRsp(rsp);
}

function parseSivyTestResult(value) {
  const view = value instanceof DataView ? value : new DataView(value.buffer || value);
  return {
    seq: view.getUint8(0),
    type: view.getUint8(1),
    status: view.getUint8(2),
    index: view.getUint8(3),
    reg: view.getUint8(4),
    expected: view.getUint16(6, true),
    actual: view.getUint16(8, true),
    matchCount: view.getUint16(10, true),
    mismatchCount: view.getUint16(12, true),
    ioErrorCount: view.getUint16(14, true),
  };
}

function sivyTestStatusName(status) {
  if (status === SIVY_TEST.PASS) return '通过';
  if (status === SIVY_TEST.MISMATCH) return '数值不匹配';
  if (status === SIVY_TEST.IO_ERROR) return 'I2C 错误';
  return `未知状态（${hex(status, 2)}）`;
}

function setSivyTestSummary(text, level = 'idle') {
  const summary = $('sivyTestSummary');
  summary.textContent = text;
  summary.classList.remove('pass', 'fail', 'running', 'idle');
  summary.classList.add(level);
}

function clearSivyTestResults() {
  state.sivyTestRows = [];
  state.sivyTestReferenceOutOfSync = false;
  $('sivyTestRows').textContent = '';
  setSivyTestSummary('等待固件测试结果', 'idle');
}

function evaluateSivyTestResult(result) {
  const expected = SIVY_REGISTER_EXPECTED.get(result.reg) ?? result.expected;
  const firmwareReferenceMatches = result.expected === expected;
  const actualAvailable = result.status !== SIVY_TEST.IO_ERROR;
  const valueMatches = actualAvailable && result.actual === expected;

  if (!firmwareReferenceMatches) {
    return {
      expected,
      pass: false,
      status: `固件期望值不一致（设备：${hex(result.expected, 4)}）`,
      firmwareReferenceMatches,
    };
  }

  if (result.status === SIVY_TEST.IO_ERROR) {
    return {
      expected,
      pass: false,
      status: 'I2C 错误',
      firmwareReferenceMatches,
    };
  }

  return {
    expected,
    pass: valueMatches,
    status: valueMatches ? '通过' : '数值不匹配',
    firmwareReferenceMatches,
  };
}

function appendSivyTestResult(result) {
  const tbody = $('sivyTestRows');
  const tr = document.createElement('tr');
  const evaluation = evaluateSivyTestResult(result);
  const isInitWrite = result.type === SIVY_TEST.RESULT_INIT_WRITE;

  if (!evaluation.firmwareReferenceMatches) {
    if (!state.sivyTestReferenceOutOfSync) {
      log(`Sivy 固件参考值与 Excel 不一致：${hex(result.reg, 2)} 设备=${hex(result.expected, 4)}，网页=${hex(evaluation.expected, 4)}`);
    }
    state.sivyTestReferenceOutOfSync = true;
  }

  const cells = [
    isInitWrite ? '初始化写入' : String(result.index),
    SIVY_REGISTER_NAMES.get(result.reg) || '--',
    hex(result.reg, 2),
    hex(evaluation.expected, 4),
    result.status === SIVY_TEST.IO_ERROR ? '--' : hex(result.actual, 4),
    evaluation.status,
    `${result.matchCount}/${result.mismatchCount}/${result.ioErrorCount}`,
  ];

  for (const value of cells) {
    const td = document.createElement('td');
    td.textContent = value;
    tr.appendChild(td);
  }
  tr.children[5].className = evaluation.pass ? 'pass' : 'fail';
  tbody.appendChild(tr);
  state.sivyTestRows.push({
    time: new Date().toISOString(),
    index: isInitWrite ? '初始化写入' : result.index,
    name: SIVY_REGISTER_NAMES.get(result.reg) || '--',
    reg: hex(result.reg, 2),
    expected: hex(evaluation.expected, 4),
    firmwareExpected: hex(result.expected, 4),
    actual: result.status === SIVY_TEST.IO_ERROR ? '--' : hex(result.actual, 4),
    status: evaluation.status,
    matchCount: result.matchCount,
    mismatchCount: result.mismatchCount,
    ioErrorCount: result.ioErrorCount,
  });
}

function onSivyTestResult(result) {
  if (state.sivyTestActiveSeq !== null && result.seq !== state.sivyTestActiveSeq) {
    log(`已忽略过期的 Sivy 测试结果，序号=${result.seq}`);
    return;
  }

  if (result.type === SIVY_TEST.RESULT_SUMMARY) {
    const firmwarePassed = result.status === SIVY_TEST.PASS;
    const passed = firmwarePassed && !state.sivyTestReferenceOutOfSync;
    const status = state.sivyTestReferenceOutOfSync ? '固件参考值不一致' : sivyTestStatusName(result.status);
    const referenceNotice = state.sivyTestReferenceOutOfSync ? '；请升级为当前测试固件' : '';
    setSivyTestSummary(
      `${status}：匹配 ${result.matchCount} 项，不匹配 ${result.mismatchCount} 项，I2C 错误 ${result.ioErrorCount} 项${referenceNotice}`,
      passed ? 'pass' : 'fail',
    );
    state.sivyTestActiveSeq = null;
    log(`Sivy I2C 测试完成：${status}，匹配=${result.matchCount}，不匹配=${result.mismatchCount}，I2C 错误=${result.ioErrorCount}`);
    void readStatus().catch((error) => log(`Sivy 测试后刷新状态失败：${error.message}`));
    const completion = state.sivyTestCompletion;
    if (completion?.seq === result.seq) {
      clearTimeout(completion.timer);
      state.sivyTestCompletion = null;
      completion.resolve({
        status: result.status,
        firmwarePassed,
        referenceOutOfSync: state.sivyTestReferenceOutOfSync,
        matchCount: result.matchCount,
        mismatchCount: result.mismatchCount,
        ioErrorCount: result.ioErrorCount,
        totalCount: result.matchCount + result.mismatchCount + result.ioErrorCount,
        result,
      });
    }
    return;
  }

  if (result.type !== SIVY_TEST.RESULT_REGISTER && result.type !== SIVY_TEST.RESULT_INIT_WRITE) {
    log(`已忽略不支持的 Sivy 测试事件类型 ${hex(result.type, 2)}`);
    return;
  }

  appendSivyTestResult(result);
}

function packSivyTestCmd(seq, opcode) {
  const buffer = new ArrayBuffer(2);
  const view = new DataView(buffer);
  view.setUint8(0, seq);
  view.setUint8(1, opcode);
  return buffer;
}

async function startSivyTest(opcode) {
  if (state.sivyTestActiveSeq !== null) {
    throw new Error('Sivy I2C 测试正在执行');
  }

  const seq = state.sivyTestSeq++ & 0xff;
  clearSivyTestResults();
  state.sivyTestActiveSeq = seq;
  setSivyTestSummary('固件正在执行测试并回传结果…', 'running');
  let resolveCompletion;
  let rejectCompletion;
  const completion = new Promise((resolve, reject) => {
    resolveCompletion = resolve;
    rejectCompletion = reject;
  });
  const timer = setTimeout(() => {
    if (state.sivyTestCompletion?.seq !== seq) return;
    state.sivyTestCompletion = null;
    state.sivyTestActiveSeq = null;
    setSivyTestSummary('等待 Sivy 测试汇总超时，请检查设备状态后重试。', 'fail');
    rejectCompletion(new Error('等待 Sivy I2C 测试汇总超时'));
  }, AUTOMATION_SIVY_TIMEOUT_MS);
  state.sivyTestCompletion = {
    seq,
    resolve: resolveCompletion,
    reject: rejectCompletion,
    timer,
  };

  try {
    await state.chars.sivyTestCtrl.writeValueWithResponse(packSivyTestCmd(seq, opcode));
  } catch (error) {
    clearTimeout(timer);
    state.sivyTestCompletion = null;
    state.sivyTestActiveSeq = null;
    setSivyTestSummary(`启动失败：${error.message}`, 'fail');
    throw error;
  }

  log(`Sivy I2C 测试已开始：序号=${seq}，操作码=${hex(opcode, 2)}`);
  return completion;
}

async function runSivySnapshot() {
  return startSivyTest(SIVY_TEST.SNAPSHOT);
}

async function runSivySelectedInitWrite() {
  if (!$('sivyTestInitConfirm').checked) {
    throw new Error('请先确认允许写入 PW_CTRL（CPW_CTRL）[0x38] = 0x36DB');
  }
  return startSivyTest(SIVY_TEST.SELECTED_INIT_WRITE);
}

function exportSivyTestCsv() {
  if (state.sivyTestRows.length === 0) {
    log('Sivy I2C 测试 CSV 未导出：没有结果行');
    return;
  }

  const columns = [
    ['time', '时间'],
    ['index', '序号'],
    ['name', '名称'],
    ['reg', '寄存器'],
    ['expected', '期望值'],
    ['firmwareExpected', '固件期望值'],
    ['actual', '实际值'],
    ['status', '状态'],
    ['matchCount', '匹配数'],
    ['mismatchCount', '不匹配数'],
    ['ioErrorCount', 'I2C 错误数'],
  ];
  const escape = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`;
  const csv = [
    columns.map(([, label]) => label).join(','),
    ...state.sivyTestRows.map((row) => columns.map(([key]) => escape(row[key])).join(',')),
  ].join('\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  link.href = url;
  link.download = `sivy_i2c_test_${stamp}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  log(`Sivy I2C 测试 CSV 已导出：${state.sivyTestRows.length} 行`);
}

function packRegReqPacket(req, seq) {
  const buffer = new ArrayBuffer(10);
  const view = new DataView(buffer);
  view.setUint8(0, seq);
  view.setUint8(1, req.op & 0xff);
  view.setUint8(2, req.target & 0xff);
  view.setUint8(3, req.width & 0xff);
  view.setUint16(4, req.addr & 0xffff, true);
  view.setUint16(6, req.value & 0xffff, true);
  view.setUint16(8, req.mask & 0xffff, true);
  return buffer;
}

function packRegReq(op) {
  return {
    target: parseNumber($('regTarget').value) & 0xff,
    op,
    width: parseNumber($('regWidth').value) & 0xff,
    addr: parseNumber($('regAddr').value) & 0xffff,
    value: parseNumber($('regValue').value) & 0xffff,
    mask: parseNumber($('regMask').value) & 0xffff,
  };
}

async function sendRegReq(req, timeoutMs = 3000) {
  const seq = state.regSeq++ & 0xff;
  const buffer = packRegReqPacket(req, seq);
  const response = new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      state.pendingReg.delete(seq);
      reject(new Error('等待 REG_RSP 响应超时'));
    }, timeoutMs);
    state.pendingReg.set(seq, { resolve, reject, timer });
  });

  try {
    await state.chars.regReq.writeValueWithResponse(buffer);
  } catch (error) {
    const pending = state.pendingReg.get(seq);
    if (pending) {
      clearTimeout(pending.timer);
      state.pendingReg.delete(seq);
    }
    throw error;
  }
  return response;
}

async function regCommand(op) {
  const request = packRegReq(op);
  if (request.target === 1 && request.addr === CHANNEL_REGISTERS[1][0].addr
      && op !== REG.READ && (state.scope.captureBusy || state.scope.thresholdBusy)) {
    throw new Error('正在保存数据或修改 CH1 阈值，请稍后再写入 CH1_CTRL。');
  }
  const rsp = await sendRegReq(request);
  if (rsp.status !== REG.OK) {
    throw new Error(`寄存器操作失败：${regStatusName(rsp.status)}`);
  }
  await readStatus();
  return rsp;
}

function channelLabel(channel) {
  if (!Number.isInteger(channel) || channel < 0 || channel >= CHANNEL_COUNT) {
    throw new Error(`通道编号必须是 0 到 ${CHANNEL_COUNT - 1} 的整数`);
  }
  return `CH${channel}`;
}

function channelElementId(channel, suffix) {
  channelLabel(channel);
  return `ch${channel}${suffix}`;
}

function channelConfigNumber(channel, suffix, maximum) {
  const id = channelElementId(channel, suffix);
  const text = String($(id).value ?? '').trim();
  const value = Number(text);
  if (!text || !Number.isInteger(value) || value < 0 || value > maximum) {
    throw new Error(`${id} 必须是 0 到 ${maximum} 的整数`);
  }
  return value;
}

function channelVthCodeFromMillivolts(channel) {
  const id = channelElementId(channel, 'VthMv');
  const text = String($(id).value ?? '').trim();
  const millivolts = Number(text);
  const { minimumMillivolts, maximumMillivolts, stepMillivolts } = CHANNEL_VTH;
  if (!text
      || !Number.isInteger(millivolts)
      || millivolts < minimumMillivolts
      || millivolts > maximumMillivolts
      || millivolts % stepMillivolts !== 0) {
    throw new Error(`${id} 必须是 ${minimumMillivolts} 到 ${maximumMillivolts} mV 之间、步进 ${stepMillivolts} mV 的整数`);
  }
  return millivolts / stepMillivolts;
}

function channelVthMillivoltsFromCode(code) {
  return code * CHANNEL_VTH.stepMillivolts;
}

function syncChipThresholdControls() {
  const busy = state.scope.thresholdBusy || state.scope.captureBusy || state.scope.settingsBusy || state.scope.analogBusy || state.autoTest.running || state.instrumentsOffBusy;
  const connected = Boolean(state.server?.connected && state.chars.regReq);
  for (const button of $('scopeChipThreshold').querySelectorAll('button')) button.disabled = busy || !connected;
  $('ch1VthMv').disabled = busy || !connected;
  $('ch1ReadBtn').disabled = busy || !connected;
  $('ch1WriteBtn').disabled = busy || !connected;
  $('scopeChipThreshold').setAttribute('aria-busy', String(state.scope.thresholdBusy));
}

function setChipThresholdStatus(zh, en, level = 'idle') {
  const node = $('scopeChipThresholdStatus');
  node.textContent = scopeSettingsText(zh, en);
  node.className = `scope-settings-status ${level}`;
}

async function readChipChannelThresholdCode(chipChannel = 1) {
  if (!Number.isInteger(chipChannel) || chipChannel < 0 || chipChannel >= CHANNEL_COUNT) throw new Error('Invalid ASC chip channel');
  if (!state.server?.connected || !state.chars.regReq) {
    throw new Error(scopeSettingsText(`请先连接芯片BLE，才能回读CH${chipChannel}阈值。`, `Connect the chip over BLE before reading its CH${chipChannel} threshold.`));
  }
  const response = await sendRegReq({
    target: 1, op: REG.READ, width: 2, addr: CHANNEL_REGISTERS[chipChannel][0].addr, value: 0, mask: 0xffff,
  });
  if (response.status !== REG.OK || !Number.isInteger(response.value) || response.value < 0 || response.value > 0xffff) {
    throw new Error(scopeSettingsText(`芯片CH${chipChannel}_CTRL回读失败：`, `Chip CH${chipChannel}_CTRL read failed: `) + regStatusName(response.status));
  }
  const code = (response.value >> 8) & 0xff;
  const millivolts = channelVthMillivoltsFromCode(code);
  $(`ch${chipChannel}VthMv`).value = String(millivolts);
  renderChannelRegisterPlan(chipChannel);
  return code;
}

async function readChipCh1ThresholdCode() { return readChipChannelThresholdCode(1); }

async function readChipCh1Threshold() {
  return channelVthMillivoltsFromCode(await readChipCh1ThresholdCode());
}

async function writeChipChannelThresholdCode(code, chipChannel = 1) {
  if (!Number.isInteger(chipChannel) || chipChannel < 0 || chipChannel >= CHANNEL_COUNT) throw new Error('Invalid ASC chip channel');
  if (!Number.isInteger(code) || code < 0 || code > 0xff) {
    throw new Error(scopeSettingsText(`CH${chipChannel}阈值原始码必须是0–255的整数。`, `CH${chipChannel} threshold code must be an integer from 0 to 255.`));
  }
  // Only update the selected channel VTH[15:8]; preserve enable and PGA bits.
  const response = await sendRegReq({
    target: 1, op: REG.UPDATE_BITS, width: 2, addr: CHANNEL_REGISTERS[chipChannel][0].addr,
    value: code << 8, mask: 0xff00,
  });
  if (response.status !== REG.OK) {
    throw new Error(scopeSettingsText(`CH${chipChannel}阈值写入失败：`, `CH${chipChannel} threshold write failed: `) + regStatusName(response.status));
  }
  const actual = await readChipChannelThresholdCode(chipChannel);
  if (actual !== code) {
    throw new Error(scopeSettingsText(`写入后回读阈值码 ${hex(actual, 2)}，与目标 ${hex(code, 2)} 不符。`,
      `Read back threshold code ${hex(actual, 2)}, expected ${hex(code, 2)}.`));
  }
  return actual;
}

async function writeChipCh1ThresholdCode(code) { return writeChipChannelThresholdCode(code, 1); }

async function writeChipCh1Threshold(millivolts) {
  const code = millivolts / CHANNEL_VTH.stepMillivolts;
  if (!Number.isInteger(code) || code < 1 || code > 0xff) {
    throw new Error(scopeSettingsText('CH1 阈值必须是 8–2040 mV，且为 8 mV 的整数档。', 'CH1 threshold must be 8–2040 mV in 8 mV steps.'));
  }
  return channelVthMillivoltsFromCode(await writeChipCh1ThresholdCode(code));
}

async function operateChipCh1Threshold(action) {
  if (state.scope.thresholdBusy || state.scope.captureBusy || state.scope.settingsBusy || state.autoTest.running || state.instrumentsOffBusy) return;
  try {
    // Capture the manually entered value before the fresh readback updates the input.
    const requested = action === 'apply' ? channelVthMillivoltsFromCode(channelVthCodeFromMillivolts(1)) : null;
    state.scope.thresholdBusy = true;
    syncScopeSettingsControls();
    syncAutomationControls();
    syncInstrumentsOffControls();
    setChipThresholdStatus('正在读取芯片 CH1 阈值…', 'Reading chip CH1 threshold…', 'running');
    await maybePowerOnForChannel(1);
    const current = await readChipCh1Threshold();
    if (action === 'read') {
      if (current === 0) {
        setChipThresholdStatus('CH1 阈值原始码为 0x00；新版零码的硬件行为待确认，请设置 8–2040 mV 后测试。',
          'CH1 raw threshold code is 0x00; revised zero-code hardware behavior is unconfirmed. Set 8–2040 mV before testing.', 'warn');
        return;
      }
      setChipThresholdStatus(`芯片 CH1 实际阈值：${current} mV。`, `Actual chip CH1 threshold: ${current} mV.`, 'pass');
      return;
    }
    const target = action === 'next' ? current + CHANNEL_VTH.stepMillivolts : requested;
    if (target > CHANNEL_VTH.maximumMillivolts) {
      throw new Error(scopeSettingsText('当前已是 2040 mV，不能再增加 8 mV。', 'Already at 2040 mV; cannot increase by 8 mV.'));
    }
    setChipThresholdStatus(`正在写入 ${target} mV 并回读…`, `Writing and verifying ${target} mV…`, 'running');
    const actual = await writeChipCh1Threshold(target);
    setChipThresholdStatus(`CH1 阈值已从 ${current} mV 改为 ${actual} mV，回读一致。`,
      `CH1 threshold changed from ${current} mV to ${actual} mV; readback matches.`, 'pass');
  } catch (error) {
    const caution = action === 'read' ? '' : ' 如已发出写入指令，请先读取当前阈值确认，避免重复递增。';
    setChipThresholdStatus(`CH1 阈值操作失败：${error.message}${caution}`,
      `CH1 threshold operation failed: ${error.message}${action === 'read' ? '' : ' If a write was sent, read the current threshold before retrying.'}`, 'fail');
    log(scopeSettingsText(`CH1 阈值操作失败：${error.message}`, `CH1 threshold operation failed: ${error.message}`));
  } finally {
    state.scope.thresholdBusy = false;
    syncScopeSettingsControls();
    syncAutomationControls();
    syncInstrumentsOffControls();
  }
}

function initializeChipThresholdControls() {
  $('scopeChipThresholdField').appendChild($('ch1VthMv').closest('label'));
  $('scopeChipThresholdReadBtn').addEventListener('click', () => { void operateChipCh1Threshold('read'); });
  $('scopeChipThresholdApplyBtn').addEventListener('click', () => { void operateChipCh1Threshold('apply'); });
  $('scopeChipThresholdNextBtn').addEventListener('click', () => { void operateChipCh1Threshold('next'); });
}

function getChannelRegisterPlan(channel) {
  const registers = CHANNEL_REGISTERS[channel];
  const channelEnabled = $(channelElementId(channel, 'Enable')).checked ? 1 : 0;
  const pgaGain = channelConfigNumber(channel, 'PgaGain', 15);
  const thresholdMillivolts = channelConfigNumber(channel, 'VthMv', CHANNEL_VTH.maximumMillivolts);
  const threshold = channelVthCodeFromMillivolts(channel);
  const featureSelect = channelConfigNumber(channel, 'FeatSel', 1);
  const averageTriggerEnabled = $(channelElementId(channel, 'AvgTriggerEnable')).checked ? 1 : 0;
  const averageTriggerEdge = channelConfigNumber(channel, 'AvgTriggerEdge', 2);
  const workWindow = channelConfigNumber(channel, 'WorkWindow', 0x0fff);
  const waitWindow = channelConfigNumber(channel, 'WaitWindow', 0x0fff);

  return [
    {
      ...registers[0],
      value: channelEnabled | (pgaGain << 2) | (threshold << 8),
      detail: `CH_EN=${channelEnabled}, PGA_GAIN=${hex(pgaGain, 1)}, VTH=${thresholdMillivolts} mV (${hex(threshold, 2)})`,
    },
    {
      ...registers[1],
      value: featureSelect | (averageTriggerEnabled << 1) | (averageTriggerEdge << 2),
      detail: `FEAT_SEL=${featureSelect}, AVG_TRG_EN=${averageTriggerEnabled}, AVG_TRG_HA=${averageTriggerEdge}`,
    },
    { ...registers[2], value: workWindow, detail: `WORK_WINDOW=${workWindow}` },
    { ...registers[3], value: waitWindow, detail: `WAIT_WINDOW=${waitWindow}` },
  ];
}

function setChannelSummary(channel, text, level = 'idle') {
  const summary = $(channelElementId(channel, 'Summary'));
  summary.textContent = text;
  summary.classList.remove('pass', 'fail', 'running', 'idle');
  summary.classList.add(level);
}

function renderChannelRegisterPlan(channel) {
  const tbody = $(channelElementId(channel, 'PreviewRows'));
  const warning = $(channelElementId(channel, 'DecodeWarning'));
  tbody.textContent = '';
  warning.textContent = '';

  try {
    for (const entry of getChannelRegisterPlan(channel)) {
      const row = document.createElement('tr');
      const cells = [entry.name, hex(entry.addr, 2), hex(entry.mask, 4), hex(entry.value, 4), entry.detail];
      for (const value of cells) {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.appendChild(cell);
      }
      tbody.appendChild(row);
    }
  } catch (error) {
    warning.textContent = `寄存器计算失败：${error.message}`;
  }
}

function clearChannelResults(channel) {
  state.channelRows[channel] = [];
  $(channelElementId(channel, 'ResultRows')).textContent = '';
  setChannelSummary(channel, '调整控件后会实时显示计算寄存器值；写入前需要勾选确认。');
}

function appendChannelResult(channel, row) {
  const tbody = $(channelElementId(channel, 'ResultRows'));
  const tr = document.createElement('tr');
  const cells = [row.step, row.name, row.addr, row.mask, row.expected, row.actual, row.status, row.note];

  for (const value of cells) {
    const cell = document.createElement('td');
    cell.textContent = value;
    tr.appendChild(cell);
  }
  tr.children[6].className = row.pass ? 'pass' : 'fail';
  tbody.appendChild(tr);
  state.channelRows[channel].push({ time: new Date().toISOString(), ...row });
}

async function maybePowerOnForChannel(channel) {
  if ($(channelElementId(channel, 'PowerOn')).checked) {
    await ctrl(CTRL.POWER_ON);
  }
}

function applyChannelReadback(channel, readbacks) {
  const registers = CHANNEL_REGISTERS[channel];
  const ctrlValue = readbacks.get(registers[0].addr);
  const featureValue = readbacks.get(registers[1].addr);
  const workWindow = readbacks.get(registers[2].addr);
  const waitWindow = readbacks.get(registers[3].addr);
  const triggerEdge = (featureValue >> 2) & 0x03;

  $(channelElementId(channel, 'Enable')).checked = (ctrlValue & 0x0001) !== 0;
  $(channelElementId(channel, 'PgaGain')).value = String((ctrlValue >> 2) & 0x0f);
  $(channelElementId(channel, 'VthMv')).value = String(channelVthMillivoltsFromCode((ctrlValue >> 8) & 0xff));
  $(channelElementId(channel, 'FeatSel')).value = String(featureValue & 0x01);
  $(channelElementId(channel, 'AvgTriggerEnable')).checked = (featureValue & 0x02) !== 0;
  $(channelElementId(channel, 'WorkWindow')).value = String(workWindow & 0x0fff);
  $(channelElementId(channel, 'WaitWindow')).value = String(waitWindow & 0x0fff);
  $(channelElementId(channel, 'AvgTriggerEdge')).value = triggerEdge <= 2 ? String(triggerEdge) : '0';

  renderChannelRegisterPlan(channel);
  if (triggerEdge > 2) {
    $(channelElementId(channel, 'DecodeWarning')).textContent = `${channelLabel(channel)}_FEAT[3:2] 读回保留值 0b11；控件保留为上升沿，写入前请确认芯片状态。`;
  }
}

async function readChannelRegisters(channel, { clear = true, expectedPlan = null, skipPowerOn = false } = {}) {
  const label = channelLabel(channel);
  const registers = CHANNEL_REGISTERS[channel];
  if (clear) clearChannelResults(channel);
  if (!skipPowerOn) await maybePowerOnForChannel(channel);

  setChannelSummary(channel, `正在读取 ${label} 寄存器并反解位域…`, 'running');
  const expectedByAddress = new Map((expectedPlan || []).map((entry) => [entry.addr, entry]));
  const readbacks = new Map();
  let ioErrors = 0;
  let mismatches = 0;

  for (const entry of registers) {
    const response = await sendRegReq({
      target: 1,
      op: REG.READ,
      width: 2,
      addr: entry.addr,
      value: 0,
      mask: 0xffff,
    });
    const expected = expectedByAddress.get(entry.addr);

    if (response.status !== REG.OK) {
      ioErrors += 1;
      appendChannelResult(channel, {
        step: '读取', name: entry.name, addr: hex(entry.addr, 2), mask: hex(entry.mask, 4),
        expected: expected ? hex(expected.value, 4) : '--', actual: '--', status: regStatusName(response.status),
        note: 'REG_REQ 读取失败', pass: false,
      });
      continue;
    }

    readbacks.set(entry.addr, response.value);
    const matches = !expected || ((response.value & entry.mask) === (expected.value & entry.mask));
    if (!matches) mismatches += 1;
    appendChannelResult(channel, {
      step: '读取', name: entry.name, addr: hex(entry.addr, 2), mask: hex(entry.mask, 4),
      expected: expected ? hex(expected.value, 4) : '--', actual: hex(response.value, 4),
      status: matches ? '通过' : '位域不匹配',
      note: expected ? (matches ? '可写位与计算值一致' : '保留位未参与比较') : '已读取并等待反解',
      pass: matches,
    });
  }

  if (readbacks.size === registers.length) applyChannelReadback(channel, readbacks);

  if (ioErrors > 0) {
    setChannelSummary(channel, `读取完成：${ioErrors} 个 I2C/REG 错误。`, 'fail');
  } else if (mismatches > 0) {
    setChannelSummary(channel, `读取完成：${mismatches} 个寄存器的可写位与计算值不匹配。`, 'fail');
  } else if (expectedPlan) {
    setChannelSummary(channel, `写入后的四个 ${label} 寄存器均已回读校验通过。`, 'pass');
  } else {
    setChannelSummary(channel, `已读取四个 ${label} 寄存器，并已反解到配置控件。`, 'pass');
  }
  return { readbacks, ioErrors, mismatches };
}

async function writeChannelRegisters(channel) {
  if (channel === 1 && (state.scope.captureBusy || state.scope.thresholdBusy)) {
    throw new Error('正在保存数据或修改 CH1 阈值，请稍后再写入 CH1。');
  }
  if (channel !== 1) return writeChannelRegistersCore(channel);
  state.scope.thresholdBusy = true;
  syncScopeSettingsControls();
  syncAutomationControls();
  syncInstrumentsOffControls();
  try {
    return await writeChannelRegistersCore(channel);
  } finally {
    state.scope.thresholdBusy = false;
    syncScopeSettingsControls();
    syncAutomationControls();
    syncInstrumentsOffControls();
  }
}

async function writeChannelRegistersCore(channel) {
  const label = channelLabel(channel);
  if (!$(channelElementId(channel, 'WriteConfirm')).checked) {
    throw new Error(`请先确认允许写入 ${label} 的可写位`);
  }

  const plan = getChannelRegisterPlan(channel);
  clearChannelResults(channel);
  await maybePowerOnForChannel(channel);
  setChannelSummary(channel, `正在按位域掩码写入 ${label} 寄存器…`, 'running');

  for (const entry of plan) {
    const response = await sendRegReq({
      target: 1,
      op: REG.UPDATE_BITS,
      width: 2,
      addr: entry.addr,
      value: entry.value,
      mask: entry.mask,
    });
    const accepted = response.status === REG.OK;
    appendChannelResult(channel, {
      step: '掩码写入', name: entry.name, addr: hex(entry.addr, 2), mask: hex(entry.mask, 4),
      expected: hex(entry.value, 4), actual: accepted ? hex(response.value, 4) : '--',
      status: accepted ? '已接受' : regStatusName(response.status),
      note: accepted ? entry.detail : 'REG_REQ 更新失败', pass: accepted,
    });
    if (!accepted) {
      setChannelSummary(channel, `${entry.name} 写入失败，未继续后续寄存器。`, 'fail');
      return {
        submitted: false,
        ioErrors: 1,
        mismatches: 0,
        failedRegister: entry.name,
        status: response.status,
      };
    }
  }

  const readback = await readChannelRegisters(channel, { clear: false, expectedPlan: plan, skipPowerOn: true });
  return { submitted: true, ...readback };
}

function exportChannelResults(channel) {
  const label = channelLabel(channel);
  const rows = state.channelRows[channel];
  if (rows.length === 0) {
    log(`${label} CSV 未导出：没有读写结果`);
    return;
  }
  const columns = [
    ['time', '时间'], ['step', '步骤'], ['name', '寄存器'], ['addr', '地址'],
    ['mask', '掩码'], ['expected', '期望值'], ['actual', '实际值'], ['status', '结果'], ['note', '说明'],
  ];
  const escape = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`;
  const csv = [
    columns.map(([, columnLabel]) => columnLabel).join(','),
    ...rows.map((row) => columns.map(([key]) => escape(row[key])).join(',')),
  ].join('\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `sivy_ch${channel}_register_${new Date().toISOString().replace(/[:.]/g, '-')}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  log(`${label} 读写 CSV 已导出：${rows.length} 行`);
}

function frequencyConfigNumber(id, maximum) {
  const text = String($(id).value ?? '').trim();
  const value = Number(text);
  if (!text || !Number.isInteger(value) || value < 0 || value > maximum) {
    throw new Error(`${id} 必须是 0 到 ${maximum} 的整数`);
  }
  return value;
}

function getFrequencyRegisterPlan() {
  const clockSelect = frequencyConfigNumber('frequencyClockSelect', 1);
  const mainSource = frequencyConfigNumber('frequencyMainSource', 1);
  const mcDivider = frequencyConfigNumber('frequencyMcDivider', 0xfe);
  const pulseWidthCode = frequencyConfigNumber('frequencyPulseWidth', 7);
  const bandwidth = frequencyConfigNumber('frequencyBandwidth', 3);
  const sampleSwitch = frequencyConfigNumber('frequencySampleSwitch', 1);
  const pllSource = frequencyConfigNumber('frequencyPllSource', 1);
  const pllEnabled = $('frequencyPllEnable').checked ? 1 : 0;
  const pllDicp = frequencyConfigNumber('frequencyPllDicp', 1);
  const pllKvco = frequencyConfigNumber('frequencyPllKvco', 15);
  const pllDm = frequencyConfigNumber('frequencyPllDm', 3);
  const pllDn = frequencyConfigNumber('frequencyPllDn', 7);
  const pllDp = frequencyConfigNumber('frequencyPllDp', 3);
  const pllBypass = $('frequencyPllBypass').checked ? 1 : 0;
  const pllPower = frequencyConfigNumber('frequencyPllPower', 3);
  const hsiEnabled = $('frequencyHsiEnable').checked ? 1 : 0;
  const hsiSelect = frequencyConfigNumber('frequencyHsiSelect', 1);
  const hsiCoarse = frequencyConfigNumber('frequencyHsiCoarse', 31);
  const hsiFine = frequencyConfigNumber('frequencyHsiFine', 63);
  const qspiDivider = frequencyConfigNumber('frequencyQspiDivider', 3);
  const clockOutput = frequencyConfigNumber('frequencyClockOutput', 7);

  if (mcDivider !== 0 && mcDivider % 2 !== 0) {
    throw new Error('MC_SEL 只能为 0 或 2 至 254 的偶数');
  }
  if (clockOutput > 4) {
    throw new Error(`COSEL=${clockOutput} 是保留值，请选择 0 至 4`);
  }

  const hsiTrim = (hsiCoarse << 6) | hsiFine;
  const inputDivider = PLL_INPUT_DIVISORS[pllDm];
  const vcoMultiplier = PLL_VCO_MULTIPLIERS[pllDn];
  const outputDivider = PLL_OUTPUT_DIVISORS[pllDp];
  const pulseWidth = PULSE_WIDTH_CYCLES[pulseWidthCode];
  const bandwidthLabels = ['>2 MHz', '1 MHz~2 MHz', '800 kHz~1 MHz', '<800 kHz'];
  const qspiDivisors = [1, 2, 4, 8];
  const clockOutputLabels = ['关闭', 'ECLK', 'HSI', 'PLL', '系统时钟'];

  return [
    {
      ...FREQUENCY_REGISTERS[0],
      value: clockSelect | (pulseWidthCode << 2) | (bandwidth << 9),
      detail: `CLK_SEL=${clockSelect ? '50 MHz' : '5 MHz'}, SAMP_CTRL=${pulseWidth} MC, CC_SEL=${bandwidthLabels[bandwidth]}`,
    },
    {
      ...FREQUENCY_REGISTERS[1],
      value: mainSource | (mcDivider << 1) | (sampleSwitch << 10) | (pllSource << 14),
      detail: `CLK_IN_SEL=${mainSource ? 'PLL' : 'HSI'}, MC_SEL=${mcDivider || '不分频'}, SAMPSW_SEL=${sampleSwitch}, PLL_CLK_SEL=${pllSource ? 'ECLK/HSE' : 'HSI'}`,
    },
    {
      ...FREQUENCY_REGISTERS[2],
      value: pllEnabled | (pllDicp << 1) | (pllKvco << 2) | (pllDm << 6)
        | (pllDn << 8) | (pllDp << 11) | (pllBypass << 13) | (pllPower << 14),
      detail: `PLL_EN=${pllEnabled}, DICP=${pllDicp}, KVCO=${pllKvco}, M=÷${inputDivider}, N=×${vcoMultiplier}, P=÷${outputDivider}, BYPASS=${pllBypass}, PW=${[75, 100, 125, 150][pllPower]}%`,
    },
    {
      ...FREQUENCY_REGISTERS[3],
      value: hsiEnabled | (hsiSelect << 1) | (hsiTrim << 2),
      detail: `HSI_EN=${hsiEnabled}, HSI_SEL=${hsiSelect ? '72 MHz' : '48 MHz'}, HSI_TRIM=${hex(hsiTrim, 3)}（粗调=${hsiCoarse}, 细调=${hsiFine}）`,
    },
    {
      ...FREQUENCY_REGISTERS[4],
      value: qspiDivider << 5,
      detail: `SCLK_FRQ=÷${qspiDivisors[qspiDivider]}`,
    },
    {
      ...FREQUENCY_REGISTERS[5],
      value: clockOutput << 3,
      detail: `COSEL=${clockOutputLabels[clockOutput]}`,
    },
  ];
}

function setFrequencySummary(text, level = 'idle') {
  const summary = $('frequencySummary');
  summary.textContent = text;
  summary.classList.remove('pass', 'fail', 'running', 'idle');
  summary.classList.add(level);
}

function frequencyOptionalPositiveNumber(id) {
  const text = String($(id).value ?? '').trim();
  if (!text) return null;
  const value = Number(text);
  if (!Number.isFinite(value) || value <= 0) {
    throw new Error(`${id} 必须是大于 0 的有效频率`);
  }
  return value;
}

function formatFrequencyMHz(value) {
  return Number(value.toFixed(6)).toString();
}

function renderFrequencyControl() {
  const tbody = $('frequencyPreviewRows');
  const warning = $('frequencyDecodeWarning');
  tbody.textContent = '';
  warning.textContent = '';

  try {
    const plan = getFrequencyRegisterPlan();
    for (const entry of plan) {
      const row = document.createElement('tr');
      const cells = [entry.name, hex(entry.addr, 2), hex(entry.mask, 4), hex(entry.value, 4), entry.detail];
      for (const value of cells) {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.appendChild(cell);
      }
      tbody.appendChild(row);
    }

    const pllSource = frequencyConfigNumber('frequencyPllSource', 1);
    const hsiSelect = frequencyConfigNumber('frequencyHsiSelect', 1);
    const pllDm = frequencyConfigNumber('frequencyPllDm', 3);
    const pllDn = frequencyConfigNumber('frequencyPllDn', 7);
    const pllDp = frequencyConfigNumber('frequencyPllDp', 3);
    const pllBypass = $('frequencyPllBypass').checked;
    const ratio = PLL_VCO_MULTIPLIERS[pllDn] / (PLL_INPUT_DIVISORS[pllDm] * PLL_OUTPUT_DIVISORS[pllDp]);
    const hsiInputMHz = hsiSelect ? 72 : 48;
    const externalInputMHz = frequencyOptionalPositiveNumber('frequencyExternalClockMHz');
    const inputMHz = pllSource ? externalInputMHz : hsiInputMHz;
    const sourceText = pllSource
      ? (externalInputMHz === null ? 'ECLK/HSE（请输入输入频率）' : `ECLK/HSE ${formatFrequencyMHz(externalInputMHz)} MHz`)
      : `${hsiInputMHz} MHz HSI（未计 HSI_TRIM 偏移）`;
    $('frequencyPllPreview').textContent = pllBypass
      ? `PLL_BYPASS=1：PLL 输出跟随 ${sourceText}，M/N/P 不参与输出频率。`
      : `按寄存器分频定义：PLL 输出 = ${sourceText} × ${PLL_VCO_MULTIPLIERS[pllDn]} ÷ ${PLL_INPUT_DIVISORS[pllDm]} ÷ ${PLL_OUTPUT_DIVISORS[pllDp]}（倍率 ${ratio}）。`;
    $('frequencyPllOutput').textContent = inputMHz === null
      ? 'PLL 预计输出频率：请输入 ECLK/HSE 输入频率。'
      : `PLL 预计输出频率：${formatFrequencyMHz(pllBypass ? inputMHz : inputMHz * ratio)} MHz${pllBypass ? '（旁路）' : ''}`;

    const coarse = frequencyConfigNumber('frequencyHsiCoarse', 31);
    const fine = frequencyConfigNumber('frequencyHsiFine', 63);
    const trim = (coarse << 6) | fine;
    $('frequencyHsiPreview').textContent = `HSI_TRIM = ${hex(trim, 3)}；粗调码 ${coarse}，细调码 ${fine}。切换或调节频率后芯片至少需要 1 µs 稳定时间。`;

    const mainSource = frequencyConfigNumber('frequencyMainSource', 1);
    const pllEnabled = $('frequencyPllEnable').checked;
    const hsiEnabled = $('frequencyHsiEnable').checked;
    const warnings = [];
    if (!hsiEnabled && (mainSource === 0 || (mainSource === 1 && pllSource === 0))) {
      warnings.push('当前时钟链路依赖 HSI，但 HSI_EN 已关闭');
    }
    if (mainSource === 1 && !pllEnabled && !pllBypass) {
      warnings.push('主时钟已选择 PLL，但 PLL_EN 已关闭且未旁路');
    }
    warning.textContent = warnings.join('；');
  } catch (error) {
    warning.textContent = `频率寄存器计算失败：${error.message}`;
    $('frequencyPllPreview').textContent = '';
    $('frequencyPllOutput').textContent = '';
    $('frequencyHsiPreview').textContent = '';
  }
}

function clearFrequencyResults() {
  state.frequencyRows = [];
  $('frequencyResultRows').textContent = '';
  setFrequencySummary('调整控件后会实时显示频率相关寄存器值；写入前需要勾选确认。');
}

function appendFrequencyResult(row) {
  const tbody = $('frequencyResultRows');
  const tr = document.createElement('tr');
  const cells = [row.step, row.name, row.addr, row.mask, row.expected, row.actual, row.status, row.note];
  for (const value of cells) {
    const cell = document.createElement('td');
    cell.textContent = value;
    tr.appendChild(cell);
  }
  tr.children[6].className = row.pass ? 'pass' : 'fail';
  tbody.appendChild(tr);
  state.frequencyRows.push({ time: new Date().toISOString(), ...row });
}

async function maybePowerOnForFrequencyControl() {
  if ($('frequencyPowerOn').checked) {
    await ctrl(CTRL.POWER_ON);
  }
}

function applyFrequencyReadback(readbacks) {
  const glbCtrl0 = readbacks.get(0x00);
  const glbCtrl1 = readbacks.get(0x02);
  const pllCtrl = readbacks.get(0x04);
  const hsiCtrl = readbacks.get(0x06);
  const qspiCtrl = readbacks.get(0x0a);
  const coCtrl = readbacks.get(0x3a);
  const hsiTrim = (hsiCtrl >> 2) & 0x07ff;

  $('frequencyClockSelect').value = String(glbCtrl0 & 0x01);
  $('frequencyPulseWidth').value = String((glbCtrl0 >> 2) & 0x07);
  $('frequencyBandwidth').value = String((glbCtrl0 >> 9) & 0x03);
  $('frequencyMainSource').value = String(glbCtrl1 & 0x01);
  $('frequencyMcDivider').value = String((glbCtrl1 >> 1) & 0xff);
  $('frequencySampleSwitch').value = String((glbCtrl1 >> 10) & 0x01);
  $('frequencyPllSource').value = String((glbCtrl1 >> 14) & 0x01);
  $('frequencyPllEnable').checked = (pllCtrl & 0x0001) !== 0;
  $('frequencyPllDicp').value = String((pllCtrl >> 1) & 0x01);
  $('frequencyPllKvco').value = String((pllCtrl >> 2) & 0x0f);
  $('frequencyPllDm').value = String((pllCtrl >> 6) & 0x03);
  $('frequencyPllDn').value = String((pllCtrl >> 8) & 0x07);
  $('frequencyPllDp').value = String((pllCtrl >> 11) & 0x03);
  $('frequencyPllBypass').checked = (pllCtrl & 0x2000) !== 0;
  $('frequencyPllPower').value = String((pllCtrl >> 14) & 0x03);
  $('frequencyHsiEnable').checked = (hsiCtrl & 0x0001) !== 0;
  $('frequencyHsiSelect').value = String((hsiCtrl >> 1) & 0x01);
  $('frequencyHsiCoarse').value = String((hsiTrim >> 6) & 0x1f);
  $('frequencyHsiFine').value = String(hsiTrim & 0x3f);
  $('frequencyQspiDivider').value = String((qspiCtrl >> 5) & 0x03);
  $('frequencyClockOutput').value = String((coCtrl >> 3) & 0x07);
  renderFrequencyControl();
}

async function readFrequencyControl({ clear = true, expectedPlan = null, skipPowerOn = false } = {}) {
  if (clear) clearFrequencyResults();
  if (!skipPowerOn) await maybePowerOnForFrequencyControl();

  setFrequencySummary('正在读取频率相关寄存器并反解位域…', 'running');
  const expectedByAddress = new Map((expectedPlan || []).map((entry) => [entry.addr, entry]));
  const readbacks = new Map();
  let ioErrors = 0;
  let mismatches = 0;

  for (const entry of FREQUENCY_REGISTERS) {
    const response = await sendRegReq({
      target: 1,
      op: REG.READ,
      width: 2,
      addr: entry.addr,
      value: 0,
      mask: 0xffff,
    });
    const expected = expectedByAddress.get(entry.addr);
    if (response.status !== REG.OK) {
      ioErrors += 1;
      appendFrequencyResult({
        step: '读取', name: entry.name, addr: hex(entry.addr, 2), mask: hex(entry.mask, 4),
        expected: expected ? hex(expected.value, 4) : '--', actual: '--', status: regStatusName(response.status),
        note: 'REG_REQ 读取失败', pass: false,
      });
      continue;
    }

    readbacks.set(entry.addr, response.value);
    const matches = !expected || ((response.value & entry.mask) === (expected.value & entry.mask));
    if (!matches) mismatches += 1;
    appendFrequencyResult({
      step: '读取', name: entry.name, addr: hex(entry.addr, 2), mask: hex(entry.mask, 4),
      expected: expected ? hex(expected.value, 4) : '--', actual: hex(response.value, 4),
      status: matches ? '通过' : '位域不匹配',
      note: expected ? (matches ? '频率位域与计算值一致' : '非目标位不参与比较') : '已读取并等待反解',
      pass: matches,
    });
  }

  if (readbacks.size === FREQUENCY_REGISTERS.length) applyFrequencyReadback(readbacks);

  if (ioErrors > 0) {
    setFrequencySummary(`读取完成：${ioErrors} 个 I2C/REG 错误。`, 'fail');
  } else if (mismatches > 0) {
    setFrequencySummary(`读取完成：${mismatches} 个寄存器的频率位域与计算值不匹配。`, 'fail');
  } else if (expectedPlan) {
    setFrequencySummary('全部频率相关寄存器均已写入并回读校验通过。', 'pass');
  } else {
    setFrequencySummary('已读取六个频率相关寄存器，并已反解到配置控件。', 'pass');
  }
  return { readbacks, ioErrors, mismatches };
}

async function writeFrequencyControl() {
  if (!$('frequencyWriteConfirm').checked) {
    throw new Error('请先确认允许写入时钟与频率位域');
  }

  const plan = getFrequencyRegisterPlan();
  const planByAddress = new Map(plan.map((entry) => [entry.addr, entry]));
  clearFrequencyResults();
  await maybePowerOnForFrequencyControl();
  setFrequencySummary('正在按安全顺序写入时钟与频率位域…', 'running');

  for (const addr of FREQUENCY_WRITE_ORDER) {
    const entry = planByAddress.get(addr);
    const response = await sendRegReq({
      target: 1,
      op: REG.UPDATE_BITS,
      width: 2,
      addr: entry.addr,
      value: entry.value,
      mask: entry.mask,
    });
    const accepted = response.status === REG.OK;
    appendFrequencyResult({
      step: '掩码写入', name: entry.name, addr: hex(entry.addr, 2), mask: hex(entry.mask, 4),
      expected: hex(entry.value, 4), actual: accepted ? hex(response.value, 4) : '--',
      status: accepted ? '已接受' : regStatusName(response.status),
      note: accepted ? entry.detail : 'REG_REQ 更新失败', pass: accepted,
    });
    if (!accepted) {
      setFrequencySummary(`${entry.name} 写入失败，未继续后续寄存器。`, 'fail');
      return;
    }
    if (entry.addr === 0x06) await delay(1);
  }

  await readFrequencyControl({ clear: false, expectedPlan: plan, skipPowerOn: true });
}

function exportFrequencyResults() {
  if (state.frequencyRows.length === 0) {
    log('频率控制 CSV 未导出：没有读写结果');
    return;
  }
  const columns = [
    ['time', '时间'], ['step', '步骤'], ['name', '寄存器'], ['addr', '地址'],
    ['mask', '掩码'], ['expected', '期望值'], ['actual', '实际值'], ['status', '结果'], ['note', '说明'],
  ];
  const escape = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`;
  const csv = [
    columns.map(([, label]) => label).join(','),
    ...state.frequencyRows.map((row) => columns.map(([key]) => escape(row[key])).join(',')),
  ].join('\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `sivy_frequency_control_${new Date().toISOString().replace(/[:.]/g, '-')}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  log(`频率控制 CSV 已导出：${state.frequencyRows.length} 行`);
}

function powerLevelCode(field) {
  const level = parseNumber($(`power${field.element}Level`).value);
  if (!Number.isInteger(level) || level < 0 || level >= POWER_LEVELS.length) {
    throw new Error(`${field.name} 功耗挡位必须是 0 到 7 的整数`);
  }
  return level;
}

function powerLevelText(level) {
  const detail = POWER_LEVELS[level];
  return `${detail.percent}%（档位 ${level}）`;
}

function getPowerControlPlan() {
  const fields = POWER_CONTROL_REGISTER.fields.map((field) => ({
    ...field,
    level: powerLevelCode(field),
  }));
  return {
    ...POWER_CONTROL_REGISTER,
    fields,
    value: fields.reduce((value, field) => value | (field.level << field.shift), 0),
    detail: `五路独立：${fields.map((field) => `${field.name}=${POWER_LEVELS[field.level].binary}（${POWER_LEVELS[field.level].percent}%）`).join('，')}`,
  };
}

function decodePowerControlValue(value) {
  return POWER_CONTROL_REGISTER.fields.map((field) => ({
    ...field,
    level: (value >> field.shift) & 0x07,
  }));
}

function setPowerSummary(text, level = 'idle') {
  const summary = $('powerSummary');
  summary.textContent = text;
  summary.classList.remove('pass', 'fail', 'running', 'idle');
  summary.classList.add(level);
}

function renderPowerControl() {
  $('powerDecodeWarning').textContent = '';
  try {
    const plan = getPowerControlPlan();
    $('powerRegisterPreview').textContent = `目标 PW_CTRL[0x38] = ${hex(plan.value, 4)}；UPDATE_BITS mask = ${hex(plan.mask, 4)}；bit 15 保留。`;

    for (const field of plan.fields) {
      const detail = POWER_LEVELS[field.level];
      $(`power${field.element}Value`).textContent = powerLevelText(field.level);
      $(`power${field.element}Code`).textContent = detail.binary;
      const stage = $(`powerStage${field.element}`);
      stage.style.setProperty('--power-level', `${((field.level + 1) / POWER_LEVELS.length) * 100}%`);
      stage.dataset.level = String(field.level);
    }
  } catch (error) {
    $('powerDecodeWarning').textContent = `功耗寄存器计算失败：${error.message}`;
  }
}

function applyPowerReadback(value) {
  const fields = decodePowerControlValue(value);
  for (const field of fields) {
    $(`power${field.element}Level`).value = String(field.level);
  }
  renderPowerControl();
}

function clearPowerResults() {
  state.powerRows = [];
  $('powerResultRows').textContent = '';
  setPowerSummary('五个滑块可独立调整；写入前需要勾选确认。');
}

function appendPowerResult(row) {
  const tbody = $('powerResultRows');
  const tr = document.createElement('tr');
  const cells = [row.step, row.name, row.addr, row.mask, row.expected, row.actual, row.status, row.note];

  for (const value of cells) {
    const cell = document.createElement('td');
    cell.textContent = value;
    tr.appendChild(cell);
  }
  tr.children[6].className = row.pass ? 'pass' : 'fail';
  tbody.appendChild(tr);
  state.powerRows.push({ time: new Date().toISOString(), ...row });
}

async function maybePowerOnForPowerControl() {
  if ($('powerControlPowerOn').checked) {
    await ctrl(CTRL.POWER_ON);
  }
}

async function readPowerControl({ clear = true, expectedPlan = null, skipPowerOn = false } = {}) {
  if (clear) clearPowerResults();
  if (!skipPowerOn) await maybePowerOnForPowerControl();

  setPowerSummary('正在读取 PW_CTRL 并反解五个功耗字段…', 'running');
  const response = await sendRegReq({
    target: 1,
    op: REG.READ,
    width: 2,
    addr: POWER_CONTROL_REGISTER.addr,
    value: 0,
    mask: 0xffff,
  });

  if (response.status !== REG.OK) {
    appendPowerResult({
      step: '读取',
      name: POWER_CONTROL_REGISTER.name,
      addr: hex(POWER_CONTROL_REGISTER.addr, 2),
      mask: hex(POWER_CONTROL_REGISTER.mask, 4),
      expected: expectedPlan ? hex(expectedPlan.value, 4) : '--',
      actual: '--',
      status: regStatusName(response.status),
      note: 'REG_REQ 读取失败',
      pass: false,
    });
    setPowerSummary('读取 PW_CTRL 失败，请检查 ASC 外部电源、I2C 和 BLE 连接。', 'fail');
    return { response, matched: false };
  }

  applyPowerReadback(response.value);
  const matched = !expectedPlan
    || ((response.value & POWER_CONTROL_REGISTER.mask) === (expectedPlan.value & POWER_CONTROL_REGISTER.mask));
  appendPowerResult({
    step: '读取',
    name: POWER_CONTROL_REGISTER.name,
    addr: hex(POWER_CONTROL_REGISTER.addr, 2),
    mask: hex(POWER_CONTROL_REGISTER.mask, 4),
    expected: expectedPlan ? hex(expectedPlan.value, 4) : '--',
    actual: hex(response.value, 4),
    status: matched ? '通过' : '功耗字段不匹配',
    note: expectedPlan ? (matched ? '五个独立功耗字段已回读校验' : 'bit 15 保留，未参与比较') : '已反解到五个独立滑块',
    pass: matched,
  });
  setPowerSummary(
    expectedPlan
      ? (matched ? 'PW_CTRL 的五个独立功耗字段已写入并回读校验通过。' : 'PW_CTRL 回读值与所选独立功耗挡位不一致。')
      : '已读取 PW_CTRL，并已反解到五个独立滑块。',
    matched ? 'pass' : 'fail',
  );
  return { response, matched };
}

async function writePowerControl() {
  if (!$('powerWriteConfirm').checked) {
    throw new Error('请先确认允许写入 PW_CTRL 的五个独立功耗字段');
  }

  const plan = getPowerControlPlan();
  clearPowerResults();
  await maybePowerOnForPowerControl();
  setPowerSummary('正在写入五个独立功耗字段…', 'running');
  const response = await sendRegReq({
    target: 1,
    op: REG.UPDATE_BITS,
    width: 2,
    addr: plan.addr,
    value: plan.value,
    mask: plan.mask,
  });

  const accepted = response.status === REG.OK;
  appendPowerResult({
    step: '掩码写入',
    name: plan.name,
    addr: hex(plan.addr, 2),
    mask: hex(plan.mask, 4),
    expected: hex(plan.value, 4),
    actual: accepted ? hex(response.value, 4) : '--',
    status: accepted ? '已接受' : regStatusName(response.status),
    note: accepted ? plan.detail : 'REG_REQ 更新失败',
    pass: accepted,
  });
  if (!accepted) {
    setPowerSummary('PW_CTRL 写入失败。', 'fail');
    return;
  }

  await readPowerControl({ clear: false, expectedPlan: plan, skipPowerOn: true });
}

function exportPowerResults() {
  if (state.powerRows.length === 0) {
    log('功耗控制 CSV 未导出：没有读写结果');
    return;
  }
  const columns = [
    ['time', '时间'], ['step', '步骤'], ['name', '寄存器'], ['addr', '地址'],
    ['mask', '掩码'], ['expected', '期望值'], ['actual', '实际值'], ['status', '结果'], ['note', '说明'],
  ];
  const escape = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`;
  const csv = [
    columns.map(([, label]) => label).join(','),
    ...state.powerRows.map((row) => columns.map(([key]) => escape(row[key])).join(',')),
  ].join('\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `sivy_power_control_${new Date().toISOString().replace(/[:.]/g, '-')}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  log(`功耗控制 CSV 已导出：${state.powerRows.length} 行`);
}

function setAscPreset(preset) {
  if (preset === 'basic') {
    $('ascTestReadList').value = ASC_REG_TEST_PRESETS.basic.map((reg) => hex(reg, 2)).join(', ');
    return;
  }

  if (preset === 'profile') {
    const config = configFromForm();
    const regs = config.profile.entries
      .filter((entry) => entry.enabled)
      .map((entry) => entry.reg);
    $('ascTestReadList').value = regs.length > 0
      ? regs.map((reg) => hex(reg, 2)).join(', ')
      : ASC_REG_TEST_PRESETS.basic.map((reg) => hex(reg, 2)).join(', ');
  }
}

function clearAscTestResults() {
  state.ascRegTestRows = [];
  $('ascTestRows').textContent = '';
}

function appendAscTestResult(row) {
  const tbody = $('ascTestRows');
  const tr = document.createElement('tr');
  const statusClass = row.pass ? 'pass' : (row.warn ? 'warn' : 'fail');
  const cells = [
    row.step,
    row.op,
    row.addr,
    row.expected,
    row.actual,
    row.status,
    row.note,
  ];

  for (const value of cells) {
    const td = document.createElement('td');
    td.textContent = value ?? '';
    tr.appendChild(td);
  }
  tr.children[5].className = statusClass;
  tbody.appendChild(tr);
  state.ascRegTestRows.push({
    time: new Date().toISOString(),
    ...row,
  });
}

function appendAscRspResult(step, op, addr, rsp, expected = '', note = '') {
  appendAscTestResult({
    step,
    op,
    addr: hex(addr, 2),
    expected,
    actual: rsp.status === REG.OK ? hex(rsp.value, 4) : '--',
    status: regStatusName(rsp.status),
    note,
    pass: rsp.status === REG.OK,
  });
}

async function maybePowerOnForAscTest() {
  if ($('ascTestPowerOn').checked) {
    await ctrl(CTRL.POWER_ON);
  }
}

async function runAscRegisterReadSuite({ clear = true } = {}) {
  if (clear) clearAscTestResults();
  await maybePowerOnForAscTest();

  const regs = parseRegisterList($('ascTestReadList').value);
  log(`ASC 寄存器读取测试：${regs.length} 个寄存器`);

  for (const addr of regs) {
    const rsp = await sendRegReq({
      target: 1,
      op: REG.READ,
      width: 2,
      addr,
      value: 0,
      mask: 0xffff,
    });
    appendAscRspResult('读取列表', '读取', addr, rsp);
  }

  await readStatus();
}

async function runAscRegisterWriteVerify({ clear = true } = {}) {
  if (clear) clearAscTestResults();
  if (!$('ascTestWriteEnable').checked) {
    appendAscTestResult({
      step: '写入校验',
      op: '跳过',
      addr: '--',
      expected: '--',
      actual: '--',
      status: '已跳过',
      note: '未启用写入校验',
      pass: false,
      warn: true,
    });
    return;
  }

  await maybePowerOnForAscTest();

  const addr = parseNumberStrict($('ascTestWriteAddr').value);
  const mask = parseNumberStrict($('ascTestWriteMask').value) & 0xffff;
  const testValue = parseNumberStrict($('ascTestWriteValue').value) & 0xffff;

  if (addr > 0x7f) throw new Error(`安全寄存器超出范围：${hex(addr, 2)}`);
  if (mask === 0) throw new Error('写入掩码不能为零');

  let original = 0;
  let originalKnown = false;
  let wrote = false;

  log(`ASC 寄存器写入校验：地址=${hex(addr, 2)} 掩码=${hex(mask, 4)} 数值=${hex(testValue, 4)}`);

  try {
    const readRsp = await sendRegReq({
      target: 1,
      op: REG.READ,
      width: 2,
      addr,
      value: 0,
      mask: 0xffff,
    });
    appendAscRspResult('写入校验', '读取原值', addr, readRsp);
    if (readRsp.status !== REG.OK) return;

    original = readRsp.value;
    originalKnown = true;

    const expected = (original & ~mask) | (testValue & mask);
    const writeRsp = await sendRegReq({
      target: 1,
      op: REG.UPDATE_BITS,
      width: 2,
      addr,
      value: testValue,
      mask,
    });
    wrote = writeRsp.status === REG.OK;
    appendAscRspResult('写入校验', '更新位', addr, writeRsp, hex(expected, 4));
    if (writeRsp.status !== REG.OK) return;

    const verifyRsp = await sendRegReq({
      target: 1,
      op: REG.READ,
      width: 2,
      addr,
      value: 0,
      mask: 0xffff,
    });
    const pass = verifyRsp.status === REG.OK && ((verifyRsp.value & mask) === (testValue & mask));
    appendAscTestResult({
      step: '写入校验',
      op: '校验',
      addr: hex(addr, 2),
      expected: hex(expected, 4),
      actual: verifyRsp.status === REG.OK ? hex(verifyRsp.value, 4) : '--',
      status: pass ? '正常' : regStatusName(verifyRsp.status),
      note: pass ? '掩码位匹配' : '掩码位不匹配',
      pass,
    });
  } finally {
    if (originalKnown && wrote) {
      const restoreRsp = await sendRegReq({
        target: 1,
        op: REG.UPDATE_BITS,
        width: 2,
        addr,
        value: original,
        mask,
      });
      appendAscRspResult('恢复', '恢复原值', addr, restoreRsp, hex(original, 4));

      const finalRsp = await sendRegReq({
        target: 1,
        op: REG.READ,
        width: 2,
        addr,
        value: 0,
        mask: 0xffff,
      });
      const restored = finalRsp.status === REG.OK && ((finalRsp.value & mask) === (original & mask));
      appendAscTestResult({
        step: '恢复',
        op: '回读',
        addr: hex(addr, 2),
        expected: hex(original, 4),
        actual: finalRsp.status === REG.OK ? hex(finalRsp.value, 4) : '--',
        status: restored ? '正常' : regStatusName(finalRsp.status),
        note: restored ? '掩码位已恢复' : '恢复值不匹配',
        pass: restored,
      });
    }
    await readStatus();
  }
}

async function runAscRegisterFullFlow() {
  clearAscTestResults();
  await runAscRegisterReadSuite({ clear: false });
  await runAscRegisterWriteVerify({ clear: false });
}

function exportAscRegisterCsv() {
  if (state.ascRegTestRows.length === 0) {
    log('ASC 寄存器 CSV 未导出：没有结果行');
    return;
  }

  const columns = [
    ['time', '时间'],
    ['step', '步骤'],
    ['op', '操作'],
    ['addr', '地址'],
    ['expected', '期望值'],
    ['actual', '实际值'],
    ['status', '状态'],
    ['note', '说明'],
  ];
  const escape = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`;
  const csv = [
    columns.map(([, label]) => label).join(','),
    ...state.ascRegTestRows.map((row) => columns.map(([key]) => escape(row[key])).join(',')),
  ].join('\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  link.href = url;
  link.download = `asc_register_test_${stamp}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  log(`ASC 寄存器 CSV 已导出：${state.ascRegTestRows.length} 行`);
}

function drawSamples() {
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  canvas.width = Math.max(1, Math.floor(rect.width * dpr));
  canvas.height = Math.max(1, Math.floor(rect.height * dpr));
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const width = rect.width;
  const height = rect.height;
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, width, height);

  const pad = { left: 46, right: 18, top: 20, bottom: 32 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  ctx.strokeStyle = 'rgba(29,29,31,0.10)';
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i += 1) {
    const y = pad.top + (plotH * i) / 4;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
  }

  ctx.fillStyle = '#6e6e73';
  ctx.font = '12px -apple-system, BlinkMacSystemFont, sans-serif';
  ctx.fillText('3300 mV', 10, pad.top + 4);
  ctx.fillText('0 mV', 22, pad.top + plotH + 4);

  const samples = state.samples.slice(-240);
  drawChannel(samples.filter((s) => s.channel === 0), '#0071e3', pad, plotW, plotH);
  drawChannel(samples.filter((s) => s.channel === 1), '#24a148', pad, plotW, plotH);
}

function drawChannel(samples, color, pad, plotW, plotH) {
  if (samples.length === 0) return;
  const minT = samples[0].timestampUs;
  const maxT = samples[samples.length - 1].timestampUs;
  const span = Math.max(1, maxT - minT);
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.beginPath();
  samples.forEach((sample, index) => {
    const value = (sample.flags & 0x01) ? sample.mv : sample.raw;
    const y = pad.top + plotH - (Math.max(0, Math.min(3300, value)) / 3300) * plotH;
    const x = pad.left + ((sample.timestampUs - minT) / span) * plotW;
    if (index === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

function prepareScopeCanvas() {
  const dpr = window.devicePixelRatio || 1;
  const rect = scopeCanvas.getBoundingClientRect();
  const pixelWidth = Math.max(1, Math.floor(rect.width * dpr));
  const pixelHeight = Math.max(1, Math.floor(rect.height * dpr));
  if (scopeCanvas.width !== pixelWidth) scopeCanvas.width = pixelWidth;
  if (scopeCanvas.height !== pixelHeight) scopeCanvas.height = pixelHeight;
  scopeCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return {
    width: rect.width,
    height: rect.height,
    pad: { left: 54, right: 18, top: 18, bottom: 30 },
  };
}

function drawScopeGrid({ width, height, pad }) {
  scopeCtx.clearRect(0, 0, width, height);
  scopeCtx.fillStyle = '#0d1726';
  scopeCtx.fillRect(0, 0, width, height);
  const plotW = Math.max(1, width - pad.left - pad.right);
  const plotH = Math.max(1, height - pad.top - pad.bottom);

  scopeCtx.strokeStyle = 'rgba(139, 176, 220, 0.15)';
  scopeCtx.lineWidth = 1;
  for (let i = 0; i <= 10; i += 1) {
    const x = pad.left + (plotW * i) / 10;
    scopeCtx.beginPath();
    scopeCtx.moveTo(x, pad.top);
    scopeCtx.lineTo(x, pad.top + plotH);
    scopeCtx.stroke();
  }
  for (let i = 0; i <= 8; i += 1) {
    const y = pad.top + (plotH * i) / 8;
    scopeCtx.beginPath();
    scopeCtx.moveTo(pad.left, y);
    scopeCtx.lineTo(width - pad.right, y);
    scopeCtx.stroke();
  }

  return { plotW, plotH };
}

function drawScopeBleSamples() {
  const layout = prepareScopeCanvas();
  const { plotW, plotH } = drawScopeGrid(layout);
  const samples = state.samples.slice(-300);

  scopeCtx.fillStyle = 'rgba(229, 236, 247, 0.7)';
  scopeCtx.font = '11px "SF Mono", Consolas, monospace';
  scopeCtx.fillText('3300 mV', 7, layout.pad.top + 4);
  scopeCtx.fillText('0 mV', 22, layout.pad.top + plotH + 4);

  const drawChannel = (channelSamples, color) => {
    if (channelSamples.length === 0) return;
    const minT = channelSamples[0].timestampUs;
    const maxT = channelSamples[channelSamples.length - 1].timestampUs;
    const span = Math.max(1, maxT - minT);
    scopeCtx.strokeStyle = color;
    scopeCtx.lineWidth = 2;
    scopeCtx.beginPath();
    channelSamples.forEach((sample, index) => {
      const value = (sample.flags & 0x01) ? sample.mv : sample.raw;
      const y = layout.pad.top + plotH - (Math.max(0, Math.min(3300, value)) / 3300) * plotH;
      const x = layout.pad.left + ((sample.timestampUs - minT) / span) * plotW;
      if (index === 0) scopeCtx.moveTo(x, y);
      else scopeCtx.lineTo(x, y);
    });
    scopeCtx.stroke();
  };

  drawChannel(samples.filter((sample) => sample.channel === 0), '#4ea1ff');
  drawChannel(samples.filter((sample) => sample.channel === 1), '#4ed08b');
  scopeCtx.fillStyle = '#4ea1ff';
  scopeCtx.fillText('CH0', layout.pad.left + 8, layout.pad.top + 14);
  scopeCtx.fillStyle = '#4ed08b';
  scopeCtx.fillText('CH1', layout.pad.left + 52, layout.pad.top + 14);
}

function normalizeScopeChannels(frame) {
  const rawChannels = Array.isArray(frame?.channels)
    ? frame.channels
    : Array.isArray(frame?.traces)
      ? frame.traces
      : [];
  const channels = [];

  for (const [index, rawChannel] of rawChannels.entries()) {
    if (!rawChannel || typeof rawChannel !== 'object') continue;
    const rawPoints = Array.isArray(rawChannel.samples)
      ? rawChannel.samples
      : Array.isArray(rawChannel.points)
        ? rawChannel.points
        : null;
    if (!rawPoints || rawPoints.length < 2) continue;

    const xStart = Number(rawChannel.xStart ?? rawChannel.t0 ?? 0);
    const xStep = Number(rawChannel.xStep ?? rawChannel.dt ?? 1);
    const points = [];
    for (const [pointIndex, point] of rawPoints.entries()) {
      let x;
      let y;
      if (Array.isArray(point)) {
        x = Number(point[0]);
        y = Number(point[1]);
      } else if (point && typeof point === 'object') {
        x = Number(point.x ?? (xStart + pointIndex * xStep));
        y = Number(point.y);
      } else {
        x = xStart + pointIndex * xStep;
        y = Number(point);
      }
      if (Number.isFinite(x) && Number.isFinite(y)) points.push({ x, y });
    }
    if (points.length < 2) continue;
    channels.push({
      label: String(rawChannel.name || rawChannel.label || `CH${index + 1}`),
      unit: String(rawChannel.unit || frame.unit || ''),
      color: String(rawChannel.color || ['#4ea1ff', '#4ed08b', '#ffd166', '#ff7a90'][index % 4]),
      points,
    });
  }

  if (channels.length === 0) {
    throw new Error('外部示波器数据格式无效：channels[].samples 或 channels[].points 至少需要两个数值');
  }
  return channels;
}

function drawExternalScopeFrame(frame) {
  const channels = normalizeScopeChannels(frame);
  const layout = prepareScopeCanvas();
  const { plotW, plotH } = drawScopeGrid(layout);
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const channel of channels) {
    for (const point of channel.points) {
      minX = Math.min(minX, point.x);
      maxX = Math.max(maxX, point.x);
      minY = Math.min(minY, point.y);
      maxY = Math.max(maxY, point.y);
    }
  }
  if (minX === maxX) maxX = minX + 1;
  if (minY === maxY) {
    minY -= 0.5;
    maxY += 0.5;
  }
  const yPadding = (maxY - minY) * 0.08;
  minY -= yPadding;
  maxY += yPadding;

  scopeCtx.fillStyle = 'rgba(229, 236, 247, 0.7)';
  scopeCtx.font = '10px "SF Mono", Consolas, monospace';
  scopeCtx.fillText(maxY.toPrecision(4), 5, layout.pad.top + 4);
  scopeCtx.fillText(minY.toPrecision(4), 5, layout.pad.top + plotH + 4);

  for (const channel of channels) {
    scopeCtx.strokeStyle = channel.color;
    scopeCtx.lineWidth = 1.8;
    scopeCtx.beginPath();
    channel.points.forEach((point, index) => {
      const x = layout.pad.left + ((point.x - minX) / (maxX - minX)) * plotW;
      const y = layout.pad.top + plotH - ((point.y - minY) / (maxY - minY)) * plotH;
      if (index === 0) scopeCtx.moveTo(x, y);
      else scopeCtx.lineTo(x, y);
    });
    scopeCtx.stroke();
  }

  let legendX = layout.pad.left + 8;
  for (const channel of channels) {
    scopeCtx.fillStyle = channel.color;
    scopeCtx.fillText(`${channel.label}${channel.unit ? ` (${channel.unit})` : ''}`, legendX, layout.pad.top + 14);
    legendX += Math.max(68, channel.label.length * 9 + 28);
  }
}

function drawScopeScreenshot(image) {
  const layout = prepareScopeCanvas();
  drawScopeGrid(layout);
  const scale = Math.min(
    layout.width / image.naturalWidth,
    layout.height / image.naturalHeight,
  );
  const drawWidth = image.naturalWidth * scale;
  const drawHeight = image.naturalHeight * scale;
  scopeCtx.drawImage(
    image,
    (layout.width - drawWidth) / 2,
    (layout.height - drawHeight) / 2,
    drawWidth,
    drawHeight,
  );
}

function drawScopeMonitor() {
  const hasVideoFrame = state.scope.source === 'video' && state.scope.lastVideoFrame;
  const hasBleSamples = state.scope.source === 'ble' && state.samples.length > 0;
  const hasExternalFrame = state.scope.source === 'websocket' && state.scope.frame;
  const hasScreenshot = (state.scope.source === 'websocket' || state.scope.previewActive) && state.scope.screenshot;
  $('scopeEmpty').classList.toggle('hidden', Boolean(hasVideoFrame || hasBleSamples || hasExternalFrame || hasScreenshot));

  if (hasScreenshot && state.scope.previewActive) {
    drawScopeScreenshot(state.scope.screenshot);
  } else if (hasVideoFrame) {
    drawVideoFrame(state.scope.lastVideoFrame);
  } else if (hasBleSamples) {
    drawScopeBleSamples();
  } else if (hasScreenshot) {
    drawScopeScreenshot(state.scope.screenshot);
  } else if (hasExternalFrame) {
    try {
      drawExternalScopeFrame(state.scope.frame);
    } catch (error) {
      log(error.message);
      state.scope.frame = null;
      const layout = prepareScopeCanvas();
      drawScopeGrid(layout);
      $('scopeEmpty').classList.remove('hidden');
    }
  } else {
    const layout = prepareScopeCanvas();
    drawScopeGrid(layout);
  }
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function concatBytes(a, b) {
  const out = new Uint8Array(a.length + b.length);
  out.set(a, 0);
  out.set(b, a.length);
  return out;
}

function encodeType(major, value, out) {
  if (value < 24) out.push((major << 5) | value);
  else if (value <= 0xff) out.push((major << 5) | 24, value);
  else if (value <= 0xffff) out.push((major << 5) | 25, value >> 8, value & 0xff);
  else out.push((major << 5) | 26, (value >>> 24) & 0xff, (value >>> 16) & 0xff, (value >>> 8) & 0xff, value & 0xff);
}

function cborEncode(value, out = []) {
  if (Number.isInteger(value) && value >= 0) {
    encodeType(0, value, out);
  } else if (typeof value === 'boolean') {
    out.push(value ? 0xf5 : 0xf4);
  } else if (value instanceof Uint8Array) {
    encodeType(2, value.length, out);
    out.push(...value);
  } else if (typeof value === 'string') {
    const encoded = new TextEncoder().encode(value);
    encodeType(3, encoded.length, out);
    out.push(...encoded);
  } else if (Array.isArray(value)) {
    encodeType(4, value.length, out);
    value.forEach((item) => cborEncode(item, out));
  } else if (value && typeof value === 'object') {
    const entries = Object.entries(value).filter(([, v]) => v !== undefined);
    encodeType(5, entries.length, out);
    entries.forEach(([k, v]) => {
      cborEncode(k, out);
      cborEncode(v, out);
    });
  } else {
    out.push(0xf6);
  }
  return new Uint8Array(out);
}

function cborDecode(bytes) {
  const data = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let offset = 0;
  const textDecoder = new TextDecoder();

  function ensureAvailable(length) {
    if (offset + length > data.length) {
      throw new Error('CBOR 数据不完整');
    }
  }

  function readLength(add) {
    if (add < 24) return add;
    ensureAvailable(1);
    if (add === 24) return data[offset++];
    if (add === 25) {
      ensureAvailable(2);
      const v = (data[offset] << 8) | data[offset + 1];
      offset += 2;
      return v;
    }
    if (add === 26) {
      ensureAvailable(4);
      const v = (data[offset] * 0x1000000) + ((data[offset + 1] << 16) | (data[offset + 2] << 8) | data[offset + 3]);
      offset += 4;
      return v >>> 0;
    }
    if (add === 27) {
      ensureAvailable(8);
      const high = (data[offset] * 0x1000000) + ((data[offset + 1] << 16) | (data[offset + 2] << 8) | data[offset + 3]);
      const low = (data[offset + 4] * 0x1000000) + ((data[offset + 5] << 16) | (data[offset + 6] << 8) | data[offset + 7]);
      offset += 8;
      const value = (BigInt(high >>> 0) << 32n) | BigInt(low >>> 0);
      return value <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(value) : value;
    }
    throw new Error(`不支持的 CBOR 长度：${add}`);
  }

  function readDefiniteBytes(expectedMajor, add) {
    const len = readLength(add);
    ensureAvailable(len);
    const value = data.slice(offset, offset + len);
    offset += len;
    return expectedMajor === 3 ? textDecoder.decode(value) : value;
  }

  function readIndefiniteBytes(expectedMajor) {
    const chunks = [];
    while (offset < data.length && data[offset] !== 0xff) {
      const head = data[offset++];
      const major = head >> 5;
      const add = head & 0x1f;
      if (major !== expectedMajor || add === 31) {
        throw new Error(`不合法的不定长 CBOR 数据块：0x${head.toString(16)}`);
      }
      const chunk = readDefiniteBytes(expectedMajor, add);
      chunks.push(chunk);
    }
    if (offset >= data.length) throw new Error('不定长 CBOR 数据项未结束');
    offset += 1;

    if (expectedMajor === 3) return chunks.join('');
    const length = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
    const value = new Uint8Array(length);
    let cursor = 0;
    for (const chunk of chunks) {
      value.set(chunk, cursor);
      cursor += chunk.length;
    }
    return value;
  }

  function readItem() {
    ensureAvailable(1);
    const head = data[offset++];
    const major = head >> 5;
    const add = head & 0x1f;
    if (major === 0) return readLength(add);
    if (major === 1) return -1 - readLength(add);
    if (major === 2) {
      return add === 31 ? readIndefiniteBytes(major) : readDefiniteBytes(major, add);
    }
    if (major === 3) {
      return add === 31 ? readIndefiniteBytes(major) : readDefiniteBytes(major, add);
    }
    if (major === 4) {
      if (add === 31) {
        const value = [];
        while (offset < data.length && data[offset] !== 0xff) {
          value.push(readItem());
        }
        if (offset >= data.length) throw new Error('不定长 CBOR 数组未结束');
        offset += 1;
        return value;
      }
      const len = readLength(add);
      return Array.from({ length: len }, () => readItem());
    }
    if (major === 5) {
      if (add === 31) {
        const obj = {};
        while (offset < data.length && data[offset] !== 0xff) {
          obj[readItem()] = readItem();
        }
        if (offset >= data.length) throw new Error('不定长 CBOR 映射未结束');
        offset += 1;
        return obj;
      }
      const len = readLength(add);
      const obj = {};
      for (let i = 0; i < len; i += 1) {
        obj[readItem()] = readItem();
      }
      return obj;
    }
    if (major === 7) {
      if (add === 20) return false;
      if (add === 21) return true;
      if (add === 22) return null;
    }
    throw new Error(`不支持的 CBOR 数据项：0x${head.toString(16)}`);
  }

  return readItem();
}

class SmpClient {
  constructor(characteristic) {
    this.characteristic = characteristic;
    this.seq = 0;
    this.pending = new Map();
    this.rx = new Uint8Array();
  }

  async init() {
    await this.characteristic.startNotifications();
    this.characteristic.addEventListener('characteristicvaluechanged', (event) => {
      this.onNotify(new Uint8Array(event.target.value.buffer.slice(0)));
    });
  }

  onNotify(chunk) {
    this.rx = concatBytes(this.rx, chunk);
    while (this.rx.length >= 8) {
      const len = (this.rx[2] << 8) | this.rx[3];
      const total = 8 + len;
      if (this.rx.length < total) return;
      const packet = this.rx.slice(0, total);
      this.rx = this.rx.slice(total);
      const seq = packet[6];
      const pending = this.pending.get(seq);
      if (pending) {
        this.pending.delete(seq);
        try {
          pending.resolve({
            op: packet[0],
            group: (packet[4] << 8) | packet[5],
            id: packet[7],
            body: cborDecode(packet.slice(8)),
          });
        } catch (error) {
          pending.reject(error);
        }
      }
    }
  }

  async command(group, id, op, body = {}, timeoutMs = 12000) {
    const seq = this.seq++ & 0xff;
    const payload = cborEncode(body);
    const packet = new Uint8Array(8 + payload.length);
    packet[0] = op;
    packet[1] = 0;
    packet[2] = (payload.length >> 8) & 0xff;
    packet[3] = payload.length & 0xff;
    packet[4] = (group >> 8) & 0xff;
    packet[5] = group & 0xff;
    packet[6] = seq;
    packet[7] = id;
    packet.set(payload, 8);

    const response = new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(seq);
        reject(new Error('等待 SMP 响应超时'));
      }, timeoutMs);
      this.pending.set(seq, {
        resolve: (value) => {
          clearTimeout(timer);
          resolve(value);
        },
        reject: (error) => {
          clearTimeout(timer);
          reject(error);
        },
      });
    });

    if (this.characteristic.properties.writeWithoutResponse) {
      await this.characteristic.writeValueWithoutResponse(packet);
    } else {
      await this.characteristic.writeValueWithResponse(packet);
    }

    const result = await response;
    const err = result.body?.err;
    const rc = result.body?.rc ?? err?.rc ?? 0;
    if (rc !== 0) {
      const name = SMP_RC_NAMES[rc] || `未知返回码_${rc}`;
      const group = err?.group !== undefined ? `，分组=${err.group}` : '';
      throw new Error(`SMP 返回码=${rc}（${name}）${group}`);
    }
    return result.body;
  }
}

async function sha256(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return new Uint8Array(digest);
}

function formatBytes(value) {
  if (!Number.isFinite(value)) return '--';
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KiB`;
  return `${(value / (1024 * 1024)).toFixed(2)} MiB`;
}

function formatTimestamp(value) {
  if (!Number.isFinite(value) || value <= 0) return '修改时间未知';
  return new Date(value).toLocaleString();
}

function setOtaProgress(done, total, status = '') {
  const safeTotal = Math.max(1, Number(total) || 1);
  const safeDone = Math.max(0, Math.min(safeTotal, Number(done) || 0));
  const percent = (safeDone / safeTotal) * 100;
  $('otaProgress').max = safeTotal;
  $('otaProgress').value = safeDone;
  $('otaProgressText').textContent =
    `${formatBytes(safeDone)} / ${formatBytes(safeTotal)} (${percent.toFixed(1)}%)${status ? ` - ${status}` : ''}`;
}

function nextFrame() {
  return new Promise((resolve) => requestAnimationFrame(resolve));
}

function normalizeBytes(value) {
  if (value instanceof Uint8Array) return value;
  if (value instanceof ArrayBuffer) return new Uint8Array(value);
  if (ArrayBuffer.isView(value)) return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
  if (Array.isArray(value)) return Uint8Array.from(value);
  return null;
}

function bytesToHex(bytes) {
  const data = normalizeBytes(bytes);
  if (!data) return '';
  return Array.from(data, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function flagSet(value) {
  return value === true || value === 1 || value === 'true';
}

function flagClear(value) {
  return value === false || value === 0 || value === 'false';
}

function isValidImageHash(hash) {
  return hash?.length === 32 || hash?.length === 48 || hash?.length === 64;
}

function imageStateSummary(body) {
  const images = Array.isArray(body?.images) ? body.images : [];
  if (images.length === 0) return '没有镜像';
  return images.map((image) => {
    const hash = normalizeBytes(image.hash);
    const slot = image.image !== undefined ? `${image.image}:${image.slot}` : `${image.slot}`;
    const flags = [
      flagSet(image.active) ? '当前运行' : '',
      flagSet(image.pending) ? '待启动' : '',
      flagSet(image.confirmed) ? '已确认' : '',
      flagSet(image.permanent) ? '永久' : '',
      flagClear(image.bootable) ? '不可启动' : '',
    ].filter(Boolean).join(',');
    return `槽位=${slot} 版本=${image.version || '--'} ${flags || '空闲'} 哈希=${bytesToHex(hash).slice(0, 16)}… 长度=${hash?.length || 0}`;
  }).join(' | ');
}

function findTestBootImage(body) {
  const images = Array.isArray(body?.images) ? body.images : [];
  const normalized = images.map((image) => ({
    ...image,
    hash: normalizeBytes(image.hash),
    hashHex: bytesToHex(image.hash),
  }));
  const activeHashes = new Set(normalized
    .filter((image) => flagSet(image.active))
    .map((image) => image.hashHex)
    .filter(Boolean));
  const candidates = normalized.filter((image) => (
    isValidImageHash(image.hash) &&
    !flagSet(image.active) &&
    !flagClear(image.bootable)
  ));
  const unique = candidates.find((image) => !activeHashes.has(image.hashHex));
  if (unique) return { image: unique };

  const duplicateActive = candidates.find((image) => activeHashes.has(image.hashHex));
  if (duplicateActive) return { duplicateActive };

  return { image: null };
}

async function readImageStateBody() {
  return state.smp.command(SMP.GROUP_IMAGE, SMP.IMG_STATE, SMP.OP_READ, {});
}

function parseMcuBootImageInfo(bytes) {
  const data = normalizeBytes(bytes);
  if (!data || data.length < 32) return null;

  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
  const magic = view.getUint32(0, true);
  if (magic !== 0x96f3b83d) return null;

  const major = view.getUint8(20);
  const minor = view.getUint8(21);
  const revision = view.getUint16(22, true);
  const build = view.getUint32(24, true);
  return {
    magic,
    version: `${major}.${minor}.${revision}+${build}`,
  };
}

function otaVersionLabel(info) {
  return info?.version ? `版本 ${info.version}` : '版本未知';
}

async function readOtaFile(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (file.name.toLowerCase().endsWith('.zip')) {
    const extracted = await extractBinFromZip(bytes);
    return {
      bytes: extracted.bytes,
      name: `${file.name} / ${extracted.name}`,
      info: parseMcuBootImageInfo(extracted.bytes),
      sourceModifiedMs: file.lastModified,
    };
  }
  return {
    bytes,
    name: file.name,
    info: parseMcuBootImageInfo(bytes),
    sourceModifiedMs: file.lastModified,
  };
}

function findEocd(bytes) {
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 0xffff - 22); i -= 1) {
    if (bytes[i] === 0x50 && bytes[i + 1] === 0x4b && bytes[i + 2] === 0x05 && bytes[i + 3] === 0x06) {
      return i;
    }
  }
  throw new Error('未找到 ZIP 文件结束记录');
}

async function extractBinFromZip(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const decoder = new TextDecoder();
  const eocd = findEocd(bytes);
  const entries = view.getUint16(eocd + 10, true);
  const cdOffset = view.getUint32(eocd + 16, true);
  const files = [];
  let ptr = cdOffset;

  for (let i = 0; i < entries; i += 1) {
    if (view.getUint32(ptr, true) !== 0x02014b50) throw new Error('ZIP 中央目录无效');
    const method = view.getUint16(ptr + 10, true);
    const compressedSize = view.getUint32(ptr + 20, true);
    const fileNameLength = view.getUint16(ptr + 28, true);
    const extraLength = view.getUint16(ptr + 30, true);
    const commentLength = view.getUint16(ptr + 32, true);
    const localOffset = view.getUint32(ptr + 42, true);
    const name = decoder.decode(bytes.slice(ptr + 46, ptr + 46 + fileNameLength));
    files.push({ name, method, compressedSize, localOffset });
    ptr += 46 + fileNameLength + extraLength + commentLength;
  }

  let target = files.find((file) => file.name.toLowerCase().endsWith('.bin'));
  const manifest = files.find((file) => file.name.toLowerCase().endsWith('manifest.json'));
  if (manifest) {
    try {
      const manifestText = decoder.decode(await extractZipEntry(bytes, view, manifest));
      const json = JSON.parse(manifestText);
      const manifestBin = json.files?.map((item) => item.file).find((name) => name?.endsWith('.bin'));
      if (manifestBin) {
        target = files.find((file) => file.name.endsWith(manifestBin)) || target;
      }
    } catch (error) {
      log(`已忽略清单文件：${error.message}`);
    }
  }

  if (!target) throw new Error('ZIP 文件中没有找到 .bin 镜像');
  return { name: target.name, bytes: await extractZipEntry(bytes, view, target) };
}

async function extractZipEntry(bytes, view, entry) {
  const local = entry.localOffset;
  if (view.getUint32(local, true) !== 0x04034b50) throw new Error(`${entry.name} 的本地文件头无效`);
  const fileNameLength = view.getUint16(local + 26, true);
  const extraLength = view.getUint16(local + 28, true);
  const start = local + 30 + fileNameLength + extraLength;
  const compressed = bytes.slice(start, start + entry.compressedSize);
  if (entry.method === 0) return compressed;
  if (entry.method === 8) {
    if (!('DecompressionStream' in window)) {
      throw new Error('当前浏览器无法解压 ZIP 文件项');
    }
    const stream = new Blob([compressed]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }
  throw new Error(`不支持的 ZIP 压缩方式：${entry.method}`);
}

async function uploadOta() {
  if (!state.smp) throw new Error('SMP OTA 特征尚未就绪');
  if (!state.otaBytes) throw new Error('请选择 OTA .bin 或 dfu_application.zip 文件');

  const image = state.otaBytes;
  let offset = 0;
  const chunkSize = 128;
  let lastLoggedPercent = -1;
  const versionLabel = otaVersionLabel(state.otaInfo);

  $('otaUploadBtn').disabled = true;
  try {
    setOtaProgress(0, image.length, `正在计算镜像哈希：${versionLabel}`);
    await nextFrame();
    const hash = await sha256(image);

    log(`OTA 开始上传：${state.otaName}，${formatBytes(image.length)}，${versionLabel}，选择时间 ${formatTimestamp(state.otaSourceModifiedMs)}`);
    while (offset < image.length) {
      const chunk = image.slice(offset, Math.min(image.length, offset + chunkSize));
      const body = offset === 0
        ? { off: offset, len: image.length, sha: hash, data: chunk }
        : { off: offset, data: chunk };

      setOtaProgress(offset, image.length, `正在发送分块：${formatBytes(offset)}`);
      await nextFrame();
      const response = await state.smp.command(SMP.GROUP_IMAGE, SMP.IMG_UPLOAD, SMP.OP_WRITE, body, 20000);
      const nextOffset = Number(response.off ?? (offset + chunk.length));
      if (!Number.isFinite(nextOffset) || nextOffset <= offset) {
        throw new Error(`SMP 上传偏移量无效：${response.off}`);
      }

      offset = Math.min(nextOffset, image.length);
      const percent = Math.floor((offset / image.length) * 100);
      setOtaProgress(offset, image.length, '正在上传');
      if (percent >= lastLoggedPercent + 5 || offset === image.length) {
        lastLoggedPercent = percent;
        log(`OTA 上传 ${percent}%（${offset}/${image.length}）`);
      }
      await delay(18);
    }

    setOtaProgress(image.length, image.length, '正在读取镜像状态');
    await nextFrame();
    const imageStateBody = await readImageStateBody();
    log(`上传后的镜像状态：${imageStateSummary(imageStateBody)}`);
    const testSelection = findTestBootImage(imageStateBody);
    if (testSelection.duplicateActive) {
      setOtaProgress(image.length, image.length, '已完成：镜像与当前运行镜像相同，未标记测试启动');
      log(`OTA 上传完成，但槽位=${testSelection.duplicateActive.slot} 的哈希与当前运行镜像相同。请重新构建/签名不同的固件镜像后再测试重启切换。`);
      if (state.otaInfo?.version && testSelection.duplicateActive.version && state.otaInfo.version !== testSelection.duplicateActive.version) {
        log(`所选 OTA 文件为 ${otaVersionLabel(state.otaInfo)}，但镜像状态仍显示 ${testSelection.duplicateActive.version}。请重新选择新构建的 zip/bin 后重试。`);
      }
      return;
    }
    if (!testSelection.image) {
      throw new Error('镜像状态中没有找到可启动的非当前镜像哈希');
    }

    const testImage = testSelection.image;
    setOtaProgress(image.length, image.length, '正在标记测试启动');
    await nextFrame();
    await state.smp.command(SMP.GROUP_IMAGE, SMP.IMG_STATE, SMP.OP_WRITE, {
      hash: testImage.hash,
      confirm: false,
    });
    setOtaProgress(image.length, image.length, '已完成：请点击“重启”启动测试镜像');
    log(`OTA 镜像已标记为测试启动：槽位=${testImage.slot}，哈希=${bytesToHex(testImage.hash).slice(0, 16)}…；点击“重启”后进入该镜像`);
  } catch (error) {
    setOtaProgress(offset, image.length, `失败：${error.message}`);
    throw error;
  } finally {
    $('otaUploadBtn').disabled = false;
  }
}

async function resetBySmp() {
  if (!state.smp) throw new Error('SMP OTA 特征尚未就绪');
  try {
    $('otaProgressText').textContent = '已发送重启命令，请在设备重启后重新连接';
    await state.smp.command(SMP.GROUP_OS, SMP.OS_RESET, SMP.OP_WRITE, {}, 2000);
  } catch (error) {
    $('otaProgressText').textContent = '已发送重启命令，请在设备重启后重新连接';
    log(`已发送重启命令：${error.message}`);
  }
}

async function imageState() {
  if (!state.smp) throw new Error('SMP OTA 特征尚未就绪');
  const body = await readImageStateBody();
  $('otaProgressText').textContent = '已读取镜像状态，请查看事件日志';
  log(`镜像状态：${imageStateSummary(body)}`);
}

function initializeChannelControls() {
  const list = $('channelControlList');
  const template = $('channelControlTemplate');
  if (list.children.length > 0) return;

  for (let channel = 0; channel < CHANNEL_COUNT; channel += 1) {
    const fragment = template.content.cloneNode(true);
    const block = fragment.querySelector('.channel-control-block');
    const registers = CHANNEL_REGISTERS[channel];
    block.open = channel === 0;
    block.dataset.channel = String(channel);
    block.querySelector('[data-channel-title]').textContent = channelLabel(channel);
    block.querySelector('[data-channel-addresses]').textContent = [
      `CTRL ${hex(registers[0].addr, 2)}`,
      `FEAT ${hex(registers[1].addr, 2)}`,
      `WORK ${hex(registers[2].addr, 2)}`,
      `WAIT ${hex(registers[3].addr, 2)}`,
    ].join(' · ');
    for (const element of block.querySelectorAll('[data-channel-id]')) {
      element.id = channelElementId(channel, element.dataset.channelId);
    }
    list.appendChild(fragment);
  }
}

function bindUi() {
  initializeChannelControls();
  initializeChipThresholdControls();
  initializeScopeSettings();
  initializeScopeCapture();
  initializeSupplyControls();
  $('instrumentsOffBtn').addEventListener('click', () => { void shutdownAllInstruments(); });
  initLanguageControl();
  ensureProfileEntries();
  restoreScopeSettings();
  restoreGeneratorSettings();
  updateDeviceFilterUi();
  updateRuntimeEnvironment();
  setConnected(false);
  resetAutomationUi();
  log(`网页测试控制台版本 ${WEB_CONSOLE_BUILD}`);
  $('deviceFilterMode').addEventListener('change', updateDeviceFilterUi);
  $('connectBtn').addEventListener('click', () => run(connect));
  $('disconnectBtn').addEventListener('click', () => run(disconnect));
  $('autoRunBtn').addEventListener('click', () => run(runAutomatedWorkflow));
  $('scopeSourceOption').addEventListener('change', () => setScopeSource($('scopeSourceOption').value));
  $('scopeConnectBtn').addEventListener('click', () => run(toggleScopeStream));
  $('scopeClearBtn').addEventListener('click', clearScopeMonitor);
  $('scopeExpandBtn').addEventListener('click', toggleScopeExpandedView);
  $('scopeFullscreenBtn').addEventListener('click', () => run(toggleScopeFullscreen));
  $('scopeInstrumentIp').addEventListener('input', () => {
    saveScopeSettings();
    if (!state.scope.socket) syncScopeControls();
  });
  $('scopeRefreshInterval').addEventListener('change', saveScopeSettings);
  $('scopeStreamUrl').addEventListener('change', saveScopeSettings);
  $('scopeAccessKey').addEventListener('change', saveScopeSettings);
  $('scopeAccessKey').addEventListener('input', saveScopeSettings);
  $('generatorApplyBtn').addEventListener('click', () => run(applyGenerator));
  $('generatorReadBtn').addEventListener('click', () => run(readGenerator));
  $('generatorOutputOffBtn').addEventListener('click', () => run(disableGeneratorOutput));
  for (const id of [
    'generatorIp', 'generatorChannel', 'generatorWaveform',
    'generatorAmplitude', 'generatorFrequency', 'generatorLoad',
  ]) {
    $(id).addEventListener('input', () => {
      saveGeneratorSettings();
      renderGeneratorPreview();
    });
    $(id).addEventListener('change', () => {
      saveGeneratorSettings();
      renderGeneratorPreview();
    });
  }
  $('refreshBtn').addEventListener('click', () => run(readStatus));
  $('readConfigBtn').addEventListener('click', () => run(readConfig));
  $('writeConfigBtn').addEventListener('click', () => run(writeConfig));
  $('applyDacBtn').addEventListener('click', () => run(async () => { await writeConfig(); await ctrl(CTRL.APPLY_DAC); }));
  $('applyConfigBtn').addEventListener('click', () => run(async () => { await writeConfig(); await ctrl(CTRL.APPLY_CONFIG); }));
  $('dacDefaultBtn').addEventListener('click', () => run(() => ctrl(CTRL.DAC_DEFAULT)));
  $('powerOnBtn').addEventListener('click', () => run(() => ctrl(CTRL.POWER_ON)));
  $('powerOffBtn').addEventListener('click', () => run(() => ctrl(CTRL.POWER_OFF)));
  $('startArmBtn').addEventListener('click', () => run(async () => { await writeConfig(); await ctrl(CTRL.START_ARM); }));
  $('stopArmBtn').addEventListener('click', () => run(() => ctrl(CTRL.STOP_ARM, 0)));
  $('lowPowerBtn').addEventListener('click', () => run(() => ctrl(CTRL.ENTER_LOW_POWER)));
  $('dacProbeBtn').addEventListener('click', () => run(() => ctrl(CTRL.DAC_PROBE)));
  $('clearDiagBtn').addEventListener('click', () => run(() => ctrl(CTRL.CLEAR_DIAG)));
  $('applyProfileBtn').addEventListener('click', () => run(async () => { await writeConfig(); await ctrl(CTRL.APPLY_PROFILE); }));
  $('regReadBtn').addEventListener('click', () => run(() => regCommand(REG.READ)));
  $('regWriteBtn').addEventListener('click', () => run(() => regCommand(REG.WRITE)));
  $('regUpdateBtn').addEventListener('click', () => run(() => regCommand(REG.UPDATE_BITS)));
  $('ascTestPreset').addEventListener('change', () => setAscPreset($('ascTestPreset').value));
  $('ascTestReadBtn').addEventListener('click', () => run(() => runAscRegisterReadSuite()));
  $('ascTestWriteBtn').addEventListener('click', () => run(() => runAscRegisterWriteVerify()));
  $('ascTestFullBtn').addEventListener('click', () => run(() => runAscRegisterFullFlow()));
  $('ascTestClearBtn').addEventListener('click', clearAscTestResults);
  $('ascTestExportBtn').addEventListener('click', exportAscRegisterCsv);
  $('sivyTestSnapshotBtn').addEventListener('click', () => run(runSivySnapshot));
  $('sivyTestInitWriteBtn').addEventListener('click', () => run(runSivySelectedInitWrite));
  $('sivyTestClearBtn').addEventListener('click', clearSivyTestResults);
  $('sivyTestExportBtn').addEventListener('click', exportSivyTestCsv);
  const channelControlSuffixes = [
    'Enable', 'PgaGain', 'VthMv', 'FeatSel', 'AvgTriggerEnable',
    'AvgTriggerEdge', 'WorkWindow', 'WaitWindow',
  ];
  for (let channel = 0; channel < CHANNEL_COUNT; channel += 1) {
    for (const suffix of channelControlSuffixes) {
      const input = $(channelElementId(channel, suffix));
      input.addEventListener('input', () => renderChannelRegisterPlan(channel));
      input.addEventListener('change', () => renderChannelRegisterPlan(channel));
    }
    $(channelElementId(channel, 'ReadBtn')).addEventListener('click', () => run(() => readChannelRegisters(channel)));
    $(channelElementId(channel, 'WriteBtn')).addEventListener('click', () => run(() => writeChannelRegisters(channel)));
    $(channelElementId(channel, 'ClearBtn')).addEventListener('click', () => clearChannelResults(channel));
    $(channelElementId(channel, 'ExportBtn')).addEventListener('click', () => exportChannelResults(channel));
    renderChannelRegisterPlan(channel);
  }
  const frequencyControlIds = [
    'frequencyClockSelect', 'frequencyMainSource', 'frequencyMcDivider', 'frequencyPulseWidth',
    'frequencyBandwidth', 'frequencySampleSwitch', 'frequencyPllSource', 'frequencyExternalClockMHz', 'frequencyPllEnable',
    'frequencyPllDicp', 'frequencyPllKvco', 'frequencyPllDm', 'frequencyPllDn', 'frequencyPllDp',
    'frequencyPllBypass', 'frequencyPllPower', 'frequencyHsiEnable', 'frequencyHsiSelect',
    'frequencyHsiCoarse', 'frequencyHsiFine', 'frequencyQspiDivider', 'frequencyClockOutput',
  ];
  for (const id of frequencyControlIds) {
    $(id).addEventListener('input', renderFrequencyControl);
    $(id).addEventListener('change', renderFrequencyControl);
  }
  $('frequencyReadBtn').addEventListener('click', () => run(() => readFrequencyControl()));
  $('frequencyWriteBtn').addEventListener('click', () => run(writeFrequencyControl));
  $('frequencyClearBtn').addEventListener('click', clearFrequencyResults);
  $('frequencyExportBtn').addEventListener('click', exportFrequencyResults);
  renderFrequencyControl();
  for (const field of POWER_CONTROL_REGISTER.fields) {
    const input = $(`power${field.element}Level`);
    input.addEventListener('input', renderPowerControl);
    input.addEventListener('change', renderPowerControl);
  }
  $('powerReadBtn').addEventListener('click', () => run(() => readPowerControl()));
  $('powerWriteBtn').addEventListener('click', () => run(writePowerControl));
  $('powerClearBtn').addEventListener('click', clearPowerResults);
  $('powerExportBtn').addEventListener('click', exportPowerResults);
  renderPowerControl();
  $('sampleCh0Btn').addEventListener('click', () => run(() => ctrl(CTRL.FORCE_SAMPLE, 0)));
  $('sampleCh1Btn').addEventListener('click', () => run(() => ctrl(CTRL.FORCE_SAMPLE, 1)));
  $('resetBtn').addEventListener('click', () => run(resetBySmp));
  $('imageStateBtn').addEventListener('click', () => run(imageState));
  $('otaChooseFileBtn').addEventListener('click', () => $('otaFile').click());
  $('otaUploadBtn').addEventListener('click', () => run(uploadOta));
  $('clearLogBtn').addEventListener('click', () => { logView.textContent = ''; });
  $('clearSamplesBtn').addEventListener('click', () => {
    state.samples = [];
    $('sampleCount').textContent = '0 个采样';
    $('latestSample').textContent = '最新值：--';
    drawSamples();
    updateScopeBleStatus();
    drawScopeMonitor();
  });
  for (const button of document.querySelectorAll('.segment')) {
    button.addEventListener('click', () => setMode(button.dataset.mode));
  }
  $('regTarget').addEventListener('change', () => {
    $('regWidth').value = $('regTarget').value === '5' ? '4' : '2';
  });
  $('otaFile').addEventListener('change', async (event) => {
    const file = event.target.files[0];
    if (!file) return;
    try {
      const image = await readOtaFile(file);
      state.otaBytes = image.bytes;
      state.otaName = image.name;
      state.otaInfo = image.info;
      state.otaSourceModifiedMs = image.sourceModifiedMs || 0;
      const versionLabel = otaVersionLabel(image.info);
      $('otaFileName').textContent = image.name;
      $('otaFileSize').textContent = `${formatBytes(image.bytes.length)} / ${versionLabel}`;
      setOtaProgress(0, image.bytes.length, `已就绪：${versionLabel}`);
      log(`OTA 镜像已加载：${image.name}，${formatBytes(image.bytes.length)}，${versionLabel}，选择时间 ${formatTimestamp(state.otaSourceModifiedMs)}`);
    } catch (error) {
      $('otaProgressText').textContent = `加载失败：${error.message}`;
      log(`OTA 加载失败：${error.message}`);
    }
  });
  window.addEventListener('resize', () => {
    drawSamples();
    drawScopeMonitor();
  });
  document.addEventListener('fullscreenchange', updateScopeFullscreenButton);
  window.addEventListener('beforeunload', () => {
    state.scope.connectionWanted = false;
    clearTimeout(state.scope.reconnectTimer);
    clearInterval(state.scope.heartbeatTimer);
    state.scope.socket?.close();
    closeVideoDecoder();
  });
  drawSamples();
  drawScopeMonitor();
  syncScopeControls();
  renderGeneratorPreview();
  localizeDocumentText();
}

let activeConsoleActions = 0;

async function run(task) {
  if (state.instrumentsOffBusy) return;
  if (window.generatorSweepControls?.running?.()) {
    log(scopeSettingsText('脉冲边界扫描正在运行，请先停止扫描。', 'Pulse boundary sweep is running. Stop it before manual actions.'));
    return;
  }
  if (window.quietNoiseControls?.running?.()) {
    log(scopeSettingsText('静态噪声采集中，请先停止后操作。', 'Quiet-input noise capture is running. Stop it before manual actions.'));
    return;
  }
  if (window.t06BaselineControls?.running() || window.t06BaselineAPI?.batchOwned()
    || window.t06BatchControls?.running?.() || window.t06PgaCompareControls?.running?.()) {
    log(scopeSettingsText('T06 自动化正在运行，请暂停后操作。', 'T06 automation is running. Pause it before using manual actions.'));
    return;
  }
  activeConsoleActions += 1;
  window.t06BaselineControls?.syncControls();
  window.quietNoiseControls?.syncControls?.();
  try {
    await task();
  } catch (error) {
    log(`错误：${webBluetoothHint(error)}`);
  } finally {
    activeConsoleActions -= 1;
    window.t06BaselineControls?.syncControls();
    window.quietNoiseControls?.syncControls?.();
  }
}

bindUi();
