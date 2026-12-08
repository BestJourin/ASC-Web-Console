'use strict';

(() => {
  const panel = $('generatorSweepPanel');
  if (!panel) return;
  const BUILD = '20261203-generator-sweep';
  const text = (zh, en) => scopeSettingsText(zh, en);
  const number = value => Number.isFinite(value) ? value.toLocaleString(text('zh-CN', 'en-US'), { maximumFractionDigits: 6 }) : '—';
  const connected = () => Boolean(state.server?.connected && state.chars.regReq);
  const labels = Array.from(document.querySelectorAll('[data-sweep-en]'), node => ({ node, zh: node.textContent, en: node.dataset.sweepEn }));
  let active = null;
  let points = [];
  let summary = null;
  let lastAxis = 'amplitude';
  let lastRestoration = null;
  let status = { zh: '', en: '', level: 'idle' };
  let planError = '';
  const channelFields = [1, 2, 3, 4].map(channel => {
    const prefix = 'generatorSweepCh' + channel;
    const row = document.createElement('tr');
    row.innerHTML = '<th id="' + prefix + 'Label"></th><td><select id="' + prefix + 'Probe"><option value="1">×1</option><option value="10" selected>×10</option></select></td>'
      + '<td><input id="' + prefix + 'Scale" type="number" min="0.000001" step="any" value="1"></td>'
      + '<td><input id="' + prefix + 'Offset" type="number" step="any" value="' + (channel <= 2 ? '-2.7' : '-2.6') + '"></td>';
    $('generatorSweepScopeChannels').appendChild(row);
    return { channel, prefix };
  });
  function setStatus(zh, en, level = 'idle') {
    status = { zh, en, level };
    $('generatorSweepStatus').textContent = text(zh, en);
    $('generatorSweepStatus').className = 'scope-settings-status ' + level;
    $('generatorSweepStatus').hidden = !zh;
  }
  function peerBusy() {
    return state.scope.captureBusy || state.scope.settingsBusy || state.scope.thresholdBusy || state.scope.analogBusy
      || state.autoTest.running || state.instrumentsOffBusy || state.supply.busy || activeConsoleActions > 0
      || $('generatorStatus').classList.contains('running') || window.quietNoiseControls?.running?.()
      || window.t06BaselineControls?.running?.() || window.t06BaselineAPI?.batchOwned?.()
      || window.t06BatchControls?.running?.() || window.t06PgaCompareControls?.running?.();
  }
  function syncControls() {
    if (active && !connected() && !active.stopReason) {
      active.stopReason = text('芯片 BLE 已断开', 'Chip BLE disconnected');
      setStatus('芯片 BLE 已断开，当前档后停止并恢复发生器。', 'Chip BLE disconnected. Stopping after the current point and restoring the generator.', 'warn');
    }
    const ownBusy = Boolean(active);
    const otherBusy = !ownBusy && peerBusy();
    for (const field of panel.querySelectorAll('input, select')) field.disabled = ownBusy;
    $('generatorSweepStart').disabled = ownBusy || otherBusy || !connected() || !$('generatorSweepReady').checked || Boolean(planError);
    $('generatorSweepStop').disabled = !active || Boolean(active.stopReason);
    $('generatorSweepStop').hidden = !active;
    $('generatorSweepStartHelp').textContent = ownBusy ? '' : otherBusy ? text('其他测试正在占用仪器，请等待结束。', 'Another operation is using the instruments.')
      : !connected() ? text('先用页首“连接设备”连接芯片蓝牙。', 'Connect chip BLE using Connect at the top of the page.')
        : planError || (!$('generatorSweepReady').checked ? text('核对接线和扫描范围，再勾选上方确认框。', 'Check wiring and scan limits, then select the confirmation above.') : '');
    $('generatorSweepStartHelp').hidden = !$('generatorSweepStartHelp').textContent;
    panel.setAttribute('aria-busy', String(ownBusy));
  }
  function syncPeers() {
    syncScopeSettingsControls(); syncAutomationControls(); syncSupplyControls(); syncChipThresholdControls();
    window.t06BaselineControls?.syncControls?.(); window.t06BatchControls?.syncControls?.();
    window.t06PgaCompareControls?.syncControls?.(); window.quietNoiseControls?.syncControls?.();
    syncControls();
  }
  function value(id, low, high, integer = false) {
    const field = $(id);
    const result = field.value.trim() ? Number(field.value) : NaN;
    if (!Number.isFinite(result) || result < low || result > high || (integer && !Number.isInteger(result))) {
      const title = field.closest('label')?.querySelector('span')?.textContent || id;
      throw new Error(text('请检查 ', 'Check ') + title);
    }
    return result;
  }
  function settings() {
    const axis = $('generatorSweepAxis').value;
    const spacing = $('generatorSweepSpacing').value;
    const low = axis === 'frequency' ? 1 : 0.001, high = axis === 'frequency' ? 50000000 : 20;
    const result = { axis, spacing, fixedFrequencyHz: value('generatorSweepFixedFrequency', 1, 50000000),
      fixedAmplitudeVpp: value('generatorSweepFixedAmplitude', 0.001, 20),
      settleSeconds: value('generatorSweepSettle', 0, 30), cycles: value('generatorSweepCycles', 2, 100, true),
      repeats: value('generatorSweepRepeats', 1, 5, true), stopOnFailure: $('generatorSweepStopOnFailure').checked,
      failureConfirmations: value('generatorSweepConfirmations', 1, 5, true),
      minEventsPerDirection: value('generatorSweepMinEvents', 1, 1000000, true),
      maxWrongDirectionFraction: value('generatorSweepWrongPercent', 0, 100) / 100,
      maxShortPulseFraction: value('generatorSweepShortPercent', 0, 100) / 100,
      minCountRatio: value('generatorSweepCountPercent', 0, 100) / 100,
      eventHighVolts: value('generatorSweepEventHigh', -1000, 1000), eventLowVolts: value('generatorSweepEventLow', -1000, 1000),
      minPulseWidthNs: value('generatorSweepPulseWidth', 1, 1000000), minPointsPerPulse: value('generatorSweepPulsePoints', 2, 100, true) };
    if (result.eventHighVolts <= result.eventLowVolts) throw new Error(text('脉冲上升判据必须高于重新就绪判据。', 'Pulse rising threshold must exceed the re-arm threshold.'));
    if (spacing === 'custom') {
      result.values = $('generatorSweepValues').value.trim().split(/[\s,，;；]+/).filter(Boolean).map(Number);
      if (!result.values.length || result.values.some(v => !Number.isFinite(v) || v < low || v > high)) throw new Error(text('自定义列表含空值或超出范围的数值。', 'The custom sequence contains invalid or out-of-range values.'));
      result.start = result.values[0]; result.end = result.values.at(-1);
    } else {
      result.start = value('generatorSweepStartValue', low, high); result.end = value('generatorSweepEndValue', low, high);
      if (spacing === 'linear') result.step = value('generatorSweepStep', 0.000001, high);
      else {
        result.percent = value('generatorSweepPercent', 0.001, 10000);
      }
    }
    return result;
  }
  function makePlan(config) {
    if (config.spacing === 'custom') {
      if (config.values.length > 500) throw new Error(text('每轮最多 500 档。', 'A sweep supports up to 500 points.'));
      return config.values.slice();
    }
    const direction = config.end >= config.start ? 1 : -1;
    const result = [config.start];
    let next = config.start;
    while (direction * (config.end - next) > Math.max(1e-12, Math.abs(config.end) * 1e-12)) {
      next = config.spacing === 'linear' ? config.start + direction * config.step * result.length
        : direction > 0 ? next * (1 + config.percent / 100) : next / (1 + config.percent / 100);
      if (!Number.isFinite(next) || result.length >= 500) throw new Error(text('每轮最多 500 档，请增大步长。', 'Increase the step to keep the sweep within 500 points.'));
      if (direction * (next - config.end) > 0) next = config.end;
      result.push(next);
    }
    return result;
  }
  function renderPlan() {
    const frequency = $('generatorSweepAxis').value === 'frequency';
    const spacing = $('generatorSweepSpacing').value;
    $('generatorSweepFixedFrequencyField').hidden = frequency; $('generatorSweepFixedAmplitudeField').hidden = !frequency;
    for (const suffix of ['StartField', 'EndField']) $('generatorSweep' + suffix).hidden = spacing === 'custom';
    $('generatorSweepStepField').hidden = spacing !== 'linear'; $('generatorSweepPercentField').hidden = spacing !== 'percent';
    $('generatorSweepCustomField').hidden = spacing !== 'custom';
    const unit = frequency ? 'Hz' : 'Vpp';
    $('generatorSweepStartLabel').textContent = text('起始值（', 'Start (') + unit + ')';
    $('generatorSweepEndLabel').textContent = text('结束值（', 'End (') + unit + ')';
    $('generatorSweepStepLabel').textContent = text('每步变化量（', 'Increment (') + unit + ')';
    $('generatorSweepCustomLabel').textContent = text('逐档数值（', 'Point sequence (') + unit + text('，逗号或空格分隔）', ', separated by commas or spaces)');
    $('generatorSweepFixedFrequency').max = '50000000';
    for (const suffix of ['StartValue', 'EndValue']) { $('generatorSweep' + suffix).min = frequency ? '1' : '0.001'; $('generatorSweep' + suffix).max = frequency ? '50000000' : '20'; }
    const chipChannel = Number($('generatorSweepChipChannel').value);
    channelFields.forEach(({ channel, prefix }, i) => { $(prefix + 'Label').textContent = 'CH' + channel + ' · AIN' + chipChannel + ['P', 'N', 'UP', 'DP'][i]; });
    $('generatorSweepWiring').textContent = text('四支探头　', 'Four probes  ') + 'CH1 → AIN' + chipChannel + 'P · CH2 → AIN' + chipChannel + 'N · CH3 → AIN' + chipChannel + 'UP · CH4 → AIN' + chipChannel + 'DP (DOWN). '
      + text('之前接 VOUT 的 CH3 需要改接 UP，地夹接确认过的板地。', 'Move CH3 from VOUT to UP. Connect probe grounds to verified board ground.');
    try {
      const config = settings(), plan = makePlan(config);
      const shown = plan.slice(0, 7).map(number).join(' → ') + (plan.length > 7 ? ' … → ' + number(plan.at(-1)) : '');
      $('generatorSweepPlan').textContent = text('共 ', 'Plan ') + plan.length + text(' 档，每档正常确认 ', ' points, normal confirmation ') + config.repeats + text(' 条；异常连续确认 ', ' records; failure confirmation ') + config.failureConfirmations + text(' 条。', ' consecutive records. ')
        + shown + ' ' + unit + (config.spacing === 'percent' ? text('。上扫乘以 1＋百分比，下扫除以同一倍率。', '. Increase by the ratio 1+percentage; decrease by dividing by that ratio. ') : '')
        + text('各档等待时间固定，采集和保存另计耗时。等差步进按固定变化量推进，实际每档耗时受 RAW 转存影响。', 'Settle waits are fixed; RAW acquisition and saving add time. Equal increments use a fixed step size, while actual point durations depend on RAW transfer.');
      planError = '';
    } catch (error) { planError = error.message; $('generatorSweepPlan').textContent = planError; }
    syncControls();
  }
  async function snapshot(channel) {
    if (!connected()) throw new Error(text('芯片 BLE 已断开。', 'Chip BLE disconnected.'));
    const chip = { chipChannel: channel };
    for (const [key, register] of [['ch1Ctrl', CHANNEL_REGISTERS[channel][0]], ['glbCtrl0', ANALOG_MONITOR_REGISTERS[0]], ['glbCtrl1', ANALOG_MONITOR_REGISTERS[1]], ['pwCtrl', POWER_CONTROL_REGISTER]]) {
      const reply = await sendRegReq({ target: 1, op: REG.READ, width: 2, addr: register.addr, value: 0, mask: 0xffff });
      if (reply.status !== REG.OK || !Number.isInteger(reply.value) || reply.value < 0 || reply.value > 0xffff) throw new Error(text('芯片设置回读失败。', 'Chip register readback failed.'));
      chip[key] = reply.value;
    }
    if (!(chip.ch1Ctrl & 1)) throw new Error(text('请先启用所选 ASC 通道。', 'Enable the selected ASC channel first.'));
    if (chip.glbCtrl1 & 0xba00) throw new Error(text('请先恢复正常采样 0，并关闭温度和校准测试路径。可在噪声面板选择 UP/DOWN 后点“恢复正常采样并回读”。', 'Restore sampling state 0 and disable temperature/calibration paths. In the noise panel, select UP/DOWN and Restore normal sampling and read back.'));
    if (!connected()) throw new Error(text('芯片 BLE 已断开。', 'Chip BLE disconnected.'));
    return chip;
  }
  const verdictText = verdict => ({ normal: text('正常', 'Normal'), 'no-pulses': text('无脉冲', 'No pulses'), abnormal: text('脉冲异常', 'Abnormal'), unresolved: text('无法判定', 'Unresolved') })[verdict] || verdict || '—';
  function reasonText(reason) {
    const source = String(reason || '');
    if (activeLanguage !== 'zh') return source;
    const rules = [
      [/does not cover the requested number/, '真实记录未覆盖要求的输入周期数'],
      [/128 real RAW samples/, '每周期真实采样点少于 128 个'],
      [/cannot resolve.*pulse width/, '采样率不足，最短脉冲无法判定'],
      [/Normal oscilloscope acquisition/, '示波器 Normal 采集模式未确认'],
      [/input clips the scope range/, 'P/N 超出示波器量程，输入和丢脉冲无法判定'],
      [/periodic P-minus-N input/, '未分辨出与发生器频率对应的 P−N 周期输入'],
      [/never reaches the low re-arm/, '输出未回到低电平'],
      [/qualified pulse count.*below/, '有效脉冲数低于设定最小值'],
      [/short-pulse fraction/, '短脉冲比例超过设定值'],
      [/Input slope.*unresolved/, '事件附近的输入斜率无法判定'],
      [/wrong-direction fraction/, '错向脉冲比例超过设定值'],
      [/per input cycle dropped/, '每周期有效脉冲数相对基准下降过多'],
      [/not.*consecutive|inconsistent/i, '重复记录的判定不一致，异常尚未确认'],
    ];
    const match = rules.find(([pattern]) => pattern.test(source));
    if (!match) return source;
    const direction = source.match(/\b(UP|DOWN)\b/);
    return (direction ? direction[1] + ' ' : '') + match[1];
  }
  function renderResults() {
    $('generatorSweepResults').hidden = !points.length && !summary;
    const body = $('generatorSweepRows'); body.replaceChildren();
    points.forEach((point, i) => {
      const row = document.createElement('tr');
      const actual = point.generator || point.generatorReadback || {};
      const measured = point.analysis || {};
      const reason = point.reason ? reasonText(point.reason) : point.reasons?.map(reasonText).join(' · ') || '';
      const values = [point.index ?? i + 1, number(point.frequencyHz ?? actual.frequencyHz), number(point.amplitudeVpp ?? actual.amplitudeVpp),
        number(point.actualDifferentialVpp ?? point.differentialVpp ?? measured.signals?.differential?.rawVppVolts),
        number(point.upCount ?? point.up?.eventCount ?? measured.up?.eventCount) + ' / ' + number(point.downCount ?? point.down?.eventCount ?? measured.down?.eventCount),
        verdictText(point.verdict ?? point.status), reason];
      values.forEach(value => { const cell = document.createElement('td'); cell.textContent = String(value); row.appendChild(cell); });
      body.appendChild(row);
    });
    const boundary = summary?.boundary;
    const unit = lastAxis === 'frequency' ? 'Hz' : 'Vpp';
    const bracket = boundary?.bracket;
    $('generatorSweepBoundary').textContent = summary?.message || (bracket
      ? text('最后相邻正常档 ', 'Last adjacent normal point ') + number(bracket[0]) + ' ' + unit + text('，首个确认异常档 ', ', first confirmed failed point ') + number(bracket[1]) + ' ' + unit
      : summary?.firstFailure ? text('已观察到异常，缺少相邻正常档，暂未形成边界区间。', 'A failure was observed without an adjacent normal point, so no boundary interval is established.')
        : summary?.scannedPoints === summary?.plannedPoints && summary ? text('本轮范围内未确认脉冲失效边界。', 'No confirmed pulse-failure boundary within this sweep range.')
          : text('已保存 ', 'Saved ') + points.length + text(' 档。扫描结束后显示正常与异常边界。', ' points. The normal/failed boundary appears when the sweep ends.'));
    if (summary?.hasRecovery) $('generatorSweepBoundary').textContent += text(' 后续档位又恢复正常，结果存在非单调变化。', ' Later points recovered to normal; the response is nonmonotonic.');
  }
  function remember(message) {
    if (message.savedPath) { $('generatorSweepSavedPath').hidden = false; $('generatorSweepSavedPath').textContent = text('源数据　', 'Originals  ') + message.savedPath; }
    if (message.point) { const index = message.point.index ?? points.length + 1; points = [...points.filter(point => point.index !== index), { ...message.point, index }].sort((a, b) => a.index - b.index); }
    if (message.summary) summary = message.summary;
    if (message.point || message.summary) renderResults();
  }
  function renderProgress(message) {
    const stages = { settling: ['等待发生器稳定', 'Waiting for the generator to settle'],
      acquiring: ['正在采集', 'Acquiring RAW'], exporting: ['正在保存 RAW', 'Saving RAW'],
      restoring: ['正在恢复发生器', 'Restoring the generator'] };
    const stage = stages[message.stage];
    if (!stage) {
      if (message.message) setStatus(message.message, message.message, 'running');
      return;
    }
    let zh = stage[0], en = stage[1];
    if (Number.isInteger(message.index)) { zh = '第 ' + message.index + ' 档　' + zh; en = 'Point ' + message.index + ' · ' + en; }
    if (Number.isInteger(message.repeat)) { zh += ' · 第 ' + message.repeat + ' 条'; en += ' · record ' + message.repeat; }
    if (Number.isFinite(message.remainingSeconds)) { zh += ' · 约余 ' + number(message.remainingSeconds) + ' 秒'; en += ' · about ' + number(message.remainingSeconds) + ' s remaining'; }
    if (Number.isInteger(message.channel)) { zh += ' · CH' + message.channel; en += ' · CH' + message.channel; }
    if (Number.isFinite(message.pointsReceived)) { zh += ' · 已保存 ' + number(message.pointsReceived) + ' 点'; en += ' · ' + number(message.pointsReceived) + ' points saved'; }
    setStatus(zh, en, 'running');
  }
  function openBridge() {
    const url = new URL($('scopeStreamUrl').value.trim());
    if (!['ws:', 'wss:'].includes(url.protocol)) throw new Error(text('请检查数据桥 WebSocket 地址。', 'Check the bridge WebSocket address.'));
    url.pathname = '/generator-sweep'; url.search = ''; url.hash = '';
    if ($('scopeAccessKey').value) url.searchParams.set('key', $('scopeAccessKey').value);
    const socket = new WebSocket(url.href);
    let pending = null, failed = null;
    function settle(error, value) { if (!pending) return; const request = pending; pending = null; clearTimeout(request.timer); error ? request.reject(error) : request.resolve(value); }
    function fail(error) { failed = error; settle(error); socket.close(); }
    function arm() { clearTimeout(pending.timer); pending.timer = setTimeout(() => fail(new Error(text('等待扫描数据桥超时。已保存记录保留，请核对发生器恢复状态。', 'Sweep bridge timeout. Saved records are retained; verify generator restoration.'))), pending.timeout); }
    socket.addEventListener('open', () => { if (pending) socket.send(JSON.stringify(pending.command)); });
    socket.addEventListener('message', event => {
      try {
        const message = JSON.parse(String(event.data));
        if (message.type !== 'generator-sweep') throw new Error(text('数据桥尚不支持边界扫描，请重启新版桥。', 'Restart the updated bridge to enable pulse boundary sweeps.'));
        remember(message);
        if (message.state === 'error') {
          if (typeof message.generatorRestored === 'boolean' || message.restorationError) lastRestoration = message;
          throw new Error(message.message || 'Generator sweep bridge error');
        }
        if (['progress', 'preparing', 'capture-progress'].includes(message.state)) {
          if (pending) arm();
          renderProgress(message);
          return;
        }
        if (!pending) return;
        if (message.state !== pending.expected) throw new Error('Unexpected sweep bridge response ' + message.state);
        settle(null, message);
      } catch (error) { fail(error); }
    });
    socket.addEventListener('error', () => fail(new Error(text('扫描数据桥连接失败。请重启新版桥，并核对 WebSocket 地址和密钥。', 'Could not connect to the sweep bridge. Restart the updated bridge and check the WebSocket URL and key.'))));
    socket.addEventListener('close', () => { failed ||= new Error(text('扫描连接关闭。请核对发生器恢复状态，部分原件已保留。', 'Sweep connection closed. Check generator restoration; partial originals are retained.')); settle(failed); });
    return { get available() { return !failed && socket.readyState === WebSocket.OPEN; },
      request(command, expected, timeout = 180000) {
        if (failed) return Promise.reject(failed);
        if (pending) return Promise.reject(new Error('Sweep request already pending'));
        return new Promise((resolve, reject) => { pending = { command, expected, timeout, resolve, reject }; arm(); if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(command)); });
      }, close() { socket.close(); } };
  }
  async function start() {
    if (active || peerBusy() || !connected()) return;
    let config, scope, generator, chipChannel;
    try {
      if (!$('generatorSweepReady').checked) throw new Error(text('请先确认接线与扫描范围。', 'Confirm wiring and scan limits first.'));
      config = settings(); makePlan(config); chipChannel = value('generatorSweepChipChannel', 0, 3, true);
      scope = { ip: normalizedScopeIp(), port: DEFAULT_SCOPE_PORT, memoryDepth: value('generatorSweepMemory', 10000, 1000000, true),
        trigger: { sourceChannel: 1, slope: 'rising', levelVolts: 2.7 }, channels: channelFields.map(({ channel, prefix }) => ({ channel,
          probeRatio: value(prefix + 'Probe', 1, 10), scaleVolts: value(prefix + 'Scale', .000001, 1e6), offsetVolts: value(prefix + 'Offset', -1e6, 1e6) })) };
      for (const channel of scope.channels.filter(channel => channel.channel >= 3)) {
        const minimum = -channel.offsetVolts - 3.5 * channel.scaleVolts;
        const maximum = -channel.offsetVolts + 3.5 * channel.scaleVolts;
        if (config.eventLowVolts < minimum || config.eventHighVolts > maximum) {
          $('generatorSweepCaptureSettings').open = true;
          throw new Error(text('CH' + channel.channel + ' 的量程未覆盖脉冲高低判据。请增大 V/div 或调整偏移，让 ' + number(config.eventLowVolts) + ' V 到 ' + number(config.eventHighVolts) + ' V 都在有效范围内。',
            'CH' + channel.channel + ' scale does not cover the pulse thresholds. Increase V/div or adjust offset to include ' + number(config.eventLowVolts) + ' V through ' + number(config.eventHighVolts) + ' V.'));
        }
      }
      generator = { ip: $('generatorIp').value.trim(), port: DEFAULT_GENERATOR_PORT, selectedChannel: Number($('generatorChannel').value) };
    } catch (error) { setStatus(error.message, error.message, 'fail'); return; }
    const session = { stopReason: '', bridge: null, completed: 0 }; active = session;
    points = []; summary = null; lastRestoration = null; lastAxis = config.axis; renderResults(); $('generatorSweepSavedPath').hidden = true;
    state.scope.captureBusy = true; syncPeers();
    try {
      setStatus('正在回读芯片和发生器，准备扫描。', 'Reading chip and generator settings and preparing the sweep.', 'running');
      const chip = await snapshot(chipChannel);
      if (session.stopReason) throw new Error(session.stopReason);
      session.bridge = openBridge();
      const ready = await session.bridge.request({ type: 'start', protocol: 1, chipChannel, chip, settings: config, scope, generator, operatorConfirmation: { wiringConfirmed: true }, webBuild: BUILD }, 'ready');
      if (ready.generatorSweepSupported === false) throw new Error(text('当前数据桥不支持脉冲边界扫描，请重启新版桥。', 'Restart the updated bridge to enable pulse boundary sweeps.'));
      const total = ready.total ?? ready.plan?.length ?? makePlan(config).length;
      let boundaryStop = false;
      for (let index = 1; index <= total; index += 1) {
        syncControls(); if (session.stopReason) break;
        const actualChip = await snapshot(chipChannel);
        if (session.stopReason) break;
        setStatus('正在扫描第 ' + index + '/' + total + ' 档。', 'Sweeping point ' + index + '/' + total + '.', 'running');
        const saved = await session.bridge.request({ type: 'step', index, chip: actualChip }, 'point-saved', 300000);
        session.completed = saved.completed ?? index;
        boundaryStop = Boolean(saved.shouldStop || saved.stopRequested || (config.stopOnFailure && saved.summary?.boundaryFound));
        if (boundaryStop) break;
      }
      if (session.stopReason) {
        const result = await session.bridge.request({ type: 'abort', reason: session.stopReason }, 'aborted', 45000);
        setStatus('扫描已停止，保存 ' + session.completed + ' 档。' + restorationText(result), 'Sweep stopped after ' + session.completed + ' saved points. ' + restorationText(result), result.restorationError ? 'fail' : 'warn');
      } else {
        const result = await session.bridge.request({ type: 'finish' }, 'complete', 45000);
        const archive = result.archiveRequestError;
        const bracketed = Array.isArray(summary?.boundary?.bracket);
        const outcomeZh = boundaryStop ? bracketed ? '已确认脉冲边界。' : '已确认脉冲异常，扫描已停止。' : '扫描完成。';
        const outcomeEn = boundaryStop ? bracketed ? 'Pulse boundary confirmed. ' : 'Pulse failure confirmed; the sweep stopped. ' : 'Sweep completed. ';
        setStatus(outcomeZh + restorationText(result) + (archive ? '归档排队失败，原件已保存。' : '原始数据已保存，已请求整轮归档。'),
          outcomeEn + restorationText(result) + (archive ? 'Archive request failed; originals are saved.' : 'Originals saved and a full-run archive requested.'), result.restorationError || archive ? 'warn' : 'pass');
      }
    } catch (error) {
      let restored = lastRestoration ? restorationText(lastRestoration) : '';
      if (session.bridge?.available) { try { const result = await session.bridge.request({ type: 'abort', reason: error.message }, 'aborted', 45000); restored = restorationText(result); } catch (_) { restored = text('请核对发生器是否恢复。', 'Verify generator restoration.'); } }
      setStatus('扫描未完成　' + error.message + '。' + restored, 'Sweep incomplete. ' + error.message + '. ' + restored, 'fail');
    } finally { session.bridge?.close(); active = null; state.scope.captureBusy = false; syncPeers(); }
  }
  function restorationText(message) {
    if (message.restorationError) return text('发生器恢复失败　', 'Generator restoration failed. ') + message.restorationError;
    if (message.generatorRestored === false) return text('发生器恢复尚未确认。', 'Generator restoration is unconfirmed. ');
    if (message.generatorRestored === true) return text('发生器已恢复开始前设置。', 'Generator restored to its initial settings. ');
    return text('请核对发生器恢复状态。', 'Verify generator restoration. ');
  }
  function stop() { if (!active || active.stopReason) return; active.stopReason = text('用户停止', 'Stopped by user'); setStatus('当前档保存后停止并恢复发生器。', 'Stopping after the current point is saved, then restoring the generator.', 'running'); syncControls(); }
  function localize() { labels.forEach(label => { label.node.textContent = text(label.zh, label.en); }); setStatus(status.zh, status.en, status.level); renderPlan(); renderResults(); }
  $('generatorSweepAxis').addEventListener('change', () => {
    const frequency = $('generatorSweepAxis').value === 'frequency';
    $('generatorSweepStartValue').value = frequency ? '1000' : '1'; $('generatorSweepEndValue').value = frequency ? '100000' : '0.1';
    $('generatorSweepStep').value = frequency ? '1000' : '0.1'; $('generatorSweepValues').value = frequency ? '1000, 2000, 5000, 10000, 20000, 50000, 100000' : '1, 0.8, 0.6, 0.4, 0.2, 0.1';
    $('generatorSweepReady').checked = false; renderPlan();
  });
  for (const field of panel.querySelectorAll('input, select')) field.addEventListener('input', () => { renderPlan(); });
  $('generatorSweepStart').addEventListener('click', () => { void start(); });
  $('generatorSweepStop').addEventListener('click', stop);
  $('languageSelect').addEventListener('change', localize);
  window.addEventListener('beforeunload', () => { if (active) active.bridge?.close(); });
  window.generatorSweepControls = { running: () => Boolean(active), syncControls, stop, localize };
  localize();
})();
