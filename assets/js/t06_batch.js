'use strict';

(() => {
  const panel = $('t06Batch');
  if (!panel) return;
  const gains = [0.5, 2 / 3, 0.8, 1, 4 / 3, 2, 8 / 3, 4, 0.25, 1 / 3, 0.4, 0.5, 2 / 3, 1, 4 / 3, 2];
  const inputs = [
    { amplitudeVpp: 1, frequencyHz: 1000 }, { amplitudeVpp: 1, frequencyHz: 10000 },
    { amplitudeVpp: 1, frequencyHz: 100000 }, { amplitudeVpp: 4, frequencyHz: 250 },
    { amplitudeVpp: 4, frequencyHz: 2500 }, { amplitudeVpp: 4, frequencyHz: 25000 },
  ];
  const gainInputs = gains.map((gain, code) => {
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.value = String(code);
    input.checked = code < 8;
    input.id = `t06BatchGain${code}`;
    label.append(input, document.createTextNode(` 0x${code.toString(16).toUpperCase()} · ${Number(gain.toFixed(3))}×`));
    $('t06BatchGains').append(label);
    return input;
  });
  gains.forEach((gain, code) => $('t06CampaignPga').add(new Option(`0x${code.toString(16).toUpperCase()} · ${Number(gain.toFixed(3))}×`, String(code))));
  $('t06CampaignPga').value = '3';
  $('t06CampaignSupplyIp').value = $('supplyIp').value.trim();
  const labels = Array.from(panel.querySelectorAll('[data-batch-en]'), (node) => ({ node, zh: node.textContent, en: node.dataset.batchEn }));
  const summary = $('t06BatchSummary');
  const savedTotalNode = document.createElement('span');
  const statusNode = $('t06BatchStatus');
  const referenceNode = $('t06BatchReferenceNote');
  const voltageFormula = $('t06BatchVoltageFormula');
  const thresholdFormula = $('t06BatchThresholdFormula');
  const campaignFields = ['t06BatchBaseVrh', 't06CampaignSupply', 't06CampaignPower', 't06CampaignPga', 't06CampaignVrh',
    't06CampaignSupplyIp', 't06CampaignSupplyChannel', 't06CampaignSupplyRail', 't06CampaignSupplyConfirmed'].map($);
  let manifest = null;
  let busy = false;
  let running = false;
  let stopping = false;
  let cooldownWaiting = false;
  let wakeCooldownWait = null;
  let cooldownRemaining = null;
  let lastConfirmedMode = null;
  let captureProgress = null;
  let captureJobId = null;
  let status = { zh: '已配置普通模式 0x0–0x7 共 8 档；保存队列并确认参考接线后即可开始。', en: 'All eight normal PGA codes 0x0–0x7 are configured. Save the queue and confirm reference readiness to start.', level: 'idle' };

  const api = () => window.t06BaselineAPI;
  const selected = () => gainInputs.filter((input) => input.checked).map((input) => Number(input.value));
  const text = (zh, en) => scopeSettingsText(zh, en);
  const connected = () => Boolean(state.server?.connected && state.chars.regReq);
  const number = (value) => Number(value).toLocaleString(text('zh-CN', 'en-US'), { maximumFractionDigits: 3 });
  const batchId = () => manifest?.id || manifest?.batchId || manifest?.name || manifest?.savedPath?.split(/[\\/]/).at(-1);
  const jobs = () => manifest?.jobs || [];
  const jobDone = (job) => ['complete', 'completed', 'skipped'].includes(job.status);
  const jobIndex = (job, index) => job.index ?? job.jobIndex ?? index;
  const jobSettings = (job) => ({ ...job, ...(job.settings || {}), ...(job.input || {}) });
  const nextJob = () => jobs().find((job) => !jobDone(job));
  const completedJobs = () => jobs().filter((job) => ['complete', 'completed'].includes(job.status)).length;
  const peerBusy = () => Boolean(window.t06PgaCompareControls?.running?.() || (!running && api()?.batchOwned?.()));

  function refreshControls() {
    render();
    window.t06BaselineControls?.syncControls?.();
    window.t06PgaCompareControls?.syncControls?.();
  }

  function baseReferenceModes() {
    const value = $('t06BatchBaseVrh').value;
    return value === 'internal' ? [0] : value === 'external' ? [2] : [0, 2];
  }

  function requestedCampaignConfig(validate = true) {
    const supplyEnabled = $('t06CampaignSupply').checked;
    const powerEnabled = $('t06CampaignPower').checked;
    if (!supplyEnabled && !powerEnabled) return null;
    const channel = Number($('supplyChannel').value);
    const rail = 'board-input';
    const ip = $('supplyIp').value.trim();
    const mappingConfirmed = true;
    if (validate && (!ip || ![1, 2].includes(channel) || !['board-input', 'AVDD', 'IOVDD'].includes(rail) || !mappingConfirmed)) {
      throw new Error(text('请在现有电源面板填写当前仪器地址并选中已接板卡的通道。',
        'Enter the current instrument address and select the connected board channel in the existing supply panel.'));
    }
    return { version: 1, enabled: true, supplyScanEnabled: supplyEnabled,
      powerSingleEnabled: powerEnabled, powerAllEnabled: powerEnabled,
      gainCodes: [Number($('t06CampaignPga').value)], vrhModes: [Number($('t06CampaignVrh').value)],
      supply: { ip, port: 5025, channel, rail, confirmed: mappingConfirmed }, powerStageSupplyVolts: null };
  }

  function phaseLabel(job) {
    return ({ supply: text('电源', 'Supply'), 'power-single': text('单项功耗', 'Single power'),
      'power-all': text('整体功耗', 'All power') })[job.phase] || text('波形／PGA', 'Waveform/PGA');
  }

  function previewCampaignJobs() {
    const config = requestedCampaignConfig(false);
    if (!config) return [];
    const policy = requestedPruningPolicy();
    const common = { gainCode: config.gainCodes[0], vrhMode: config.vrhModes[0] };
    const result = [];
    function add(input, phase, extra = {}) {
      const settings = { ...input, ...common };
      const pruning = { ...previewPruning(settings, policy), skipCondition: false };
      result.push({ ...settings, phase, status: 'planned', pruning, ...extra });
    }
    if (config.supplyScanEnabled) for (const voltage of [3, 5, 5.5]) {
      add({ amplitudeVpp: 1, frequencyHz: 10000 }, 'supply', { supplyVoltage: voltage });
      add({ amplitudeVpp: 4, frequencyHz: 2500 }, 'supply', { supplyVoltage: voltage });
    }
    if (config.powerSingleEnabled || config.powerAllEnabled) {
      if (config.powerSingleEnabled) {
      for (const field of ['pwrCtl', 'ampIn', 'pga', 'sampAmp', 'comp']) for (const percent of [50, 100, 150, 200]) {
        add({ amplitudeVpp: 4, frequencyHz: 2500 }, 'power-single', { powerField: field, powerPercent: percent });
      }
      }
      if (config.powerAllEnabled) {
      for (const percent of [50, 100, 150, 200]) {
        add({ amplitudeVpp: 4, frequencyHz: 2500 }, 'power-all', { powerPercent: percent });
      }
      }
    }
    return result;
  }

  function requestedPruningPolicy() {
    return { version: 1, voltageFormula: voltageFormula.value, thresholdFormula: thresholdFormula.value,
      peakLimitVolts: 4.78, commonModeVolts: 2.7, emptyCaptureLimit: 5 };
  }

  function previewPruning(settings, policy) {
    const gain = gains[settings.gainCode];
    const peak = policy.voltageFormula === 'biased-differential'
      ? policy.commonModeVolts + settings.amplitudeVpp * gain / 2
      : (settings.amplitudeVpp / 2 + policy.commonModeVolts) * gain;
    const limit = 1000 * (policy.thresholdFormula === 'input-times-gain'
      ? settings.amplitudeVpp * gain : settings.amplitudeVpp / gain);
    return { skipCondition: peak > policy.peakLimitVolts, peakVolts: peak,
      thresholdLimitMillivolts: limit,
      captureCount: Math.max(0, Math.min(255, Math.floor((limit + 1e-9) / 8))) };
  }

  function previewJobs() {
    const policy = requestedPruningPolicy();
    const base = baseReferenceModes().flatMap((vrhMode) => inputs.flatMap((input) => selected().map((gainCode) => {
      const settings = { ...input, vrhMode, gainCode };
      const pruning = previewPruning(settings, policy);
      return { ...settings, phase: 'waveform-pga', status: pruning.skipCondition ? 'skipped' : 'planned', pruning };
    })));
    return [...base, ...previewCampaignJobs()];
  }

  function setStatus(zh, en, level = 'idle') {
    status = { zh, en, level };
    statusNode.textContent = text(zh, en);
    statusNode.className = `scope-settings-status ${level}`;
  }

  function renderCaptureProgress() {
    if (manifest) {
      const confirmed = jobs().reduce((sum, job) => sum + Math.max(job.completedCaptures || 0,
        captureProgress?.jobId === job.id ? captureProgress.completed || 0 : 0), 0);
      savedTotalNode.textContent = text(` 已确认保存 ${number(confirmed)} 档阈值。`, ` Confirmed saved ${number(confirmed)} thresholds.`);
    } else savedTotalNode.textContent = '';
    const progressNode = $('t06BatchCaptureProgress');
    const detailNode = $('t06BatchCaptureStatus');
    const lastNode = $('t06BatchLastCapture');
    progressNode.hidden = detailNode.hidden = !captureProgress;
    const view = captureProgress?.lastCaptureData && api()?.formatCapture
      ? api().formatCapture(captureProgress.lastCaptureData) : captureProgress?.lastCapture;
    lastNode.hidden = !view?.visible;
    if (!captureProgress) return;
    const job = jobs().find((item) => item.id === captureProgress.jobId);
    const count = (value) => Number.isSafeInteger(value) && value >= 0 ? value : 0;
    const saved = Math.max(count(job?.completedCaptures), count(captureProgress.completed));
    const skipped = Math.max(count(job?.skippedCaptures), count(captureProgress.skipped));
    const total = count(captureProgress.total) || (job ? (job.lastCode ?? 255) - (job.firstCode ?? 1) + 1 : 0);
    const cumulative = jobs().reduce((sum, item) => sum + (item.id === job?.id ? saved : count(item.completedCaptures)), 0);
    const index = job ? jobIndex(job, jobs().indexOf(job)) + 1 : '?';
    const planned = Number.isSafeInteger(manifest?.plannedCaptures)
      ? text(`（静态上限 ${number(manifest.plannedCaptures)} 档）`, ` (static maximum ${number(manifest.plannedCaptures)} thresholds)`) : '';
    const supply = captureProgress.supplyMeasurement;
    const measuredSupply = supply && Number.isFinite(supply.measuredVoltageVolts) && Number.isFinite(supply.measuredCurrentAmps)
      ? text(` · 板端电源实测 ${supply.measuredVoltageVolts.toFixed(3)} V / ${supply.measuredCurrentAmps.toFixed(3)} A`,
        ` · Board-supply output measured ${supply.measuredVoltageVolts.toFixed(3)} V / ${supply.measuredCurrentAmps.toFixed(3)} A`) : '';
    progressNode.textContent = text(`第 ${index}/${jobs().length} 组 · 本组已确认保存 ${number(saved)}/${number(total)} 档 · 本组剪枝 ${number(skipped)} 档 · 全队列已确认保存 ${number(cumulative)} 档${planned}`,
      `Condition ${index}/${jobs().length} · Confirmed saved in this condition ${number(saved)}/${number(total)} thresholds · ${number(skipped)} pruned in this condition · Queue confirmed saved ${number(cumulative)} thresholds${planned}`);
    progressNode.textContent += measuredSupply;
    progressNode.className = `scope-settings-status ${captureProgress.level || 'idle'}`;
    detailNode.textContent = text(captureProgress.zh || '', captureProgress.en || '');
    lastNode.className = `scope-settings-status ${view?.level || 'idle'}`;
    $('t06BatchAssessment').textContent = view?.assessment || '';
    $('t06BatchSampling').textContent = view?.sampling || '';
  }

  function receiveCaptureProgress(snapshot) {
    if (!running || snapshot.batchId !== batchId() || snapshot.jobId !== captureJobId) return;
    captureProgress = { ...snapshot };
    renderCaptureProgress();
  }

  function render() {
    if (!manifest) {
      $('t06CampaignSupplyIp').value = $('supplyIp').value.trim();
      $('t06CampaignSupplyChannel').value = $('supplyChannel').value;
      $('t06CampaignSupplyRail').value = 'board-input';
      $('t06CampaignSupplyConfirmed').checked = true;
    }
    const codes = manifest?.gainCodes || manifest?.pgaCodes || manifest?.plan?.pgaCodes || selected();
    const count = codes.length;
    const plan = manifest ? jobs() : previewJobs();
    const skipped = plan.filter((job) => job.status === 'skipped').length;
    const captures = manifest?.plannedCaptures ?? plan.reduce((sum, job) => sum +
      (job.status === 'skipped' ? 0 : (job.pruning?.captureCount ??
        Math.min(job.pruningDecision?.firstSkippedThresholdCode ?? 256, (job.lastCode ?? 255) + 1) - (job.firstCode ?? 1))), 0);
    const completed = jobs().filter((job) => ['complete', 'completed'].includes(job.status)).length;
    const baseGroups = 6 * count * (manifest?.baseVrhModes || baseReferenceModes()).length;
    const extensionCount = manifest ? jobs().filter((job) => ['supply', 'power-single', 'power-all'].includes(job.phase)).length : previewCampaignJobs().length;
    summary.textContent = manifest
      ? text(`批量目录：${manifest.savedPath || batchId()} · 已完成 ${completed} 组，整组跳过 ${skipped} 组，共 ${jobs().length} 组。`,
        `Batch: ${manifest.savedPath || batchId()} · ${completed} completed, ${skipped} skipped, ${jobs().length} total conditions.`)
      : text(`已选 ${count}/8 档 PGA · 基础 ${baseGroups} 组＋后续 ${extensionCount} 组＝${plan.length} 组条件 · 整组跳过 ${skipped} 组，阈值上限剪枝后最多 ${number(captures)} 次采集。${count === 8 ? '' : '请先选定 8 个编码。'}`,
        `${count}/8 PGA codes selected · ${baseGroups} base + ${extensionCount} appended = ${plan.length} conditions · ${skipped} skipped; at most ${number(captures)} captures after threshold-limit pruning. ${count === 8 ? '' : 'Select exactly 8 codes first.'}`);
    const campaign = manifest?.campaign || (!manifest && requestedCampaignConfig(false));
    $('t06CampaignSummary').textContent = campaign
      ? text(`顺序：波形／PGA → ${campaign.supplyScanEnabled ? '电源 6 组 → ' : ''}${campaign.powerSingleEnabled || campaign.powerAllEnabled ? '单项功耗 20 组 → 五项一起 4 组' : '结束'}。后续阶段 PGA ${campaign.gainCodes.map((code) => '0x' + code.toString(16).toUpperCase()).join('、')}，${campaign.vrhModes.map((mode) => mode === 2 ? '外部' : '内部').join('／')} VRH。`,
        `Order: waveform/PGA → ${campaign.supplyScanEnabled ? '6 supply conditions → ' : ''}${campaign.powerSingleEnabled || campaign.powerAllEnabled ? '20 single-power → 4 all-power conditions' : 'finish'}. Appended-stage PGA ${campaign.gainCodes.map((code) => '0x' + code.toString(16).toUpperCase()).join(', ')}, ${campaign.vrhModes.map((mode) => mode === 2 ? 'external' : 'internal').join('/')} VRH.`)
      : text('未追加电源／功耗阶段。', 'No appended supply or power stages.');
    if (manifest?.pruningPolicy) summary.textContent += text(` 阈值上限剪枝后最多 ${number(captures)} 次采集。`,
      ` At most ${number(captures)} captures after threshold-limit pruning.`);
    if (Number.isFinite(manifest?.estimatedRemainingRawBytes) && Number.isFinite(manifest?.diskFreeBytes)) {
      const needed = manifest.estimatedRemainingRawBytes / 1e9;
      const free = manifest.diskFreeBytes / 1e9;
      summary.textContent += text(` 剩余原始 CSV 估算约 ${number(needed)} GB，磁盘可用 ${number(free)} GB（不含截图等开销）。`,
        ` Remaining RAW CSV estimate: ${number(needed)} GB; available disk: ${number(free)} GB, excluding images and other overhead.`);
      if (needed > free) summary.textContent += text(' 预计空间不足，请先调整保存位置或释放空间。',
        ' Estimated storage exceeds available space; adjust the runs location or free space before acquisition.');
      summary.className = `scope-settings-status ${needed > free ? 'warn' : 'idle'}`;
    }
    const next = nextJob();
    const nextSettings = next && jobSettings(next);
    const mode = nextSettings?.vrhMode ?? baseReferenceModes()[0];
    referenceNode.textContent = mode === 2
      ? text('下一组使用外部 VRH：确认外部参考已接好、参考电压正确后，勾选下方确认。切换接线后再继续。',
        'The next group uses external VRH. Confirm the external reference connection and voltage, then check readiness before continuing.')
      : text('下一组使用内部 VRH：确认夹具已处于内部参考测试状态，再勾选下方确认。',
        'The next group uses internal VRH. Confirm the fixture is ready for internal-reference testing, then check readiness.');
    $('t06BatchExternalVolts').closest('label').hidden = mode !== 2;
    const baselineBusy = api()?.isBusy?.() || false;
    const locked = busy || running || baselineBusy || peerBusy();
    const available = !locked;
    $('t06BatchCreate').disabled = !available || count !== 8 || !connected();
    $('t06BatchLoad').disabled = !available;
    $('t06BatchStart').disabled = !available || !manifest || !next || !connected() || !$('t06BatchReferenceReady').checked;
    $('t06BatchStop').disabled = !running || stopping;
    $('t06BatchStop').textContent = cooldownWaiting
      ? text('立即暂停队列（保持停发）', 'Pause queue now (keep output off)')
      : text('当前阈值后暂停队列', 'Pause after the current threshold');
    for (const input of [...gainInputs, voltageFormula, thresholdFormula, ...campaignFields]) input.disabled = locked || Boolean(manifest);
    for (const id of ['t06CampaignSupplyIp', 't06CampaignSupplyChannel', 't06CampaignSupplyRail', 't06CampaignSupplyConfirmed']) $(id).disabled = true;
    for (const id of ['t06BatchNormal', 't06BatchLowNoise', 't06BatchClear', 't06BatchNew']) $(id).disabled = locked;
    $('t06BatchReferenceReady').disabled = locked;
    $('t06BatchExternalVolts').disabled = locked;
    summary.append(savedTotalNode);
    renderCaptureProgress();
    renderJobs();
  }

  function renderJobs() {
    const tbody = $('t06BatchJobs');
    tbody.replaceChildren();
    const plan = manifest ? jobs() : previewJobs();
    plan.forEach((job, index) => {
      const settings = jobSettings(job);
      const row = document.createElement('tr');
      const detail = job.phase === 'supply' ? ` · ${number(job.supplyVoltage ?? job.supplyAction?.voltageVolts)} V`
        : job.phase === 'power-single' ? ` · ${job.powerField || job.powerAction?.field} ${job.powerPercent ?? job.powerAction?.percent}%`
          : job.phase === 'power-all' ? ` · ${job.powerPercent ?? job.powerAction?.percent}%` : '';
      const values = [index + 1, `${phaseLabel(job)}${detail} · ${settings.amplitudeVpp} Vpp · ${number(settings.frequencyHz)} Hz`,
        `0x${Number(settings.gainCode).toString(16).toUpperCase()} · ${Number(gains[settings.gainCode]?.toFixed(3))}×`,
        settings.vrhMode === 2 ? text('外部', 'External') : text('内部', 'Internal'),
        job.status === 'skipped' ? text('跳过：峰值超过 4.78 V', 'Skipped: peak exceeds 4.78 V') : job.status || 'planned'];
      const decision = job.pruningDecision || job.pruning;
      if (decision?.peakVolts != null) row.title = text(`规则峰值 ${number(decision.peakVolts)} V；阈值上限 ${number(decision.thresholdLimitMillivolts)} mV`,
        `Rule peak ${number(decision.peakVolts)} V; threshold limit ${number(decision.thresholdLimitMillivolts)} mV`);
      for (const value of values) { const cell = document.createElement('td'); cell.textContent = String(value); row.append(cell); }
      tbody.append(row);
    });
  }

  function endpoint() {
    const url = new URL($('scopeStreamUrl').value.trim());
    if (!['ws:', 'wss:'].includes(url.protocol)) throw new Error(text('数据桥地址必须是 ws:// 或 wss://。', 'Bridge URL must use ws:// or wss://.'));
    url.pathname = '/t06-batch'; url.hash = ''; url.search = '';
    if ($('scopeAccessKey').value) url.searchParams.set('key', $('scopeAccessKey').value);
    return url.href;
  }

  function request(command, expected) {
    return new Promise((resolve, reject) => {
      const socket = new WebSocket(endpoint());
      const timer = setTimeout(() => done(new Error(text('批量队列数据桥超时。', 'Batch bridge timed out.'))), 20000);
      let settled = false;
      function done(error, value) {
        if (settled) return; settled = true; clearTimeout(timer); socket.close();
        if (error) reject(error); else resolve(value);
      }
      socket.addEventListener('open', () => socket.send(JSON.stringify({ protocol: 1, ...command })));
      socket.addEventListener('message', (event) => {
        try {
          const response = JSON.parse(event.data);
          if (response.type !== 't06-batch' || response.state === 'error') throw new Error(response.message || 'Invalid batch response');
          if (response.state !== expected) throw new Error(`Unexpected batch state: ${response.state}`);
          const value = response.batch || response.manifest || response;
          if (value.jobs) {
            manifest = value;
            const codes = value.gainCodes || value.pgaCodes;
            if (Array.isArray(codes)) gainInputs.forEach((input) => { input.checked = codes.includes(Number(input.value)); });
            if (value.pruningPolicy) {
              voltageFormula.value = value.pruningPolicy.voltageFormula;
              thresholdFormula.value = value.pruningPolicy.thresholdFormula;
            }
            const modes = value.baseVrhModes || [0, 2];
            $('t06BatchBaseVrh').value = modes.length === 2 ? 'both' : modes[0] === 2 ? 'external' : 'internal';
            const config = value.campaign;
            $('t06CampaignSupply').checked = Boolean(config?.enabled && config.supplyScanEnabled);
            $('t06CampaignPower').checked = Boolean(config?.enabled && (config.powerSingleEnabled || config.powerAllEnabled));
            if (config) {
              $('t06CampaignPga').value = String(config.gainCodes[0]);
              $('t06CampaignVrh').value = String(config.vrhModes[0]);
              $('t06CampaignSupplyIp').value = config.supply?.ip || '';
              $('t06CampaignSupplyChannel').value = config.supply?.channel ? String(config.supply.channel) : '';
              $('t06CampaignSupplyRail').value = config.supply?.rail || '';
              $('t06CampaignSupplyConfirmed').checked = Boolean(config.supply?.confirmed);
            }
          }
          done(null, response);
        } catch (error) { done(error); }
      });
      socket.addEventListener('error', () => done(new Error(text('无法连接批量队列数据桥，请重启新版数据桥。', 'Could not connect to batch storage. Restart the updated bridge.'))));
      socket.addEventListener('close', () => { if (!settled) done(new Error('Batch bridge connection closed')); });
    });
  }

  function checkFixedChip(chip, job) {
    const fixed = manifest.fixedChip;
    if (!fixed) throw new Error('Missing fixed chip snapshot');
    if ((chip.ch1Ctrl & 0x00c3) !== (fixed.ch1Ctrl & 0x00c3) ||
        (chip.glbCtrl0 & ~0x1800) !== (fixed.glbCtrl0 & ~0x1800) ||
        chip.glbCtrl1 !== fixed.glbCtrl1 ||
        (['power-single', 'power-all'].includes(job?.phase)
          ? (chip.pwCtrl & 0x8000) !== (fixed.pwCtrl & 0x8000)
          : chip.pwCtrl !== fixed.pwCtrl)) {
      throw new Error(text('固定配置或功耗回读发生变化，批量测试已停止；不会自动改回。',
        'Fixed settings or power readback changed. Batch stopped without rewriting them.'));
    }
  }

  async function create() {
    if (busy || running || peerBusy() || api()?.isBusy?.() || selected().length !== 8) return;
    busy = true; refreshControls();
    try {
      if ((!api()?.getAcquisitionSettings && !api()?.getRequestedSettings) || !api()?.readChipSettings) throw new Error('T06 batch API unavailable; refresh the page');
      captureProgress = null; captureJobId = null;
      const settings = api().getAcquisitionSettings?.() || api().getRequestedSettings();
      const fixedChip = await api().readChipSettings();
      const campaign = requestedCampaignConfig();
      const modes = baseReferenceModes();
      const extension = campaign ? { campaign, baseVrhModes: modes } : modes.length === 2 ? {} : {
        baseVrhModes: modes, campaign: { version: 1, enabled: false, supplyScanEnabled: false,
          powerSingleEnabled: false, powerAllEnabled: false, gainCodes: [Number($('t06CampaignPga').value)],
          vrhModes: [Number($('t06CampaignVrh').value)], supply: null, powerStageSupplyVolts: null },
      };
      await request({ type: 'create', gainCodes: selected(), includeZero: false, pruningPolicy: requestedPruningPolicy(),
        ...extension,
        chip: fixedChip, scope: settings.scope, generator: settings.generator,
        thresholdEncoding: 'code-times-8mv-v2', samplingPolicy: 'two-cycles-target-points-v1',
        build: WEB_CONSOLE_BUILD }, 'created');
      $('t06BatchReferenceReady').checked = false;
      setStatus('批量队列已保存；未启动采集。选定参考接线并确认后，可开始本组。',
        'Batch queue saved; acquisition has not started. Confirm reference readiness to start this group.');
    } catch (error) { setStatus(`建立队列失败：${error.message}`, `Could not create batch: ${error.message}`, 'fail'); }
    finally { busy = false; refreshControls(); }
  }

  async function load() {
    if (busy || running || peerBusy() || api()?.isBusy?.()) return;
    busy = true; refreshControls();
    try {
      captureProgress = null; captureJobId = null;
      await request({ type: 'status' }, 'status');
      $('t06BatchReferenceReady').checked = false;
      setStatus('已加载最近未完成队列；确认参考接线后继续。', 'Loaded the latest interrupted batch. Confirm reference readiness to continue.');
    } catch (error) { setStatus(`读取队列失败：${error.message}`, `Could not load batch: ${error.message}`, 'fail'); }
    finally { busy = false; refreshControls(); }
  }

  function needsCooldown() {
    if (!nextJob()) return false;
    const cooldown = manifest?.cooldown;
    if (['pending', 'resting'].includes(cooldown?.state)) return true;
    const boundary = Math.floor(completedJobs() / 5) * 5;
    return boundary > 0 && !(cooldown?.state === 'complete' && cooldown.afterCompletedJobs >= boundary);
  }

  function showCooldown() {
    const remaining = Math.max(0, Math.ceil(cooldownRemaining || 0));
    const count = manifest?.cooldown?.afterCompletedJobs ?? completedJobs();
    setStatus(`已完成 ${count} 组；发生器输出已确认关闭，流程休息中，剩余 ${remaining} 秒。`,
      `${count} conditions completed. Generator output is confirmed OFF; resting for ${remaining} more seconds.`, 'running');
  }

  function cooldownTick(milliseconds) {
    return new Promise((resolve) => {
      const finish = () => { clearTimeout(timer); wakeCooldownWait = null; resolve(); };
      const timer = setTimeout(finish, milliseconds);
      wakeCooldownWait = finish;
      if (stopping) finish();
    });
  }

  async function ensureCooldown() {
    if (!needsCooldown()) return !stopping;
    cooldownWaiting = true; cooldownRemaining = null;
    setStatus('每完成 5 组休息 2 分钟：正在关闭并回读发生器输出…',
      'Resting for 2 minutes after five completed conditions: disabling and verifying generator output…', 'running');
    render();
    try {
      let response = await request({ type: 'cooldown-start', batchId: batchId() }, 'cooldown-started');
      while (!stopping) {
        if (manifest.cooldown?.state === 'complete') return true;
        if (manifest.cooldown?.state !== 'resting' || !Number.isFinite(manifest.cooldown.readyAtUnixSeconds)) {
          throw new Error(text('数据桥未确认发生器停发与休息状态，队列已暂停。',
            'The bridge did not confirm generator output-off and cooldown state. Queue paused.'));
        }
        const rest = response.cooldownStatus;
        const remaining = Number.isFinite(rest?.remainingSeconds) ? Math.max(0, rest.remainingSeconds)
          : Number.isFinite(rest?.serverTimeUnixSeconds) ? Math.max(0, manifest.cooldown.readyAtUnixSeconds - rest.serverTimeUnixSeconds) : null;
        if (remaining === null) throw new Error(text('缺少数据桥休息计时，队列已暂停。', 'Missing bridge cooldown timing. Queue paused.'));
        const deadline = performance.now() + remaining * 1000;
        do {
          cooldownRemaining = Math.max(0, (deadline - performance.now()) / 1000);
          showCooldown();
          if (cooldownRemaining <= 0 || stopping) break;
          await cooldownTick(Math.min(1000, cooldownRemaining * 1000));
        } while (!stopping);
        if (stopping) return false;
        // Only the bridge can confirm that the full output-off interval elapsed.
        response = await request({ type: 'cooldown-status', batchId: batchId() }, 'cooldown-status');
        if (response.cooldownStatus?.continuityVerified === false || response.cooldownStatus?.continuityUnverified === true) {
          response = await request({ type: 'cooldown-start', batchId: batchId() }, 'cooldown-started');
          continue;
        }
        if (response.cooldownStatus?.remainingSeconds > 0) continue;
        await request({ type: 'cooldown-finish', batchId: batchId() }, 'cooldown-finished');
        if (manifest.cooldown?.state !== 'complete') throw new Error('Cooldown completion was not confirmed');
        return true;
      }
      return false;
    } finally { cooldownWaiting = false; cooldownRemaining = null; wakeCooldownWait?.(); render(); }
  }

  async function start() {
    if (running || busy || peerBusy() || api()?.isBusy?.() || !nextJob() || !$('t06BatchReferenceReady').checked) return;
    const startingMode = jobSettings(nextJob()).vrhMode;
    const externalReferenceVolts = startingMode === 2 ? $('t06BatchExternalVolts').valueAsNumber : null;
    if (startingMode === 2 && (!Number.isFinite(externalReferenceVolts) || externalReferenceVolts <= 0)) {
      setStatus('请记录实际外部参考电压。', 'Record the actual external reference voltage.', 'fail'); return;
    }
    running = true; stopping = false; lastConfirmedMode = startingMode;
    api()?.setBatchOwner?.(true); refreshControls();
    try {
      while (!stopping && nextJob()) {
        if (!await ensureCooldown()) break;
        const job = nextJob();
        const index = jobIndex(job, jobs().indexOf(job));
        const settings = jobSettings(job);
        if (settings.vrhMode !== lastConfirmedMode) {
          $('t06BatchReferenceReady').checked = false;
          setStatus('本参考组已完成。请切换并确认下一组参考接线后继续。',
            'This reference group is complete. Change and confirm the next reference fixture before continuing.', 'warn');
          break;
        }
        if (manifest.campaign?.enabled) {
          setStatus('正在回读并准备本阶段的板卡供电，保留原限流…',
            'Reading and preparing the board supply for this condition, preserving its current limit…', 'running');
          await request({ type: 'prepare-job', batchId: batchId(), jobId: job.id }, 'job-prepared');
          if (stopping) break;
        }
        const chip = await api().readChipSettings();
        checkFixedChip(chip, job);
        if (stopping) break;
        await request({ type: 'reserve-job', batchId: batchId(), jobId: job.id, chip,
          referenceAcknowledged: true, externalReferenceVolts }, 'job-reserved');
        const reserved = jobs().find((item, position) => jobIndex(item, position) === index) || job;
        if (stopping) break;
        setStatus(`正在采集第 ${index + 1}/${jobs().length} 组：${settings.amplitudeVpp} Vpp、${number(settings.frequencyHz)} Hz、PGA 0x${settings.gainCode.toString(16).toUpperCase()}。`,
          `Capturing condition ${index + 1}/${jobs().length}: ${settings.amplitudeVpp} Vpp, ${number(settings.frequencyHz)} Hz, PGA 0x${settings.gainCode.toString(16).toUpperCase()}.`, 'running');
        captureJobId = reserved.id;
        captureProgress = { batchId: batchId(), jobId: reserved.id, completed: reserved.completedCaptures || 0,
          total: (reserved.lastCode ?? 255) - (reserved.firstCode ?? 1) + 1, skipped: reserved.skippedCaptures || 0,
          zh: '正在准备本组采集…', en: 'Preparing this condition…', level: 'running' };
        render();
        let linked = reserved.runName || reserved.childRun || null;
        const onRunPath = async (savedPath, runName) => {
          const childRun = runName || savedPath.split(/[\\/]/).filter(Boolean).at(-1);
          if (linked === childRun) return;
          await request({ type: 'link-job', batchId: batchId(), jobId: reserved.id, runName: childRun }, 'job-linked');
          linked = childRun;
        };
        const result = await api().runBatchJob({ batchId: batchId(), jobId: reserved.id, jobIndex: index,
          job: { ...reserved, ...jobSettings(reserved) }, includeZero: Boolean(manifest.includeZero),
          campaign: manifest.campaign || null,
          pruningPolicy: manifest.pruningPolicy || null,
          fixedChip: manifest.fixedChip, scope: manifest.scope, generator: manifest.generator,
          childRun: reserved.runName || reserved.childRun || null, onProgress: receiveCaptureProgress });
        // Count only bridge-confirmed saved thresholds. A retry or a partially
        // read channel never advances the saved count.
        if (captureProgress?.jobId === reserved.id && Number.isSafeInteger(result?.completed)) {
          captureProgress = { ...captureProgress, completed: result.completed, total: result.total ?? captureProgress.total,
            skipped: result.skipped ?? captureProgress.skipped, savedPath: result.savedPath || captureProgress.savedPath };
          renderCaptureProgress();
        }
        // The server binds the child before instrument setup and can recover a
        // completed child here even if the browser missed its final message.
        await request({ type: 'status', batchId: batchId() }, 'status');
        linked = jobs().find((item) => item.id === reserved.id)?.runName || linked;
        if (result?.savedPath && !linked) await onRunPath(result.savedPath, result.runName);
        if (result?.status !== 'complete') {
          await request({ type: 'abort', batchId: batchId(), message: result?.error || 'Stopped during condition' }, 'aborted');
          setStatus(`批量采集已暂停，已有数据保留。${result?.error || ''}`, `Batch paused; saved data are retained. ${result?.error || ''}`, result?.error ? 'fail' : 'warn');
          break;
        }
        await request({ type: 'finish-job', batchId: batchId(), jobId: reserved.id }, 'job-finished');
        render();
        if (!await ensureCooldown()) break;
      }
      if (!nextJob()) setStatus('批量采集完成，原始数据和配置已分别保存。', 'Batch complete. RAW data and settings have been saved.', 'pass');
      else if (stopping) {
        await request({ type: 'abort', batchId: batchId(), message: 'Stopped by user' }, 'aborted');
        setStatus('批量队列已暂停，已保存的数据保留，可继续本组。', 'Batch queue paused. Saved data are retained; resume this group later.', 'warn');
      }
    } catch (error) {
      try { await request({ type: 'abort', batchId: batchId(), message: error.message }, 'aborted'); } catch (_) { /* Existing records remain resumable. */ }
      setStatus(`批量采集停止：${error.message}`, `Batch stopped: ${error.message}`, 'fail');
    } finally { running = false; busy = false; api()?.setBatchOwner?.(false); refreshControls(); }
  }

  function localize() {
    for (const { node, zh, en } of labels) node.textContent = text(zh, en);
    if (cooldownWaiting && cooldownRemaining !== null) showCooldown();
    else setStatus(status.zh, status.en, status.level);
    render();
  }
  for (const input of [...gainInputs, voltageFormula, thresholdFormula, ...campaignFields, $('t06BatchReferenceReady'), $('t06BatchExternalVolts')]) {
    input.addEventListener('change', render);
    if (input.tagName === 'INPUT' && input.type !== 'checkbox') input.addEventListener('input', render);
  }
  for (const [id, first] of [['t06BatchNormal', 0], ['t06BatchLowNoise', 8]]) $(id).addEventListener('click', () => {
    if (busy || running || peerBusy() || api()?.isBusy?.()) return;
    manifest = null; captureProgress = null; captureJobId = null;
    gainInputs.forEach((input, code) => { input.checked = code >= first && code < first + 8; }); render();
  });
  $('t06BatchClear').addEventListener('click', () => {
    if (busy || running || peerBusy() || api()?.isBusy?.()) return;
    manifest = null; captureProgress = null; captureJobId = null;
    gainInputs.forEach((input) => { input.checked = false; }); render();
  });
  $('t06BatchNew').addEventListener('click', () => {
    if (busy || running || peerBusy() || api()?.isBusy?.()) return;
    manifest = null;
    captureProgress = null; captureJobId = null;
    gainInputs.forEach((input, code) => { input.checked = code < 8; });
    $('t06BatchReferenceReady').checked = false;
    setStatus('新队列已恢复普通模式 0x0–0x7；保存队列并确认参考接线后即可开始。',
      'New queue reset to normal PGA codes 0x0–0x7. Save the queue and confirm reference readiness to start.');
    render();
  });
  $('t06BatchCreate').addEventListener('click', () => { void create(); });
  $('t06BatchLoad').addEventListener('click', () => { void load(); });
  $('t06BatchStart').addEventListener('click', () => { void start(); });
  $('t06BatchStop').addEventListener('click', () => { stopping = true; wakeCooldownWait?.(); api()?.stop?.(); render(); });
  $('languageSelect').addEventListener('change', localize);
  for (const id of ['supplyIp', 'supplyChannel']) $(id).addEventListener(id === 'supplyIp' ? 'input' : 'change', () => {
    if (!manifest && !busy && !running) render();
  });
  new MutationObserver(() => { if (!busy && !running) render(); }).observe($('t06StartBtn'), { attributes: true, attributeFilter: ['disabled'] });
  window.t06BatchControls = { syncControls: render, running: () => running || busy };
  localize();
})();
