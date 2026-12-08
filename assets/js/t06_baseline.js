'use strict';

(() => {
  const panel = $('t06Baseline');
  const startInput = $('t06StartMv');
  const endInput = $('t06EndMv');
  const gainSelect = $('t06GainCode');
  const chipChannelSelect = $('t06ChipChannel');
  const pruningEnabled = $('t06PruningEnabled');
  const pruningVoltageFormula = $('t06PruningVoltageFormula');
  const pruningThresholdFormula = $('t06PruningThresholdFormula');
  const pruningSummary = $('t06PruningSummary');
  const probeChannelSelect = $('t06ProbeChannel');
  const vrhSelect = $('t06VrhMode');
  const frequencyInput = $('t06FrequencyHz');
  const amplitudeInput = $('t06AmplitudeVpp');
  const conditionsNode = $('t06ConditionsSummary');
  const slopeNode = $('t06SignalSlope');
  const samplingPlanNode = $('t06SamplingPlan');
  const triggerSource = $('t06TriggerSource');
  const triggerSlope = $('t06TriggerSlope');
  const triggerLevel = $('t06TriggerLevel');
  const memoryDepth = $('t06MemoryDepth');
  const probeButtons = [[1, $('t06Ch1ProbeOneBtn')], [10, $('t06Ch1ProbeTenBtn')]];
  const probeStatusNode = $('t06Ch1ProbeStatus');
  const startButton = $('t06StartBtn');
  const resumeButton = $('t06ResumeBtn');
  const stopButton = $('t06StopBtn');
  const statusNode = $('t06Status');
  const lastCaptureNode = $('t06LastCapture');
  const assessmentNode = $('t06Assessment');
  const samplingNode = $('t06Sampling');
  const powerFields = POWER_CONTROL_REGISTER.fields.map((field) => {
    const label = document.createElement('label');
    const title = document.createElement('span');
    title.textContent = field.label + '功耗';
    title.dataset.t06En = ({ pwrCtl: 'Global power', ampIn: 'Input amplifier power',
      pga: 'PGA power', sampAmp: 'Sampling amplifier power', comp: 'Comparator power' })[field.key];
    const select = document.createElement('select');
    select.id = 't06Power' + field.element;
    const keep = document.createElement('option');
    keep.value = 'current';
    keep.textContent = '保持当前';
    keep.dataset.t06En = 'Keep current';
    select.appendChild(keep);
    POWER_LEVELS.forEach((level, code) => select.add(new Option(level.percent + '%', String(code))));
    label.append(title, select);
    $('t06PowerFields').appendChild(label);
    return { ...field, select };
  });
  const labels = Array.from(panel.querySelectorAll('[data-t06-en]'), (node) => ({
    node, zh: node.textContent, en: node.dataset.t06En,
  }));
  const userStopReason = 'Stopped by user';
  const bleStopReason = 'Chip BLE disconnected';
  const gainMask = 0x003c;
  const vrhMask = 0x1800;
  const legacyThresholdEncoding = 'code-plus-one-times-8mv-v1';
  const thresholdEncodings = [legacyThresholdEncoding, CHANNEL_VTH.encoding];
  const samplingPolicy = 'two-cycles-target-points-v1';
  const inputScaleVolts = 0.5;
  const scopeSignals = ['AIN1P', 'AIN1N', 'AIN1UP', 'AIN1DP'];
  const scopeFields = scopeSignals.map((signal, index) => {
    const channel = index + 1;
    const prefix = `t06ScopeCh${channel}`;
    const fields = {
      channel,
      probeId: `${prefix}ProbeRatio`,
      scaleId: `${prefix}Scale`, scaleUnitId: `${prefix}ScaleUnit`,
      offsetId: `${prefix}Offset`, offsetUnitId: `${prefix}OffsetUnit`,
    };
    const row = document.createElement('tr');
    row.innerHTML = `
      <th scope="row" id="${prefix}Signal">CH${channel} · ${signal}</th>
      <td><select id="${fields.probeId}"><option value="1">×1</option><option value="10" selected>×10</option></select></td>
      <td><div class="scope-setting-value">
        <input id="${fields.scaleId}" type="number" min="0" step="any" inputmode="decimal">
        <select id="${fields.scaleUnitId}"><option value="0.001">mV/div</option><option value="1">V/div</option></select>
      </div></td>
      <td><div class="scope-setting-value">
        <input id="${fields.offsetId}" type="number" step="any" inputmode="text">
        <select id="${fields.offsetUnitId}"><option value="0.001">mV</option><option value="1">V</option></select>
      </div></td>`;
    $('t06ScopeChannels').appendChild(row);
    const defaults = DEFAULT_SCOPE_CHANNEL_SETTINGS[channel === 3 ? 4 : channel];
    const scale = channel <= 2 ? inputScaleVolts / Number(defaults.scaleUnit) : defaults.scale;
    $(fields.scaleId).value = String(scale);
    $(fields.scaleUnitId).value = defaults.scaleUnit;
    $(fields.offsetId).value = String(defaults.offset);
    $(fields.offsetUnitId).value = defaults.offsetUnit;
    bindScopeUnitChange(fields.scaleId, fields.scaleUnitId);
    bindScopeUnitChange(fields.offsetId, fields.offsetUnitId);
    return fields;
  });
  let current = null;
  let batchOwner = false;
  let adoptedConditions = null;
  let lastCapture = null;
  let probeStatus = null;
  let status = {
    zh: '连接芯片 BLE，并准备信号发生器与示波器。',
    en: 'Connect chip BLE and prepare the generator and oscilloscope.', level: 'idle',
  };

  function selectedChipChannel() {
    const channel = Number(chipChannelSelect.value);
    if (!Number.isInteger(channel) || channel < 0 || channel > 3) throw new Error('Select ASC CH0–CH3');
    return channel;
  }

  function requestedPruningPolicy() {
    return pruningEnabled.checked ? { version: 1, voltageFormula: pruningVoltageFormula.value,
      thresholdFormula: pruningThresholdFormula.value, peakLimitVolts: 4.78, commonModeVolts: 2.7, emptyCaptureLimit: 5 } : null;
  }

  function renderPruning(settings) {
    const policy = adoptedConditions ? adoptedConditions.pruningPolicy : requestedPruningPolicy();
    if (!policy) {
      pruningSummary.textContent = scopeSettingsText('本单组不剪枝，按所选起止码逐档保存。', 'No standalone pruning; capture every code in the requested range.');
      return;
    }
    const gains = [0.5, 2/3, 0.8, 1, 4/3, 2, 8/3, 4, 0.25, 1/3, 0.4, 0.5, 2/3, 1, 4/3, 2];
    const gain = gains[settings.gainCode];
    if (!Number.isFinite(gain) || !Number.isFinite(settings.amplitudeVpp)) {
      pruningSummary.textContent = scopeSettingsText('启用剪枝；保持当前PGA将在开始回读后计算上限。', 'Pruning enabled; limits for Keep current PGA are calculated after readback.');
      return;
    }
    const peak = policy.voltageFormula === 'biased-differential' ? 2.7 + settings.amplitudeVpp * gain / 2 : (settings.amplitudeVpp / 2 + 2.7) * gain;
    const limit = 1000 * (policy.thresholdFormula === 'input-times-gain' ? settings.amplitudeVpp * gain : settings.amplitudeVpp / gain);
    const code = Math.min(255, Math.max(0, Math.floor(limit / 8 + 1e-9)));
    pruningSummary.textContent = scopeSettingsText(`工程估算峰值 ${formattedNumber(peak, 4)} V（限4.78 V）${peak > 4.78 ? '，整组将跳过' : ''}；DAC名义上限 ${formattedNumber(limit)} mV / 码0x${code.toString(16).toUpperCase().padStart(2,'0')}；连续五档双零事件剪掉余下高码。`,
      `Engineering peak ${formattedNumber(peak, 4)} V (limit 4.78 V)${peak > 4.78 ? '; condition will be skipped' : ''}; nominal DAC limit ${formattedNumber(limit)} mV / code 0x${code.toString(16).toUpperCase().padStart(2,'0')}; five successful empty captures prune the remaining tail.`);
  }

  function renderStatus() {
    if (current?.onProgress) { publishProgress(); return; }
    statusNode.textContent = scopeSettingsText(status.zh, status.en);
    statusNode.className = `scope-settings-status ${status.level}`;
  }

  function setStatus(zh, en, level) {
    status = { zh, en, level };
    renderStatus();
  }

  function publishProgress() {
    if (!current?.onProgress) return;
    const { batchContext, completed, total, skipped, path, runName, code, millivolts, captureProgress } = current;
    try {
      current.onProgress({ ...batchContext, completed, total, skipped, savedPath: path, runName, code, millivolts,
        ...captureProgress, zh: status.zh.replace(/T06 基线/g, '本组采集'),
        en: status.en.replace(/T06 baseline/g, 'Condition acquisition'), level: status.level,
        lastCapture: capturePresentation(), lastCaptureData: lastCapture,
        supplyMeasurement: current.supplyMeasurement || null });
    } catch (error) { console.error('T06 progress display failed', error); }
  }

  function renderProbeStatus() {
    probeStatusNode.hidden = !probeStatus;
    if (probeStatus) {
      probeStatusNode.textContent = scopeSettingsText(probeStatus.zh, probeStatus.en);
      probeStatusNode.className = `scope-settings-status ${probeStatus.level}`;
    }
  }

  function setProbeStatus(zh, en, level) {
    probeStatus = { zh, en, level };
    renderProbeStatus();
  }

  function formattedNumber(value, maximumFractionDigits = 2) {
    return value.toLocaleString(scopeSettingsText('zh-CN', 'en-US'), { maximumFractionDigits });
  }

  function renderRunConditions() {
    if (current?.onProgress) return;
    if (adoptedConditions && !adoptedConditions.settings) {
      conditionsNode.textContent = scopeSettingsText('正在读取续扫记录中的测试条件…', 'Reading the saved resume conditions…');
      slopeNode.textContent = '';
      samplingPlanNode.textContent = '';
      return;
    }
    const settings = adoptedConditions?.settings || {
      gainCode: gainSelect.value === 'current' ? null : Number(gainSelect.value),
      vrhMode: vrhSelect.value === 'current' ? null : Number(vrhSelect.value),
      frequencyHz: frequencyInput.checkValidity() ? frequencyInput.valueAsNumber : NaN,
      amplitudeVpp: amplitudeInput.checkValidity() ? amplitudeInput.valueAsNumber : NaN,
      powerLevels: Object.fromEntries(powerFields.map((field) => [field.key, selectedCode(field.select, 7)])),
    };
    const chipChannel = adoptedConditions?.chipChannel ?? selectedChipChannel();
    ['P','N','UP','DP'].forEach((suffix, i) => { $(`t06ScopeCh${i+1}Signal`).textContent = `CH${i+1} · AIN${chipChannel}${suffix}`; });
    renderPruning(settings);
    const optionLabel = (select, code) => code == null
      ? scopeSettingsText('保持当前（开始时回读确认）', 'Keep current (determined by startup readback)')
      : Array.from(select.options).find((option) => option.value === String(code))?.textContent
        || scopeSettingsText('无效选择', 'Invalid selection');
    const frequency = Number.isFinite(settings.frequencyHz) && settings.frequencyHz > 0
      ? `${formattedNumber(settings.frequencyHz, 6)} Hz` : scopeSettingsText('待输入有效值', 'enter a valid value');
    const amplitude = Number.isFinite(settings.amplitudeVpp) && settings.amplitudeVpp > 0
      ? `${formattedNumber(settings.amplitudeVpp, 6)} Vpp` : scopeSettingsText('待输入有效值', 'enter a valid value');
    let heading = scopeSettingsText('本轮设定', 'Requested run conditions');
    if (adoptedConditions) {
      heading = adoptedConditions.resumed
        ? scopeSettingsText('续扫保存条件', 'Saved resume conditions')
        : scopeSettingsText('本轮待应用条件', 'Pending run conditions');
      if (adoptedConditions.confirmed) {
        heading = adoptedConditions.resumed
          ? scopeSettingsText('续扫采用条件', 'Adopted resume conditions')
          : scopeSettingsText('本轮采用条件', 'Adopted run conditions');
      }
    }
    conditionsNode.textContent = `${heading} · PGA ${optionLabel(gainSelect, settings.gainCode)} · VRH ${optionLabel(vrhSelect, settings.vrhMode)} · ${scopeSettingsText('频率', 'Frequency')} ${frequency} · ${scopeSettingsText('差分幅度', 'Differential amplitude')} ${amplitude}`;
    const powerSummary = powerFields.map((field) => {
      const level = settings.powerLevels?.[field.key];
      return `${scopeSettingsText(field.label, field.name)} ${Number.isInteger(level)
        ? POWER_LEVELS[level].percent + '%' : scopeSettingsText('保持当前', 'Keep current')}`;
    });
    conditionsNode.textContent += ' · ' + powerSummary.join(' / ');
    conditionsNode.textContent += ` · ASC CH${chipChannel}`;
    const risingSlope = 2 * settings.frequencyHz * settings.amplitudeVpp;
    slopeNode.textContent = Number.isFinite(risingSlope) && risingSlope > 0
      ? scopeSettingsText(
        `50% 对称差分三角波的理论上升斜率（信号源设定） ${formattedNumber(risingSlope, 6)} V/s = ${formattedNumber(risingSlope / 1000, 6)} mV/µs · 2 × f × Vpp`,
        `Theoretical rising slope of the 50% symmetric differential triangle (source setpoint) ${formattedNumber(risingSlope, 6)} V/s = ${formattedNumber(risingSlope / 1000, 6)} mV/µs · 2 × f × Vpp`)
      : scopeSettingsText('输入有效频率与差分幅度后计算理论上升斜率。', 'Enter a valid frequency and differential amplitude to calculate the theoretical rising slope.');
    if (adoptedConditions?.resumed && adoptedConditions.samplingPolicy !== samplingPolicy) {
      samplingPlanNode.textContent = scopeSettingsText('续扫沿用历史采集策略：从 RAW 记录中保存两个周期，点数以实际回读为准。',
        'Resume retains the historical acquisition policy: save two cycles from the RAW record with the actual sample count.');
    } else {
      const points = adoptedConditions?.targetPoints || Number(memoryDepth.value);
      const rate = points * settings.frequencyHz / 2;
      samplingPlanNode.textContent = Number.isFinite(rate) && rate > 0
        ? scopeSettingsText(`采样目标：两个周期（${formattedTime(2 / settings.frequencyHz)}）保存 ${formattedNumber(points)} 个真实点/通道，所需采样率 ${formattedSampleRate(rate)}。超过四通道 2 GSa/s 或仪器档位限制时，使用可达到的最高采样率并保存实际点数，不补点。`,
          `Sampling target: ${formattedNumber(points)} real points/channel over two cycles (${formattedTime(2 / settings.frequencyHz)}), requiring ${formattedSampleRate(rate)}. Above the four-channel 2 GSa/s or available rate limit, save the maximum real samples available; no samples are fabricated.`)
        : scopeSettingsText('输入有效频率后计算两周期的目标采样率。', 'Enter a valid frequency to calculate the two-cycle sample-rate target.');
    }
  }

  function formattedTime(seconds) {
    if (seconds >= 1) return `${formattedNumber(seconds, 4)} s`;
    if (seconds >= 1e-3) return `${formattedNumber(seconds * 1e3, 4)} ms`;
    if (seconds >= 1e-6) return `${formattedNumber(seconds * 1e6, 4)} µs`;
    return `${formattedNumber(seconds * 1e9, 4)} ns`;
  }

  function formattedSampleRate(rate) {
    if (rate >= 1e9) return `${formattedNumber(rate / 1e9, 4)} GSa/s`;
    if (rate >= 1e6) return `${formattedNumber(rate / 1e6, 4)} MSa/s`;
    if (rate >= 1e3) return `${formattedNumber(rate / 1e3, 4)} kSa/s`;
    return `${formattedNumber(rate, 4)} Sa/s`;
  }

  function formatDirection(label, reading) {
    const mean = Number.isFinite(reading.meanMillivolts)
      ? `${formattedNumber(reading.meanMillivolts)} mV`
      : scopeSettingsText('样本不足', 'insufficient samples');
    const opposite = reading.pairing === 'opposite-direction';
    const eventCount = reading.eventCount ?? scopeSettingsText('未计算', 'not calculated');
    return scopeSettingsText(`${label} ${mean}（${reading.count} 段有效步幅，${eventCount} 个事件${opposite ? '，以上一反向事件为参考' : ''}）`,
      `${label} ${mean} (${reading.count} eligible steps, ${eventCount} events${opposite ? ', using the previous opposite event as reference' : ''})`);
  }

  function capturePresentation(capture = lastCapture) {
    const { assessment, window: captureWindow, millivolts, inputAmplitudeVerified, screenshotStatus } = capture || {};
    const amplitudeWarning = inputAmplitudeVerified === false;
    const screenshotMissing = screenshotStatus === 'missing';
    const pointTargetMissed = captureWindow?.pointTargetMet === false;
    const qualityWarning = assessment?.quality === 'review-required';
    const presentation = { visible: Boolean(assessment || captureWindow),
      level: amplitudeWarning || screenshotMissing || pointTargetMissed || qualityWarning || (assessment && assessment.status !== 'ok') ? 'warn' : 'idle',
      assessment: '', sampling: '' };
    const threshold = scopeSettingsText(`最近保存 ${millivolts} mV 档的平均输入阈值`, `Mean input thresholds for the latest saved ${millivolts} mV code`);
    const thresholdSummary = assessment
      ? `${threshold} · ${formatDirection('UP', assessment.up)} · ${formatDirection('DOWN', assessment.down)}`
      : '';
    const measuredVpp = captureWindow?.inputDifferentialVpp;
    const amplitudeStatus = amplitudeWarning && (Number.isFinite(measuredVpp)
      ? scopeSettingsText(`差分输入实测 ${formattedNumber(measuredVpp, 4)} Vpp，超出设定容差。`,
        `Measured differential input ${formattedNumber(measuredVpp, 4)} Vpp is outside the set tolerance.`)
      : scopeSettingsText('差分输入幅度超出设定容差。', 'Differential input amplitude is outside the set tolerance.'));
    const screenshotWarning = screenshotMissing && scopeSettingsText('示波器截图读取超时或失败，波形已保存。', 'Scope screenshot read failed. Waveforms were saved.');
    const qualityStatus = qualityWarning && scopeSettingsText('阈值已算出，但输入纹波、有效样本数或两种算法一致性需要复核，详见 assessment.json。',
      'Thresholds were calculated, but input ripple, sample count or agreement between methods needs review; see assessment.json.');
    const analysisError = assessment?.status === 'error' && scopeSettingsText('计算失败；原始数据已保存，采集继续，可稍后重新计算。',
      'Analysis failed; RAW data were saved and acquisition continues. Recalculate later.');
    presentation.assessment = [thresholdSummary, amplitudeStatus, screenshotWarning, qualityStatus, analysisError].filter(Boolean).join(' · ');
    if (!captureWindow) {
      return presentation;
    }
    const { cycles, durationSeconds, pointsPerChannel, sampleIntervalSeconds, sampleRateSaPerSecond,
      rawCycles, rawPointsPerChannel } = captureWindow;
    const duration = formattedTime(durationSeconds);
    const interval = formattedTime(sampleIntervalSeconds);
    const rate = formattedSampleRate(sampleRateSaPerSecond);
    const savedPoints = formattedNumber(pointsPerChannel);
    const rawPoints = formattedNumber(rawPointsPerChannel);
    const rawCoverage = formattedNumber(rawCycles);
    presentation.sampling = scopeSettingsText(
      `保存 ${cycles} 周期（${duration}，${savedPoints} 点/通道），实际时间分辨率 ${interval}/点（${rate}）。RAW 内存覆盖约 ${rawCoverage} 周期（${rawPoints} 点/通道）。`,
      `Saved ${cycles} cycles (${duration}, ${savedPoints} points/channel) at ${interval}/sample (${rate}). RAW memory covers about ${rawCoverage} cycles (${rawPoints} points/channel).`,
    );
    if (Number.isInteger(captureWindow.targetPointsPerChannel) && Number.isFinite(captureWindow.targetSampleRateSaPerSecond)) {
      presentation.sampling += scopeSettingsText(` 目标 ${formattedNumber(captureWindow.targetPointsPerChannel)} 点/通道（${formattedSampleRate(captureWindow.targetSampleRateSaPerSecond)}），${captureWindow.pointTargetMet ? '已达到' : '未达到'}。`,
        ` Target ${formattedNumber(captureWindow.targetPointsPerChannel)} points/channel (${formattedSampleRate(captureWindow.targetSampleRateSaPerSecond)}): ${captureWindow.pointTargetMet ? 'met' : 'not met'}.`);
      if (!captureWindow.pointTargetMet) presentation.sampling += scopeSettingsText(' 已按仪器实际能力保存两周期的真实数据。', ' Two cycles of real samples were saved at the available scope rate.');
    }
    return presentation;
  }

  function renderLastCapture() {
    if (current?.onProgress) { publishProgress(); return; }
    const view = capturePresentation();
    lastCaptureNode.hidden = !view.visible;
    lastCaptureNode.className = `scope-settings-status ${view.level}`;
    assessmentNode.textContent = view.assessment;
    samplingNode.textContent = view.sampling;
  }

  function localize() {
    for (const { node, zh, en } of labels) node.textContent = scopeSettingsText(zh, en);
    for (const { channel, scaleId, scaleUnitId, offsetId, offsetUnitId } of scopeFields) {
      for (const [id, zh, en] of [
        [scaleId, '垂直量程', 'vertical scale'], [scaleUnitId, '量程单位', 'scale unit'],
        [offsetId, '垂直偏移', 'vertical offset'], [offsetUnitId, '偏移单位', 'offset unit'],
      ]) {
        $(id).setAttribute('aria-label', `CH${channel} ${scopeSettingsText(zh, en)}`);
      }
    }
    triggerLevel.placeholder = scopeSettingsText('自动（量程中心）', 'Auto (range center)');
    renderStatus();
    renderProbeStatus();
    renderLastCapture();
    renderRunConditions();
  }

  function chipConnected() {
    return Boolean(state.server?.connected && state.chars.regReq);
  }

  function otherOperationBusy(ignoreBatchOwner = false) {
    const scope = state.scope;
    return (scope.captureBusy && !(ignoreBatchOwner && batchOwner && !current)) || scope.settingsBusy || scope.thresholdBusy || scope.analogBusy
      || state.autoTest.running || state.instrumentsOffBusy || state.supply.busy
      || activeConsoleActions > 0 || $('generatorStatus').classList.contains('running');
  }

  function syncControls() {
    if (current?.needsChip && !chipConnected()) current.stopReason = bleStopReason;
    const queueBusy = Boolean(window.t06BatchControls?.running?.() || window.t06PgaCompareControls?.running?.());
    const busy = Boolean(current) || batchOwner || queueBusy || otherOperationBusy();
    startButton.disabled = busy || !chipConnected();
    resumeButton.disabled = busy;
    for (const [, button] of probeButtons) button.disabled = busy;
    stopButton.disabled = !current || !current.canStop || Boolean(current.stopReason);
    for (const field of panel.querySelectorAll('input, select')) {
      field.disabled = Boolean(current) || batchOwner || queueBusy;
    }
  }

  async function setCh1ProbeRatio(probeRatio) {
    if (current || otherOperationBusy()) return;
    state.scope.settingsBusy = true;
    syncScopeSettingsControls();
    const channel = Number(probeChannelSelect.value);
    setProbeStatus(`正在设置并回读 CH${channel} ×${probeRatio}…`, `Setting and reading back CH${channel} ×${probeRatio}…`, 'running');
    try {
      const response = await sendScopeSettingsCommand({
        type: channel === 1 ? 'ch1-probe' : 'channel-probe', ...(channel === 1 ? {} : { channel }), ip: normalizedScopeIp(), port: DEFAULT_SCOPE_PORT, probeRatio,
      });
      const actual = response.settings?.probeRatio;
      if (channel !== 1 && response.settings?.channel !== channel) throw new Error('Probe readback returned the wrong scope input channel');
      if (!Number.isFinite(actual) || actual <= 0) {
        throw new Error(scopeSettingsText('示波器回读的探头倍率无效。', 'The oscilloscope probe attenuation readback is invalid.'));
      }
      if (actual === probeRatio && response.state === 'ok' && !response.mismatches?.length) {
        $(`t06ScopeCh${channel}ProbeRatio`).value = String(probeRatio);
        setProbeStatus(`CH${channel} 探头倍率回读为 ×${actual}。`, `CH${channel} probe attenuation reads ×${actual}.`, 'pass');
      } else {
        const detail = response.mismatches?.join(' · ');
        const suffix = detail ? ` · ${detail}` : '';
        setProbeStatus(`请求 CH${channel} ×${probeRatio}，示波器回读 ×${actual}。${suffix}`,
          `Requested CH${channel} ×${probeRatio}. The oscilloscope reads ×${actual}.${suffix}`, 'warn');
      }
    } catch (error) {
      setProbeStatus(`CH${channel} 探头倍率设置失败。${error.message}`, `Could not set CH${channel} probe attenuation. ${error.message}`, 'fail');
    } finally {
      state.scope.settingsBusy = false;
      syncScopeSettingsControls();
    }
  }

  function thresholdCode(input) {
    const code = input.valueAsNumber / CHANNEL_VTH.stepMillivolts;
    if (!Number.isInteger(code) || code < 1 || code > 255) {
      throw new Error(scopeSettingsText('阈值范围为 8–2040 mV，步进 8 mV。', 'Thresholds must be 8–2040 mV in 8 mV steps.'));
    }
    return code;
  }

  function selectedCode(select, maximum) {
    if (select.value === 'current') return null;
    const code = Number(select.value);
    if (!select.value || !Number.isInteger(code) || code < 0 || code > maximum) {
      throw new Error(scopeSettingsText('PGA 或 VRH 选择无效。', 'Invalid PGA gain or VRH mode.'));
    }
    return code;
  }

  function signalValue(input, zh, en) {
    const value = input.valueAsNumber;
    if (!Number.isFinite(value) || value < Number(input.min) || value > Number(input.max)) {
      throw new Error(scopeSettingsText(zh, en));
    }
    return value;
  }

  function requestedScopeSettings() {
    const sourceChannel = Number(triggerSource.value);
    const slope = triggerSlope.value;
    const levelVolts = triggerLevel.value.trim() ? triggerLevel.valueAsNumber : null;
    if (triggerLevel.validity.badInput || (levelVolts !== null && !Number.isFinite(levelVolts))) {
      triggerLevel.focus();
      throw new Error(scopeSettingsText('请输入有效的触发电平，或留空使用量程中心。',
        'Enter a finite trigger level or leave it blank to use the range center.'));
    }
    const channels = scopeFields.map(({ channel, probeId, scaleId, scaleUnitId, offsetId, offsetUnitId }) => ({
      channel,
      probeRatio: Number($(probeId).value),
      scaleVolts: scopeSettingValue(scaleId, scaleUnitId, `CH${channel} V/div`, true),
      offsetVolts: scopeSettingValue(offsetId, offsetUnitId, `CH${channel} ${scopeSettingsText('偏移', 'offset')}`, false),
    }));
    return {
      ip: normalizedScopeIp(), port: DEFAULT_SCOPE_PORT,
      memoryDepth: Number(memoryDepth.value),
      channels, trigger: { sourceChannel, slope, levelVolts },
    };
  }

  function bridgeUrl() {
    const url = new URL($('scopeStreamUrl').value.trim());
    if (url.protocol !== 'ws:' && url.protocol !== 'wss:') {
      throw new Error(scopeSettingsText('数据桥地址必须使用 ws:// 或 wss://。', 'The bridge URL must use ws:// or wss://.'));
    }
    url.pathname = '/t06';
    url.search = '';
    url.hash = '';
    const accessKey = $('scopeAccessKey').value;
    if (accessKey) url.searchParams.set('key', accessKey);
    return url.href;
  }

  async function readRegister(register) {
    const response = await sendRegReq({ target: 1, op: REG.READ, width: 2, addr: register.addr, value: 0, mask: 0xffff });
    if (response.status !== REG.OK || !Number.isInteger(response.value) || response.value < 0 || response.value > 0xffff) {
      throw new Error(scopeSettingsText(`芯片 ${register.name} 回读失败。`, `Chip ${register.name} readback failed.`));
    }
    return response.value;
  }

  async function readChipSettings(chipChannel = 1) {
    return {
      ch1Ctrl: await readRegister(CHANNEL_REGISTERS[chipChannel][0]),
      ...(chipChannel === 1 ? {} : { chipChannel }),
      glbCtrl0: await readRegister(ANALOG_MONITOR_REGISTERS[0]),
      glbCtrl1: await readRegister(ANALOG_MONITOR_REGISTERS[1]),
      pwCtrl: await readRegister(POWER_CONTROL_REGISTER),
    };
  }

  async function writeRegisterField(register, value, mask) {
    const response = await sendRegReq({ target: 1, op: REG.UPDATE_BITS, width: 2, addr: register.addr, value, mask });
    if (response.status !== REG.OK) {
      throw new Error(scopeSettingsText(`芯片 ${register.name} 写入失败。`, `Chip ${register.name} write failed.`));
    }
  }

  async function configureChip(initial, settings, session) {
    if (session.batchContext && !session.allowPowerChanges && initial.pwCtrl !== session.fixedChip.pwCtrl) {
      throw new Error(scopeSettingsText('批量测试功耗寄存器发生变化，已停止；不会写回修改。',
        'Batch power register changed; stopped without writing it.'));
    }
    const gainBits = settings.gainCode << 2;
    const vrhBits = settings.vrhMode << 11;
    const expected = {
      ...initial,
      ch1Ctrl: (initial.ch1Ctrl & ~gainMask) | gainBits,
      glbCtrl0: (initial.glbCtrl0 & ~vrhMask) | vrhBits,
      glbCtrl1: initial.glbCtrl1,
    };
    if (settings.powerLevels) {
      const bits = powerFields.reduce((value, field) => value | (settings.powerLevels[field.key] << field.shift), 0);
      expected.pwCtrl = (initial.pwCtrl & ~POWER_CONTROL_REGISTER.mask) | bits;
    }
    if (expected.ch1Ctrl !== initial.ch1Ctrl) await writeRegisterField(CHANNEL_REGISTERS[session.chipChannel][0], gainBits, gainMask);
    if (session.stopReason === bleStopReason) return null;
    if (expected.glbCtrl0 !== initial.glbCtrl0) await writeRegisterField(ANALOG_MONITOR_REGISTERS[0], vrhBits, vrhMask);
    if (session.stopReason === bleStopReason) return null;
    if (expected.pwCtrl !== initial.pwCtrl) {
      if (session.batchContext && !session.allowPowerChanges) throw new Error('This batch phase cannot modify PW_CTRL');
      await writeRegisterField(POWER_CONTROL_REGISTER, expected.pwCtrl & POWER_CONTROL_REGISTER.mask, POWER_CONTROL_REGISTER.mask);
    }
    if (session.stopReason === bleStopReason) return null;
    const actual = await readChipSettings(session.chipChannel);
    if (actual.ch1Ctrl !== expected.ch1Ctrl || actual.glbCtrl0 !== expected.glbCtrl0
        || actual.glbCtrl1 !== expected.glbCtrl1 || actual.pwCtrl !== expected.pwCtrl) {
      throw new Error(scopeSettingsText('PGA、VRH 或五项功耗回读不一致，或其他固定寄存器位发生变化。',
        'PGA, VRH or power readback mismatched, or another fixed register field changed.'));
    }
    return actual;
  }

  function openBridge(url, recordPath) {
    const socket = new WebSocket(url);
    let pending = null;
    let failure = null;

    function settle(error, message) {
      if (!pending) return;
      const { resolve, reject, timer } = pending;
      pending = null;
      clearTimeout(timer);
      if (error) reject(error);
      else resolve(message);
    }

    function fail(error) {
      failure = error;
      settle(error);
      socket.close();
    }

    function armTimeout() {
      clearTimeout(pending.timer);
      pending.timer = setTimeout(() => fail(new Error(scopeSettingsText(
        '等待 T06 数据桥响应超时。', 'Timed out waiting for the T06 bridge.',
      ))), pending.timeout);
    }

    socket.addEventListener('open', () => {
      if (pending) socket.send(JSON.stringify(pending.command));
    });
    socket.addEventListener('message', (event) => {
      if (!pending) return;
      try {
        const message = JSON.parse(String(event.data));
        if (message.type !== 't06') throw new Error('Invalid T06 bridge response');
        recordPath(message.savedPath, message.runName);
        if (message.state === 'preparing' && pending.expected === 'ready') {
          armTimeout();
          if (message.phase === 'retrying-control') setStatus(
            `示波器控制回读超时，正在用新连接重试 ${message.attempt}/${message.maxAttempts}：${message.operation}。已保存数据保留。`,
            `Scope control readback timed out; retrying with a fresh connection ${message.attempt}/${message.maxAttempts}: ${message.operation}. Saved data are retained.`, 'running');
          return;
        }
        if (message.state === 'capture-progress' && pending.expected === 'saved') {
          armTimeout();
          pending.onProgress?.(message);
          return;
        }
        if (message.state === 'error') {
          if (pending.command.protocol === 8 && /protocol/i.test(message.message || '')) {
            throw new Error(scopeSettingsText('当前数据桥版本不支持 T06 续扫。请重启新版数据桥并刷新页面。',
              'The current bridge version does not support resuming T06. Restart the updated bridge and refresh the page.'));
          }
          if (pending.expected === 'ready' && /protocol/i.test(message.message || '')) {
            throw new Error(scopeSettingsText('当前数据桥版本不支持每档截图。请重启新版数据桥并刷新页面。',
              'The current bridge version does not support per-step screenshots. Restart the updated bridge and refresh the page.'));
          }
          const error = new Error(message.message || 'T06 bridge error');
          error.confirmedProgress = { completed: message.completed, total: message.total, skipped: message.skippedCodeCount };
          throw error;
        }
        if (message.state !== pending.expected && !(pending.expected === 'ready' && message.state === 'skipped')) throw new Error(`Unexpected T06 bridge response: ${message.state}`);
        settle(null, message);
      } catch (error) {
        fail(error);
      }
    });
    socket.addEventListener('error', () => fail(new Error(scopeSettingsText(
      '无法连接 T06 数据桥，请检查地址、密钥和数据桥版本。', 'Could not connect to T06. Check the bridge URL, access key and version.',
    ))));
    socket.addEventListener('close', () => {
      failure ||= new Error(scopeSettingsText('T06 数据桥连接已关闭。', 'The T06 bridge connection closed.'));
      settle(failure);
    });

    return {
      get available() { return !failure && socket.readyState === WebSocket.OPEN; },
      request(command, expected, timeout = 60000, onProgress) {
        if (failure) return Promise.reject(failure);
        return new Promise((resolve, reject) => {
          pending = { command, expected, resolve, reject, timeout, onProgress };
          armTimeout();
          if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(command));
        });
      },
      close() { socket.close(); },
    };
  }

  async function findInterruptedRun(url, context = null) {
    const discovery = openBridge(url, () => {});
    try {
      const run = await discovery.request({ type: 'resume-info', protocol: 8,
        chipChannel: context ? 1 : selectedChipChannel(),
        ...(context ? { batchContext: { batchId: context.batchId,
          jobId: context.jobId || `job_${String(context.jobIndex + 1).padStart(3, '0')}` }, resumeRun: context.childRun } : {}) },
      'resume-info', 15000);
      const id = run.runName || (typeof run.savedPath === 'string' ? run.savedPath.split(/[\\/]/).filter(Boolean).at(-1) : null);
      const { firstCode, lastCode, nextCode, completed, total, settings } = run;
      const skipped = Number.isInteger(run.skippedCodeCount) ? run.skippedCodeCount : 0;
      const thresholdEncoding = run.thresholdEncoding ?? legacyThresholdEncoding;
      const minimumCode = thresholdEncoding === CHANNEL_VTH.encoding && !context?.includeZero ? 1 : 0;
      if (!id || !Number.isInteger(firstCode) || !Number.isInteger(lastCode) || firstCode < minimumCode || lastCode > 255 ||
          firstCode > lastCode || total !== lastCode - firstCode + 1 || !Number.isInteger(completed) ||
          completed < 0 || completed > total || skipped < 0 || completed + skipped > total || nextCode !== firstCode + completed + skipped ||
          !Number.isInteger(settings?.gainCode) || settings.gainCode < 0 || settings.gainCode > 15 ||
          !Number.isInteger(settings?.vrhMode) || settings.vrhMode < 0 || settings.vrhMode > 3 ||
          !thresholdEncodings.includes(thresholdEncoding)) {
        throw new Error(scopeSettingsText('续扫记录信息无效。', 'The interrupted run returned invalid resume information.'));
      }
      const chipChannel = run.chipChannel ?? 1;
      if (!Number.isInteger(chipChannel) || chipChannel < 0 || chipChannel > 3 || (context && chipChannel !== 1)) throw new Error('Invalid saved ASC chip channel');
      return { ...run, id, thresholdEncoding, chipChannel };
    } finally {
      discovery.close();
    }
  }

  function requestedAcquisitionSettings() {
    return {
      scope: requestedScopeSettings(),
      generator: {
        ip: $('generatorIp').value.trim(), port: DEFAULT_GENERATOR_PORT,
        channel: Number($('generatorChannel').value), load: $('generatorLoad').value,
      },
    };
  }

  function requestedRunSettings() {
    const startCode = thresholdCode(startInput);
    const endCode = thresholdCode(endInput);
    if (endCode < startCode) throw new Error(scopeSettingsText('结束阈值必须大于或等于起始阈值。', 'The end threshold must be at or above the start threshold.'));
    return {
      startCode, endCode,
      chipChannel: selectedChipChannel(),
      ...(requestedPruningPolicy() ? { pruningPolicy: requestedPruningPolicy() } : {}),
      settings: {
        gainCode: selectedCode(gainSelect, 15),
        vrhMode: selectedCode(vrhSelect, 3),
        powerLevels: Object.fromEntries(powerFields.map((field) => [field.key, selectedCode(field.select, 7)])),
        frequencyHz: signalValue(frequencyInput, '输入频率必须在 0.001–50,000,000 Hz 范围内。',
          'Input frequency must be 0.001–50,000,000 Hz.'),
        amplitudeVpp: signalValue(amplitudeInput, '差分输入幅度必须在 0.001–8 Vpp 范围内。',
          'Differential input amplitude must be 0.001–8 Vpp.'),
      },
      ...requestedAcquisitionSettings(),
    };
  }

  async function startBaseline(resume = false, batch = null) {
    if (current || (!batch && (batchOwner || window.t06BatchControls?.running?.() || window.t06PgaCompareControls?.running?.()))
      || otherOperationBusy(Boolean(batch)) || (!resume && !chipConnected())) return;
    const session = { canStop: true, needsChip: !resume, stopReason: '', path: '', completed: 0, total: 0,
      chipChannel: batch ? 1 : selectedChipChannel() };
    session.skipped = 0;
    if (batch) {
      batch = { ...batch, job: { ...batch.job, ...(batch.job.settings || {}) } };
      Object.assign(session, { batchContext: { batchId: batch.batchId, jobId: batch.jobId || `job_${String(batch.jobIndex + 1).padStart(3, '0')}` }, fixedChip: batch.fixedChip });
      session.powerPhase = ['power-single', 'power-all'].includes(batch.job.phase);
      session.supplyMeasurement = batch.supplyMeasurement || null;
      if (typeof batch.onProgress === 'function') session.onProgress = batch.onProgress;
    }
    const singleRunView = session.onProgress ? { status, adoptedConditions, lastCapture } : null;
    if (singleRunView) { lastCapture = null; adoptedConditions = null; }
    let outcome = { status: 'failed', savedPath: '', completed: 0, total: 0 };
    current = session;
    state.scope.captureBusy = true;
    syncScopeSettingsControls();
    syncAutomationControls();
    let bridge = null;
    const path = () => session.path ? ` · ${session.path}` : '';
    const progress = () => `${session.completed}/${session.total}${session.skipped ? scopeSettingsText(`，剪枝 ${session.skipped} 档`, `, ${session.skipped} pruned`) : ''}`;

    try {
      const requested = resume ? null : batch ? {
        startCode: batch.includeZero ? 0 : 1, endCode: 255,
        chipChannel: 1,
        ...(batch.pruningPolicy ? { pruningPolicy: batch.pruningPolicy } : {}),
        settings: { gainCode: batch.job.gainCode, vrhMode: batch.job.vrhMode,
          frequencyHz: batch.job.frequencyHz, amplitudeVpp: batch.job.amplitudeVpp,
          powerLevels: session.powerPhase ? batch.job.powerLevels : Object.fromEntries(powerFields.map((field) => [field.key, (batch.fixedChip.pwCtrl >> field.shift) & 7])) },
        scope: batch.scope, generator: batch.generator,
      } : requestedRunSettings();
      adoptedConditions = { settings: requested?.settings || null, resumed: resume, confirmed: false,
        chipChannel: session.chipChannel, pruningPolicy: requested?.pruningPolicy || null,
        samplingPolicy: resume ? null : samplingPolicy, targetPoints: requested?.scope.memoryDepth };
      renderRunConditions();
      const url = bridgeUrl();
      let interrupted = null;
      if (resume) {
        setStatus('正在查找上次中断的 T06 记录…', 'Finding the last interrupted T06 run…', 'running');
        interrupted = await findInterruptedRun(url, batch);
        session.path = interrupted.savedPath;
        session.runName = interrupted.id;
        session.completed = interrupted.completed;
        session.skipped = interrupted.skippedCodeCount || 0;
        session.total = interrupted.total;
        session.chipChannel = interrupted.chipChannel;
        if (!batch) chipChannelSelect.value = String(session.chipChannel);
        adoptedConditions.chipChannel = session.chipChannel;
        adoptedConditions.pruningPolicy = interrupted.pruningPolicy || null;
        adoptedConditions.settings = interrupted.settings;
        adoptedConditions.samplingPolicy = interrupted.samplingPolicy;
        adoptedConditions.targetPoints = interrupted.requestedScopeMemoryDepth || interrupted.scope?.memoryDepth;
        renderRunConditions();
      } else {
        session.total = requested.endCode - requested.startCode + 1;
      }
      let firstPending = interrupted ? interrupted.nextCode : requested.startCode;
      const endCode = interrupted ? interrupted.lastCode : requested.endCode;
      let allStepsSaved = Boolean(interrupted && session.completed + session.skipped === session.total);
      lastCapture = null;
      renderLastCapture();
      let captureTimeout = 120000;

      let initial, settings;
      if (!session.stopReason && !allStepsSaved) {
        if (!chipConnected()) {
          throw new Error(scopeSettingsText('连接 ASC 芯片后可继续采集剩余阈值。', 'Connect the ASC chip to continue capturing the remaining thresholds.'));
        }
        session.needsChip = true;
        setStatus('正在回读芯片设置…', 'Reading chip settings…', 'running');
        initial = await readChipSettings(session.chipChannel);
        if (batch && ((!session.powerPhase && initial.pwCtrl !== batch.fixedChip.pwCtrl)
            || (initial.pwCtrl & 0x8000) !== (batch.fixedChip.pwCtrl & 0x8000) || initial.glbCtrl1 !== batch.fixedChip.glbCtrl1
            || (initial.glbCtrl0 & ~vrhMask) !== (batch.fixedChip.glbCtrl0 & ~vrhMask)
            || (initial.ch1Ctrl & 0xff & ~gainMask) !== (batch.fixedChip.ch1Ctrl & 0xff & ~gainMask))) {
          throw new Error('Batch fixed chip settings changed; power and fixed settings will not be rewritten');
        }
        if (!(initial.ch1Ctrl & 1) || (initial.glbCtrl1 & ANALOG_MONITOR_REGISTERS[1].mask)) {
          throw new Error(scopeSettingsText(`请先启用芯片 CH${session.chipChannel} 并选择正常采样（T_SAMP_PD=0）。`, `Enable chip CH${session.chipChannel} and select normal sampling (T_SAMP_PD=0) first.`));
        }
        settings = interrupted?.settings || {
          ...requested.settings,
          gainCode: requested.settings.gainCode ?? ((initial.ch1Ctrl & gainMask) >>> 2),
          vrhMode: requested.settings.vrhMode ?? ((initial.glbCtrl0 & vrhMask) >>> 11),
        };
        settings = { ...settings, powerLevels: Object.fromEntries(powerFields.map((field) =>
          [field.key, settings.powerLevels?.[field.key] ?? ((initial.pwCtrl >> field.shift) & 7)])) };
        adoptedConditions.settings = settings;
        renderRunConditions();
      }

      if (!allStepsSaved && state.scope.previewRequest) await state.scope.previewRequest;
      let chip;
      if (!session.stopReason) {
        if (interrupted) {
          setStatus(`正在恢复上次的 T06 设置，已保存 ${progress()} 档${path()}`,
            `Restoring the previous T06 settings. Saved ${progress()} thresholds${path()}`, 'running');
        } else {
          setStatus('正在预设三角波和示波器…', 'Preparing the triangle and oscilloscope…', 'running');
        }
        bridge = openBridge(url, (savedPath, runName) => {
          if (typeof savedPath === 'string' && savedPath) session.path = savedPath;
          if (typeof runName === 'string' && runName) session.runName = runName;
        });
        const start = interrupted ? { protocol: 8, resumeRun: interrupted.id, chipChannel: session.chipChannel }
          : { ...requested, protocol: 11, settings, thresholdEncoding: CHANNEL_VTH.encoding, samplingPolicy };
        if (batch) {
          start.batchContext = session.batchContext;
          if (!interrupted) start.protocol = 12;
          start.includeZero = Boolean(batch.includeZero);
        }
        if (initial) start.chip = initial;
        const ready = await bridge.request({ type: 'start', ...start, build: WEB_CONSOLE_BUILD }, 'ready', 90000);
        if ((ready.chipChannel ?? 1) !== session.chipChannel) {
          throw new Error(scopeSettingsText('数据桥未确认所选ASC通道，请重启新版数据桥；尚未写入PGA或阈值。', 'The bridge did not confirm the selected ASC channel. Restart the updated bridge; PGA and threshold were not written.'));
        }
        const runScope = interrupted?.scope || requested?.scope;
        if (runScope?.channels?.some((channel) => channel.probeRatio === 1) && ready.perChannelProbeRatiosSupported !== true) {
          throw new Error(scopeSettingsText('数据桥未确认独立探头倍率支持，请重启新版数据桥，避免按旧版强制×10采集。', 'The bridge did not confirm per-channel probe ratios. Restart the updated bridge before using ×1 probes.'));
        }
        if (!batch && (interrupted?.pruningPolicy || requested?.pruningPolicy) && ready.standalonePruningSupported !== true) {
          throw new Error(scopeSettingsText('数据桥未确认单组剪枝支持，请重启新版数据桥后重试。', 'The bridge did not confirm standalone pruning support. Restart the updated bridge.'));
        }
        if (ready.state === 'skipped') {
          session.skipped = ready.skippedCodeCount || session.total;
          session.canStop = false;
          outcome.status = 'skipped';
          const reason = ready.skipDecision?.reason || ready.reason || 'configured-engineering-estimate';
          setStatus(`本单组按剪枝规则跳过，未采集波形。原因：${reason}${path()}`, `Standalone condition skipped by the recorded pruning rule; no waveform measured. Reason: ${reason}${path()}`, 'warn');
          return { ...outcome, savedPath: session.path, runName: session.runName, completed: 0, skipped: session.skipped, total: session.total };
        }
        if (ready.total !== session.total || !session.path) throw new Error('Invalid T06 run reservation');
        if (interrupted) {
          if (!Number.isInteger(ready.completed) || ready.completed < interrupted.completed ||
              ready.completed > session.total || ready.nextCode !== interrupted.firstCode + ready.completed + (ready.skippedCodeCount || 0)) {
            throw new Error(scopeSettingsText('续扫起点确认无效。', 'The bridge returned an invalid resume checkpoint.'));
          }
          session.completed = ready.completed;
          session.skipped = ready.skippedCodeCount || 0;
          firstPending = ready.nextCode;
          allStepsSaved = session.completed + session.skipped === session.total;
          if (allStepsSaved) {
            session.needsChip = false;
            if (session.stopReason === bleStopReason) session.stopReason = '';
          }
        }
        if (ready.cycles !== 2) {
          throw new Error(scopeSettingsText('数据桥未启用 T06 双周期采集。请重启新版数据桥并刷新页面。',
            'The bridge does not support two-cycle T06 capture. Restart the updated bridge and refresh the page.'));
        }
        if (batch && !allStepsSaved) {
          session.allowPowerChanges = ready.powerWriteAllowed === true;
          if (session.powerPhase !== session.allowPowerChanges) {
            throw new Error('The bridge did not confirm this campaign phase power-write policy');
          }
        }
        const expectedEncoding = interrupted?.thresholdEncoding || CHANNEL_VTH.encoding;
        const actualEncoding = ready.thresholdEncoding ?? (interrupted ? legacyThresholdEncoding : null);
        if (actualEncoding !== expectedEncoding) {
          throw new Error(scopeSettingsText('数据桥阈值编码与本轮不一致，请重启新版数据桥并刷新页面。',
            'The bridge threshold encoding does not match this run. Restart the updated bridge and refresh the page.'));
        }
        if ((!interrupted || interrupted.samplingPolicy === samplingPolicy) && !allStepsSaved &&
            (!ready.samplingPolicySupported || ready.samplingPolicy !== samplingPolicy)) {
          throw new Error(scopeSettingsText('数据桥未支持两周期目标点数采集，请重启新版数据桥并刷新页面。',
            'The bridge does not support two-cycle target-point capture. Restart the updated bridge and refresh the page.'));
        }
        adoptedConditions.samplingPolicy = ready.samplingPolicy || adoptedConditions.samplingPolicy;
        settings = ready.settings || settings || interrupted?.settings;
        if (!allStepsSaved && !ready.powerControlSupported) {
          throw new Error(scopeSettingsText('数据桥未支持 T06 五项功耗校验，请重启新版数据桥。',
            'Restart the updated bridge to enable T06 power readback verification.'));
        }
        adoptedConditions.settings = settings;
        renderRunConditions();
        if (Number.isSafeInteger(ready.captureTimeoutMs) && ready.captureTimeoutMs > captureTimeout) {
          captureTimeout = ready.captureTimeoutMs;
        }
      }
      if (!session.stopReason && firstPending <= endCode) {
        setStatus('正在应用并回读 PGA、VRH 与五项功耗…', 'Applying and verifying PGA, VRH and power settings…', 'running');
        chip = await configureChip(initial, settings, session);
      }
      if (!session.stopReason && firstPending <= endCode) {
        setStatus('正在启动发生器和示波器连续采集…', 'Starting generator output and continuous oscilloscope acquisition…', 'running');
        const configured = await bridge.request({ type: 'configure-chip', ...chip }, 'configured');
        adoptedConditions.settings = configured.settings || settings;
        adoptedConditions.confirmed = true;
        renderRunConditions();
        for (let code = firstPending; code <= endCode && !session.stopReason; code += 1) {
          const millivolts = (code + (interrupted?.thresholdEncoding === legacyThresholdEncoding ? 1 : 0))
            * CHANNEL_VTH.stepMillivolts;
          Object.assign(session, { code, millivolts, captureProgress: { phase: 'configuring-threshold' } });
          setStatus(`正在采集 ${millivolts} mV，已保存 ${progress()} 档${path()}`,
            `Capturing ${millivolts} mV, saved ${progress()} thresholds${path()}`, 'running');
          await writeChipChannelThresholdCode(code, session.chipChannel);
          const readback = await readChipSettings(session.chipChannel);
          if (readback.ch1Ctrl !== ((code << 8) | (chip.ch1Ctrl & 0xff))
              || readback.glbCtrl0 !== chip.glbCtrl0 || readback.glbCtrl1 !== chip.glbCtrl1
              || readback.pwCtrl !== chip.pwCtrl) {
            throw new Error(scopeSettingsText('芯片阈值回读不一致，或固定配置发生变化。', 'Threshold readback mismatched or fixed chip settings changed.'));
          }
          if (session.stopReason === bleStopReason) break;
          const saved = await bridge.request({ type: 'capture', code, ...readback }, 'saved', captureTimeout, (event) => {
            if (session.stopReason) return;
            if (event.supplyMeasurement?.readbackKind === 'measured-output') {
              session.supplyMeasurement = event.supplyMeasurement;
            }
            session.captureProgress = { phase: event.phase, channel: event.channel, points: event.points, totalPoints: event.totalPoints,
              attempt: event.attempt, maxAttempts: event.maxAttempts };
            if (event.phase === 'acquiring') {
              setStatus(`等待 ${millivolts} mV 波形稳定后暂停保存，已保存 ${progress()} 档${path()}`,
                `Waiting for the ${millivolts} mV trace to settle before pausing and saving. Saved ${progress()} thresholds${path()}`, 'running');
            } else if (event.phase === 'exporting' && Number.isInteger(event.channel) &&
                event.channel >= 1 && event.channel <= 4 && Number.isFinite(event.points) && Number.isFinite(event.totalPoints)) {
              const points = `${formattedNumber(event.points)}/${formattedNumber(event.totalPoints)}`;
              setStatus(`正在保存 ${millivolts} mV · CH${event.channel} · ${points} 点，已完成 ${progress()} 档${path()}`,
                `Saving ${millivolts} mV · CH${event.channel} · ${points} points, completed ${progress()} thresholds${path()}`, 'running');
            } else if (event.phase === 'retrying') {
              setStatus(`波形传输失败，正在重新采集 ${millivolts} mV 档，已保存 ${progress()} 档${path()}`,
                `Waveform transfer failed. Retaking the ${millivolts} mV threshold. Saved ${progress()} thresholds${path()}`, 'running');
            } else if (event.phase === 'retrying-transfer') {
              setStatus(`正在重试 ${millivolts} mV · CH${event.channel} 数据传输，第 ${event.attempt}/${event.maxAttempts} 次${path()}`,
                `Retrying ${millivolts} mV · CH${event.channel} transfer, attempt ${event.attempt}/${event.maxAttempts}${path()}`, 'running');
            } else if (event.phase === 'retrying-read') {
              setStatus(`仪器回读超时，正在重连 ${event.attempt}/${event.maxAttempts}：${event.operation}，已保存 ${progress()} 档${path()}`,
                `Instrument readback timed out; fresh connection ${event.attempt}/${event.maxAttempts}: ${event.operation}. Saved ${progress()} thresholds${path()}`, 'running');
            } else if (event.phase === 'retrying-control') {
              setStatus(`示波器控制回读超时，正在用新连接重试 ${event.attempt}/${event.maxAttempts}：${event.operation}，已保存 ${progress()} 档${path()}`,
                `Scope control readback timed out; fresh connection ${event.attempt}/${event.maxAttempts}: ${event.operation}. Saved ${progress()} thresholds${path()}`, 'running');
            } else if (event.phase === 'resuming') {
              setStatus(`${millivolts} mV 波形已保存，正在恢复示波器采集${path()}`,
                `${millivolts} mV traces saved. Resuming oscilloscope acquisition${path()}`, 'running');
            } else if (event.phase === 'adjusting-sampling') {
              setStatus(`正在按频率调整采样，目标 ${formattedSampleRate(event.targetSampleRate)}，回读 ${formattedSampleRate(event.actualSampleRate)}${path()}`,
                `Adjusting sampling for the input frequency: target ${formattedSampleRate(event.targetSampleRate)}, actual ${formattedSampleRate(event.actualSampleRate)}${path()}`, 'running');
            } else if (event.phase === 'sampling-limited') {
              setStatus(`已到当前采样率档位限制，按 ${formattedSampleRate(event.actualSampleRate)} 保存两周期真实数据${path()}`,
                `Scope rate limit reached; saving two cycles of real samples at ${formattedSampleRate(event.actualSampleRate)}${path()}`, 'running');
            }
          });
          if (saved.code !== code || saved.completed !== session.completed + 1 || saved.total !== session.total) {
            throw new Error('Invalid T06 capture confirmation');
          }
          if (saved.supplyMeasurement?.readbackKind === 'measured-output') {
            session.supplyMeasurement = saved.supplyMeasurement;
          }
          session.completed = saved.completed;
          session.skipped = saved.skippedCodeCount || 0;
          if (saved.nextCode !== undefined) {
            if (!Number.isInteger(saved.nextCode) || saved.nextCode !== code + 1 + session.skipped || saved.nextCode > endCode + 1) {
              throw new Error('Invalid T06 pruning checkpoint');
            }
            code = saved.nextCode - 1;
          }
          lastCapture = {
            millivolts, assessment: saved.assessment, window: saved.window,
            inputAmplitudeVerified: saved.inputAmplitudeVerified, screenshotStatus: saved.screenshotStatus,
          };
          session.captureProgress = { phase: 'saved' };
          if (session.onProgress) setStatus(`已确认保存 ${millivolts} mV，已保存 ${progress()} 档${path()}`,
            `Confirmed ${millivolts} mV saved; ${progress()} thresholds${path()}`, 'running');
          renderLastCapture();
        }
      }

      session.canStop = false;
      syncControls();
      if (session.stopReason) {
        outcome.status = 'aborted';
        if (bridge) await bridge.request({ type: 'abort', reason: session.stopReason }, 'aborted');
        const disconnected = session.stopReason === bleStopReason;
        setStatus(`${disconnected ? '芯片 BLE 已断开，扫档结束' : '扫档已结束'}。已保存 ${progress()} 档${path()}`,
          `${disconnected ? 'Chip BLE disconnected' : 'Sweep ended'}. Saved ${progress()} thresholds${path()}`, disconnected ? 'fail' : 'warn');
      } else {
        const complete = await bridge.request({ type: 'finish' }, 'complete');
        if (complete.completed + (complete.skippedCodeCount || 0) !== session.total || complete.total !== session.total) throw new Error('Invalid T06 completion confirmation');
        outcome.status = 'complete';
        if (allStepsSaved) {
          setStatus(`T06 基线完成。已保存 ${progress()} 档${path()}`,
            `T06 baseline complete. Saved ${progress()} thresholds${path()}`, 'pass');
        } else {
          setStatus(`T06 基线完成。已保存 ${progress()} 档。发生器继续输出，示波器已恢复连续采集${path()}`,
            `T06 baseline complete. Saved ${progress()} thresholds. Generator output remains on and the oscilloscope has resumed continuous acquisition${path()}`, 'pass');
        }
      }
    } catch (error) {
      outcome.error = error.message;
      const confirmed = error.confirmedProgress;
      if (confirmed?.total === session.total && Number.isSafeInteger(confirmed.completed) &&
          confirmed.completed >= session.completed && confirmed.completed <= session.total &&
          Number.isSafeInteger(confirmed.skipped ?? 0) && (confirmed.skipped ?? 0) >= 0 &&
          confirmed.completed + (confirmed.skipped ?? 0) <= session.total) {
        session.completed = confirmed.completed; session.skipped = confirmed.skipped || 0;
      }
      session.canStop = false;
      syncControls();
      if (bridge?.available) {
        try { await bridge.request({ type: 'abort', reason: error.message }, 'aborted', 15000); }
        catch (_) { /* The bridge also handles a dropped session. */ }
      }
      if (resume && !session.total) {
        setStatus(`无法继续上次的 T06。${error.message}`, `Could not resume the last T06 run. ${error.message}`, 'fail');
      } else {
        setStatus(`T06 基线失败。${error.message} 已确认保存 ${progress()} 档${path()}`,
          `T06 baseline failed. ${error.message} Confirmed ${progress()} thresholds${path()}`, 'fail');
      }
    } finally {
      bridge?.close();
      current = null;
      if (singleRunView) {
        ({ status, adoptedConditions, lastCapture } = singleRunView);
        renderStatus(); renderRunConditions(); renderLastCapture();
      }
      state.scope.captureBusy = batchOwner;
      syncScopeSettingsControls();
      syncAutomationControls();
    }
    return { ...outcome, savedPath: session.path, runName: session.runName,
      completed: session.completed, skipped: session.skipped, total: session.total };
  }

  function stopCurrent() {
    if (!current?.canStop || current.stopReason) return;
    current.stopReason = userStopReason;
    syncControls();
    setStatus('正在等待当前操作完成后结束扫档…', 'Ending the sweep after the current operation…', 'running');
  }

  window.t06BaselineAPI = {
    getRequestedSettings: requestedRunSettings,
    getAcquisitionSettings: requestedAcquisitionSettings,
    formatCapture: (capture) => capturePresentation(capture),
    readChipSettings,
    isBusy: () => Boolean(current) || otherOperationBusy(true),
    setBatchOwner(active) {
      batchOwner = Boolean(active);
      state.scope.captureBusy = batchOwner || Boolean(current);
      syncScopeSettingsControls(); syncAutomationControls(); syncControls(); syncSupplyControls();
    },
    batchOwned: () => batchOwner,
    runBatchJob: (context) => startBaseline(Boolean(context.childRun), context),
    stop: stopCurrent,
  };

  window.t06BaselineControls = { syncControls, running: () => Boolean(current) };
  startButton.addEventListener('click', () => { void startBaseline(); });
  resumeButton.addEventListener('click', () => { void startBaseline(true); });
  for (const [ratio, button] of probeButtons) {
    button.addEventListener('click', () => { void setCh1ProbeRatio(ratio); });
  }
  for (const field of [chipChannelSelect, pruningEnabled, pruningVoltageFormula, pruningThresholdFormula, gainSelect, vrhSelect, frequencyInput, amplitudeInput, memoryDepth, ...powerFields.map((field) => field.select)]) {
    for (const eventName of ['input', 'change']) {
      field.addEventListener(eventName, () => {
        if (current) return;
        adoptedConditions = null;
        renderRunConditions();
      });
    }
  }
  stopButton.addEventListener('click', () => {
    stopCurrent();
  });
  $('languageSelect').addEventListener('change', localize);
  localize();
  syncControls();
})();
