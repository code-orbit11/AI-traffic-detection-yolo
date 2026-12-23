/**
 * 视频抽帧检测（模式二）
 * ===========================================================
 * 做的事情：
 *   上传视频 → 后端按固定间隔抽帧逐张推理 → 前端把「每帧一张图 + 检测结果」
 *   画成时间轴，点哪一帧就看哪一帧的框，并在下方用折线图看各类目标数量随时间的变化。
 *
 * 为什么单独一个文件：
 *   图片模式的状态（state.file / state.result / 请求序号）和视频完全两套，
 *   混进 app.js 会让原本已经跑通的单图流程变脆。这里只通过三个出口和外部交互：
 *     · window.AppUI.toast / renderStats（复用侧边栏的提示与统计面板）
 *     · window.AppUI.mode()（判断当前是不是视频模式，决定统计面板画哪套数据）
 *     · app.js 在切模式时调用 VideoMode.activate() / deactivate()
 *
 * 画框完全复用 DetectionRenderer：抽帧图本身就是一张普通图片，
 * 检测框坐标是原视频像素坐标，渲染器那套「显示尺寸 ↔ 原图尺寸」换算直接能用。
 */
(function () {
  'use strict';

  var cfg = window.APP_CONFIG;
  var TC = window.TrafficClasses;

  function $(id) { return document.getElementById(id); }

  var api = new ApiClient();
  var renderer = null;
  var els = {};
  var inited = false;

  var state = {
    active: false,
    file: null,
    objectUrl: null,        // 本地视频预览用的 blob URL
    result: null,           // normalizeVideo 之后的结果
    activeIndex: 0,
    onlyTargets: false,
    busy: false,
    phaseText: '',
    seq: 0,
    controller: null,
    timer: null,
    timerStart: 0,
    stageTimer: null,
    capability: {
      supported: false,
      known: false,
      reason: '正在检查后端视频能力…',
      maxMb: cfg.MAX_VIDEO_MB,
      ext: cfg.VIDEO_ACCEPT_EXT
    }
  };

  /* ============================ 初始化 ============================ */
  function init() {
    if (inited) return;
    inited = true;

    els = {
      pane: $('videoPane'),
      dropZone: $('videoDropZone'),
      input: $('videoInput'),
      result: $('videoResult'),
      frame: $('videoFrame'),
      overlay: $('videoOverlay'),
      loading: $('videoLoading'),
      loadingText: $('videoLoadingText'),
      status: $('videoStatus'),
      frameMeta: $('videoFrameMeta'),
      player: $('videoPlayer'),
      strip: $('frameStrip'),
      frameCount: $('frameCount'),
      onlyTargets: $('onlyTargets'),
      chart: $('chart'),
      chartLegend: $('chartLegend'),
      chartPeak: $('chartPeak'),
      chartTooltip: $('chartTooltip'),
      metrics: $('videoMetrics'),
      summary: $('videoSummary'),
      badge: $('videoBadge'),
      summaryPanel: $('videoSummaryPanel'),
      historyList: $('videoHistoryList'),
      sampleFps: $('sampleFps'),
      maxFrames: $('maxFrames'),
      btnChoose: $('btnVideoChoose'),
      btnUpload: $('btnVideoUpload'),
      btnCancel: $('btnVideoCancel'),
      btnExport: $('btnVideoExport'),
      btnExportData: $('btnVideoExportData'),
      exportFormat: $('videoExportFormat'),
      btnReset: $('btnVideoReset'),
      btnHistory: $('btnVideoHistory'),
      btnClearHistory: $('btnClearVideoHistory'),
      dropHint: $('videoDropHint')
    };

    renderer = new DetectionRenderer(els.frame, els.overlay);
    renderer.onRendered = function (items) { renderStats(items); };
    renderer.setThreshold(cfg.DEFAULT_THRESHOLD);

    bind();
    updateCapabilityUI();
    els.input.addEventListener('change', function (e) {
      handleFiles(e.target.files);
      e.target.value = '';
    });
  }

  function bind() {
    els.btnChoose.addEventListener('click', function (e) { e.stopPropagation(); pick(); });
    els.btnUpload.addEventListener('click', pick);
    els.dropZone.addEventListener('click', pick);
    els.dropZone.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); }
    });

    els.btnReset.addEventListener('click', reset);
    els.btnCancel.addEventListener('click', cancelDetection);
    els.btnExport.addEventListener('click', exportFrame);
    els.btnExportData.addEventListener('click', exportData);
    els.btnHistory.addEventListener('click', function () { loadHistory(true); });
    els.btnClearHistory.addEventListener('click', clearAllHistory);

    // 折线图交互：悬浮显示该时间点各类别数量，点击跳转到最近抽帧
    els.chart.addEventListener('mousemove', onChartMove);
    els.chart.addEventListener('mouseleave', hideChartTooltip);
    els.chart.addEventListener('click', onChartClick);
    els.chart.addEventListener('keydown', onChartKeydown);

    // 拖拽：只处理视频文件；图片拖进来交给图片模式的提示，不在这里静默失败
    ['dragenter', 'dragover'].forEach(function (evt) {
      els.dropZone.addEventListener(evt, function (e) {
        if (state.busy) return;
        e.preventDefault();
        e.stopPropagation();
        els.dropZone.classList.add('is-dragover');
      });
    });
    ['dragleave', 'drop'].forEach(function (evt) {
      els.dropZone.addEventListener(evt, function (e) {
        e.preventDefault();
        e.stopPropagation();
        els.dropZone.classList.remove('is-dragover');
        if (evt === 'drop' && e.dataTransfer && e.dataTransfer.files) handleFiles(e.dataTransfer.files);
      });
    });

    els.onlyTargets.addEventListener('change', function (e) {
      state.onlyTargets = !!e.target.checked;
      renderStrip();
      updateActiveThumb();
    });

    els.strip.addEventListener('click', function (e) {
      var btn = e.target.closest('.frame-thumb');
      if (!btn) return;
      var idx = Number(btn.getAttribute('data-idx'));
      if (!isNaN(idx)) selectFrame(idx);
    });

    // 拖动视频进度条 → 自动切到最近的抽帧
    els.player.addEventListener('seeked', function () {
      if (!state.result || !state.result.frames.length) return;
      if (!isFinite(els.player.currentTime)) return;
      var best = nearestFrame(els.player.currentTime);
      if (best !== null && best !== state.activeIndex) selectFrame(best, { seek: false });
    });

    els.historyList.addEventListener('click', function (e) {
      var del = e.target.closest('.history__delete');
      if (del) {
        e.preventDefault();
        e.stopPropagation();
        deleteHistoryItem(del.getAttribute('data-id'));
        return;
      }
      var li = e.target.closest('.history__item');
      if (!li) return;
      var id = li.getAttribute('data-id');
      if (id) openRecord(id);
    });
  }

  /* ============================ 能力/状态 ============================ */
  function capabilityMaxMb() {
    return Number(state.capability.maxMb) || cfg.MAX_VIDEO_MB;
  }

  function capabilityExts() {
    return Array.isArray(state.capability.ext) && state.capability.ext.length
      ? state.capability.ext
      : cfg.VIDEO_ACCEPT_EXT;
  }

  function updateCapabilityUI() {
    var supported = !!state.capability.supported;
    if (!els.btnChoose) return;
    els.btnChoose.disabled = state.busy || !supported;
    els.btnUpload.disabled = state.busy || !supported;
    els.input.disabled = !supported;
    if (els.dropHint) {
      var exts = capabilityExts().map(function (ext) {
        return String(ext).replace(/^\./, '').toUpperCase();
      }).join('、');
      els.dropHint.textContent = '按固定间隔抽帧逐张检测 · 支持 ' + exts + '，单个 ≤ ' + capabilityMaxMb() + 'MB';
    }
    syncResultActionButtons();
  }

  function setCapability(cap) {
    var next = cap || {};
    state.capability = {
      supported: !!next.supported,
      known: next.known !== false,
      reason: next.reason || (next.supported ? '' : '当前后端版本不支持视频检测，请更新并重启后端'),
      maxMb: Number(next.maxMb) || state.capability.maxMb || cfg.MAX_VIDEO_MB,
      ext: Array.isArray(next.ext) && next.ext.length ? next.ext : state.capability.ext,
      sampleFps: Number(next.sampleFps) || 0,
      maxFrames: Number(next.maxFrames) || 0,
      frameLimit: Number(next.frameLimit) || 0
    };

    if (state.capability.frameLimit && els.maxFrames) {
      var firstAllowed = null;
      for (var i = 0; i < els.maxFrames.options.length; i++) {
        var opt = els.maxFrames.options[i];
        var tooLarge = Number(opt.value) > state.capability.frameLimit;
        opt.disabled = tooLarge;
        if (!tooLarge && firstAllowed === null) firstAllowed = Number(opt.value);
      }
      if (Number(els.maxFrames.value) > state.capability.frameLimit && firstAllowed !== null) {
        els.maxFrames.value = String(firstAllowed);
      }
    }

    updateCapabilityUI();
    if (!state.capability.supported) {
      if (!state.busy) setStatus('warn', state.capability.reason);
    } else if (!state.result && !state.busy) {
      setStatus('idle', '未上传视频');
    }
  }

  function setStatus(kind, text) {
    if (!els.status) return;
    els.status.className = 'video-status is-' + (kind || 'idle');
    els.status.textContent = text || '';
  }

  function setPhase(text) {
    state.phaseText = text || '';
    renderBusyText();
    if (state.busy && state.phaseText) setStatus('working', state.phaseText);
  }

  function renderBusyText() {
    if (!state.busy || !els.loadingText) return;
    var s = ((Date.now() - state.timerStart) / 1000).toFixed(1);
    els.loadingText.textContent = (state.phaseText || '正在处理视频…') + ' ' + s + 's';
  }

  function currentThreshold() {
    var value = renderer ? Number(renderer.threshold) : NaN;
    return isNaN(value) ? Number(cfg.DEFAULT_THRESHOLD) || 0 : value;
  }

  /** 统一按当前阈值过滤检测框；折线图、概览、指标卡和条带计数都走这里。 */
  function detectionsAtThreshold(detections, threshold) {
    var t = threshold == null ? currentThreshold() : Number(threshold);
    if (!Array.isArray(detections)) return [];
    return detections.filter(function (d) {
      var conf = Number(d.confidence != null ? d.confidence : d.conf);
      return !isNaN(conf) && conf >= t - 1e-9;
    });
  }

  function frameVisibleCount(frame, threshold) {
    return detectionsAtThreshold(frame && frame.detections, threshold).length;
  }

  function visibleSummary() {
    var threshold = currentThreshold();
    var frames = state.result ? state.result.frames : [];
    var total = 0;
    var withTargets = 0;
    var maxObjects = 0;
    frames.forEach(function (frame) {
      var n = frameVisibleCount(frame, threshold);
      total += n;
      if (n > 0) withTargets += 1;
      if (n > maxObjects) maxObjects = n;
    });
    return {
      threshold: threshold,
      total: total,
      framesWithTargets: withTargets,
      framesWithoutTargets: frames.length - withTargets,
      maxObjects: maxObjects,
      avgObjects: frames.length ? total / frames.length : 0
    };
  }

  function updateResultStatus() {
    if (!state.result || state.busy) return;
    var visible = visibleSummary();
    var rawTotal = Number(state.result.summary && state.result.summary.totalDetections) || 0;
    if (visible.total > 0) {
      setStatus('success', '检测完成：当前阈值下发现 ' + visible.total + ' 个目标');
    } else if (rawTotal > 0) {
      setStatus('empty', '检测完成：当前阈值下无目标（原始 ' + rawTotal + ' 个）');
    } else {
      setStatus('empty', '检测完成：未检测到目标');
    }
  }

  function pick() {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再换视频', 'warn'); return; }
    if (!state.capability.supported) {
      toast(state.capability.reason || '当前后端版本不支持视频检测，请更新并重启后端', 'warn', 6000);
      return;
    }
    els.input.click();
  }

  /* ============================ 上传与检测 ============================ */
  function handleFiles(files) {
    if (!files || !files.length) return;
    if (state.busy) { toast('正在检测中，请等本次结果返回后再换视频', 'warn'); return; }
    if (!state.capability.supported) {
      toast(state.capability.reason || '当前后端版本不支持视频检测，请更新并重启后端', 'warn', 6000);
      return;
    }
    var file = files[0];

    var okType = cfg.VIDEO_ACCEPT_MIME.indexOf(file.type) !== -1;
    if (!okType) {
      var ext = (file.name || '').toLowerCase().match(/\.[^.]+$/);
      okType = !!(ext && cfg.VIDEO_ACCEPT_EXT.indexOf(ext[0]) !== -1);
    }
    if (!okType) {
      toast('文件格式不支持：请上传 MP4 / AVI / MOV / MKV / WebM / M4V / MPG / MPEG 视频', 'error');
      return;
    }
    var maxMb = capabilityMaxMb();
    if (file.size > maxMb * 1024 * 1024) {
      toast('视频过大（' + (file.size / 1048576).toFixed(1) + ' MB），请压缩或截取到 ' + maxMb + ' MB 以内', 'error', 5200);
      return;
    }

    state.file = file;
    if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
    state.objectUrl = URL.createObjectURL(file);

    els.dropZone.hidden = true;
    els.result.hidden = false;
    els.btnReset.disabled = false;
    els.btnExport.disabled = true;
    syncResultActionButtons();
    els.player.src = state.objectUrl;
    els.player.load();

    // 先把上一个视频的结果区清掉：新视频若解码失败，也不会出现
    // "播放器放新视频、时间轴和框还是旧视频"的错位
    clearResultArea('正在抽帧检测，结果马上出来');

    startDetect(file);
  }

  function startDetect(file) {
    var seq = ++state.seq;
    var controller = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    state.controller = controller;

    if (window.AppUI && window.AppUI.isMock()) {
      // 离线演示里没有视频数据，直接说明而不是发一个注定失败的请求
      failToIdle('离线演示只覆盖图片模式；看视频抽帧请先切回真实接口', 'warn', 'warn', '离线演示仅支持图片模式');
      return;
    }

    setBusy(true);
    setPhase('正在上传视频…');
    setStatus('working', '正在上传视频…');

    var opts = {
      sampleFps: Number(els.sampleFps.value) || cfg.VIDEO_SAMPLE_FPS,
      maxFrames: Number(els.maxFrames.value) || cfg.VIDEO_MAX_FRAMES,
      onUploadProgress: function (loaded, total) {
        if (seq !== state.seq || !state.busy) return;
        var pct = total ? Math.round(loaded / total * 100) : 0;
        if (pct >= 100) setPhase('上传完成，正在抽帧…');
        else setPhase(pct > 0 ? '正在上传视频… ' + pct + '%' : '正在上传视频…');
      },
      onStage: function (stage) {
        if (seq !== state.seq || !state.busy) return;
        if (stage === 'sampling') {
          setPhase('上传完成，正在抽帧…');
          clearTimeout(state.stageTimer);
          state.stageTimer = setTimeout(function () {
            if (seq === state.seq && state.busy) setPhase('正在逐帧推理…');
          }, 700);
        } else if (stage === 'finalizing') {
          clearTimeout(state.stageTimer);
          setPhase('正在整理结果…');
        }
      }
    };

    var promise = api.detectVideo(file, opts, controller ? controller.signal : null);

    promise.then(function (result) {
      if (seq !== state.seq) return;
      // 让「正在整理结果…」至少完成一次界面刷新，然后再画较重的 SVG 时间轴
      return new Promise(function (resolve) {
        if (window.requestAnimationFrame) window.requestAnimationFrame(function () { resolve(result); });
        else setTimeout(function () { resolve(result); }, 0);
      });
    }).then(function (result) {
      if (!result || seq !== state.seq) return;
      state.result = result;
      renderResult();
      // 新记录已经进库，顺手刷一下「最近视频检测」，否则要手动点刷新才看得到
      loadHistory(false);
      var visible = visibleSummary();
      var s = result.summary;
      toast(
        '视频检测完成：抽帧 ' + result.frames.length + ' 张，' + visible.framesWithTargets +
        ' 帧有目标，共 ' + visible.total + ' 个目标（阈值 ≥ ' + visible.threshold.toFixed(2) + '）',
        'ok', 4200
      );
      if (s.truncated) {
        toast('已达到最多帧数上限，只覆盖到 ' + fmtTime(s.coveredUntil) + '；想看完整视频请调大「最多帧数」', 'warn', 6000);
      }
      // updateResultStatus() 在忙碌状态下会主动跳过；结果已经渲染完成后
      // 先结束忙碌态，确保状态栏切换为“检测完成”，而不是停在“正在整理结果”。
      setBusy(false);
      updateResultStatus();
    }).catch(function (err) {
      if (seq !== state.seq) return;
      if (err && err.name === 'AbortError') return;
      var msg = (err && err.message) || '视频检测失败，请检查后端服务是否启动';
      var statusText = '检测失败';
      if (err && err.name === 'TimeoutError') {
        statusText = '请求超时';
      } else if (err && (err.status === 404 || err.status === 405)) {
        statusText = '视频接口未部署';
        if (window.AppUI && window.AppUI.videoUnsupported) window.AppUI.videoUnsupported(msg);
      } else if (err && err.status === 503) {
        statusText = '模型未加载';
      } else if (err && (err.code === 'NETWORK' || /无法连接后端/.test(msg))) {
        statusText = '后端不可用';
      }
      failToIdle(msg, 'error', 'error', statusText);
    }).finally(function () {
      if (seq !== state.seq) return;
      clearTimeout(state.stageTimer);
      state.stageTimer = null;
      state.controller = null;
      setBusy(false);
    });
  }

  function setBusy(busy) {
    state.busy = busy;
    els.loading.hidden = !busy;
    els.btnChoose.disabled = busy || !state.capability.supported;
    els.btnUpload.disabled = busy || !state.capability.supported;
    els.btnCancel.hidden = !busy;
    els.btnCancel.disabled = !busy;
    els.sampleFps.disabled = busy;
    els.maxFrames.disabled = busy;
    els.dropZone.classList.toggle('is-busy', busy);
    els.historyList.classList.toggle('is-busy', busy);
    syncResultActionButtons();

    if (busy) {
      state.timerStart = Date.now();
      clearTimeout(state.stageTimer);
      state.stageTimer = null;
      renderBusyText();
      clearInterval(state.timer);
      state.timer = setInterval(renderBusyText, 100);
    } else {
      clearTimeout(state.stageTimer);
      state.stageTimer = null;
      if (state.timer) {
        clearInterval(state.timer);
        state.timer = null;
      }
    }
  }

  function syncResultActionButtons() {
    if (!els.btnExport) return;
    var hasResult = !!state.result;
    els.btnExport.disabled = state.busy || !hasResult;
    els.btnExportData.disabled = state.busy || !hasResult;
    els.exportFormat.disabled = state.busy || !hasResult;
    els.btnReset.disabled = state.busy || els.result.hidden;
    var hasHistory = !!(els.historyList && els.historyList.querySelector('.history__item'));
    els.btnClearHistory.disabled = state.busy || !hasHistory;
  }

  /* ============================ 结果渲染 ============================ */
  function renderResult() {
    els.result.hidden = false;
    els.dropZone.hidden = true;
    els.btnReset.disabled = false;
    syncResultActionButtons();

    if (!els.player.getAttribute('src') && state.result.video.url) {
      els.player.src = state.result.video.url;
    }

    renderSummary();
    renderStrip();
    renderChart();

    // 默认选中第一张在当前阈值下有目标的帧，没有就选第一帧
    var first = 0;
    for (var i = 0; i < state.result.frames.length; i++) {
      if (frameVisibleCount(state.result.frames[i]) > 0) { first = i; break; }
    }
    selectFrame(first, { seek: true });
  }

  function fmtDurationMs(ms) {
    if (ms == null || !isFinite(Number(ms))) return '—';
    var value = Number(ms);
    if (value >= 1000) return (value / 1000).toFixed(2) + ' s';
    return (value >= 100 ? value.toFixed(0) : value.toFixed(1)) + ' ms';
  }

  function renderMetrics(visible) {
    if (!state.result || !els.metrics) {
      if (els.metrics) {
        els.metrics.innerHTML = '';
        els.metrics.hidden = true;
      }
      return;
    }
    var r = state.result;
    var inference = r.inferenceMs != null ? r.inferenceMs : r.elapsedMs;
    var inferenceLabel = r.inferenceMs != null ? '逐帧推理合计' : '整次检测耗时';
    var cards = [
      { label: '检测目标总数', value: String(visible.total), note: '当前阈值 ≥ ' + visible.threshold.toFixed(2) },
      { label: '有目标帧数', value: visible.framesWithTargets + ' / ' + r.frames.length, note: '按当前阈值统计' },
      { label: '单帧最多目标', value: String(visible.maxObjects), note: '当前阈值下的峰值' },
      { label: '平均每帧目标', value: visible.avgObjects.toFixed(1), note: '当前阈值下平均' },
      { label: '模型推理耗时', value: fmtDurationMs(inference), note: inferenceLabel },
      { label: '当前模型', value: r.model || '—', note: r.recordId != null ? '记录 #' + r.recordId : '7 类交通目标' }
    ];
    els.metrics.innerHTML = cards.map(function (card) {
      return '<div class="metric-card">' +
        '<span class="metric-card__label">' + card.label + '</span>' +
        '<strong class="metric-card__value" title="' + card.value + '">' + card.value + '</strong>' +
        '<span class="metric-card__note">' + card.note + '</span>' +
        '</div>';
    }).join('');
    els.metrics.hidden = false;
  }

  function renderSummary() {
    var r = state.result;
    var v = r.video;
    var s = r.summary;
    var visible = visibleSummary();

    els.badge.textContent = r.frames.length + ' 帧';
    renderMetrics(visible);

    var rows = [
      ['视频时长', v.duration != null ? fmtTime(v.duration) : '未知'],
      ['抽帧帧数', r.frames.length + ' 张'],
      ['抽帧间隔', v.sampleFps ? fmtFps(v.sampleFps) + (v.frameStep ? '（每 ' + v.frameStep + ' 帧取 1 张）' : '') : '—'],
      ['覆盖到', fmtTime(s.coveredUntil)],
      ['有目标帧', visible.framesWithTargets + ' / ' + r.frames.length],
      ['目标总数', visible.total + ' 个'],
      ['单帧最多', visible.maxObjects + ' 个'],
      ['平均每帧', visible.avgObjects.toFixed(1) + ' 个'],
      ['检测耗时', r.elapsedMs != null ? (r.elapsedMs / 1000).toFixed(1) + ' s' : '—'],
      ['记录编号', r.recordId != null ? '#' + r.recordId : '—']
    ];

    els.summary.innerHTML = rows.map(function (kv) {
      return '<div class="summary-item">' +
        '<span class="summary-item__k">' + kv[0] + '</span>' +
        '<span class="summary-item__v">' + kv[1] + '</span>' +
        '</div>';
    }).join('') +
      '<p class="video-opts__hint" style="grid-column:1/-1">概览和折线图按当前置信度阈值 ≥ ' +
      visible.threshold.toFixed(2) + ' 实时统计，调整滑块会同步刷新。</p>' +
      (s.truncated
        ? '<p class="video-opts__hint" style="grid-column:1/-1">已达到最多帧数上限，结果只覆盖到 ' + fmtTime(s.coveredUntil) + '</p>'
        : '');
  }

  function renderStrip() {
    var frames = state.result ? state.result.frames : [];
    var shown = frames.filter(function (f) { return !state.onlyTargets || frameVisibleCount(f) > 0; });

    els.frameCount.textContent = shown.length + ' / ' + frames.length + ' 帧';

    if (!shown.length) {
      els.strip.innerHTML = '<p class="empty">当前筛选条件下没有可显示的帧</p>';
      return;
    }

    els.strip.innerHTML = shown.map(function (f) {
      var count = frameVisibleCount(f);
      var cls = 'frame-thumb' + (count ? '' : ' is-empty') +
        (f.index === state.activeIndex ? ' is-active' : '');
      return '<button class="' + cls + '" type="button" data-idx="' + f.index + '" title="' +
        f.timeLabel + ' · ' + count + ' 个目标">' +
        '<img src="' + f.imageUrl + '" alt="' + f.timeLabel + ' 抽帧" loading="lazy" />' +
        '<span class="frame-thumb__time">' + f.timeLabel + '</span>' +
        '<span class="frame-thumb__count">' + count + '</span>' +
        '</button>';
    }).join('');
  }

  function updateActiveThumb() {
    var btns = els.strip.querySelectorAll('.frame-thumb');
    for (var i = 0; i < btns.length; i++) {
      btns[i].classList.toggle('is-active', Number(btns[i].getAttribute('data-idx')) === state.activeIndex);
    }
  }

  function selectFrame(index, opts) {
    if (!state.result || !state.result.frames.length) return;
    hideChartTooltip();
    index = Math.max(0, Math.min(index, state.result.frames.length - 1));
    state.activeIndex = index;
    var f = state.result.frames[index];

    setFrameImage(f.imageUrl);
    renderer.setData(f.detections);
    updateFrameMeta(f);
    updateActiveThumb();
    renderChartMarker();
    if (!opts || opts.seek !== false) seekVideo(f.timestamp);
  }

  function setFrameImage(url) {
    var img = els.frame;
    if (!url) return;
    if (img.getAttribute('src') === url) {
      // 同一张图重选时 <img> 不会再触发 load，手动补一次渲染统计
      if (img.complete && img.naturalWidth) renderer.render();
      return;
    }
    var needCors = /^https?:/i.test(url) && isCrossOrigin(url);
    img.onerror = function () {
      if (img.hasAttribute('crossorigin')) {
        img.removeAttribute('crossorigin');
        img.src = url;
      } else {
        toast('抽帧图加载失败：' + url, 'error', 5200);
      }
    };
    if (needCors) img.setAttribute('crossorigin', 'anonymous');
    else img.removeAttribute('crossorigin');
    img.src = url;
  }

  function isCrossOrigin(src) {
    try {
      return new URL(src, location.href).origin !== location.origin;
    } catch (e) {
      return true;
    }
  }

  function updateFrameMeta(f) {
    if (!f) {
      els.frameMeta.textContent = '';
      return;
    }
    var parts = [
      '第 ' + (f.index + 1) + ' / ' + state.result.frames.length + ' 帧',
      '时间 ' + f.timeLabel,
      '原图 ' + (f.width || '?') + ' × ' + (f.height || '?')
    ];
    if (f.inferenceMs != null) parts.push('推理 ' + Number(f.inferenceMs).toFixed(0) + ' ms');
    parts.push('目标 ' + frameVisibleCount(f) + ' 个（阈值 ≥ ' + currentThreshold().toFixed(2) + '）');
    if (state.result.video.fps) parts.push('视频 ' + state.result.video.fps.toFixed(0) + ' FPS');
    els.frameMeta.textContent = parts.join('  ·  ');
  }

  function seekVideo(ts) {
    var p = els.player;
    if (!p || !p.getAttribute('src') || !isFinite(ts)) return;
    // 容差必须小于抽帧间隔：每秒 3 帧时帧间隔只有 0.333s，固定 0.35 会把相邻帧当成
    // "已经在目标时间"直接跳过，点了缩略图但画面不跳。
    var sampleFps = (state.result && state.result.video && state.result.video.sampleFps) || 1;
    var tol = Math.max(0.02, Math.min(0.2, 0.4 / sampleFps));
    if (Math.abs((p.currentTime || 0) - ts) < tol) return;
    try { p.currentTime = ts; } catch (e) { /* 元数据还没加载完，忽略 */ }
  }

  function nearestFrame(t) {
    var frames = state.result.frames;
    var best = 0;
    var bestGap = Infinity;
    for (var i = 0; i < frames.length; i++) {
      var gap = Math.abs(frames[i].timestamp - t);
      if (gap < bestGap) { bestGap = gap; best = i; }
    }
    return bestGap <= Math.max(1, 2 / (state.result.video.sampleFps || 1)) ? best : null;
  }

  /* ============================ 折线图 ============================ */
  function classCounts(dets, threshold) {
    var counts = {};
    detectionsAtThreshold(dets, threshold).forEach(function (d) {
      counts[d.class_key] = (counts[d.class_key] || 0) + 1;
    });
    return counts;
  }

  function renderChart() {
    var frames = state.result ? state.result.frames : [];
    hideChartTooltip();
    if (!frames.length) {
      els.chart.innerHTML = '';
      els.chartLegend.innerHTML = '';
      if (els.chartPeak) els.chartPeak.textContent = '';
      state.chart = null;
      return;
    }

    var threshold = currentThreshold();
    var stats = frames.map(function (f) { return classCounts(f.detections, threshold); });
    var visibleTotals = frames.map(function (f) { return frameVisibleCount(f, threshold); });
    var series = [];
    TC.list.forEach(function (def) {
      var values = stats.map(function (c) { return c[def.id] || 0; });
      if (values.some(function (v) { return v > 0; })) {
        series.push({ def: def, values: values });
      }
    });

    els.chartLegend.innerHTML = series.map(function (s) {
      return '<span><i style="background:' + s.def.color + '"></i>' + s.def.zh + '</span>';
    }).join('');

    var peakIndex = 0;
    var peakCount = -1;
    visibleTotals.forEach(function (n, i) {
      if (n > peakCount) { peakCount = n; peakIndex = i; }
    });
    if (els.chartPeak) {
      els.chartPeak.textContent = peakCount > 0
        ? '峰值 ' + fmtTime(frames[peakIndex].timestamp) + ' · ' + peakCount + ' 个目标'
        : '';
    }

    if (!series.length) {
      var rawHasTarget = frames.some(function (f) { return frameVisibleCount(f, 0) > 0; });
      els.chart.innerHTML = '<p class="empty">' +
        (rawHasTarget ? '当前置信度阈值下没有可见目标，请降低阈值查看' : '这段视频的抽帧里没有检出任何目标') +
        '</p>';
      state.chart = null;
      return;
    }

    var W = 720, H = 210, padL = 36, padR = 14, padT = 14, padB = 30;
    var plotW = W - padL - padR;
    var plotH = H - padT - padB;

    var maxV = 1;
    series.forEach(function (s) {
      s.values.forEach(function (v) { if (v > maxV) maxV = v; });
    });
    maxV = Math.ceil(maxV * 1.15);

    var ts = frames.map(function (f) { return f.timestamp; });
    var maxT = Math.max(1, ts[ts.length - 1]);

    function X(t) { return padL + (t / maxT) * plotW; }
    function Y(v) { return padT + plotH - (v / maxV) * plotH; }

    var parts = [];
    parts.push('<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="各类目标数量随时间变化折线图">');

    // 网格与刻度
    for (var g = 0; g <= 4; g++) {
      var val = maxV * g / 4;
      var y = Y(val);
      parts.push('<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + y.toFixed(1) + '" stroke="#e6edf6" stroke-width="1"/>');
      parts.push('<text x="' + (padL - 6) + '" y="' + (y + 3.5).toFixed(1) + '" text-anchor="end" font-size="10" fill="#94a3b8">' + Math.round(val) + '</text>');
    }
    // 横轴时间刻度（固定 4 段，避免挤在一起）
    var ticks = 4;
    for (var k = 0; k <= ticks; k++) {
      var t = maxT * k / ticks;
      var x = X(t);
      parts.push('<line x1="' + x.toFixed(1) + '" y1="' + (padT + plotH) + '" x2="' + x.toFixed(1) + '" y2="' + (padT + plotH + 4) + '" stroke="#cbd5e1" stroke-width="1"/>');
      parts.push('<text x="' + x.toFixed(1) + '" y="' + (H - 10) + '" text-anchor="middle" font-size="10" fill="#94a3b8">' + fmtTime(t) + '</text>');
    }

    var bandWidth = Math.max(8, Math.min(18, plotW / Math.max(frames.length, 1) * 0.7));
    var active = frames[state.activeIndex];
    if (active) {
      parts.push('<rect class="chart-active-band" x="' + (X(active.timestamp) - bandWidth / 2).toFixed(1) + '" y="' + padT +
        '" width="' + bandWidth.toFixed(1) + '" height="' + plotH + '" rx="3" fill="rgba(37,99,235,.075)"/>');
    }

    // 折线
    series.forEach(function (s) {
      var pts = s.values.map(function (v, i) { return X(ts[i]).toFixed(1) + ',' + Y(v).toFixed(1); }).join(' ');
      parts.push('<polyline fill="none" stroke="' + s.def.color + '" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" points="' + pts + '"/>');
      if (frames.length <= 40) {
        s.values.forEach(function (v, i) {
          parts.push('<circle cx="' + X(ts[i]).toFixed(1) + '" cy="' + Y(v).toFixed(1) + '" r="2.4" fill="#fff" stroke="' + s.def.color + '" stroke-width="1.6"/>');
        });
      }
    });

    // 当前选中帧竖线；切帧时由 renderChartMarker() 只移动标记，不重画整张 SVG。
    if (active) {
      var ax = X(active.timestamp);
      parts.push('<line class="chart-active" x1="' + ax.toFixed(1) + '" y1="' + padT + '" x2="' + ax.toFixed(1) + '" y2="' + (padT + plotH) + '" stroke="#2563eb" stroke-dasharray="3 3" stroke-width="1.4"/>');
    }

    // 坐标轴
    parts.push('<line x1="' + padL + '" y1="' + (padT + plotH) + '" x2="' + (W - padR) + '" y2="' + (padT + plotH) + '" stroke="#cbd5e1" stroke-width="1"/>');

    // 透明命中区放在最上层：悬浮显示提示，点击直接跳到最近抽帧
    for (var i = 0; i < frames.length; i++) {
      var center = X(ts[i]);
      var left = i === 0 ? padL : (X(ts[i - 1]) + center) / 2;
      var right = i === frames.length - 1 ? padL + plotW : (center + X(ts[i + 1])) / 2;
      parts.push('<rect class="chart-hit' + (i === state.activeIndex ? ' is-active' : '') + '" data-chart-index="' + i +
        '" x="' + left.toFixed(1) + '" y="' + padT + '" width="' + Math.max(1, right - left).toFixed(1) +
        '" height="' + plotH + '" fill="transparent" pointer-events="all"></rect>');
    }
    parts.push('</svg>');

    els.chart.innerHTML = parts.join('');
    state.chart = {
      W: W,
      H: H,
      padT: padT,
      padL: padL,
      plotW: plotW,
      plotH: plotH,
      maxT: maxT,
      bandWidth: bandWidth,
      ts: ts
    };
  }

  /** 只更新折线图上「当前帧」的竖向高亮，切帧时调用，不重画整张图 */
  function renderChartMarker() {
    if (!state.chart || !state.result || !state.result.frames.length) return;
    var svg = els.chart.querySelector('svg');
    if (!svg) return;
    var band = svg.querySelector('.chart-active-band');
    var line = svg.querySelector('.chart-active');
    var f = state.result.frames[state.activeIndex];
    if (!f) return;
    var x = state.chart.maxT
      ? state.chart.padL + (f.timestamp / state.chart.maxT) * state.chart.plotW
      : state.chart.padL;
    if (band) band.setAttribute('x', (x - state.chart.bandWidth / 2).toFixed(1));
    if (line) {
      line.setAttribute('x1', x.toFixed(1));
      line.setAttribute('x2', x.toFixed(1));
    }
    var hits = svg.querySelectorAll('.chart-hit');
    for (var i = 0; i < hits.length; i++) {
      hits[i].classList.toggle('is-active', Number(hits[i].getAttribute('data-chart-index')) === state.activeIndex);
    }
  }

  function hideChartTooltip() {
    if (els.chartTooltip) els.chartTooltip.hidden = true;
  }

  function chartIndexFromEvent(e) {
    var node = e.target;
    while (node && node !== els.chart) {
      if (node.getAttribute && node.hasAttribute('data-chart-index')) {
        var direct = Number(node.getAttribute('data-chart-index'));
        if (!isNaN(direct)) return direct;
      }
      node = node.parentNode;
    }
    if (!state.chart || !state.chart.ts || !state.chart.ts.length) return null;
    var svg = els.chart.querySelector('svg');
    if (!svg) return null;
    var rect = svg.getBoundingClientRect();
    if (!rect.width) return null;
    var vx = (e.clientX - rect.left) / rect.width * state.chart.W;
    if (vx < state.chart.padL - 8 || vx > state.chart.padL + state.chart.plotW + 8) return null;
    var best = 0;
    var bestGap = Infinity;
    for (var i = 0; i < state.chart.ts.length; i++) {
      var px = state.chart.padL + (state.chart.ts[i] / state.chart.maxT) * state.chart.plotW;
      var gap = Math.abs(px - vx);
      if (gap < bestGap) { bestGap = gap; best = i; }
    }
    return best;
  }

  function showChartTooltip(index, e) {
    if (!state.result || !els.chartTooltip) return;
    var f = state.result.frames[index];
    if (!f) { hideChartTooltip(); return; }
    var visible = detectionsAtThreshold(f.detections);
    var counts = classCounts(visible);
    var rows = TC.list.map(function (def) {
      return '<span class="tip-row"><i style="background:' + def.color + '"></i>' +
        '<span>' + def.zh + '</span><b>' + (counts[def.id] || 0) + '</b></span>';
    }).join('');
    els.chartTooltip.innerHTML = '<strong>' + f.timeLabel + ' · 共 ' + visible.length + ' 个目标</strong>' + rows;
    els.chartTooltip.hidden = false;

    var box = els.chartTooltip.parentElement.getBoundingClientRect();
    var tipW = els.chartTooltip.offsetWidth;
    var tipH = els.chartTooltip.offsetHeight;
    var x = e.clientX - box.left + 12;
    var y = e.clientY - box.top - 12;
    x = Math.min(Math.max(8, x), Math.max(8, box.width - tipW - 8));
    y = Math.min(Math.max(8, y), Math.max(8, box.height - tipH - 8));
    els.chartTooltip.style.left = x + 'px';
    els.chartTooltip.style.top = y + 'px';
  }

  function onChartMove(e) {
    if (!state.chart) return;
    var index = chartIndexFromEvent(e);
    if (index === null) { hideChartTooltip(); return; }
    showChartTooltip(index, e);
  }

  function onChartClick(e) {
    var index = chartIndexFromEvent(e);
    if (index !== null && state.result) selectFrame(index);
  }

  function onChartKeydown(e) {
    if (!state.result || !state.result.frames.length) return;
    var next = null;
    if (e.key === 'ArrowLeft') next = state.activeIndex - 1;
    else if (e.key === 'ArrowRight') next = state.activeIndex + 1;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = state.result.frames.length - 1;
    if (next !== null) {
      e.preventDefault();
      selectFrame(Math.max(0, Math.min(next, state.result.frames.length - 1)));
    }
  }

  /* ============================ 统计面板 ============================ */
  function renderStats(items) {
    if (!window.AppUI) return;
    var total = 0;
    if (state.result && state.result.frames[state.activeIndex]) {
      total = state.result.frames[state.activeIndex].detections.length;
    }
    window.AppUI.renderStats(items, total, !!state.result);
  }

  /* ============================ 最近视频 ============================ */
  function loadHistory(showToast) {
    if (window.AppUI && window.AppUI.isMock()) {
      els.historyList.innerHTML = '<li class="empty">离线演示不读取视频记录</li>';
      syncResultActionButtons();
      return;
    }
    api.videoHistory(cfg.VIDEO_HISTORY_LIMIT).then(function (items) {
      renderHistory(items);
      if (showToast) {
        toast(items.length ? '已刷新最近视频记录' : '暂无视频检测记录', items.length ? 'ok' : 'warn');
      }
    }).catch(function () {
      els.historyList.innerHTML = '<li class="empty">视频记录加载失败：后端 /api/video/history 未就绪</li>';
      syncResultActionButtons();
      if (showToast) toast('视频记录加载失败，请确认后端已启动', 'error');
    });
  }

  function renderHistory(items) {
    if (!items.length) {
      els.historyList.innerHTML = '<li class="empty">暂无视频记录</li>';
      syncResultActionButtons();
      return;
    }
    els.historyList.innerHTML = items.map(function (it) {
      var thumb = it.cover
        ? '<img class="history__thumb" src="' + it.cover + '" alt="视频封面" loading="lazy" />'
        : '<span class="history__thumb"></span>';
      return '<li class="history__item" data-id="' + it.id + '">' +
        thumb +
        '<span class="history__meta">' +
        '<span class="history__title">视频 #' + it.id + (it.duration != null ? ' · ' + fmtTime(it.duration) : '') + '</span>' +
        '<span class="history__time">' + (it.createdAt || '时间未知') + '</span>' +
        '</span>' +
        '<span class="history__count">' + it.sampled + ' 帧</span>' +
        '<button class="history__delete" type="button" data-id="' + it.id + '" title="删除视频记录 #' + it.id +
        '" aria-label="删除视频记录 #' + it.id + '">×</button>' +
        '</li>';
    }).join('');

    Array.prototype.forEach.call(els.historyList.querySelectorAll('.history__thumb'), function (img) {
      if (img.tagName !== 'IMG') return;
      img.addEventListener('error', function () {
        img.classList.add('is-broken');
        img.removeAttribute('src');
        img.alt = '封面已失效';
      });
    });
    syncResultActionButtons();
  }

  function deleteHistoryItem(id) {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再删除历史', 'warn'); return; }
    if (!id) return;
    if (window.AppUI && window.AppUI.isMock()) {
      toast('离线演示不读取视频历史', 'warn');
      return;
    }
    if (!window.confirm('确定删除视频记录 #' + id + ' 吗？')) return;
    api.deleteVideo(id).then(function () {
      if (state.result && String(state.result.recordId) === String(id)) {
        state.result.recordId = null;
        renderSummary();
      }
      return loadHistory(false);
    }).then(function () {
      toast('已删除视频记录 #' + id, 'ok');
    }).catch(function (err) {
      toast((err && err.message) || '删除视频记录失败', 'error', 5200);
    });
  }

  function clearAllHistory() {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再清空历史', 'warn'); return; }
    if (window.AppUI && window.AppUI.isMock()) {
      toast('离线演示不读取视频历史', 'warn');
      return;
    }
    if (!window.confirm('确定清空全部视频检测历史吗？\n这会删除所有视频历史记录，但不会影响已导出的本地文件。')) return;
    els.btnClearHistory.disabled = true;
    var deleted = 0;

    function deleteBatch() {
      // 后端单页最多 100 条，循环取-删直到清空，确保不是只删了当前显示的前 5 条。
      return api.videoHistory(100).then(function (items) {
        if (!items.length) return null;
        return Promise.all(items.map(function (item) {
          return api.deleteVideo(item.id).then(function () {
            deleted += 1;
          }).catch(function (err) {
            if (err && err.status === 404) return; // 已被其他请求删掉，继续清剩余记录
            throw err;
          });
        })).then(deleteBatch);
      });
    }

    deleteBatch().then(function () {
      renderHistory([]);
      if (state.result && state.result.recordId != null) {
        state.result.recordId = null;
        renderSummary();
      }
      toast('已清空全部视频历史，共删除 ' + deleted + ' 条', 'ok');
    }).catch(function (err) {
      toast((err && err.message) || '清空视频历史失败，请稍后重试', 'error', 5600);
      loadHistory(false);
    }).finally(function () {
      syncResultActionButtons();
    });
  }

  function openRecord(id) {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再查看记录', 'warn'); return; }
    var seq = ++state.seq;
    setStatus('working', '正在载入视频记录 #' + id + '…');
    toast('正在载入视频记录 #' + id + '…', 'ok', 1600);
    api.videoRecord(id).then(function (result) {
      if (seq !== state.seq) return;
      state.result = result;
      state.file = null;
      if (state.objectUrl) { URL.revokeObjectURL(state.objectUrl); state.objectUrl = null; }
      els.result.hidden = false;
      els.dropZone.hidden = true;
      els.player.src = result.video.url;
      renderResult();
      updateResultStatus();
      toast('已载入视频记录 #' + id + '，共 ' + result.frames.length + ' 帧', 'ok');
    }).catch(function (err) {
      if (seq !== state.seq) return;
      setStatus('error', '视频历史记录载入失败');
      toast((err && err.message) || '视频记录载入失败', 'error', 5200);
    });
  }

  /* ============================ 导出 / 清空 ============================ */
  function csvCell(value) {
    var text = value == null ? '' : String(value);
    return '"' + text.replace(/"/g, '""') + '"';
  }

  function downloadText(filename, text, mime) {
    var blob = new Blob([text], { type: mime + ';charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function exportStamp() {
    var d = new Date();
    function p(n) { return (n < 10 ? '0' : '') + n; }
    return d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + '_' +
      p(d.getHours()) + p(d.getMinutes()) + p(d.getSeconds());
  }

  function exportData() {
    if (!state.result) { toast('请先检测一段视频', 'warn'); return; }
    var format = els.exportFormat.value || 'csv-detections';
    var threshold = currentThreshold();
    var stamp = exportStamp();
    var rootName = 'video_' + (state.result.recordId != null ? state.result.recordId : 'result') +
      '_threshold-' + threshold.toFixed(2) + '_' + stamp;

    if (format === 'csv-detections') {
      var lines = [[
        'frame_index', 'frame_number', 'time_sec', 'time_label',
        'class_id', 'class_name_zh', 'class_name_source', 'confidence',
        'bbox_x1', 'bbox_y1', 'bbox_x2', 'bbox_y2'
      ]];
      state.result.frames.forEach(function (frame) {
        detectionsAtThreshold(frame.detections, threshold).forEach(function (det) {
          var box = Array.isArray(det.bbox) ? det.bbox : [];
          var sourceName = det.raw && (det.raw.class_name || det.raw.label || det.raw.name);
          lines.push([
            frame.index,
            frame.frameIndex != null ? frame.frameIndex : '',
            frame.timestamp,
            frame.timeLabel,
            det.class_key != null ? det.class_key : (det.class_id != null ? det.class_id : ''),
            det.class_name || '',
            sourceName || det.class_name || '',
            Number(det.confidence || 0).toFixed(4),
            box[0] != null ? box[0] : '',
            box[1] != null ? box[1] : '',
            box[2] != null ? box[2] : '',
            box[3] != null ? box[3] : ''
          ].map(csvCell).join(','));
        });
      });
      downloadText(rootName + '_detections.csv', '\ufeff' + lines.join('\r\n'), 'text/csv');
      toast('已导出全部抽帧检测结果 CSV（当前阈值 ≥ ' + threshold.toFixed(2) + '）', 'ok', 4200);
      return;
    }

    if (format === 'csv-frame-stats') {
      var header = ['frame_index', 'frame_number', 'time_sec', 'time_label', 'total'].concat(
        TC.list.map(function (def) { return def.zh; })
      );
      var statLines = [header];
      state.result.frames.forEach(function (frame) {
        var counts = classCounts(frame.detections, threshold);
        var row = [
          frame.index,
          frame.frameIndex != null ? frame.frameIndex : '',
          frame.timestamp,
          frame.timeLabel,
          frameVisibleCount(frame, threshold)
        ].concat(TC.list.map(function (def) { return counts[def.id] || 0; }));
        statLines.push(row.map(csvCell).join(','));
      });
      downloadText(rootName + '_frame_stats.csv', '\ufeff' + statLines.join('\r\n'), 'text/csv');
      toast('已导出逐帧类别统计 CSV（当前阈值 ≥ ' + threshold.toFixed(2) + '）', 'ok', 4200);
      return;
    }

    var visible = visibleSummary();
    var visibleClassCounts = {};
    TC.list.forEach(function (def) { visibleClassCounts[def.zh] = 0; });
    state.result.frames.forEach(function (frame) {
      detectionsAtThreshold(frame.detections, threshold).forEach(function (det) {
        visibleClassCounts[det.class_name] = (visibleClassCounts[det.class_name] || 0) + 1;
      });
    });

    var report = {
      schema_version: '1.0',
      exported_at: new Date().toISOString(),
      threshold: threshold,
      model: state.result.model || '',
      record_id: state.result.recordId,
      video: state.result.video,
      summary_visible: {
        total_detections: visible.total,
        frames_with_targets: visible.framesWithTargets,
        frames_without_targets: visible.framesWithoutTargets,
        max_objects_per_frame: visible.maxObjects,
        avg_objects_per_frame: Number(visible.avgObjects.toFixed(2)),
        counts_by_class: visibleClassCounts
      },
      summary_backend: state.result.summary,
      frames: state.result.frames.map(function (frame) {
        var dets = detectionsAtThreshold(frame.detections, threshold).map(function (det) {
          return {
            class_id: det.class_key,
            class_name: det.class_name,
            source_class_name: det.raw && (det.raw.class_name || det.raw.label || det.raw.name) || det.class_name,
            confidence: Number(det.confidence || 0),
            bbox: det.bbox
          };
        });
        return {
          index: frame.index,
          frame_index: frame.frameIndex,
          timestamp: frame.timestamp,
          time_label: frame.timeLabel,
          image_url: frame.imageUrl,
          inference_ms: frame.inferenceMs,
          total: dets.length,
          detections: dets
        };
      })
    };
    downloadText(rootName + '_report.json', JSON.stringify(report, null, 2), 'application/json');
    toast('已导出 JSON 分析报告（当前阈值 ≥ ' + threshold.toFixed(2) + '）', 'ok', 4200);
  }

  function exportFrame() {
    if (!state.result) { toast('请先检测一段视频', 'warn'); return; }
    var off = renderer.exportCanvas();
    if (!off) { toast('导出失败：当前帧尚未加载完成', 'error'); return; }
    try {
      var f = state.result.frames[state.activeIndex];
      var a = document.createElement('a');
      a.download = 'video_frame_' + (f.timeLabel.replace(/:/g, '-')) + '.png';
      a.href = off.toDataURL('image/png');
      a.click();
      toast('已导出当前帧（原分辨率）', 'ok');
    } catch (e) {
      toast('导出失败：画布被跨域图片污染，请让后端 /uploads 返回 CORS 头', 'error', 6000);
    }
  }

  /**
   * 只清结果区（抽帧图、时间轴、图表、概览、统计），不动播放器和文件。
   * 换新视频时先清它，旧结果就不会和新视频混在一起。
   */
  function clearResultArea(hint) {
    state.result = null;
    state.activeIndex = 0;
    state.chart = null;
    hideChartTooltip();

    els.frame.removeAttribute('src');
    renderer.clear();
    els.frameMeta.textContent = '';
    els.strip.innerHTML = '';
    els.chart.innerHTML = '';
    els.chartLegend.innerHTML = '';
    if (els.chartPeak) els.chartPeak.textContent = '';
    if (els.metrics) {
      els.metrics.innerHTML = '';
      els.metrics.hidden = true;
    }
    els.badge.textContent = '—';
    els.frameCount.textContent = '0 / 0 帧';
    els.summary.innerHTML = '<p class="empty">' + (hint || '上传视频后显示时长、抽帧数与目标总量') + '</p>';
    syncResultActionButtons();
    if (window.AppUI) window.AppUI.renderStats([], 0, false);
  }

  /** 新视频检测失败：播放器和结果区一起退回「未检测」，让用户直接重选一个 */
  function failToIdle(msg, kind, statusKind, statusText) {
    clearResultArea(msg);
    if (state.objectUrl) { URL.revokeObjectURL(state.objectUrl); state.objectUrl = null; }
    state.file = null;

    els.player.pause();
    els.player.removeAttribute('src');
    els.player.load();
    els.result.hidden = true;
    els.dropZone.hidden = false;
    els.btnReset.disabled = true;
    syncResultActionButtons();
    setStatus(statusKind || (kind === 'warn' ? 'warn' : 'error'), statusText || msg);
    toast(msg, kind || 'error', 7000);
  }

  function reset() {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再清空', 'warn'); return; }
    cancelPending();
    if (state.objectUrl) { URL.revokeObjectURL(state.objectUrl); state.objectUrl = null; }
    state.file = null;
    state.result = null;
    state.activeIndex = 0;
    state.chart = null;
    clearTimeout(state.stageTimer);
    state.stageTimer = null;

    els.player.pause();
    els.player.removeAttribute('src');
    els.player.load();
    els.frame.removeAttribute('src');
    renderer.clear();
    els.result.hidden = true;
    els.dropZone.hidden = false;
    hideChartTooltip();
    if (els.chartPeak) els.chartPeak.textContent = '';
    if (els.metrics) {
      els.metrics.innerHTML = '';
      els.metrics.hidden = true;
    }
    els.btnReset.disabled = true;
    els.frameMeta.textContent = '';
    els.summary.innerHTML = '<p class="empty">上传视频后显示时长、抽帧数与目标总量</p>';
    els.badge.textContent = '—';
    els.frameCount.textContent = '0 / 0 帧';
    els.strip.innerHTML = '';
    els.chart.innerHTML = '';
    els.chartLegend.innerHTML = '';
    syncResultActionButtons();
    setStatus(state.capability.supported ? 'idle' : 'warn', state.capability.supported ? '未上传视频' : state.capability.reason);
    if (window.AppUI) window.AppUI.renderStats([], 0);
  }

  function cancelPending() {
    state.seq += 1;
    if (state.controller) {
      try { state.controller.abort(); } catch (e) { /* 忽略 */ }
      state.controller = null;
    }
    if (state.busy) setBusy(false);
  }

  function cancelDetection() {
    if (!state.busy) return;
    state.seq += 1;
    if (state.controller) {
      try { state.controller.abort(); } catch (e) { /* 忽略 */ }
      state.controller = null;
    }
    clearTimeout(state.stageTimer);
    state.stageTimer = null;
    setBusy(false);
    failToIdle('已取消视频检测，可调整参数后重新选择视频', 'warn', 'warn', '已取消检测');
  }

  /* ============================ 工具 ============================ */
  function fmtTime(sec) {
    var s = Math.max(0, Math.round(Number(sec) || 0));
    var m = Math.floor(s / 60);
    var r = s % 60;
    return (m < 10 ? '0' : '') + m + ':' + (r < 10 ? '0' : '') + r;
  }

  function fmtFps(v) {
    var n = Number(v) || 0;
    if (!n) return '—';
    return n >= 1 ? (n % 1 === 0 ? n + ' 帧/秒' : n.toFixed(1) + ' 帧/秒') : '每 ' + Math.round(1 / n) + ' 秒 1 帧';
  }

  function toast(msg, kind, ms) {
    if (window.AppUI && window.AppUI.toast) window.AppUI.toast(msg, kind, ms);
  }

  /* ============================ 对外接口 ============================ */
  window.VideoMode = {
    init: init,
    activate: function () {
      init();
      state.active = true;
      els.summaryPanel.hidden = false;
      if (state.result) {
        // 回到视频模式时把统计面板刷回「当前这一帧」，否则会停留在图片模式清空后的 0
        if (els.frame.complete && els.frame.naturalWidth) renderer.render();
        else renderStats([]);
      } else if (window.AppUI) {
        window.AppUI.renderStats([], 0, false);
        if (state.capability.supported) setStatus('idle', '未上传视频');
      }
      loadHistory(false);
    },
    deactivate: function () {
      state.active = false;
      if (els.player) els.player.pause();
      if (els.summaryPanel) els.summaryPanel.hidden = true;
    },
    handleFiles: handleFiles,
    setCapability: setCapability,
    setThreshold: function (v) {
      if (renderer) renderer.setThreshold(v);
      if (state.result) {
        hideChartTooltip();
        renderSummary();
        renderStrip();
        updateFrameMeta(state.result.frames[state.activeIndex]);
        renderChart();
        updateResultStatus();
      }
    },
    toggleClass: function (key) { if (renderer) renderer.toggleClass(key); },
    // 统计面板要按「当前模式的渲染器」判断哪类被隐藏，app.js 的 renderStats 通过这个函数来问
    isHidden: function (key) { return !!(renderer && renderer.isHidden(key)); },
    isBusy: function () { return state.busy; },
    reset: reset
  };
})();
