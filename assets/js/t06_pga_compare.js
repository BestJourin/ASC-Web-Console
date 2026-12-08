'use strict';

(() => {
  const panel = $('t06PgaCompare');
  if (!panel) return;
  const profile = 'pga-comparison-v1';
  const gains = [0.5, 2 / 3, 0.8, 1, 4 / 3, 2, 8 / 3, 4, 0.25, 1 / 3, 0.4, 0.5, 2 / 3, 1, 4 / 3, 2];
  const policy = { version: 1, voltageFormula: 'biased-differential', thresholdFormula: 'input-times-gain',
    peakLimitVolts: 4.78, commonModeVolts: 2.7, emptyCaptureLimit: 5 };
  const labels = Array.from(panel.querySelectorAll('[data-pga-en]'), (node) => ({ node, zh: node.textContent, en: node.dataset.pgaEn }));
  let manifest = null;
  let busy = false;
  let running = false;
  let stopping = false;
  let reportStatus = null;
  let captureProgress = null;
  let status = { zh: '独立扫描全部 16 档 PGA，尚未创建队列。', en: 'Independent scan of all 16 PGA codes. No queue has been created.', level: 'idle' };
  const api = () => window.t06BaselineAPI;
  const text = (zh, en) => scopeSettingsText(zh, en);
  const number = (value) => Number(value).toLocaleString(text('zh-CN', 'en-US'), { maximumFractionDigits: 3 });
  const connected = () => Boolean(state.server?.connected && state.chars.regReq);
  const jobs = () => manifest?.jobs || [];
  const settings = (job) => ({ ...job, ...(job.settings || {}) });
  const done = (job) => ['complete', 'completed', 'skipped'].includes(job.status);
  const nextJob = () => jobs().find((job) => !done(job));
  const batchId = () => manifest?.id || manifest?.savedPath?.split(/[\\/]/).at(-1);
  const peerBusy = () => Boolean(api()?.isBusy?.() || api()?.batchOwned?.() || window.t06BatchControls?.running?.());
  const available = () => !busy && !running && !peerBusy();

  function setStatus(zh, en, level = 'idle') {
    status = { zh, en, level };
    $('t06PgaStatus').textContent = text(zh, en);
    $('t06PgaStatus').className = `scope-settings-status ${level}`;
  }

  function render() {
    const totalCaptures = gains.reduce((sum, gain) => sum + Math.min(255, Math.floor(gain * 1000 / 8 + 1e-9)), 0);
    const finished = jobs().filter((job) => ['complete', 'completed'].includes(job.status)).length;
    const skipped = jobs().filter((job) => job.status === 'skipped').length;
    $('t06PgaSummary').textContent = manifest
      ? text(`对比目录：${manifest.savedPath || batchId()} · 已完成 ${finished}/16 组，整组跳过 ${skipped} 组。`,
        `Comparison: ${manifest.savedPath || batchId()} · ${finished}/16 completed, ${skipped} skipped.`)
      : text(`16 档 PGA · 内部 VRH · 01–FF · 阈值上限剪枝后最多 ${number(totalCaptures)} 次采集；五档无脉冲规则可继续缩短。`,
        `16 PGA codes · internal VRH · 01–FF · at most ${number(totalCaptures)} captures after threshold-limit pruning; five empty captures can shorten the sweep further.`);
    $('t06PgaSummary').className = 'scope-settings-status idle';
    if (Number.isFinite(manifest?.estimatedRemainingRawBytes) && Number.isFinite(manifest?.diskFreeBytes)) {
      const needed = manifest.estimatedRemainingRawBytes / 1e9;
      const free = manifest.diskFreeBytes / 1e9;
      $('t06PgaSummary').textContent += text(` 剩余 CSV 估算 ${number(needed)} GB，可用 ${number(free)} GB，截图等另计。`,
        ` Remaining CSV estimate: ${number(needed)} GB; available: ${number(free)} GB, excluding images and other overhead.`);
      if (needed > free) $('t06PgaSummary').className = 'scope-settings-status warn';
    }
    const enabled = available();
    $('t06PgaCreate').disabled = !enabled || !connected();
    $('t06PgaLoad').disabled = !enabled;
    $('t06PgaStart').disabled = !enabled || !connected() || !manifest || !nextJob() || !$('t06PgaReady').checked;
    $('t06PgaStop').disabled = !running || stopping;
    $('t06PgaReady').disabled = busy || running || peerBusy();
    $('t06PgaReport').disabled = !enabled || !manifest || !jobs().some((job) => job.runName);
    $('t06PgaReportStatus').hidden = !reportStatus;
    if (reportStatus) {
      $('t06PgaReportStatus').textContent = text(reportStatus.zh, reportStatus.en);
      $('t06PgaReportStatus').className = `scope-settings-status ${reportStatus.level}`;
    }
    renderCaptureProgress();
    const tbody = $('t06PgaJobs');
    tbody.replaceChildren();
    const plan = manifest ? jobs() : gains.map((gain, gainCode) => ({ settings: { gainCode }, status: 'planned' }));
    for (const job of plan) {
      const code = settings(job).gainCode;
      const gain = gains[code];
      const lastCode = Math.min(255, Math.floor(1000 * gain / 8 + 1e-9));
      const row = document.createElement('tr');
      const statusText = ({ planned: text('待采集', 'Planned'), active: text('采集中', 'Active'),
        complete: text('完成', 'Complete'), completed: text('完成', 'Complete'),
        skipped: text('整组跳过', 'Skipped'), failed: text('中断，可续跑', 'Interrupted; resumable'),
        aborted: text('暂停，可续跑', 'Paused; resumable') })[job.status] || job.status;
      for (const value of [`0x${code.toString(16).toUpperCase()}`, code < 8 ? text('普通', 'Normal') : text('低噪声', 'Low noise'),
        `${number(gain)}×`, `01–${lastCode.toString(16).toUpperCase().padStart(2, '0')} · 8–${lastCode * 8} mV`, statusText]) {
        const cell = document.createElement('td'); cell.textContent = value; row.append(cell);
      }
      tbody.append(row);
    }
  }

  function renderCaptureProgress() {
    $('t06PgaCaptureStatus').hidden = !captureProgress;
    if (captureProgress) $('t06PgaCaptureStatus').textContent = text(captureProgress.zh, captureProgress.en);
  }

  function refresh() {
    render();
    window.t06BaselineControls?.syncControls?.();
    window.t06BatchControls?.syncControls?.();
  }

  function endpoint() {
    const url = new URL($('scopeStreamUrl').value.trim());
    if (!['ws:', 'wss:'].includes(url.protocol)) throw new Error(text('数据桥地址必须是 ws:// 或 wss://。', 'Bridge URL must use ws:// or wss://.'));
    url.pathname = '/t06-batch'; url.hash = ''; url.search = '';
    if ($('scopeAccessKey').value) url.searchParams.set('key', $('scopeAccessKey').value);
    return url.href;
  }

  function acceptManifest(value) {
    if (value.profile !== profile || !Array.isArray(value.jobs) || value.jobs.length !== 16 ||
      value.jobs.some((job, index) => {
        const item = settings(job);
        return item.gainCode !== index || item.vrhMode !== 0 || item.amplitudeVpp !== 1 || item.frequencyHz !== 1000;
      })) throw new Error(text('返回的队列不是 16 档 PGA 对比测试，已拒绝加载。', 'Returned queue is not the 16-code PGA comparison; loading was rejected.'));
    manifest = value;
  }

  function request(command, expected) {
    return new Promise((resolve, reject) => {
      const socket = new WebSocket(endpoint());
      const timer = setTimeout(() => finish(new Error(text('PGA 对比队列数据桥超时。', 'PGA comparison bridge timed out.'))), 20000);
      let settled = false;
      function finish(error, response) {
        if (settled) return; settled = true; clearTimeout(timer); socket.close();
        if (error) reject(error); else resolve(response);
      }
      socket.addEventListener('open', () => socket.send(JSON.stringify({ protocol: 1, profile, ...command })));
      socket.addEventListener('message', (event) => {
        try {
          const response = JSON.parse(event.data);
          if (response.type !== 't06-batch' || response.state === 'error') throw new Error(response.message || 'Invalid PGA comparison response');
          if (response.state !== expected) throw new Error(`Unexpected PGA comparison state: ${response.state}`);
          if (response.batch) acceptManifest(response.batch);
          finish(null, response);
        } catch (error) { finish(error); }
      });
      socket.addEventListener('error', () => finish(new Error(text('无法连接 PGA 对比队列数据桥。', 'Could not connect to the PGA comparison bridge.'))));
      socket.addEventListener('close', () => { if (!settled) finish(new Error('PGA comparison bridge connection closed')); });
    });
  }

  function checkFixedChip(chip) {
    const fixed = manifest.fixedChip;
    if (!fixed || (chip.ch1Ctrl & 0x00c3) !== (fixed.ch1Ctrl & 0x00c3) ||
      (chip.glbCtrl0 & ~0x1800) !== (fixed.glbCtrl0 & ~0x1800) ||
      chip.glbCtrl1 !== fixed.glbCtrl1 || chip.pwCtrl !== fixed.pwCtrl) {
      throw new Error(text('固定配置或功耗回读已改变，对比暂停；不会自动改回。', 'Fixed settings or power readback changed. Comparison paused without rewriting them.'));
    }
  }

  async function create() {
    if (!available() || !connected()) return;
    busy = true; refresh();
    try {
      const requested = api().getAcquisitionSettings?.() || api().getRequestedSettings();
      const chip = await api().readChipSettings();
      await request({ type: 'create', gainCodes: gains.map((_, code) => code), baseVrhModes: [0],
        includeZero: false, pruningPolicy: policy, chip, scope: requested.scope, generator: requested.generator,
        thresholdEncoding: 'code-times-8mv-v2', samplingPolicy: 'two-cycles-target-points-v1', build: WEB_CONSOLE_BUILD }, 'created');
      $('t06PgaReady').checked = false;
      reportStatus = null; captureProgress = null;
      setStatus('PGA 对比队列已保存，未启动仪器。确认内部参考夹具后开始。', 'PGA comparison queue saved. Instruments have not started. Confirm the internal-reference fixture before starting.');
    } catch (error) { setStatus(`创建 PGA 对比队列失败：${error.message}`, `Could not create PGA comparison: ${error.message}`, 'fail'); }
    finally { busy = false; refresh(); }
  }

  async function load() {
    if (!available()) return;
    busy = true; refresh();
    try {
      await request({ type: 'status' }, 'status');
      $('t06PgaReady').checked = false;
      reportStatus = null; captureProgress = null;
      setStatus('已加载最近未完成的 PGA 对比队列；确认接线后可继续。', 'Loaded the latest interrupted PGA comparison. Confirm the fixture to resume.');
    } catch (error) { setStatus(`读取 PGA 对比队列失败：${error.message}`, `Could not load PGA comparison: ${error.message}`, 'fail'); }
    finally { busy = false; refresh(); }
  }

  async function updateReport(automatic = false) {
    if (!manifest || (!automatic && !available())) return;
    const previousBusy = busy;
    busy = true;
    reportStatus = { zh: '正在从已保存的计算结果生成对比汇总…', en: 'Summarizing saved assessments…', level: 'running' };
    refresh();
    try {
      const response = await request({ type: 'comparison-report', batchId: batchId() }, 'comparison-report');
      const report = response.report;
      if (!report || typeof report.reportPath !== 'string') throw new Error('Missing comparison report path');
      reportStatus = {
        zh: `对比汇总：${report.reportPath} · 已采 ${number(report.capturedThresholdCount)} 档，其中 ${number(report.eligibleThresholdCount)} 档可参与等增益比较。原始数据未修改。`,
        en: `Comparison report: ${report.reportPath} · ${number(report.capturedThresholdCount)} captured thresholds; ${number(report.eligibleThresholdCount)} eligible for matched-gain comparison. RAW data are unchanged.`,
        level: report.warningCount || report.excludedThresholdCount ? 'warn' : 'idle',
      };
    } catch (error) {
      reportStatus = { zh: `对比汇总暂未生成：${error.message}。已保存数据保留，可稍后更新汇总。`,
        en: `Comparison report unavailable: ${error.message}. Saved data are retained; update the report later.`, level: 'warn' };
    } finally { busy = previousBusy; refresh(); }
  }

  async function start() {
    if (!available() || !connected() || !nextJob() || !$('t06PgaReady').checked) return;
    running = true; stopping = false;
    api().setBatchOwner(true); refresh();
    try {
      while (!stopping && nextJob()) {
        const job = nextJob();
        const index = job.index ?? jobs().indexOf(job);
        const chip = await api().readChipSettings();
        checkFixedChip(chip);
        if (stopping) break;
        await request({ type: 'reserve-job', batchId: batchId(), jobId: job.id, chip, referenceAcknowledged: true,
          externalReferenceVolts: null }, 'job-reserved');
        const reserved = jobs().find((item) => item.id === job.id);
        if (stopping) break;
        const code = settings(reserved).gainCode;
        setStatus(`正在采集 PGA 0x${code.toString(16).toUpperCase()} · ${number(gains[code])}×（第 ${index + 1}/16 组）。`,
          `Capturing PGA 0x${code.toString(16).toUpperCase()} · ${number(gains[code])}× (condition ${index + 1}/16).`, 'running');
        captureProgress = null;
        render();
        const result = await api().runBatchJob({ batchId: batchId(), jobId: reserved.id, jobIndex: index,
          job: { ...reserved, ...settings(reserved) }, includeZero: false,
          campaign: null, pruningPolicy: manifest.pruningPolicy, fixedChip: manifest.fixedChip,
          scope: manifest.scope, generator: manifest.generator, childRun: reserved.runName || null,
          onProgress(snapshot) {
            if (!running || snapshot.batchId !== batchId() || snapshot.jobId !== reserved.id) return;
            captureProgress = { ...snapshot }; renderCaptureProgress();
          } });
        await request({ type: 'status', batchId: batchId() }, 'status');
        if (result?.savedPath && !jobs().find((item) => item.id === reserved.id)?.runName) {
          const runName = result.runName || result.savedPath.split(/[\\/]/).filter(Boolean).at(-1);
          await request({ type: 'link-job', batchId: batchId(), jobId: reserved.id, runName }, 'job-linked');
        }
        if (result?.status !== 'complete') {
          await request({ type: 'abort', batchId: batchId(), message: result?.error || 'Stopped during PGA condition' }, 'aborted');
          setStatus(`PGA 对比已暂停，数据保留，可续跑。${result?.error || ''}`, `PGA comparison paused; data are retained and resumable. ${result?.error || ''}`, result?.error ? 'fail' : 'warn');
          break;
        }
        await request({ type: 'finish-job', batchId: batchId(), jobId: reserved.id }, 'job-finished');
        render();
      }
      if (!nextJob()) setStatus('16 档 PGA 对比采集完成。原始数据与计算结果分开保存，可按等增益配对比较。',
        'All 16 PGA conditions are complete. RAW data and assessments are saved separately; compare matched nominal gains.', 'pass');
      else if (stopping) {
        await request({ type: 'abort', batchId: batchId(), message: 'Stopped by user' }, 'aborted');
        setStatus('PGA 对比队列已暂停，已保存的数据保留，可继续。', 'PGA comparison queue paused. Saved data are retained and resumable.', 'warn');
      }
    } catch (error) {
      try { await request({ type: 'abort', batchId: batchId(), message: error.message }, 'aborted'); } catch (_) { /* Saved queue remains resumable. */ }
      setStatus(`PGA 对比停止：${error.message}`, `PGA comparison stopped: ${error.message}`, 'fail');
    } finally {
      if (jobs().some((job) => job.runName)) await updateReport(true);
      running = false; busy = false; api().setBatchOwner(false); refresh();
    }
  }

  function localize() {
    for (const { node, zh, en } of labels) node.textContent = text(zh, en);
    setStatus(status.zh, status.en, status.level); render();
  }
  $('t06PgaCreate').addEventListener('click', () => { void create(); });
  $('t06PgaLoad').addEventListener('click', () => { void load(); });
  $('t06PgaStart').addEventListener('click', () => { void start(); });
  $('t06PgaReport').addEventListener('click', () => { void updateReport(); });
  $('t06PgaStop').addEventListener('click', () => { stopping = true; api()?.stop?.(); render(); });
  $('t06PgaReady').addEventListener('change', render);
  $('languageSelect').addEventListener('change', localize);
  new MutationObserver(render).observe($('t06StartBtn'), { attributes: true, attributeFilter: ['disabled'] });
  window.t06PgaCompareControls = { syncControls: render, running: () => running || busy };
  localize();
})();
