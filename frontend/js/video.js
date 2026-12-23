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
    seq: 0,
    controller: null,
    timer: null,
    timerStart: 0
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
      frameMeta: $('videoFrameMeta'),
      player: $('videoPlayer'),
      strip: $('frameStrip'),
      frameCount: $('frameCount'),
      onlyTargets: $('onlyTargets'),
      chart: $('chart'),
      chartLegend: $('chartLegend'),
      summary: $('videoSummary'),
      badge: $('videoBadge'),
      summaryPanel: $('videoSummaryPanel'),
      historyList: $('videoHistoryList'),
      sampleFps: $('sampleFps'),
      maxFrames: $('maxFrames'),
      btnChoose: $('btnVideoChoose'),
      btnUpload: $('btnVideoUpload'),
      btnExport: $('btnVideoExport'),
      btnReset: $('btnVideoReset'),
      btnHistory: $('btnVideoHistory')
    };

    renderer = new DetectionRenderer(els.frame, els.overlay);
    renderer.onRendered = function (items) { renderStats(items); };
    renderer.setThreshold(cfg.DEFAULT_THRESHOLD);

    bind();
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
    els.btnExport.addEventListener('click', exportFrame);
    els.btnHistory.addEventListener('click', function () { loadHistory(true); });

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
      var li = e.target.closest('.history__item');
      if (!li) return;
      var id = li.getAttribute('data-id');
      if (id) openRecord(id);
    });
  }

  function pick() {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再换视频', 'warn'); return; }
    els.input.click();
  }

  /* ============================ 上传与检测 ============================ */
  function handleFiles(files) {
    if (!files || !files.length) return;
    if (state.busy) { toast('正在检测中，请等本次结果返回后再换视频', 'warn'); return; }
    var file = files[0];

    var okType = cfg.VIDEO_ACCEPT_MIME.indexOf(file.type) !== -1;
    if (!okType) {
      var ext = (file.name || '').toLowerCase().match(/\.[^.]+$/);
      okType = !!(ext && cfg.VIDEO_ACCEPT_EXT.indexOf(ext[0]) !== -1);
    }
    if (!okType) {
      toast('文件格式不支持：请上传 MP4 / AVI / MOV / MKV / WebM 视频', 'error');
      return;
    }
    if (file.size > cfg.MAX_VIDEO_MB * 1024 * 1024) {
      toast('视频过大（' + (file.size / 1048576).toFixed(1) + ' MB），请压缩或截取到 ' + cfg.MAX_VIDEO_MB + ' MB 以内', 'error', 5200);
      return;
    }

    state.file = file;
    if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
    state.objectUrl = URL.createObjectURL(file);

    els.dropZone.hidden = true;
    els.result.hidden = false;
    els.btnReset.disabled = false;
    els.btnExport.disabled = true;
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
      setBusy(false);
      failToIdle('离线演示只覆盖图片模式；看视频抽帧请先切回真实接口', 'warn');
      return;
    }

    setBusy(true);

    var opts = {
      sampleFps: Number(els.sampleFps.value) || cfg.VIDEO_SAMPLE_FPS,
      maxFrames: Number(els.maxFrames.value) || cfg.VIDEO_MAX_FRAMES
    };

    var promise = api.detectVideo(file, opts, controller ? controller.signal : null);

    promise.then(function (result) {
      if (seq !== state.seq) return;
      state.result = result;
      renderResult();
      // 新记录已经进库，顺手刷一下「最近视频检测」，否则要手动点刷新才看得到
      loadHistory(false);
      var s = result.summary;
      toast(
        '视频检测完成：抽帧 ' + result.frames.length + ' 张，' + s.framesWithTargets +
        ' 帧有目标，共 ' + s.totalDetections + ' 个目标',
        'ok', 4200
      );
      if (s.truncated) {
        toast('已达到最多帧数上限，只覆盖到 ' + fmtTime(s.coveredUntil) + '；想看完整视频请调大「最多帧数」', 'warn', 6000);
      }
    }).catch(function (err) {
      if (seq !== state.seq) return;
      if (err && err.name === 'AbortError') return;
      failToIdle((err && err.message) || '视频检测失败，请检查后端服务是否启动');
    }).then(function () {
      if (seq !== state.seq) return;
      state.controller = null;
      setBusy(false);
    });
  }

  function setBusy(busy) {
    state.busy = busy;
    els.loading.hidden = !busy;
    els.btnChoose.disabled = busy;
    els.btnUpload.disabled = busy;
    els.btnReset.disabled = busy || els.result.hidden;
    els.btnExport.disabled = busy || !state.result;
    els.sampleFps.disabled = busy;
    els.maxFrames.disabled = busy;
    els.dropZone.classList.toggle('is-busy', busy);

    if (busy) {
      state.timerStart = Date.now();
      els.loadingText.textContent = '正在抽帧检测…';
      clearInterval(state.timer);
      state.timer = setInterval(function () {
        var s = ((Date.now() - state.timerStart) / 1000).toFixed(1);
        els.loadingText.textContent = '正在抽帧检测… ' + s + 's';
      }, 100);
    } else if (state.timer) {
      clearInterval(state.timer);
      state.timer = null;
    }
  }

  /* ============================ 结果渲染 ============================ */
  function renderResult() {
    els.result.hidden = false;
    els.dropZone.hidden = true;
    els.btnReset.disabled = false;
    els.btnExport.disabled = false;

    if (!els.player.getAttribute('src') && state.result.video.url) {
      els.player.src = state.result.video.url;
    }

    renderSummary();
    renderStrip();
    renderChart();

    // 默认选中第一张有目标的帧，没有就选第一帧
    var first = 0;
    for (var i = 0; i < state.result.frames.length; i++) {
      if (state.result.frames[i].total > 0) { first = i; break; }
    }
    selectFrame(first, { seek: true });
  }

  function renderSummary() {
    var r = state.result;
    var v = r.video;
    var s = r.summary;

    els.badge.textContent = r.frames.length + ' 帧';

    var rows = [
      ['视频时长', v.duration != null ? fmtTime(v.duration) : '未知'],
      ['抽帧帧数', r.frames.length + ' 张'],
      ['抽帧间隔', v.sampleFps ? fmtFps(v.sampleFps) + (v.frameStep ? '（每 ' + v.frameStep + ' 帧取 1 张）' : '') : '—'],
      ['覆盖到', fmtTime(s.coveredUntil)],
      ['有目标帧', s.framesWithTargets + ' / ' + r.frames.length],
      ['目标总数', s.totalDetections + ' 个'],
      ['单帧最多', s.maxObjects + ' 个'],
      ['平均每帧', s.avgObjects.toFixed(1) + ' 个'],
      ['检测耗时', r.elapsedMs != null ? (r.elapsedMs / 1000).toFixed(1) + ' s' : '—'],
      ['记录编号', r.recordId != null ? '#' + r.recordId : '—']
    ];

    els.summary.innerHTML = rows.map(function (kv) {
      return '<div class="summary-item">' +
        '<span class="summary-item__k">' + kv[0] + '</span>' +
        '<span class="summary-item__v">' + kv[1] + '</span>' +
        '</div>';
    }).join('') + (s.truncated
      ? '<p class="video-opts__hint" style="grid-column:1/-1">已达到最多帧数上限，结果只覆盖到 ' + fmtTime(s.coveredUntil) + '</p>'
      : '');
  }

  function renderStrip() {
    var frames = state.result ? state.result.frames : [];
    var shown = frames.filter(function (f) { return !state.onlyTargets || f.total > 0; });

    els.frameCount.textContent = shown.length + ' / ' + frames.length + ' 帧';

    if (!shown.length) {
      els.strip.innerHTML = '<p class="empty">当前筛选条件下没有可显示的帧</p>';
      return;
    }

    els.strip.innerHTML = shown.map(function (f) {
      var cls = 'frame-thumb' + (f.total ? '' : ' is-empty') +
        (f.index === state.activeIndex ? ' is-active' : '');
      return '<button class="' + cls + '" type="button" data-idx="' + f.index + '" title="' +
        f.timeLabel + ' · ' + f.total + ' 个目标">' +
        '<img src="' + f.imageUrl + '" alt="' + f.timeLabel + ' 抽帧" loading="lazy" />' +
        '<span class="frame-thumb__time">' + f.timeLabel + '</span>' +
        '<span class="frame-thumb__count">' + f.total + '</span>' +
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
    var parts = [
      '第 ' + (f.index + 1) + ' / ' + state.result.frames.length + ' 帧',
      '时间 ' + f.timeLabel,
      '原图 ' + (f.width || '?') + ' × ' + (f.height || '?')
    ];
    if (f.inferenceMs != null) parts.push('推理 ' + Number(f.inferenceMs).toFixed(0) + ' ms');
    parts.push('目标 ' + f.total + ' 个');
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
  function classCounts(dets) {
    var counts = {};
    dets.forEach(function (d) { counts[d.class_key] = (counts[d.class_key] || 0) + 1; });
    return counts;
  }

  function renderChart() {
    var frames = state.result ? state.result.frames : [];
    if (!frames.length) { els.chart.innerHTML = ''; els.chartLegend.innerHTML = ''; state.chart = null; return; }

    var stats = frames.map(function (f) { return classCounts(f.detections); });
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

    if (!series.length) {
      els.chart.innerHTML = '<p class="empty">这段视频的抽帧里没有检出任何目标</p>';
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

    // 当前选中帧的竖线，和上面的画面联动。
    // 几何信息存到 state.chart，切帧时由 renderChartMarker() 只挪这根线，不重画整张 SVG。
    state.chart = { padT: padT, padL: padL, plotW: plotW, plotH: plotH, maxT: maxT };
    var active = state.result.frames[state.activeIndex];
    if (active) {
      var ax = X(active.timestamp);
      parts.push('<line class="chart-active" x1="' + ax.toFixed(1) + '" y1="' + padT + '" x2="' + ax.toFixed(1) + '" y2="' + (padT + plotH) + '" stroke="#2563eb" stroke-dasharray="3 3" stroke-width="1.2"/>');
    }

    // 坐标轴
    parts.push('<line x1="' + padL + '" y1="' + (padT + plotH) + '" x2="' + (W - padR) + '" y2="' + (padT + plotH) + '" stroke="#cbd5e1" stroke-width="1"/>');
    parts.push('</svg>');

    els.chart.innerHTML = parts.join('');
  }

  /** 只更新折线图上「当前帧」那根虚线，切帧时调用，不重画整张图 */
  function renderChartMarker() {
    if (!state.chart || !state.result || !state.result.frames.length) return;
    var svg = els.chart.querySelector('svg');
    if (!svg) return;
    var line = svg.querySelector('.chart-active');
    var f = state.result.frames[state.activeIndex];
    if (!line || !f) return;
    var x = state.chart.maxT
      ? state.chart.padL + (f.timestamp / state.chart.maxT) * state.chart.plotW
      : state.chart.padL;
    line.setAttribute('x1', x.toFixed(1));
    line.setAttribute('x2', x.toFixed(1));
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
      return;
    }
    api.videoHistory(cfg.VIDEO_HISTORY_LIMIT).then(function (items) {
      renderHistory(items);
      if (showToast) {
        toast(items.length ? '已刷新最近视频记录' : '暂无视频检测记录', items.length ? 'ok' : 'warn');
      }
    }).catch(function () {
      els.historyList.innerHTML = '<li class="empty">视频记录加载失败：后端 /api/video/history 未就绪</li>';
      if (showToast) toast('视频记录加载失败，请确认后端已启动', 'error');
    });
  }

  function renderHistory(items) {
    if (!items.length) {
      els.historyList.innerHTML = '<li class="empty">暂无视频记录</li>';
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
  }

  function openRecord(id) {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再查看记录', 'warn'); return; }
    var seq = ++state.seq;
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
      toast('已载入视频记录 #' + id + '，共 ' + result.frames.length + ' 帧', 'ok');
    }).catch(function (err) {
      if (seq !== state.seq) return;
      toast((err && err.message) || '视频记录载入失败', 'error', 5200);
    });
  }

  /* ============================ 导出 / 清空 ============================ */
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

    els.frame.removeAttribute('src');
    renderer.clear();
    els.frameMeta.textContent = '';
    els.strip.innerHTML = '';
    els.chart.innerHTML = '';
    els.chartLegend.innerHTML = '';
    els.badge.textContent = '—';
    els.frameCount.textContent = '0 / 0 帧';
    els.summary.innerHTML = '<p class="empty">' + (hint || '上传视频后显示时长、抽帧数与目标总量') + '</p>';
    els.btnExport.disabled = true;
    if (window.AppUI) window.AppUI.renderStats([], 0, false);
  }

  /** 新视频检测失败：播放器和结果区一起退回「未检测」，让用户直接重选一个 */
  function failToIdle(msg, kind) {
    clearResultArea(msg);
    if (state.objectUrl) { URL.revokeObjectURL(state.objectUrl); state.objectUrl = null; }
    state.file = null;

    els.player.pause();
    els.player.removeAttribute('src');
    els.player.load();
    els.result.hidden = true;
    els.dropZone.hidden = false;
    els.btnReset.disabled = true;
    els.btnExport.disabled = true;
    toast(msg, kind || 'error', 7000);
  }

  function reset() {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再清空', 'warn'); return; }
    cancelPending();
    if (state.objectUrl) { URL.revokeObjectURL(state.objectUrl); state.objectUrl = null; }
    state.file = null;
    state.result = null;
    state.activeIndex = 0;

    els.player.pause();
    els.player.removeAttribute('src');
    els.player.load();
    els.frame.removeAttribute('src');
    renderer.clear();
    els.result.hidden = true;
    els.dropZone.hidden = false;
    els.btnExport.disabled = true;
    els.btnReset.disabled = true;
    els.frameMeta.textContent = '';
    els.summary.innerHTML = '<p class="empty">上传视频后显示时长、抽帧数与目标总量</p>';
    els.badge.textContent = '—';
    els.strip.innerHTML = '';
    els.chart.innerHTML = '';
    els.chartLegend.innerHTML = '';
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
      }
      loadHistory(false);
    },
    deactivate: function () {
      state.active = false;
      if (els.player) els.player.pause();
      if (els.summaryPanel) els.summaryPanel.hidden = true;
    },
    handleFiles: handleFiles,
    setThreshold: function (v) { if (renderer) renderer.setThreshold(v); },
    toggleClass: function (key) { if (renderer) renderer.toggleClass(key); },
    // 统计面板要按「当前模式的渲染器」判断哪类被隐藏，app.js 的 renderStats 通过这个函数来问
    isHidden: function (key) { return !!(renderer && renderer.isHidden(key)); },
    isBusy: function () { return state.busy; },
    reset: reset
  };
})();
