'use strict';

(() => {
  const panel = $('quietNoisePanel');
  if (!panel) return;
  const BUILD = '20261203-quiet-vdiff-mode';
  const SCOPE_STORAGE_KEY = 'sivy-asc-noise-scope-settings-v1';
  const gains = [0.5, 2 / 3, 0.8, 1, 4 / 3, 2, 8 / 3, 4, 0.25, 1 / 3, 0.4, 0.5, 2 / 3, 1, 4 / 3, 2];
  const text = (zh, en) => scopeSettingsText(zh, en);
  const number = (value, digits = 6) => Number.isFinite(value) ? value.toLocaleString(text('zh-CN', 'en-US'), { maximumFractionDigits: digits }) : '—';
  const connected = () => Boolean(state.server?.connected && state.chars.regReq);
  let active = null;
  let reading = false;
  let chipSnapshot = null;
  let lastSummary = null;
  let latestBlock = null;
  let lastExpectedCommonMode = null;
  let wallMilliseconds = 0;
  let lastMeasurementMode = 'events';
  let lastInputCondition = 'small-signal';
  let lastVoutSamplePd = 1;
  let uiMeasurementMode = 'vout';
  let monitorApplied = null;
  let status = { zh: '', en: '' };
  let scopeStatus = { zh: '', en: '', level: 'idle' };
  let pgaProgress = null;
  let pgaRestoration = null;
  let vdiffRecords = [];
  const channel3Settings = { events: { scale: '1', offset: '-2.6', probe: '10' }, vout: { scale: '1', offset: '0', probe: '10' }, working: { scale: '1', offset: '-2.6', probe: '10' } };
  const signals = ['P', 'N', 'UP', 'DP'];
  const fields = signals.map((suffix, i) => {
    const channel = i + 1;
    const prefix = 'quietNoiseCh' + channel;
    const row = document.createElement('tr');
    row.innerHTML = '<th id="' + prefix + 'Label"></th><td><select id="' + prefix + 'Probe"><option value="1">×1</option><option value="10" selected>×10</option></select></td>'
      + '<td><input id="' + prefix + 'Scale" type="number" min="0.000001" step="any" value="' + (channel <= 2 ? '0.1' : '1') + '"></td>'
      + '<td><input id="' + prefix + 'Offset" type="number" step="any" value="' + (channel <= 2 ? '-2.7' : channel === 3 ? '0' : '-2.6') + '"></td>';
    $('quietNoiseScopeChannels').appendChild(row);
    return { channel, prefix, row };
  });
  const labels = Array.from(document.querySelectorAll('[data-noise-en]'), node => ({ node, zh: node.textContent, en: node.dataset.noiseEn }));
  const quietVdiffMode = () => $('quietNoiseMode').value === 'quiet-vout';
  const measurementMode = () => quietVdiffMode() ? 'vout' : ['vout', 'working'].includes($('quietNoiseMode').value) ? $('quietNoiseMode').value : 'events';
  const inputCondition = () => quietVdiffMode() ? 'quiet' : measurementMode() === 'vout' ? 'periodic-input'
    : $('quietNoiseInputCondition').value === 'quiet' ? 'quiet' : 'periodic-input';
  const voutSamplePd = () => 1;
  const captureFields = () => fields.filter(({ channel }) => measurementMode() !== 'vout' || channel <= 3);

  function rememberScopeSettings() {
    channel3Settings[measurementMode()] = { scale: $('quietNoiseCh3Scale').value, offset: $('quietNoiseCh3Offset').value,
      probe: $('quietNoiseCh3Probe').value };
    const saved = { timebaseMs: $('quietNoiseTimebaseMs').value, channels: fields.map(({ prefix }) => ({ scale: $(prefix + 'Scale').value,
      offset: $(prefix + 'Offset').value, probe: $(prefix + 'Probe').value })), channel3Settings };
    try { localStorage.setItem(SCOPE_STORAGE_KEY, JSON.stringify(saved)); } catch (_) { /* Settings work without browser storage. */ }
  }
  function restoreScopeSettings() {
    try {
      const saved = JSON.parse(localStorage.getItem(SCOPE_STORAGE_KEY) || 'null');
      if (!saved || !Array.isArray(saved.channels) || saved.channels.length !== 4) return;
      const valid = entry => entry && Number.isFinite(Number(entry.scale)) && Number(entry.scale) > 0
        && Number(entry.scale) <= 1e6 && Number.isFinite(Number(entry.offset)) && Math.abs(Number(entry.offset)) <= 1e6
        && ['1', '10'].includes(String(entry.probe));
      if (!saved.channels.every(valid)) return;
      if (!['events', 'vout', 'working'].every(mode => valid(saved.channel3Settings?.[mode]))) return;
      fields.forEach(({ prefix }, i) => {
        $(prefix + 'Scale').value = saved.channels[i].scale;
        $(prefix + 'Offset').value = saved.channels[i].offset;
        $(prefix + 'Probe').value = saved.channels[i].probe;
      });
      Object.assign(channel3Settings, saved.channel3Settings);
      $('quietNoiseCh3Scale').value = channel3Settings.vout.scale;
      $('quietNoiseCh3Offset').value = channel3Settings.vout.offset;
      $('quietNoiseCh3Probe').value = channel3Settings.vout.probe;
      if (saved.timebaseMs != null && Number.isFinite(Number(saved.timebaseMs))
          && Number(saved.timebaseMs) >= .001 && Number(saved.timebaseMs) <= 100) {
        $('quietNoiseTimebaseMs').value = String(saved.timebaseMs);
      }
    } catch (_) { /* Invalid browser settings leave the initial form values. */ }
  }
  function setScopeStatus(zh, en, level = 'idle') {
    scopeStatus = { zh, en, level };
    $('quietNoiseScopeStatus').textContent = text(zh, en);
    $('quietNoiseScopeStatus').className = 'scope-settings-status ' + level;
    $('quietNoiseScopeStatus').hidden = !zh;
  }
  function scopeChannels() {
    return captureFields().map(({ channel, prefix }) => ({ channel,
      probeRatio: Number($(prefix + 'Probe').value),
      scaleVolts: requiredNumber(prefix + 'Scale', 0.000001, 1e6),
      offsetVolts: requiredNumber(prefix + 'Offset', -1e6, 1e6) }));
  }
  function applyNoiseScopeReadback(settings, expectedChannels) {
    if (!settings || !Array.isArray(settings.channels) || !Number.isFinite(settings.timebaseSeconds)
        || settings.timebaseSeconds <= 0) throw new Error(text('示波器设置回读不完整。', 'Incomplete scope setting readback.'));
    const readback = expectedChannels.map(channel => {
      const entries = settings.channels.filter(entry => entry.channel === channel);
      const entry = entries[0];
      if (entries.length !== 1 || !Number.isFinite(entry.scaleVolts) || entry.scaleVolts <= 0
          || !Number.isFinite(entry.offsetVolts) || ![1, 10].includes(entry.probeRatio)) {
        throw new Error(text('CH' + channel + ' 回读的量程、偏移或倍率无效。', 'Invalid scale, offset or probe ratio for CH' + channel + '.'));
      }
      return entry;
    });
    applyScopeSettingsReadback({ ...settings, channels: readback });
    $('quietNoiseTimebaseMs').value = String(Number((settings.timebaseSeconds * 1000).toPrecision(12)));
    updateDefaultWindow();
    for (const entry of readback) {
      const prefix = 'quietNoiseCh' + entry.channel;
      $(prefix + 'Scale').value = String(entry.scaleVolts);
      $(prefix + 'Offset').value = String(entry.offsetVolts);
      $(prefix + 'Probe').value = String(entry.probeRatio);
    }
    rememberScopeSettings();
  }
  async function updateNoiseScope(apply) {
    if (active || reading || peerBusy()) return;
    let channels, ip, timebaseSeconds;
    try {
      ip = normalizedScopeIp();
      channels = apply ? scopeChannels() : captureFields().map(({ channel }) => ({ channel }));
      if (apply) timebaseSeconds = requestedTimebase();
    } catch (error) { setScopeStatus(error.message, error.message, 'fail'); return; }
    reading = true; state.scope.settingsBusy = true; syncPeers();
    $('quietNoiseInputConfirmed').checked = false;
    setScopeStatus(apply ? '正在应用本表并回读示波器设置…' : '正在读取示波器当前设置…',
      apply ? 'Applying table settings and reading back the scope…' : 'Reading current scope settings…', 'running');
    let changed = 0;
    try {
      const warnings = [];
      if (apply) {
        const timing = await sendScopeSettingsCommand({ type: 'timebase', ip, port: DEFAULT_SCOPE_PORT, timebaseSeconds });
        applyNoiseScopeReadback(timing.settings, []);
        warnings.push(...(timing.mismatches || []));
        for (const channel of channels) {
          const response = await sendScopeSettingsCommand({ type: 'apply', ip, port: DEFAULT_SCOPE_PORT, ...channel });
          applyNoiseScopeReadback(response.settings, [channel.channel]);
          changed += 1;
          warnings.push(...(response.mismatches || []));
        }
      } else {
        const response = await sendScopeSettingsCommand({ type: 'read', ip, port: DEFAULT_SCOPE_PORT, includeProbeRatios: true });
        applyNoiseScopeReadback(response.settings, channels.map(entry => entry.channel));
      }
      $('quietNoiseScopeSettings').open = true;
      if (warnings.length) {
        const details = warnings.join(' · ');
        setScopeStatus('已显示仪器实际值，请核对档位。' + details, 'Actual instrument values are displayed. Check the available settings. ' + details, 'warn');
      } else {
        setScopeStatus(apply ? '本表设置已应用并回读。开始采集将使用这些数值。' : '已将示波器当前设置填入本表。开始采集将使用这些数值。',
          apply ? 'Table settings applied and verified. Start will use these values.' : 'Current scope settings copied into this table. Start will use these values.', 'pass');
      }
    } catch (error) {
      const detail = (apply && changed ? text('已回读 ' + changed + ' 路。', changed + ' channels verified. ') : '') + error.message;
      setScopeStatus('示波器设置未完成。' + detail + ' 请点击读取按钮确认实际设置。',
        'Scope setup incomplete. ' + detail + ' Read the scope settings to confirm actual values.', 'fail');
    } finally { reading = false; state.scope.settingsBusy = false; syncPeers(); }
  }

  function selectedChannel() {
    const n = Number($('quietNoiseChipChannel').value);
    if (!Number.isInteger(n) || n < 0 || n > 3) throw new Error(text('请选择 ASC CH0–CH3。', 'Select ASC CH0–CH3.'));
    return n;
  }
  function setStatus(zh, en, level = 'idle') {
    status = { zh, en };
    $('quietNoiseStatus').textContent = text(zh, en);
    $('quietNoiseStatus').className = 'scope-settings-status ' + level;
    $('quietNoiseStatus').hidden = !zh;
  }
  function peerBusy() {
    return state.scope.captureBusy || state.scope.settingsBusy || state.scope.thresholdBusy || state.scope.analogBusy
      || state.autoTest.running || state.instrumentsOffBusy || state.supply.busy || activeConsoleActions > 0
      || $('generatorStatus').classList.contains('running') || window.t06BaselineControls?.running?.()
      || window.t06BaselineAPI?.batchOwned?.() || window.t06BatchControls?.running?.() || window.t06PgaCompareControls?.running?.();
  }
  function syncPeers() {
    syncScopeSettingsControls(); syncAutomationControls(); syncSupplyControls();
    window.t06BaselineControls?.syncControls?.(); window.t06BatchControls?.syncControls?.(); window.t06PgaCompareControls?.syncControls?.();
    syncControls();
  }
  function syncControls() {
    if (active && !connected() && !active.stopReason) {
      active.stopReason = text('芯片 BLE 已断开', 'Chip BLE disconnected');
      setStatus('芯片 BLE 已断开；当前记录保存后停止，已保存原件保留。', 'Chip BLE disconnected; stopping after the current block. Saved originals are retained.', 'warn');
    }
    const ownBusy = Boolean(active) || reading;
    const otherBusy = !ownBusy && peerBusy();
    const chipReady = connected();
    const confirmed = $('quietNoiseInputConfirmed').checked;
    const chipHelp = active ? '' : reading ? text('正在读取或应用设置。', 'Reading or applying settings.')
      : otherBusy ? text('其他测试或仪器操作正在占用设备，请等待结束。', 'Another test or instrument operation is using the equipment.')
        : !chipReady ? text('请先用页首的“连接设备”连接芯片蓝牙。', 'Use Connect at the top of the page to connect chip BLE.') : '';
    for (const field of panel.querySelectorAll('input, select')) field.disabled = ownBusy;
    $('quietNoiseBlocks').disabled = ownBusy || quietVdiffMode();
    $('quietNoiseInputCondition').disabled = ownBusy || quietVdiffMode();
    $('quietNoiseVoutSamplePd').disabled = true;
    $('quietNoiseReadChip').disabled = ownBusy || otherBusy || !chipReady;
    $('quietNoiseStart').disabled = ownBusy || otherBusy || !chipReady || !confirmed;
    $('quietNoisePgaStart').disabled = ownBusy || otherBusy || !chipReady || !confirmed || measurementMode() !== 'vout' || quietVdiffMode();
    $('quietNoiseStop').disabled = !active || Boolean(active.stopReason);
    $('quietNoiseStop').hidden = !active;
    $('quietNoiseApplyMonitor').disabled = ownBusy || otherBusy || !chipReady;
    $('quietNoiseReadScope').disabled = ownBusy || otherBusy;
    $('quietNoiseApplyScope').disabled = ownBusy || otherBusy;
    $('quietNoiseStartHelp').textContent = active ? '' : chipHelp || (!confirmed ? text('核对输入和探头后，勾选上方确认框即可开始。', 'Check the input and probes, then select the confirmation above to start.') : '');
    $('quietNoiseStartHelp').hidden = !$('quietNoiseStartHelp').textContent;
    panel.setAttribute('aria-busy', String(ownBusy));
  }
  function requiredNumber(id, minimum, maximum, integer = false) {
    const field = $(id);
    const value = field.value.trim() ? field.valueAsNumber : NaN;
    if (!Number.isFinite(value) || value < minimum || value > maximum || (integer && !Number.isInteger(value))) {
      const details = field.closest('details');
      if (details) details.open = true;
      field.focus();
      throw new Error(text('请检查测量参数：', 'Check measurement parameter: ') + (field.closest('label')?.querySelector('span')?.textContent || id));
    }
    return value;
  }
  function requestedTimebase() {
    return requiredNumber('quietNoiseTimebaseMs', .001, inputCondition() === 'quiet' ? 1 : 100) / 1000;
  }
  function plan(blocksId = 'quietNoiseBlocks') {
    const blocks = quietVdiffMode() ? 1 : requiredNumber(blocksId, 1, 200, true);
    const mode = measurementMode();
    const condition = inputCondition();
    const windowSeconds = requestedTimebase() * 10;
    if (mode === 'working' && condition === 'quiet') throw new Error(text('重构测试需要外部周期输入。', 'Reconstruction requires an external periodic input.'));
    const common = { blocks, windowSeconds, measurementMode: mode, inputCondition: condition };
    if (condition !== 'quiet') {
      common.inputFrequencyHz = requiredNumber('quietNoiseInputFrequency', 1, 1e6);
      if ($('quietNoiseInputAmplitude').value.trim()) common.inputAmplitudeVpp = requiredNumber('quietNoiseInputAmplitude', 0.000001, 20);
    }
    if (mode === 'vout') return { ...common, voutSamplePd: voutSamplePd() };
    const minimumPulseWidthSeconds = requiredNumber('quietNoisePulseWidthNs', 1, 1e6) * 1e-9;
    const minimumPointsPerPulse = requiredNumber('quietNoisePointsPerPulse', 2, 100, true);
    const eventHighVolts = requiredNumber('quietNoiseEventHigh', -1000, 1000);
    const eventLowVolts = requiredNumber('quietNoiseEventLow', -1000, 1000);
    if (eventLowVolts >= eventHighVolts) throw new Error(text('重新就绪判据必须低于上升判据。', 'The re-arm threshold must be below the rising threshold.'));
    const result = { ...common, eventHighVolts, eventLowVolts, minimumPulseWidthSeconds, minimumPointsPerPulse };
    if (mode === 'working') {
      result.stepSource = $('quietNoiseStepSource').value === 'preset' ? 'preset' : 'nominal';
      if (result.stepSource === 'preset') {
        result.upStepMillivolts = requiredNumber('quietNoiseUpStep', 0.000001, 1e6);
        result.downStepMillivolts = requiredNumber('quietNoiseDownStep', 0.000001, 1e6);
      }
    }
    return result;
  }
  function renderPlan() {
    updateDefaultWindow();
    if (quietVdiffMode()) $('quietNoiseBlocks').value = '1';
    const blocks = Number($('quietNoiseBlocks').value), ms = Number($('quietNoiseWindowMs').value);
    const width = Number($('quietNoisePulseWidthNs').value), points = Number($('quietNoisePointsPerPulse').value);
    const mode = measurementMode(), vout = mode === 'vout', working = mode === 'working', small = inputCondition() !== 'quiet';
    $('quietNoiseInputConditionField').hidden = false;
    if (quietVdiffMode()) $('quietNoiseInputCondition').value = 'quiet';
    else if (vout || working) $('quietNoiseInputCondition').value = 'periodic-input';
    $('quietNoiseAmplitudeField').hidden = !small;
    $('quietNoiseQuietCommonModeField').hidden = !quietVdiffMode();
    $('quietNoiseQuietNote').hidden = !quietVdiffMode();
    $('quietNoiseQuietNote').textContent = text('保持已经实现的稳定零差分，填写实际共模；无需设为 2.7 V。仍接 P/N/VOUT 三路，程序自动设置监控模式 T_SAMP_PD=1。只采 1 条，不切换 PGA；结果为 VDIFF 均值、去直流后的交流 RMS 和峰峰值，不计算周期散布、记录间漂移或零输入脉冲。时基沿用本表（本模式最多 1 ms/div），不自动改变。',
      'Keep the stable zero differential input and enter its measured common mode; 2.7 V is not required. Keep P/N/VOUT connected. Monitor mode T_SAMP_PD=1 is automatic. Capture one record without switching PGA. Report VDIFF mean, mean-removed AC RMS and Vpp; no periodic scatter, between-record drift or zero-input pulse counts. The displayed timebase is preserved (maximum 1 ms/div).');
    $('quietNoiseTriggerLabel').textContent = text('示波器 CH1 触发电平（V，不设置共模）', 'Scope CH1 trigger level (V; does not set common mode)');
    $('quietNoisePgaControls').hidden = !vout || quietVdiffMode();
    $('quietNoisePgaStart').hidden = !vout || quietVdiffMode();
    $('quietNoisePgaPlan').textContent = text('计划 16 档 × 每档 ', 'Plan: 16 gains × ')
      + number(Number($('quietNoisePgaBlocks').value), 0) + text(' 条 × 每条 ', ' records × ') + number(ms) + ' ms'
      + text('；切档等待 ', '; settling ') + number(Number($('quietNoisePgaSettle').value)) + text(' 秒。整轮一个文件夹，完成后统一压缩。', ' s. One folder per batch; archive only after completion.');
    $('quietNoiseWindowMs').max = small ? '1000' : '10';
    $('quietNoiseTimebaseMs').max = small ? '100' : '1';
    $('quietNoisePlan').textContent = text('计划 ', 'Plan: ') + number(blocks, 0) + text(' 条 × ', ' blocks × ') + number(ms) + ' ms. '
      + (vout ? text('保存 P/N/VOUT 三路；不统计脉冲。', 'Save P/N/VOUT; no pulse counts.') : text('保存 P/N/UP/DOWN 四路；脉冲采样目标至少 ', 'Save P/N/UP/DOWN; target pulse sampling ≥ ') + number(points / (width * 1e-9) / 1e6) + ' MSa/s. ')
      + (working ? text('按填写的频率比较至少3个完整周期；周期或事件不够时保留RAW并说明原因。', 'Compare at least 3 complete periods at the entered frequency; insufficient cycles or events retain RAW with an explanation.') : '')
      + text(' 实际时间与采样率以保存的RAW为准，转存空隙不计入观察。', ' Actual duration/rate come from RAW; transfer gaps are unobserved.');
    if (small) {
      const cycles = ms * Number($('quietNoiseInputFrequency').value) / 1000;
      $('quietNoisePlan').textContent += text(' 按填写频率，本条目标约 ', ' At the entered frequency, each requested block covers about ') + number(cycles, 2) + text(' 周期；每周期变化需至少3个完整周期。', ' periods; cycle variation requires at least 3 complete periods.');
    }
    const channel = Number($('quietNoiseChipChannel').value);
    fields.forEach(({ channel: scopeChannel, prefix, row }, i) => {
      row.hidden = vout && scopeChannel === 4;
      $(prefix + 'Label').textContent = 'CH' + scopeChannel + ' · ' + (vout && scopeChannel === 3 ? 'VOUT / VDIFF' : 'AIN' + channel + signals[i]);
    });
    for (const node of panel.querySelectorAll('[data-quiet-events]')) node.hidden = vout;
    $('quietNoiseVoutStateField').hidden = !vout;
    const needsNormalSampling = chipSnapshot && (chipSnapshot.glbCtrl1 & 0xba00) !== 0;
    $('quietNoiseMonitorLink').hidden = !vout && !working && !needsNormalSampling;
    $('quietNoiseFrequencyField').hidden = !small;
    $('quietNoiseDecoderSettings').hidden = !working;
    $('quietNoisePresetFields').hidden = $('quietNoiseStepSource').value !== 'preset';
    const quietOption = $('quietNoiseInputCondition').querySelector('[value="quiet"]');
    quietOption.disabled = !quietVdiffMode() && (vout || working);
    quietOption.hidden = !quietVdiffMode() && (vout || working);
    $('quietNoiseInputCondition').querySelector('[value="periodic-input"]').hidden = quietVdiffMode();
    const continuous = vout && voutSamplePd() === 1;
    $('quietNoiseApplyMonitor').textContent = vout
      ? text('立即设置监控模式并回读', 'Set monitor mode and read back now')
      : text('恢复正常采样并回读', 'Restore normal sampling and read back');
    $('quietNoiseIntro').textContent = quietVdiffMode() ? text('在稳定零差分输入下只采 1 条 P/N/VDIFF，查看电压噪声波动；保留当前 PGA，不进行 PGA 对比。', 'Capture one P/N/VDIFF record at stable zero differential input to inspect voltage fluctuations. Keep the current PGA; no PGA comparison.') : working ? text('用 UP/DOWN 重构输入，与实测 P−N 比较误差和重复性。', 'Reconstruct the input from UP/DOWN and compare it with measured P−N for error and repeatability.') : vout ? text('输入由你提供，例如 1 Vpp、1 kHz；记录不同 PGA 下从 VOUT 读出的 VDIFF 工作波形，每档默认采 3 次。无需让 P、N 相等，也不要求固定到 2.7 V。', 'Supply the input yourself, for example 1 Vpp at 1 kHz. Capture VDIFF from VOUT at each PGA gain, three records per gain by default. P and N need not be equal or fixed to 2.7 V.') : text('同时记录 P−N 与 UP/DOWN。只有在安静直流输入下，才用计数观察背景事件。', 'Record P−N and UP/DOWN together. Use event counts to observe background events with a quiet DC input.');
    $('quietNoiseConfirmText').textContent = small ? text('我已自行设置输入信号，核对接线、探头倍率和输入工作范围；网页不改信号源。', 'I set the external input and checked wiring, probe ratios and the operating input range. The page does not change the generator.') : text('我已让P/N处于相同且合法的安静共模，核对接线和探头倍率；没有短接两个有源输出。', 'I held P/N at the same legal quiet common mode and checked wiring/probe ratios without shorting active outputs.');
    const wiring = 'CH1 → AIN' + channel + 'P · CH2 → AIN' + channel + 'N · ' + (vout ? 'CH3 → VOUT' : 'CH3 → AIN' + channel + 'UP · CH4 → AIN' + channel + 'DP');
    $('quietNoiseWiring').textContent = text('示波器接线　', 'Scope wiring  ') + wiring + (vout
      ? text('。新版板 VOUT 测试钩为 U12，地夹接确认过的 AGND。CH4 留空。', '. VOUT is test hook U12 on the current board revision. Connect the grounds to verified AGND. Leave CH4 unused.')
      : text('（DOWN）。', ' (DOWN).'));
    $('quietNoiseVoutSetup').textContent = vout
      ? text('开始采集会自动设置 ASC CH' + channel + ' → VOUT、T_SAMP_PD=1，并回读确认监控模式；也可用下方按钮提前应用。', 'Capture automatically sets ASC CH' + channel + ' → VOUT and T_SAMP_PD=1, then verifies monitor mode. The button below can apply it in advance. ')
        + text('示波器 CH3 的量程在“采集参数与探头倍率”里调。', 'Set the scope CH3 scale under Acquisition settings and probe ratios.')
      : text('从手动 VOUT 诊断切回来时，用此按钮关闭 VOUT 并恢复芯片正常采样（T_SAMP_PD=0）。', 'Use this after manual VOUT diagnostics to turn off VOUT and restore normal chip sampling (T_SAMP_PD=0).');
    $('quietNoiseResultNote').textContent = working ? text('RMSE包含阈值偏差、重构台阶、时序与测量波动；周期散布还包含源和时基变化，不单独归因芯片噪声。步长全程固定，只在首事件处用输入初始化一次，不逐周期对齐优化。', 'RMSE includes threshold bias, reconstruction steps, timing and measurement fluctuations. Cycle scatter also includes source/timebase variation; it is not isolated chip noise. Steps remain fixed with one reference initialization at the first event; no per-cycle alignment optimization.') : vout ? text('本轮比较 VDIFF 工作波形、幅度和重复性。RMS、峰峰值与周期散布用于描述波形，不自动判定哪档更好。', 'Compare VDIFF working waveforms, amplitude and repeatability. RMS, Vpp and periodic scatter describe waveforms; they do not automatically rank PGA quality.') : small ? text('有输入时的脉冲按实际事件报告，交流RMS包含输入信号本身。', 'With an input present, pulses are actual responses and AC RMS includes that input.') : text('结果仅描述保存窗口内的观察率；窗口间有空隙。输入RMS包含测量链，不作芯片噪声扣除或SNR/ENOB换算。', 'Rates describe saved windows only, with transfer gaps. Input RMS includes the measurement chain; no chip-noise subtraction or SNR/ENOB calculation.');
    if (quietVdiffMode()) {
      $('quietNoiseResultNote').textContent = text('交流 RMS 为本条波形减去平均电压后的均方根；同时报告均值与峰峰值。结果包含输入源、监控通路、探头及示波器，不直接等于芯片本底噪声。单条记录不报告记录间漂移，也不测零输入脉冲。',
        'AC RMS is the record RMS after subtracting its mean. Mean and Vpp are also reported. Results include source, monitor, probes and scope, not isolated chip noise. A single record does not report between-record drift or zero-input pulses.');
    }
    renderNominalStep();
  }
  function renderNominalStep() {
    const chip = chipSnapshot;
    $('quietNoiseNominalStep').textContent = chip ? text('当前名义步长：UP和DOWN均为 ', 'Current nominal step: UP and DOWN both ') + number(8 * ((chip.ch1Ctrl >> 8) & 255) / gains[(chip.ch1Ctrl >> 2) & 15]) + text(' mV。名义阈值偏高/偏低会体现在重构误差中。', ' mV. Differences from the actual threshold remain visible in reconstruction error.') : text('先读取芯片设置，查看当前名义步长。', 'Read chip settings to see the nominal step.');
  }
  async function readRegister(register) {
    const response = await sendRegReq({ target: 1, op: REG.READ, width: 2, addr: register.addr, value: 0, mask: 0xffff });
    if (response.status !== REG.OK || !Number.isInteger(response.value) || response.value < 0 || response.value > 0xffff) throw new Error(text('芯片寄存器回读失败：', 'Chip register readback failed: ') + register.name);
    return response.value;
  }
  async function snapshot(channel) {
    if (!connected()) throw new Error(text('请先连接芯片 BLE。', 'Connect chip BLE first.'));
    const chip = { chipChannel: channel, ch1Ctrl: await readRegister(CHANNEL_REGISTERS[channel][0]), glbCtrl0: await readRegister(ANALOG_MONITOR_REGISTERS[0]), glbCtrl1: await readRegister(ANALOG_MONITOR_REGISTERS[1]), pwCtrl: await readRegister(POWER_CONTROL_REGISTER) };
    if (!connected()) throw new Error(text('芯片 BLE 已断开。', 'Chip BLE disconnected.'));
    chipSnapshot = chip;
    renderSnapshot();
    renderPlan();
    return chip;
  }
  function verifyChipSnapshot(chip, settings) {
    const tout = (chip.glbCtrl0 >>> 13) & 7, pd = (chip.glbCtrl1 >>> 11) & 1;
    const vout = settings.measurementMode === 'vout';
    const requestedPd = vout ? settings.voutSamplePd : 0;
    const fix = vout ? requestedPd === 1 ? text('请点“设置连续 VOUT 并回读”。', 'Click Set continuous VOUT and read back.') : text('请点“设置 VOUT 并回读”。', 'Click Set VOUT and read back.')
      : text('请点“恢复正常采样并回读”。', 'Click Restore normal sampling and read back.');
    if (!(chip.ch1Ctrl & 1)) throw new Error(text('被测 ASC 通道未使能。请到“ASC 四通道寄存器配置”启用所选通道。', 'Enable the selected ASC channel in the four-channel register settings.'));
    if (vout && tout !== chip.chipChannel + 4) {
      const actual = tout >= 4 ? 'ASC CH' + (tout - 4) : text('关闭', 'off');
      const registerValue = 'TOUT_SEL=' + tout.toString(2).padStart(3, '0') + 'b';
      throw new Error(text('本轮要测ASC CH' + chip.chipChannel + '，当前 VOUT ' + registerValue + '（' + actual + '）。', 'The selected channel is ASC CH' + chip.chipChannel + '. Current VOUT is ' + registerValue + ' (' + actual + '). ') + fix);
    }
    if (pd !== requestedPd) throw new Error(text('T_SAMP_PD 与要求状态不一致。当前为 ' + pd + '，所选模式要求 ' + requestedPd + '。', 'Current T_SAMP_PD is ' + pd + '. The selected mode requires ' + requestedPd + '. ') + fix);
    if (chip.glbCtrl1 & 0xb200) throw new Error(text('温度输出或校准/旁路仍开启。', 'Temperature output or calibration/bypass remains active. ') + fix);
    if (settings.measurementMode === 'working' && settings.stepSource === 'nominal' && ((chip.ch1Ctrl >> 8) & 255) === 0) {
      throw new Error(text('阈值码 00 的名义步长为 0。请改用独立标定的固定步长，或选择输入波动与事件计数。', 'Nominal step at threshold code 00 is zero. Choose independently calibrated steps or switch to input and event counts.'));
    }
  }
  function renderSnapshot() {
    renderNominalStep();
    if (!chipSnapshot) {
      $('quietNoiseChipSnapshot').textContent = text('点击开始时也会自动回读当前阈值、PGA、VRH 和偏置。', 'Start also reads the current threshold, PGA, VRH and bias automatically.');
      return;
    }
    const chip = chipSnapshot, code = (chip.ch1Ctrl >> 8) & 0xff, gainCode = (chip.ch1Ctrl >> 2) & 15;
    const gain = gains[gainCode], vrh = (chip.glbCtrl0 >> 11) & 3;
    const names = text(['内部默认', '内部01', '外部输入', '内部参考输出'], ['Internal default', 'Internal01', 'External input', 'Internal output']);
    const powers = POWER_CONTROL_REGISTER.fields.map(field => field.name + ' ' + (((chip.pwCtrl >> field.shift) & 7) + 1) * 25 + '%');
    $('quietNoiseChipSnapshot').textContent = 'ASC CH' + chip.chipChannel + ' · ' + text('阈值码', 'Threshold code') + ' 0x' + code.toString(16).toUpperCase().padStart(2, '0')
      + ' · ' + text('软件名义', 'Software nominal') + ' ' + number(8 * code) + ' mV / ' + text('输入折算名义', 'nominal input-referred') + ' ' + number(8 * code / gain) + ' mV'
      + ' · PGA ' + gainCode + ' (' + number(gain, 3) + '×) · VRH ' + vrh + ' ' + names[vrh] + ' · ' + powers.join(' / ')
      + ' · TOUT_SEL=' + ((chip.glbCtrl0 >>> 13) & 7).toString(2).padStart(3, '0') + 'b · T_SAMP_PD=' + ((chip.glbCtrl1 >>> 11) & 1)
      + ' · ' + text('仅回读，不等于实测阈值或功耗', 'Readback only; not measured threshold or power');
  }
  async function inspectChip() {
    if (active || reading || peerBusy()) return;
    reading = true; state.scope.thresholdBusy = true; syncPeers();
    try {
      await snapshot(selectedChannel());
      setStatus('当前芯片设置已回读；核对实际输入和接线，勾选确认后可开始。没有写入芯片。', 'Current settings read. Check actual input and wiring, then confirm and start. No chip register was written.', 'pass');
    } catch (error) { setStatus('读取当前设置失败：' + error.message, 'Current-setting read failed: ' + error.message, 'fail'); }
    finally { reading = false; state.scope.thresholdBusy = false; syncPeers(); }
  }
  function renderSummary(summary = lastSummary) {
    if (!summary) return;
    lastSummary = summary;
    $('quietNoiseResult').hidden = false;
    const signalBody = $('quietNoiseSignalResults'); signalBody.replaceChildren();
    const mode = summary.measurementMode ?? active?.settings.measurementMode ?? lastMeasurementMode;
    const vout = mode === 'vout', working = mode === 'working';
    const small = (summary.inputCondition ?? active?.settings.inputCondition ?? lastInputCondition) !== 'quiet';
    const quietResult = $('quietNoiseQuietResult');
    quietResult.hidden = !vout || small;
    if (vout && !small) {
      const metric = summary.signals?.vout || {};
      const within = metric.withinBlockAcRmsVolts ?? metric.acRmsVolts;
      quietResult.textContent = text('零差分 VDIFF：均值 ', 'Zero differential VDIFF: mean ') + number(metric.meanVolts)
        + text(' V；交流 RMS ', ' V; AC RMS ') + number(within * 1000)
        + text(' mV；原始峰峰值 ', ' mV; raw Vpp ') + number(metric.rawVppVolts * 1000) + ' mV。'
        + text(' 实测 P−N 均值 ', ' Measured P−N mean ') + number(summary.signals?.differential?.meanVolts * 1000) + ' mV。'
        + text('只采 1 条，保留当前 PGA；不计算周期散布或记录间漂移，也不统计 UP/DOWN。结果包含整条测量链的影响。', 'One record at the current PGA; no periodic scatter, between-record drift or UP/DOWN counting. Results include the full measurement chain.');
    }
    const labels = { vp: 'VP', vn: 'VN', differential: 'VP−VN', commonMode: '(VP+VN)/2', vout: 'VOUT / VDIFF' };
    for (const key of (vout ? ['vp', 'vn', 'differential', 'commonMode', 'vout'] : ['vp', 'vn', 'differential', 'commonMode'])) {
      const metric = summary.signals?.[key]; if (!metric) continue;
      const row = document.createElement('tr');
      for (const value of [labels[key], number(metric.meanVolts), number(metric.acRmsVolts * 1000), number(metric.rawVppVolts * 1000)]) { const cell = document.createElement('td'); cell.textContent = value; row.appendChild(cell); }
      signalBody.appendChild(row);
    }
    const eventBody = $('quietNoiseEventResults'); eventBody.replaceChildren();
    $('quietNoiseEventTable').hidden = vout;
    for (const direction of (vout ? [] : ['up', 'down'])) {
      const metric = summary[direction]; if (!metric) continue;
      const row = document.createElement('tr');
      const rate = metric.ratePerSecond == null ? text('不可可靠报告', 'Not reliable') : number(metric.ratePerSecond, 3);
      for (const value of [direction.toUpperCase(), number(metric.eventCount, 0), number(metric.qualifiedPulseCount, 0) + ' / ' + number(metric.shortPulseCount, 0), rate]) { const cell = document.createElement('td'); cell.textContent = value; row.appendChild(cell); }
      eventBody.appendChild(row);
    }
    const warnings = [vout ? text('VDIFF 为 VOUT 监控口实际采到的工作波形。', 'VDIFF is the operating waveform captured from the VOUT monitor. ')
      + (lastVoutSamplePd ? text('本轮为连续诊断，正常采样更新已暂停。', 'During continuous diagnostics, normal sampling updates are paused.')
        : text('正常采样时也可能看到事件更新或复位尖峰。', 'Normal sampling can also show event-update or reset spikes.'))
      : working ? text('重构误差包含阈值、量化台阶、时序和测量影响。', 'Reconstruction errors include threshold, quantization, timing and measurement effects.') : text('仅统计 AUTO 保存的离散窗口。窗口间的事件未知，触发选择可能影响观察率。', 'Only AUTO saved windows are observed. Events in transfer gaps are unknown, and trigger selection may affect the observed rate.')];
    if (small) warnings.push(text('保留了周期输入：表内交流RMS包含输入信号，UP/DOWN也可能由输入触发。', 'A periodic input is present: table AC RMS includes that signal and UP/DOWN can be input-driven.'));
    const reliable = summary.resolution?.rateReliable === true && ['up', 'down'].every(key => summary[key]?.ratePerSecond != null);
    if (!vout && !reliable) warnings.push(small ? text('采样/输出状态不足，事件计数与工作误差仅作诊断。', 'Sampling/output state is insufficient; event counts and working errors are diagnostic only.') : text('采样/输出状态不足以可靠给出背景事件率；候选计数仅作诊断。', 'Sampling/output state cannot support a reliable background-event rate; candidate counts are diagnostic only.'));
    const analysis = latestBlock?.analysis;
    if (analysis?.scopeModeNormal === false || summary.scopeModeNormal === false) warnings.push(text('示波器不是 Normal 采样模式，平均或高分辨率处理会影响波形与统计。', 'The scope is not in Normal acquisition; averaging or high-resolution processing affects waveforms and statistics.'));
    const flat = Object.entries(summary.signals || {}).filter(([, metric]) => metric.constant).map(([key]) => labels[key] || key);
    if (flat.length) warnings.push(text('完全平线：', 'Constant traces: ') + flat.join(', ') + text('。请核对连接、量程和仪器分辨率。', '. Check connections, scale and instrument resolution.'));
    const cm = summary.signals?.commonMode?.meanVolts;
    const expected = active?.expectedQuietCommonMode ?? lastExpectedCommonMode;
    if (inputCondition() === 'quiet' && Number.isFinite(cm) && Number.isFinite(expected)) warnings.push(text('实测共模与填写值相差 ', 'Measured common mode minus entered value: ') + number((cm - expected) * 1000, 3) + ' mV');
    $('quietNoiseReliability').textContent = warnings.join(' ');
    $('quietNoiseReliability').className = 'scope-settings-status warn';
    const voutRepeatability = $('quietNoiseVoutRepeatability');
    voutRepeatability.hidden = !vout || !small;
    if (vout && small) {
      const repeatability = summary.voutRepeatability || latestBlock?.analysis?.voutRepeatability || {};
      const ok = repeatability.status === 'available';
      voutRepeatability.textContent = (ok ? text('VDIFF每周期变化：', 'VDIFF cycle-to-cycle variation: ') + number(repeatability.withinPhaseRmsVolts * 1000) + ' mV RMS. ' : text('VDIFF每周期变化暂不可算：', 'VDIFF cycle-to-cycle variation is unavailable: ') + simpleReason(repeatability.reason))
        + text(' 实测共模 ', ' Measured common mode ') + number(cm) + ' V · P−N Vpp ' + number(summary.signals?.differential?.rawVppVolts * 1000) + ' mV. '
        + text('按填写频率描述周期间重复性；结合各次波形一起看，不自动排序 PGA 优劣。', 'Describes cycle repeatability at the entered frequency. Review it with the captured waveforms; PGA quality is not ranked automatically.');
      if (repeatability.measurementQualified === false) voutRepeatability.textContent += text(' 仅诊断：采样分辨率或Normal采集条件不足。', ' Diagnostic only: sampling resolution or Normal-acquisition conditions are insufficient.');
      voutRepeatability.className = 'scope-settings-status ' + (ok && repeatability.measurementQualified !== false ? 'pass' : 'warn');
    }
    renderWorking(summary, working);
    renderTiming();
  }
  function simpleReason(reason) {
    const value = String(reason || '');
    if (/no.*(?:rising|event|pulse)|(?:event|pulse).*not.*(?:observed|found)/i.test(value)) return text('这段没有看到脉冲，暂时算不了重构；源数据已保存。', 'No pulses were observed, so reconstruction is unavailable; RAW is saved.');
    if (/128.*sample|samples.*128/i.test(value)) return text('每周期真实采样点不足，先提高采样率或降低输入频率。', 'Too few real samples per period; increase sample rate or lower input frequency.');
    if (/no resolved|constant|periodic working input is not established/i.test(value)) return text('当前量程未分辨出变化，不能认定噪声为零；请核对输入和量程。', 'No variation was resolved at this scale; this is not zero noise. Check the input and scale.');
    if (/three|period.*(?:resolve|record)|individual.*block/i.test(value)) return text('单条记录未覆盖3个完整且采样足够的设定周期；可延长记录或核对填写频率。', 'No single block covers 3 complete, sufficiently sampled declared periods; lengthen the record or check the entered frequency.');
    return text('本段暂不满足分析条件，源数据已保存；详细原因保存在analysis.json。', 'Analysis conditions were not met; RAW and the detailed reason in analysis.json are saved.');
  }
  function renderWorking(summary, show) {
    $('quietNoiseWorkingResults').hidden = !show;
    if (!show) return;
    const metric = summary.working || {};
    const available = metric.status === 'available';
    const qualified = available && metric.measurementQualified !== false;
    $('quietNoiseWorkingStatus').textContent = available ? text('重构已计算。先看RMSE，再看每个周期的误差是否稳定。', 'Reconstruction computed. Check RMSE, then whether the error repeats consistently each period.') : simpleReason(metric.reason);
    if (available && !qualified) $('quietNoiseWorkingStatus').textContent += text(' 仅诊断：采样分辨率或Normal采集条件不足。', ' Diagnostic only: sampling resolution or Normal-acquisition conditions are insufficient.');
    $('quietNoiseWorkingStatus').className = 'scope-settings-status ' + (qualified ? 'pass' : 'warn');
    const body = $('quietNoiseWorkingMetrics'); body.replaceChildren();
    const periodic = metric.periodic || {};
    const rows = [
      [text('总重构误差 RMSE', 'Total reconstruction error RMSE'), available ? number(metric.rmseVolts * 1000) + ' mV' : '—', text('重构与实测P−N差多少；包括偏差和波动。', 'Difference from measured P−N, including bias and fluctuations.')],
      [text('平均误差', 'Mean error'), available ? number(metric.meanErrorVolts * 1000) + ' mV' : '—', text('正值表示平均偏高，负值表示平均偏低。', 'Positive means a high reconstruction bias; negative means low.')],
      [text('周期间误差散布（按填写频率）', 'Cycle-to-cycle error scatter (entered frequency)'), periodic.status === 'available' ? number(periodic.withinPhaseRmsVolts * 1000) + ' mV' : text('暂不可算', 'Unavailable'), periodic.status === 'available' ? text('同一相位每次差多少；含源、时基及事件变化。', 'Error variation at the same phase, including source, timebase and event variation.') : simpleReason(periodic.reason)],
      [text('覆盖的设定周期', 'Covered declared periods'), number(periodic.completeCycles, 0), text('按你填写的频率分窗；频率填错也会计入散布。', 'Periods use the entered frequency; a wrong frequency also increases scatter.')],
    ];
    for (const values of rows) {
      const row = document.createElement('tr');
      for (const value of values) { const cell = document.createElement('td'); cell.textContent = value; row.appendChild(cell); }
      body.appendChild(row);
    }
    $('quietNoiseWorkingDecoder').textContent = available ? text('重构固定步长：UP ', 'Fixed reconstruction steps: UP ') + number(metric.upStepVolts * 1000) + ' mV / DOWN ' + number(metric.downStepVolts * 1000) + ' mV · ' + (metric.stepSource === 'preset' ? text('独立预设值', 'independent preset') : text('芯片名义值', 'chip nominal')) + text('。仅在首事件处用实测输入初始化一次，不逐周期重新拟合。周期散布不是纯芯片噪声或SNR。', '. Measured input initializes the first event once; no per-cycle refitting. Cycle scatter is not intrinsic chip noise or SNR.') : '';
    const preview = latestBlock?.analysis?.working?.preview || metric.preview || [];
    renderWorkingPlot(preview);
  }
  function renderWorkingPlot(preview) {
    const host = $('quietNoiseWorkingPlot'); host.replaceChildren();
    const values = Array.isArray(preview) ? preview.filter(p => ['timeSeconds', 'referenceVolts', 'reconstructedVolts', 'errorVolts'].every(key => Number.isFinite(p[key]))) : [];
    host.hidden = values.length < 2;
    $('quietNoiseWorkingPlotNote').hidden = host.hidden;
    if (host.hidden) return;
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 840 370'); svg.style.width = '100%'; svg.style.minWidth = '480px';
    svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', text('实测输入与重构波形，以及重构误差', 'Measured input, reconstructed waveform and reconstruction error'));
    const add = (name, attrs, content) => { const n = document.createElementNS(ns, name); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v)); if (content != null) n.textContent = content; svg.appendChild(n); return n; };
    const t0 = values[0].timeSeconds, span = values[values.length - 1].timeSeconds - t0;
    if (!(span > 0)) { host.hidden = true; $('quietNoiseWorkingPlotNote').hidden = true; return; }
    let lo = Infinity, hi = -Infinity, errorMax = 0;
    for (const p of values) { lo = Math.min(lo, p.referenceVolts, p.reconstructedVolts); hi = Math.max(hi, p.referenceVolts, p.reconstructedVolts); errorMax = Math.max(errorMax, Math.abs(p.errorVolts)); }
    const pad = Math.max((hi - lo) * .08, 1e-6); lo -= pad; hi += pad; errorMax = Math.max(errorMax * 1.1, 1e-6);
    const x = t => 82 + 730 * (t - t0) / span, y = v => 202 - 158 * (v - lo) / (hi - lo), ey = v => 288 - 49 * v / errorMax;
    add('rect', { x: 0, y: 0, width: 840, height: 370, fill: '#fff' });
    for (const value of [lo, (hi + lo) / 2, hi]) { const yy = y(value); add('line', { x1: 82, y1: yy, x2: 812, y2: yy, stroke: '#dbe3ef' }); add('text', { x: 74, y: yy + 4, 'text-anchor': 'end', fill: '#334155', 'font-size': 12 }, number(value * 1000, 2)); }
    add('line', { x1: 82, y1: 288, x2: 812, y2: 288, stroke: '#cbd5e1' });
    add('text', { x: 82, y: 21, fill: '#2563eb', 'font-size': 13 }, text('蓝：实测P−N', 'Blue: measured P−N'));
    add('text', { x: 270, y: 21, fill: '#ea580c', 'font-size': 13 }, text('橙：UP/DOWN重构', 'Orange: UP/DOWN reconstruction'));
    add('text', { x: 15, y: 40, fill: '#334155', 'font-size': 12 }, 'mV');
    const line = key => values.map((p, i) => (i ? 'L' : 'M') + x(p.timeSeconds).toFixed(2) + ',' + y(p[key]).toFixed(2)).join(' ');
    add('path', { d: line('referenceVolts'), fill: 'none', stroke: '#2563eb', 'stroke-width': 1.7 });
    let steps = 'M' + x(values[0].timeSeconds).toFixed(2) + ',' + y(values[0].reconstructedVolts).toFixed(2);
    for (const p of values.slice(1)) steps += ' H' + x(p.timeSeconds).toFixed(2) + ' V' + y(p.reconstructedVolts).toFixed(2);
    add('path', { d: steps, fill: 'none', stroke: '#ea580c', 'stroke-width': 1.5 });
    add('text', { x: 82, y: 228, fill: '#475569', 'font-size': 13 }, text('重构−实测输入（mV）', 'Reconstructed − measured input (mV)'));
    for (const v of [-errorMax, 0, errorMax]) add('text', { x: 74, y: ey(v) + 4, 'text-anchor': 'end', fill: '#475569', 'font-size': 12 }, number(v * 1000, 2));
    add('path', { d: values.map((p, i) => (i ? 'L' : 'M') + x(p.timeSeconds).toFixed(2) + ',' + ey(p.errorVolts).toFixed(2)).join(' '), fill: 'none', stroke: '#64748b', 'stroke-width': 1.3 });
    for (const f of [0, .5, 1]) add('text', { x: 82 + 730 * f, y: 357, 'text-anchor': 'middle', fill: '#334155', 'font-size': 12 }, number(span * f * 1000, 3));
    add('text', { x: 810, y: 369, 'text-anchor': 'end', fill: '#334155', 'font-size': 12 }, text('距预览起点时间（ms）', 'Time from preview start (ms)'));
    host.appendChild(svg);
    $('quietNoiseWorkingPlotNote').textContent = text('最近一条记录的抽点预览；蓝线是实测输入，橙线是事件重构，下面灰线是两者的差。计算使用真实RAW，预览点数不代表新增采样。', 'Downsampled preview of the latest record: blue is measured input, orange is event reconstruction, gray is their difference. Metrics use real RAW; preview points are not extra acquired samples.');
  }
  function renderTiming() {
    $('quietNoiseTiming').hidden = !active && !lastSummary && !latestBlock;
    const elapsed = active ? (performance.now() - active.startedAt) / 1000 : wallMilliseconds / 1000;
    const obs = lastSummary?.timing?.observationDurationSeconds;
    const record = lastSummary?.timing?.recordDurationSeconds;
    const done = active?.completed ?? lastSummary?.blockCount ?? lastSummary?.timing?.blockCount ?? 0;
    const total = active?.settings.blocks;
    $('quietNoiseTiming').textContent = text('已保存 ', 'Saved ') + done + (total ? '/' + total : '') + text(' 条；累计有效采样时间 ', ' blocks; sampled observation time ')
      + (Number.isFinite(obs) ? number(obs * 1000) + ' ms' : text('待实际RAW确认', 'awaiting actual RAW'))
      + text('；记录时间合计 ', '; recorded duration ') + (Number.isFinite(record) ? number(record * 1000) + ' ms' : '—')
      + text('；总耗时 ', '; elapsed wall time ') + number(elapsed, 1) + text(' 秒。两者不能混为连续观察。', ' s. These do not mean continuous observation.');
    if (active?.pgaSweep) $('quietNoiseTiming').textContent = text('16 档任务：已完成 ', '16-gain batch: completed ')
      + (pgaProgress?.completedGains ?? 0) + '/16' + text(' 档。当前档：', ' gains. Current gain: ') + $('quietNoiseTiming').textContent;
    const interval = latestBlock?.window?.sampleIntervalSeconds ?? latestBlock?.analysis?.timing?.sampleIntervalSeconds;
    const points = latestBlock?.window?.pointsPerChannel ?? latestBlock?.analysis?.timing?.pointsPerChannel;
    if (Number.isFinite(interval) && interval > 0) $('quietNoiseTiming').textContent += text(' 最近一条：', ' Latest block: ') + number(1 / interval / 1e6, 3) + ' MSa/s · ' + number(interval * 1e9, 3) + ' ns/point · ' + number(points, 0) + text('真实点/通道。', ' real points/channel.');
  }
  function remember(message) {
    if (typeof message.savedPath === 'string' && message.savedPath) {
      $('quietNoiseSavedPath').hidden = false;
      $('quietNoiseSavedPath').textContent = text('源数据：', 'Original data: ') + message.savedPath;
    }
    if (active && Number.isInteger(message.completed)) active.completed = message.completed;
    if (message.pgaSweep && active?.pgaSweep) { pgaProgress = message.pgaSweep; renderPgaResults(); }
    if (message.block) {
      latestBlock = message.block;
      const preview = message.block.analysis?.vdiffPreview;
      if (preview?.points?.length) {
        const record = { index: message.block.index, preview };
        vdiffRecords = [...vdiffRecords.filter(entry => entry.index !== record.index), record];
      }
      renderVdiffWaveforms();
    }
    if (message.summary) renderSummary(message.summary);
    else renderTiming();
  }
  function renderPgaResults() {
    $('quietNoisePgaResults').hidden = !pgaProgress;
    const body = $('quietNoisePgaRows'); body.replaceChildren();
    if (!pgaProgress) { renderVdiffWaveforms(); return; }
    const rows = Array.isArray(pgaProgress.results) ? pgaProgress.results : [];
    for (let code = 0; code < 16; code += 1) {
      const result = rows.find(entry => entry.gainCode === code);
      const signal = result?.summary?.signals?.vout || result || {};
      const repeat = result?.summary?.voutRepeatability?.withinPhaseRmsVolts ?? result?.withinPhaseRmsVolts;
      const normal = result?.scopeModeNormal ?? result?.summary?.scopeModeNormal;
      const stateText = result?.status === 'complete' ? (normal === false ? text('已存（非 Normal）', 'Saved (non-Normal)') : text('已完成', 'Complete'))
        : pgaProgress.currentGainCode === code ? text('当前档', 'Current') : text('未采集', 'Not acquired');
      const mv = value => Number.isFinite(value) ? number(value * 1000) : '—';
      const row = document.createElement('tr');
      for (const value of ['0x' + code.toString(16).toUpperCase(), number(gains[code], 3) + '×',
        result ? String(result.completedBlocks) : '—', number(signal.meanVolts),
        mv(signal.withinBlockAcRmsVolts), mv(signal.betweenBlockMeanRmsVolts),
        mv(repeat), mv(signal.rawVppVolts), stateText]) {
        const cell = document.createElement('td'); cell.textContent = value; row.appendChild(cell);
      }
      body.appendChild(row);
    }
    renderVdiffWaveforms();
  }
  function renderVdiffWaveforms() {
    const host = $('quietNoisePgaWaveforms'); host.replaceChildren();
    if (measurementMode() !== 'vout') { host.hidden = true; return; }
    const groups = (pgaProgress?.results || []).map(row => ({ code: row.gainCode, records: row.blockResults || [] }));
    if (vdiffRecords.length && (!pgaProgress || pgaProgress.currentGainCode != null)) {
      const code = pgaProgress?.currentGainCode ?? null;
      if (!groups.some(group => group.code === code)) groups.push({ code, records: vdiffRecords });
    }
    const prepared = groups.map(group => ({ ...group, records: group.records.map(record => ({ ...record,
      points: (record.preview?.points || []).filter(point => Number.isFinite(point.timeSeconds) && Number.isFinite(point.volts))
    })).filter(record => record.points.length >= 2) })).filter(group => group.records.length);
    host.hidden = !prepared.length; if (host.hidden) return;
    const title = document.createElement('h3'); title.textContent = text('VDIFF 重复采集波形', 'Repeated VDIFF captures'); host.appendChild(title);
    const note = document.createElement('p'); note.className = 'scope-settings-note';
    note.textContent = text('每档各次波形按记录起点叠加，全部档位共用纵轴。预览保留真实 RAW 的极值抽点；完整数据见 CSV。不做相位、幅度拟合。', 'Records are overlaid from their first sample; all gains share one voltage axis. Preview uses extrema from real RAW; full data is in CSV. No phase or amplitude fitting.'); host.appendChild(note);
    let lo = Infinity, hi = -Infinity, span = 0;
    for (const group of prepared) for (const record of group.records) {
      const t0 = record.points[0].timeSeconds;
      for (const point of record.points) { lo = Math.min(lo, point.volts); hi = Math.max(hi, point.volts); span = Math.max(span, point.timeSeconds - t0); }
    }
    const padding = Math.max((hi - lo) * .08, .001); lo -= padding; hi += padding;
    if (!(span > 0)) { host.hidden = true; return; }
    const colors = ['#2563eb', '#ea580c', '#16a34a', '#9333ea'];
    const ns = 'http://www.w3.org/2000/svg';
    for (const group of prepared) {
      const section = document.createElement('div'); section.className = 'scope-settings';
      const heading = document.createElement('h4');
      heading.textContent = (group.code == null ? text('当前档', 'Current gain') : 'PGA 0x' + group.code.toString(16).toUpperCase() + ' · ' + number(gains[group.code], 3) + '×')
        + ' · ' + group.records.map(record => text('第 ', 'Record ') + record.index).join(' / '); section.appendChild(heading);
      const svg = document.createElementNS(ns, 'svg'); svg.setAttribute('viewBox', '0 0 840 260');
      svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', heading.textContent + ' VDIFF'); svg.style.width = '100%'; svg.style.maxHeight = '300px';
      const add = (tag, attributes, content) => { const node = document.createElementNS(ns, tag); for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value)); if (content != null) node.textContent = content; svg.appendChild(node); return node; };
      const x = value => 82 + 720 * value / span, y = value => 214 - 172 * (value - lo) / (hi - lo);
      add('rect', { x: 0, y: 0, width: 840, height: 260, fill: '#fff' });
      for (const level of [lo, (lo + hi) / 2, hi]) {
        add('line', { x1: 82, x2: 802, y1: y(level), y2: y(level), stroke: '#dbe3ef' });
        add('text', { x: 74, y: y(level) + 4, 'text-anchor': 'end', 'font-size': 12, fill: '#334155' }, number(level, 4) + ' V');
      }
      group.records.forEach((record, index) => {
        const color = colors[index % colors.length], t0 = record.points[0].timeSeconds;
        add('path', { 'data-record-index': record.index, d: record.points.map((point, i) => (i ? 'L' : 'M') + x(point.timeSeconds - t0).toFixed(2) + ',' + y(point.volts).toFixed(2)).join(' '), fill: 'none', stroke: color, 'stroke-width': 1.3, opacity: .8 });
        add('text', { x: 82 + index * 120, y: 21, fill: color, 'font-size': 12 }, text('第 ', 'Record ') + record.index);
      });
      for (const fraction of [0, .5, 1]) add('text', { x: x(span * fraction), y: 244, 'text-anchor': 'middle', 'font-size': 12, fill: '#334155' }, number(span * fraction * 1000, 3) + ' ms');
      section.appendChild(svg); host.appendChild(section);
    }
  }
  function renderPgaRestoration() {
    const node = $('quietNoisePgaRestoration');
    node.hidden = !pgaRestoration;
    if (!pgaRestoration) return;
    const restored = pgaRestoration.status === 'restored';
    const unchanged = pgaRestoration.status === 'not-attempted';
    node.className = 'scope-settings-status ' + (restored || unchanged ? 'pass' : pgaRestoration.status === 'restoring' ? 'running' : 'fail');
    node.textContent = restored ? text('原 PGA 已恢复并回读验证。', 'Original PGA restored and verified.')
      : unchanged ? text('尚未切换 PGA，原配置保留。', 'No PGA change was attempted; original settings retained.')
        : pgaRestoration.status === 'restoring' ? text('正在恢复原 PGA 并回读，请勿断开蓝牙或关闭页面…', 'Restoring the original PGA and verifying. Keep BLE and this page open…')
          : text('原 PGA 恢复失败或未确认：', 'Original PGA restoration failed or is unverified: ') + (pgaRestoration.message || '')
            + text(' 请重新连接并核对芯片 PGA。', ' Reconnect and verify the chip PGA.');
  }
  function verifyPgaChip(actual, original, code, settings) {
    verifyChipSnapshot(actual, settings);
    const expected = { ...original, ch1Ctrl: (original.ch1Ctrl & ~0x003c) | (code << 2) };
    if (Object.keys(expected).some(key => actual[key] !== expected[key])) {
      throw new Error(text('PGA 回读不一致，或阈值／监控／功耗等其他配置发生变化。', 'PGA readback mismatch or another threshold/monitor/power setting changed.'));
    }
  }
  async function writePgaCode(session, code) {
    if (!connected()) throw new Error(text('芯片 BLE 已断开，无法切换或恢复 PGA。', 'Chip BLE disconnected; PGA cannot be changed or restored.'));
    session.pgaTouched = true; // A timed-out write may already have reached the chip.
    const response = await sendRegReq({ target: 1, op: REG.UPDATE_BITS, width: 2,
      addr: CHANNEL_REGISTERS[session.chipChannel][0].addr, value: code << 2, mask: 0x003c });
    if (response.status !== REG.OK) throw new Error(text('PGA 写入失败：', 'PGA write failed: ') + regStatusName(response.status));
    const actual = await snapshot(session.chipChannel);
    verifyPgaChip(actual, session.originalChip, code, session.settings);
    const field = $('ch' + session.chipChannel + 'PgaGain');
    if (field) { field.value = String(code); renderChannelRegisterPlan(session.chipChannel); }
    if (session.chipChannel === 1) $('scopePgaGainSelect').value = String(code);
    return actual;
  }
  async function restoreOriginalPga(session) {
    if (!session.pgaTouched) return { status: 'not-attempted' };
    pgaRestoration = { status: 'restoring' }; renderPgaRestoration();
    try {
      const code = (session.originalChip.ch1Ctrl >>> 2) & 15;
      const chip = await writePgaCode(session, code);
      return { status: 'restored', chip };
    } catch (error) {
      return { status: connected() ? 'failed' : 'disconnected', message: error.message };
    }
  }
  async function prepareVdiffMonitor(session, initial) {
    if (!(initial.ch1Ctrl & 1)) throw new Error(text('请先使能所选 ASC 通道。', 'Enable the selected ASC channel first.'));
    const target = { ...initial, glbCtrl0: (initial.glbCtrl0 & ~0xe000) | ((4 + session.chipChannel) << 13),
      glbCtrl1: (initial.glbCtrl1 & ~0xba00) | 0x0800 };
    session.monitorTouched = false;
    monitorApplied = null; renderMonitorApplied();
    setStatus('正在自动设置 VOUT 监控与 T_SAMP_PD=1，并回读确认…', 'Automatically setting VOUT monitoring and T_SAMP_PD=1, then verifying…', 'running');
    const update = async (addr, mask, value) => {
      if (!connected()) throw new Error(text('芯片 BLE 已断开，无法设置监控模式。', 'Chip BLE disconnected; monitor mode cannot be set.'));
      const response = await sendRegReq({ target: 1, op: REG.UPDATE_BITS, width: 2, addr, mask, value: value & mask });
      if (response.status !== REG.OK) throw new Error(text('监控寄存器写入失败：', 'Monitor-register write failed: ') + regStatusName(response.status));
    };
    try {
      for (const entry of [{ addr: ANALOG_MONITOR_REGISTERS[1].addr, mask: 0xba00, key: 'glbCtrl1' },
        { addr: ANALOG_MONITOR_REGISTERS[0].addr, mask: 0xe000, key: 'glbCtrl0' }]) {
        if (initial[entry.key] === target[entry.key]) continue;
        if (session.stopReason) throw new Error(session.stopReason);
        session.monitorTouched = true; // A timed-out register write may have reached the device.
        await update(entry.addr, entry.mask, target[entry.key]);
      }
      const prepared = await snapshot(session.chipChannel);
      if (Object.keys(target).some(key => prepared[key] !== target[key])) {
        throw new Error(text('监控模式回读不一致，未开始采集。', 'Monitor-mode readback mismatch; acquisition was not started.'));
      }
      verifyChipSnapshot(prepared, session.settings);
      session.monitorPreparation = { status: 'verified', autoConfigured: true,
        initialChip: { ...initial }, preparedChip: { ...prepared }, restorePolicy: 'keep-monitor-enabled' };
      monitorApplied = { channel: session.chipChannel, samplePd: 1 }; renderMonitorApplied();
      $('scopeToutSelect').value = String(4 + session.chipChannel); $('scopeSamplePd').value = '1';
      return prepared;
    } catch (error) {
      if (session.monitorTouched) {
        const problems = [];
        for (const entry of [{ addr: ANALOG_MONITOR_REGISTERS[0].addr, mask: 0xe000, key: 'glbCtrl0' },
          { addr: ANALOG_MONITOR_REGISTERS[1].addr, mask: 0xba00, key: 'glbCtrl1' }]) {
          try { await update(entry.addr, entry.mask, initial[entry.key]); } catch (restoreError) { problems.push(restoreError.message); }
        }
        try {
          const actual = await snapshot(session.chipChannel);
          if (Object.keys(initial).some(key => actual[key] !== initial[key])) problems.push(text('原寄存器回读不一致', 'Original register readback mismatch'));
          $('scopeToutSelect').value = String((actual.glbCtrl0 >>> 13) & 7); $('scopeSamplePd').value = String((actual.glbCtrl1 >>> 11) & 1);
        } catch (restoreError) { problems.push(restoreError.message); }
        const outcome = problems.length ? text('原监控状态恢复未确认：', 'Original monitor state restoration is unverified: ') + problems.join(' · ')
          : text('原监控寄存器已恢复并回读。', 'Original monitor registers restored and verified.');
        $('quietNoiseApplyStatus').textContent = outcome;
        throw new Error(error.message + ' ' + outcome);
      }
      throw error;
    }
  }
  function openBridge() {
    const url = new URL($('scopeStreamUrl').value.trim());
    if (!['ws:', 'wss:'].includes(url.protocol)) throw new Error(text('数据桥必须使用ws://或wss://。', 'Bridge URL must use ws:// or wss://.'));
    url.pathname = '/quiet-noise'; url.search = ''; url.hash = '';
    if ($('scopeAccessKey').value) url.searchParams.set('key', $('scopeAccessKey').value);
    const socket = new WebSocket(url.href);
    let pending = null, failed = null;
    const settle = (error, reply) => { if (!pending) return; const p = pending; pending = null; clearTimeout(p.timer); error ? p.reject(error) : p.resolve(reply); };
    const fail = error => { failed = error; settle(error); socket.close(); };
    const arm = () => { clearTimeout(pending.timer); pending.timer = setTimeout(() => fail(new Error(text('等待波形采集桥响应超时；已保存原件保留。', 'Waveform capture bridge timed out; saved originals are retained.'))), pending.timeout); };
    socket.addEventListener('open', () => { if (pending) socket.send(JSON.stringify(pending.command)); });
    socket.addEventListener('message', event => {
      try {
        const message = JSON.parse(String(event.data));
        if (message.type !== 'quiet-noise') throw new Error('Unexpected quiet-input bridge protocol; update/restart the bridge');
        remember(message);
        if (message.state === 'error') throw new Error(message.message || 'Quiet-input bridge error');
        if (['preparing', 'progress', 'capture-start', 'capture-progress'].includes(message.state)) { if (pending) arm(); return; }
        if (!pending) return;
        if (message.state !== pending.expected) throw new Error('Unexpected quiet-input bridge response: ' + message.state);
        settle(null, message);
      } catch (error) { fail(error); }
    });
    socket.addEventListener('error', () => fail(new Error(text('波形采集连不上数据桥。请检查数据桥是否已启动，以及示波器区的 WebSocket 地址和访问密钥。', 'Waveform acquisition could not reach the data bridge. Check that the bridge is running and verify the WebSocket address and access key in the scope section.'))));
    socket.addEventListener('close', () => { failed ||= new Error(text('安静输入测试桥连接已关闭，原件保留。', 'Quiet-input bridge closed; originals are retained.')); settle(failed); });
    return { get available() { return !failed && socket.readyState === WebSocket.OPEN; }, request(command, expected, timeout = 120000) {
      if (failed) return Promise.reject(failed);
      if (pending) return Promise.reject(new Error('A quiet-input request is already pending'));
      return new Promise((resolve, reject) => { pending = { command, expected, timeout, resolve, reject }; arm(); if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(command)); });
    }, close() { socket.close(); } };
  }
  async function start(pgaSweep = false) {
    if (active || reading || peerBusy() || !connected()) return;
    if (pgaSweep && quietVdiffMode()) return;
    let settings, commonMode, expectedQuietCommonMode, chipChannel, scope, sweep;
    try {
      if (!$('quietNoiseInputConfirmed').checked) throw new Error(text('请先确认外部输入、接线和探头倍率。', 'Confirm the external input, wiring and probe ratios first.'));
      settings = plan(pgaSweep ? 'quietNoisePgaBlocks' : 'quietNoiseBlocks');
      if (pgaSweep && settings.measurementMode !== 'vout') throw new Error(text('16 档 PGA 自动采集需要选择 VOUT 模式。', 'The 16-gain batch requires VOUT mode.'));
      if (pgaSweep) sweep = { gainCodes: Array.from({ length: 16 }, (_, code) => code),
        settleSeconds: requiredNumber('quietNoisePgaSettle', 0, 30) };
      commonMode = requiredNumber('quietNoiseCommonMode', -1000, 1000); chipChannel = selectedChannel();
      if (quietVdiffMode()) expectedQuietCommonMode = requiredNumber('quietNoiseQuietCommonMode', -1000, 1000);
      else if (settings.inputCondition === 'quiet') expectedQuietCommonMode = commonMode;
      scope = { ip: normalizedScopeIp(), port: DEFAULT_SCOPE_PORT, memoryDepth: Number($('quietNoiseMemoryDepth').value), trigger: { sourceChannel: 1, slope: 'rising', levelVolts: commonMode },
        timebaseSeconds: requestedTimebase(), channels: scopeChannels() };
      rememberScopeSettings();
    } catch (error) { setStatus(error.message, error.message, 'fail'); return; }
    active = { settings, commonMode, expectedQuietCommonMode, chipChannel, pgaSweep, pgaTouched: false, completed: 0, stopReason: '', startedAt: performance.now(), bridge: null };
    lastExpectedCommonMode = settings.inputCondition === 'quiet' ? expectedQuietCommonMode : null;
    lastMeasurementMode = settings.measurementMode; lastInputCondition = settings.inputCondition;
    lastVoutSamplePd = settings.voutSamplePd ?? 0;
    const session = active;
    pgaProgress = pgaSweep ? { completedGains: 0, totalGains: 16, currentGainCode: null, results: [] } : null;
    pgaRestoration = null; vdiffRecords = []; renderPgaResults(); renderPgaRestoration();
    lastSummary = null; latestBlock = null; wallMilliseconds = 0; $('quietNoiseResult').hidden = true; $('quietNoiseSavedPath').hidden = true;
    state.scope.captureBusy = true; syncPeers();
    const timer = setInterval(() => { syncControls(); renderTiming(); }, 1000);
    try {
      const vout = settings.measurementMode === 'vout';
      setStatus(vout ? '正在确认数据桥支持自动监控设置，随后回读芯片…' : '正在回读当前芯片与准备示波器；不会改动信号源、电源或芯片配置。',
        vout ? 'Checking bridge support for automatic monitor setup before reading the chip…' : 'Reading current chip settings and preparing the scope; generator, supply and chip configuration are preserved.', 'running');
      const bridge = openBridge(); session.bridge = bridge;
      if (vout) {
        const capabilities = await bridge.request({ type: 'capabilities', protocol: 1 }, 'capabilities', 15000);
        if (capabilities.quietNoiseAutoMonitorSupported !== true || capabilities.quietNoisePeriodicInputSupported !== true
            || capabilities.quietNoiseExplicitTimebaseSupported !== true
            || (pgaSweep && capabilities.quietNoisePgaSweepSupported !== true)) {
          throw new Error(text('当前数据桥不支持按本表时基自动采集；请重启新版桥并刷新网页。尚未写入芯片。', 'The running bridge does not support capture at this table timebase. Restart the updated bridge and refresh the page; no chip write was attempted.'));
        }
      }
      let chip = await snapshot(chipChannel);
      if (session.stopReason) throw new Error(session.stopReason);
      if (vout) chip = await prepareVdiffMonitor(session, chip);
      verifyChipSnapshot(chip, settings);
      session.originalChip = { ...chip };
      if (session.stopReason) throw new Error(session.stopReason);
      const ready = await bridge.request({ type: 'start', protocol: 1, chipChannel, chip, scope, settings,
        ...(pgaSweep ? { pgaSweep: sweep } : {}),
        ...(vout ? { monitorPreparation: session.monitorPreparation } : {}),
        operatorConfirmation: { inputConditionConfirmed: true, quietInputConfirmed: settings.inputCondition === 'quiet',
          ...(settings.inputCondition === 'periodic-input' ? { triggerLevelVolts: commonMode }
            : { expectedCommonModeVolts: expectedQuietCommonMode }) }, webBuild: BUILD }, 'ready');
      if (ready.chipChannel != null && ready.chipChannel !== chipChannel) throw new Error('Bridge returned a different ASC chip channel');
      if (pgaSweep && ready.quietNoisePgaSweepSupported !== true) throw new Error(text('当前数据桥不支持 16 档 PGA 自动采集；请重启新版桥。尚未写入 PGA。', 'The running bridge does not support the 16-gain PGA batch. Restart the updated bridge; no PGA write was attempted.'));
      if (settings.inputCondition === 'periodic-input' && ready.quietNoisePeriodicInputSupported !== true) throw new Error(text('当前数据桥不支持外部周期输入采集；请重启新版桥并刷新网页。本轮尚未切换 PGA 或采集 RAW。', 'The running bridge does not support external periodic inputs. Restart the updated bridge and refresh the page; no PGA change or RAW acquisition was attempted.'));
      if (settings.measurementMode === 'working' && ready.quietNoiseWorkingSupported !== true) throw new Error(text('当前数据桥不支持重构与重复性分析；请重启新版桥并刷新网页。本轮尚未采集RAW。', 'The running bridge does not support reconstruction/repeatability. Restart the updated bridge and refresh the page; no RAW block was acquired.'));
      if (pgaSweep) { await runPgaSweep(session, bridge, sweep); return; }
      for (let index = 1; index <= settings.blocks; index += 1) {
        syncControls();
        if (session.stopReason) break;
        const actual = await snapshot(chipChannel);
        verifyChipSnapshot(actual, settings);
        syncControls();
        if (session.stopReason) break;
        setStatus('正在采集测试记录 ' + index + '/' + settings.blocks + '；转存空隙不计观察时间。', 'Capturing measurement block ' + index + '/' + settings.blocks + '; transfer gaps are excluded from observation time.', 'running');
        const saved = await bridge.request({ type: 'capture', index, chip: actual }, 'block-saved', 180000);
        if (saved.index !== index || (Number.isInteger(saved.completed) && saved.completed !== index)) throw new Error('Saved quiet-input block index mismatch');
        session.completed = index;
        renderTiming();
      }
      if (session.stopReason) {
        await bridge.request({ type: 'abort', reason: session.stopReason }, 'aborted', 30000);
        setStatus('已停止；保存 ' + session.completed + '/' + settings.blocks + ' 条，部分原始数据保留，不算整轮完成。', 'Stopped; saved ' + session.completed + '/' + settings.blocks + ' blocks. Partial originals are retained; this is not a completed round.', 'warn');
      } else {
        const result = await bridge.request({ type: 'finish' }, 'complete', 30000);
        const archive = result.archiveRequestError;
        const unavailable = settings.measurementMode === 'working' && lastSummary?.working?.status !== 'available';
        setStatus('测试RAW已保存完成。' + (unavailable ? ' 本轮事件不足，未得到可用重构RMSE；请看结果说明。' : '') + (archive ? ' 原件已保留，但D盘压缩排队失败：' + archive : ' 整轮无损压缩已请求，是否校验完成以归档状态为准。'),
          'Measurement RAW saved. ' + (unavailable ? 'Reconstruction RMSE is unavailable; see the result explanation. ' : '') + (archive ? 'Originals retained; D: archive request failed: ' + archive : 'Lossless archive requested; verification completion is reported by archive status.'), archive || unavailable ? 'warn' : 'pass');
      }
    } catch (error) {
      if (pgaSweep && session.pgaTouched && !session.restoration) {
        session.restoration = await restoreOriginalPga(session);
        pgaRestoration = session.restoration; renderPgaRestoration();
      }
      if (session.bridge?.available) {
        try { await session.bridge.request({ type: 'abort', reason: error.message,
          ...(pgaSweep ? { restoration: session.restoration || { status: 'not-attempted' } } : {}) }, 'aborted', 15000); } catch (_) { /* Server also handles lost sessions. */ }
      }
      if (pgaSweep && session.pgaTouched && !session.bridge?.available && session.restoration?.status === 'restored') {
        $('quietNoisePgaRestoration').textContent += text(' 数据桥已断开，文件中可能仍记为恢复未确认；不算整轮完成。', ' The bridge closed, so saved restoration metadata may remain unverified; the batch is incomplete.');
      }
      const savedText = pgaSweep ? text('已完成 ', 'Completed ') + (pgaProgress?.completedGains ?? 0) + '/16' + text(' 档', ' gains')
        : text('已确认保存 ', 'Saved ') + session.completed + text(' 条', ' blocks');
      setStatus('测试未完成：' + error.message + '；' + savedText + '，原件保留。', 'Measurement incomplete: ' + error.message + '; ' + savedText + ', originals retained.', 'fail');
    } finally {
      clearInterval(timer); wallMilliseconds = performance.now() - session.startedAt;
      session.bridge?.close(); active = null; state.scope.captureBusy = false; syncPeers(); renderTiming();
    }
  }
  async function runPgaSweep(session, bridge, sweep) {
    const { settings, chipChannel } = session;
    for (const code of sweep.gainCodes) {
      syncControls();
      if (session.stopReason) break;
      const before = await snapshot(chipChannel);
      verifyPgaChip(before, session.originalChip, session.lastGainCode ?? ((session.originalChip.ch1Ctrl >>> 2) & 15), settings);
      if (session.stopReason) break;
      setStatus('正在切换 PGA 0x' + code.toString(16).toUpperCase() + '（' + number(gains[code], 3) + '×）并回读…',
        'Applying and verifying PGA 0x' + code.toString(16).toUpperCase() + ' (' + number(gains[code], 3) + '×)…', 'running');
      const chip = await writePgaCode(session, code); session.lastGainCode = code;
      if (session.stopReason) break;
      session.completed = 0; lastSummary = null; latestBlock = null; vdiffRecords = [];
      await bridge.request({ type: 'gain-start', gainCode: code, chip }, 'gain-ready', 60000);
      for (let index = 1; index <= settings.blocks; index += 1) {
        syncControls();
        if (session.stopReason) break;
        const actual = await snapshot(chipChannel);
        verifyPgaChip(actual, session.originalChip, code, settings);
        if (session.stopReason) break;
        setStatus('PGA 0x' + code.toString(16).toUpperCase() + '（第 ' + (code + 1) + '/16 档），正在采集 ' + index + '/' + settings.blocks + ' 条…',
          'PGA 0x' + code.toString(16).toUpperCase() + ' (gain ' + (code + 1) + '/16), capturing ' + index + '/' + settings.blocks + '…', 'running');
        const saved = await bridge.request({ type: 'capture', index, chip: actual }, 'block-saved', 180000);
        if (saved.index !== index || (Number.isInteger(saved.completed) && saved.completed !== index)) throw new Error('Saved PGA block index mismatch');
        session.completed = index; renderTiming();
      }
      if (session.stopReason) break;
      await bridge.request({ type: 'gain-finish' }, 'gain-complete', 30000);
    }
    session.restoration = await restoreOriginalPga(session);
    pgaRestoration = session.restoration; renderPgaRestoration();
    if (session.restoration.status !== 'restored') {
      if (!session.pgaTouched && session.stopReason) {
        await bridge.request({ type: 'abort', reason: session.stopReason, restoration: session.restoration }, 'aborted', 30000);
        setStatus('已停止；尚未切换 PGA，原件保留。', 'Stopped before changing PGA. Saved originals retained.', 'warn');
        return;
      }
      throw new Error(text('原 PGA 恢复失败，整轮不能标记完成。', 'Original PGA restoration failed; the batch cannot be marked complete.') + (session.restoration.message || ''));
    }
    if (session.stopReason) {
      await bridge.request({ type: 'abort', reason: session.stopReason, restoration: session.restoration }, 'aborted', 30000);
      setStatus('已停止；原 PGA 已恢复，已保存原件保留，不算 16 档整轮完成。', 'Stopped. Original PGA restored; saved originals retained. The 16-gain batch is incomplete.', 'warn');
      return;
    }
    const result = await bridge.request({ type: 'finish', restoration: session.restoration }, 'complete', 30000);
    setStatus('16 档 PGA 已全部采集，原 PGA 已恢复并验证。' + (result.archiveRequestError ? ' 原件保留，压缩排队失败：' + result.archiveRequestError : ' 整轮无损压缩已请求，校验状态以归档列表为准。'),
      'All 16 PGA gains captured; original PGA restored and verified. ' + (result.archiveRequestError ? 'Originals retained; archive request failed: ' + result.archiveRequestError : 'Lossless batch archive requested; see archive verification status.'), result.archiveRequestError ? 'warn' : 'pass');
  }
  function stop() {
    if (!active || active.stopReason) return;
    active.stopReason = text('用户停止', 'Stopped by user');
    setStatus('当前记录保存完成后停止；不会丢弃已保存原件。', 'Stopping after the current block is saved; saved originals are retained.', 'running');
    syncControls();
  }
  function resetResult() {
    $('quietNoiseInputConfirmed').checked = false;
    lastSummary = null; latestBlock = null; wallMilliseconds = 0; vdiffRecords = [];
    pgaProgress = null; pgaRestoration = null; renderPgaResults(); renderPgaRestoration();
    $('quietNoiseResult').hidden = true; $('quietNoiseSavedPath').hidden = true;
    $('quietNoiseQuietResult').hidden = true;
    $('quietNoiseWorkingPlot').replaceChildren();
    setStatus('', '');
    renderPlan(); renderSnapshot(); renderTiming(); renderVdiffWaveforms(); syncControls();
  }
  function updateDefaultWindow() {
    const milliseconds = $('quietNoiseTimebaseMs').valueAsNumber;
    if (Number.isFinite(milliseconds) && milliseconds > 0) {
      $('quietNoiseWindowMs').value = String(Number((milliseconds * 10).toPrecision(12)));
    }
  }
  function renderMonitorApplied() {
    $('quietNoiseApplyStatus').textContent = monitorApplied === null ? ''
      : text('已写入并回读：', 'Written and read back: ')
        + (monitorApplied.channel === null ? text('VOUT关闭', 'VOUT off') : 'ASC CH' + monitorApplied.channel + ' → VOUT')
        + ' · T_SAMP_PD=' + monitorApplied.samplePd;
  }
  async function applyNormalMonitor() {
    if (active || reading || peerBusy() || !connected()) return;
    reading = true; syncPeers();
    monitorApplied = null; renderMonitorApplied();
    try {
      const vout = measurementMode() === 'vout';
      const channel = selectedChannel();
      const samplePd = vout ? voutSamplePd() : 0;
      await applyScopeAnalogMonitor({ tout: vout ? 4 + channel : 0, samplePd, normalOperation: !vout });
      monitorApplied = { channel: vout ? channel : null, samplePd };
      renderMonitorApplied();
      await snapshot(channel);
      setStatus('', '');
    } catch (error) {
      setStatus('设置未完成：' + error.message, 'Setup incomplete: ' + error.message, 'fail');
    } finally { reading = false; renderPlan(); syncPeers(); }
  }
  function localize() {
    for (const label of labels) label.node.textContent = text(label.zh, label.en);
    $('quietNoiseStatus').textContent = text(status.zh, status.en);
    renderPlan(); renderSnapshot(); renderMonitorApplied();
    setScopeStatus(scopeStatus.zh, scopeStatus.en, scopeStatus.level); syncControls();
    renderPgaResults(); renderPgaRestoration();
    if (lastSummary) renderSummary(); else renderTiming();
  }
  $('quietNoiseStart').addEventListener('click', () => { void start(); });
  $('quietNoisePgaStart').addEventListener('click', () => { void start(true); });
  $('quietNoiseStop').addEventListener('click', stop);
  $('quietNoiseReadChip').addEventListener('click', () => { void inspectChip(); });
  $('quietNoiseReadScope').addEventListener('click', () => { void updateNoiseScope(false); });
  $('quietNoiseApplyScope').addEventListener('click', () => { void updateNoiseScope(true); });
  $('quietNoiseApplyMonitor').addEventListener('click', () => { void applyNormalMonitor(); });
  $('quietNoiseInputConfirmed').addEventListener('change', syncControls);
  $('quietNoiseMode').addEventListener('change', () => {
    if (active) return;
    channel3Settings[uiMeasurementMode] = { scale: $('quietNoiseCh3Scale').value, offset: $('quietNoiseCh3Offset').value,
      probe: $('quietNoiseCh3Probe').value };
    uiMeasurementMode = measurementMode();
    $('quietNoiseCh3Scale').value = channel3Settings[uiMeasurementMode].scale;
    $('quietNoiseCh3Offset').value = channel3Settings[uiMeasurementMode].offset;
    $('quietNoiseCh3Probe').value = channel3Settings[uiMeasurementMode].probe;
    if (quietVdiffMode()) $('quietNoiseInputCondition').value = 'quiet';
    else if (uiMeasurementMode === 'working' || uiMeasurementMode === 'vout') $('quietNoiseInputCondition').value = 'periodic-input';
    $('quietNoiseBlocks').value = quietVdiffMode() ? '1' : uiMeasurementMode === 'events' ? '10' : '3';
    $('quietNoiseMemoryDepth').value = uiMeasurementMode === 'working' ? '1000000' : '100000';
    monitorApplied = null; renderMonitorApplied();
    updateDefaultWindow(true);
    resetResult();
  });
  $('quietNoiseInputCondition').addEventListener('change', () => { if (!active) { updateDefaultWindow(); resetResult(); } });
  $('quietNoiseVoutSamplePd').addEventListener('change', () => { monitorApplied = null; renderMonitorApplied(); resetResult(); });
  $('quietNoiseStepSource').addEventListener('change', () => { if (!active) resetResult(); });
  $('quietNoiseChipChannel').addEventListener('change', () => { chipSnapshot = null; monitorApplied = null; renderMonitorApplied(); resetResult(); });
  for (const field of [$('quietNoiseCommonMode'), $('quietNoiseQuietCommonMode'), $('quietNoiseInputFrequency'), $('quietNoiseInputAmplitude'), $('quietNoiseUpStep'), $('quietNoiseDownStep'), ...fields.map(({ prefix }) => $(prefix + 'Probe'))]) field.addEventListener('change', () => { if (!active) { $('quietNoiseInputConfirmed').checked = false; syncControls(); } });
  for (const id of ['quietNoiseBlocks', 'quietNoiseWindowMs', 'quietNoisePulseWidthNs', 'quietNoisePointsPerPulse', 'quietNoisePgaBlocks', 'quietNoisePgaSettle']) $(id).addEventListener('input', renderPlan);
  $('quietNoiseInputFrequency').addEventListener('input', () => { updateDefaultWindow(); renderPlan(); });
  $('quietNoiseTimebaseMs').addEventListener('input', () => {
    if (active || reading) return;
    $('quietNoiseInputConfirmed').checked = false;
    updateDefaultWindow(); renderPlan(); rememberScopeSettings(); syncControls();
    setScopeStatus('时基已修改。点“应用本表设置并回读”可预览，开始采集将使用本表时基。',
      'Timebase changed. Apply and read back to preview; acquisition uses the displayed timebase.');
  });
  for (const { prefix } of fields) {
    for (const suffix of ['Scale', 'Offset', 'Probe']) $(prefix + suffix).addEventListener('change', () => {
      if (active || reading) return;
      $('quietNoiseInputConfirmed').checked = false;
      rememberScopeSettings();
      setScopeStatus('本表有修改。点“应用本表设置并回读”可立即预览，开始采集也会使用这些数值。',
        'Table values changed. Apply and read back to preview now. Start also uses these values.');
      syncControls();
    });
  }
  $('languageSelect').addEventListener('change', localize);
  window.addEventListener('beforeunload', () => { if (active) active.bridge?.close(); });
  window.quietNoiseControls = { running: () => Boolean(active) || reading, syncControls, stop, localize };
  restoreScopeSettings(); localize(); syncControls();
})();
