/**
 * 页面主逻辑：上传 → 预览 → 推理 → 画框 → 统计 → 历史
 * ===========================================================
 * 状态管理保持最简（一个 state 对象 + 几个渲染函数），
 * 没有框架依赖，双击 index.html 或用 python 起个静态服务器即可运行。
 */
(function () {
  'use strict';

  var cfg = window.APP_CONFIG;
  var TC = window.TrafficClasses;

  function $(id) { return document.getElementById(id); }

  var api = new ApiClient();
  var renderer = null;

  // 'image' 单图检测 | 'video' 视频抽帧检测
  var mode = 'image';
  var videoCapability = {
    supported: false,
    known: false,
    reason: '正在检查后端视频能力…'
  };

  var state = {
    mode: 'api',              // 'api' | 'mock'
    file: null,
    objectUrl: null,          // 本地预览用的 blob URL，换图时要 revoke 掉
    result: null,             // 归一化后的推理结果
    history: [],
    activeHistoryId: null,
    busy: false,
    timer: null,
    timerStart: 0,
    seq: 0,                   // 请求序号：只有"最新一次"请求的结果才允许落到界面
    controller: null,         // 当前请求的 AbortController，换图/清空时中断
    tainted: false            // 图片跨域且未开 CORS：能看但导出会被浏览器拦
  };

  document.addEventListener('DOMContentLoaded', init);

  function init() {
    renderer = new DetectionRenderer($('preview'), $('overlay'));
    renderer.onRendered = function (items) {
      if (mode === 'image') renderStats(items);
    };
    renderer.setThreshold(cfg.DEFAULT_THRESHOLD);
    $('thVal').textContent = cfg.DEFAULT_THRESHOLD.toFixed(2);
    $('threshold').value = cfg.DEFAULT_THRESHOLD;
    $('apiInfo').textContent = cfg.API_BASE
      ? cfg.API_BASE
      : (location.protocol === 'file:' ? 'file:// 打开（无法调接口）' : location.origin);

    // 视频模式自己管状态，这里只把元素初始化好，真正创建时机在切到视频时
    if (window.VideoMode) window.VideoMode.init();
    setVideoCapability(false, '正在检查后端视频能力…');

    bindEvents();
    applyModeUI();

    // 演示直达：index.html?demo=1（可选 &mock=1 强制离线演示）
    // 用途：答辩时一个链接直接出结果；做报告截图时也不用每次手动点。
    // 注意：这段必须在 loadHistory 之前，否则 mock 模式下会被接口返回的历史覆盖（竞态）。
    var params = new URLSearchParams(location.search);
    if (params.get('mock') === '1') {
      $('mockToggle').checked = true;
      state.mode = 'mock';
      setApiState('mock');
      setVideoCapability(false, '离线演示仅支持图片模式');
    }

    checkHealth();
    loadHistory();

    if (params.get('demo') === '1') {
      setTimeout(loadDemo, 150);
    }

    // 页面通过 file:// 直接打开时给出明确提示（Canvas 可用，但接口请求会被浏览器拦住）
    if (location.protocol === 'file:') {
      toast('当前是 file:// 方式打开，接口无法请求。想看完整流程请开启「离线演示」，或用 python 启动本地服务', 'warn', 6000);
    }
  }

  /* ============================ 事件绑定 ============================ */
  function bindEvents() {
    $('modeImage').addEventListener('click', function () { setMode('image'); });
    $('modeVideo').addEventListener('click', function () { setMode('video'); });

    $('btnChoose').addEventListener('click', function (e) {
      e.stopPropagation();
      $('fileInput').click();
    });
    $('dropZone').addEventListener('click', function () { $('fileInput').click(); });
    $('dropZone').addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('fileInput').click(); }
    });
    $('fileInput').addEventListener('change', function (e) {
      handleFiles(e.target.files);
      e.target.value = '';   // 允许连续选择同一张图
    });

    // 图片加载完成后补一次尺寸信息（原图/显示尺寸只有 load 后才知道）
    $('preview').addEventListener('load', function () { updateMeta(state.result); });

    $('btnUpload').addEventListener('click', function () { $('fileInput').click(); });
    $('btnDemo').addEventListener('click', function (e) { e.stopPropagation(); loadDemo(); });
    $('btnReset').addEventListener('click', resetView);
    $('btnDownload').addEventListener('click', downloadResult);
    $('btnRefresh').addEventListener('click', function () { loadHistory(true); });
    $('btnClearImageHistory').addEventListener('click', clearAllImageHistory);

    $('threshold').addEventListener('input', function (e) {
      var v = parseFloat(e.target.value) || 0;
      $('thVal').textContent = v.toFixed(2);
      renderer.setThreshold(v);
      if (window.VideoMode) window.VideoMode.setThreshold(v);
    });

    $('mockToggle').addEventListener('change', function (e) {
      // 检测进行中不允许切模式：切了之后在途响应会落到错误的模式下
      if (state.busy || (window.VideoMode && window.VideoMode.isBusy())) {
        e.target.checked = state.mode === 'mock';
        toast('正在检测中，请等本次结果返回后再切换模式', 'warn');
        return;
      }
      // 离线演示只有图片的假数据，开之前先回到图片模式
      if (e.target.checked && mode === 'video') setMode('image');
      cancelPending();
      state.mode = e.target.checked ? 'mock' : 'api';
      if (state.mode === 'mock') {
        setApiState('mock');
        setVideoCapability(false, '离线演示仅支持图片模式');
        toast('已切换为离线演示：使用手写假 JSON，不依赖后端', 'ok');
        if (!state.result) loadDemo();
        else loadHistory();
      } else {
        setApiState('idle');
        setVideoCapability(false, '正在检查后端视频能力…');
        toast('已切回真实接口模式', 'ok');
        checkHealth();
        loadHistory();
      }
    });

    // 统计面板：点击类别行隐藏/恢复该类（视频模式下作用在当前帧的图层）
    $('statsList').addEventListener('click', function (e) {
      var row = e.target.closest('.stat');
      if (!row) return;
      var key = row.getAttribute('data-key');
      if (key === null) return;
      if (mode === 'video' && window.VideoMode) window.VideoMode.toggleClass(Number(key));
      else renderer.toggleClass(Number(key));
    });

    // 历史记录点击回看
    $('historyList').addEventListener('click', function (e) {
      var del = e.target.closest('.history__delete');
      if (del) {
        e.preventDefault();
        e.stopPropagation();
        deleteImageHistory(del.getAttribute('data-id'));
        return;
      }
      var li = e.target.closest('.history__item');
      if (!li) return;
      var id = li.getAttribute('data-id');
      var item = state.history.filter(function (h) { return String(h.id) === String(id); })[0];
      if (item) loadRecord(item);
    });

    // 整页拖拽上传（视频模式下转交给 VideoMode）
    var dragDepth = 0;
    window.addEventListener('dragenter', function (e) {
      if (!hasFile(e) || state.busy) return;
      e.preventDefault();
      dragDepth++;
      if (mode === 'image') $('dropZone').classList.add('is-dragover');
    });
    window.addEventListener('dragover', function (e) {
      if (!hasFile(e)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
    });
    window.addEventListener('dragleave', function (e) {
      if (!hasFile(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) $('dropZone').classList.remove('is-dragover');
    });
    window.addEventListener('drop', function (e) {
      if (!hasFile(e)) return;
      e.preventDefault();
      dragDepth = 0;
      $('dropZone').classList.remove('is-dragover');
      if (mode === 'video') {
        if (window.VideoMode) window.VideoMode.handleFiles(e.dataTransfer.files);
        return;
      }
      // 检测进行中禁止换图：否则旧响应回来会盖到新图上
      if (state.busy) { toast('正在检测中，请等本次结果返回后再换图', 'warn'); return; }
      handleFiles(e.dataTransfer.files);
    });

    // Ctrl+V 粘贴截图/图片（视频不支持粘贴，避免把图片塞进视频流程）
    window.addEventListener('paste', function (e) {
      if (!e.clipboardData) return;
      if (mode === 'video') { toast('视频请点「选择视频」上传，粘贴只支持图片', 'warn'); return; }
      if (state.busy) { toast('正在检测中，请等本次结果返回后再换图', 'warn'); return; }
      var files = e.clipboardData.files;
      if (files && files.length) {
        handleFiles(files);
      } else if (e.clipboardData.items) {
        for (var i = 0; i < e.clipboardData.items.length; i++) {
          var it = e.clipboardData.items[i];
          if (it.kind === 'file' && it.type.indexOf('image/') === 0) {
            handleFiles([it.getAsFile()]);
            break;
          }
        }
      }
    });
  }

  function hasFile(e) {
    var dt = e.dataTransfer;
    return !!(dt && dt.types && Array.prototype.indexOf.call(dt.types, 'Files') !== -1);
  }

  /* ============================ 模式切换 ============================ */
  function setMode(next) {
    if (next === mode) return;

    if (next === 'video') {
      if (!videoCapability.supported) {
        toast(videoCapability.reason || '当前后端版本不支持视频检测，请更新并重启后端', 'warn', 6000);
        return;
      }
      if (state.busy) { toast('图片正在检测中，请等本次结果返回后再切换', 'warn'); return; }
      cancelPending();               // 图片模式在途请求作废，避免晚到的响应写回界面
      mode = 'video';
      applyModeUI();
      if (window.VideoMode) window.VideoMode.activate();
      return;
    }

    if (window.VideoMode && window.VideoMode.isBusy()) {
      toast('视频正在抽帧检测中，请等结果返回后再切换', 'warn');
      return;
    }
    mode = 'image';
    applyModeUI();
    if (window.VideoMode) window.VideoMode.deactivate();
    // 回到图片模式：把统计面板换回当前图片的数据
    if (state.result && $('preview').getAttribute('src')) renderer.render();
    else renderStats([]);
  }

  /** 只切显示，不动数据：图片结果和视频结果各自保留，来回切不丢 */
  function applyModeUI() {
    var isVideo = mode === 'video';
    $('modeImage').classList.toggle('is-active', !isVideo);
    $('modeVideo').classList.toggle('is-active', isVideo);
    $('modeImage').setAttribute('aria-selected', String(!isVideo));
    $('modeVideo').setAttribute('aria-selected', String(isVideo));
    $('imagePane').hidden = isVideo;
    $('videoPane').hidden = !isVideo;
    $('imageToolbar').hidden = isVideo;
    $('videoToolbar').hidden = !isVideo;
    $('imageHistoryPanel').hidden = isVideo;
    refreshModeHint();
  }

  function refreshModeHint() {
    var hint = $('modeHint');
    if (!hint) return;
    if (!videoCapability.supported) {
      hint.textContent = videoCapability.reason || '当前后端版本不支持视频检测，请更新并重启后端';
      hint.classList.add('is-warn');
      return;
    }
    hint.classList.remove('is-warn');
    hint.textContent = mode === 'video'
      ? '按固定间隔抽帧，逐帧检测后沿时间轴回看'
      : '单张图片：上传即出结果，按类别统计';
  }

  /* ============================ 上传与校验 ============================ */
  function handleFiles(files) {
    if (!files || !files.length) return;
    // 双保险：拖拽/粘贴入口已拦，这里再拦一次，防止别处误调
    if (state.busy) {
      toast('正在检测中，请等本次结果返回后再换图', 'warn');
      return;
    }
    var file = files[0];

    var okType = cfg.ACCEPT_MIME.indexOf(file.type) !== -1;
    if (!okType) {
      var ext = (file.name || '').toLowerCase().match(/\.[^.]+$/);
      okType = !!(ext && cfg.ACCEPT_EXT.indexOf(ext[0]) !== -1);
    }
    if (!okType) {
      toast('文件格式不支持：请上传 JPG / PNG / WEBP / BMP 图片', 'error');
      return;
    }
    if (file.size > cfg.MAX_SIZE_MB * 1024 * 1024) {
      toast('图片过大（' + (file.size / 1048576).toFixed(1) + ' MB），请压缩到 ' + cfg.MAX_SIZE_MB + ' MB 以内', 'error');
      return;
    }

    state.file = file;
    showImage(URL.createObjectURL(file), true);
    detect(file);
  }

  function showImage(src, isBlob) {
    var img = $('preview');
    if (isBlob) {
      if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
      state.objectUrl = src;
    } else {
      if (state.objectUrl) {
        URL.revokeObjectURL(state.objectUrl);
        state.objectUrl = null;
      }
    }
    setImageSrc(src);

    $('dropZone').hidden = true;
    $('stageWrap').hidden = false;
    $('btnDownload').disabled = false;
    $('btnReset').disabled = false;

    // 换图先清空旧框，避免旧结果叠在新图上（视觉 bug，答辩时很扎眼）
    renderer.clear();
    state.result = null;
    updateMeta();
  }

  /**
   * 设置图片地址，并处理跨域：
   * 前后端分端口部署时图片来自另一个源，浏览器会把 canvas 标成"被污染"，
   * toDataURL() 直接抛 SecurityError。给 <img> 加 crossorigin=anonymous 后，
   * 只要服务端返回了 CORS 头，画布就能正常导出像素。
   * 如果服务端没配 CORS，带 crossorigin 的图片会直接加载失败——此时降级为
   * 普通加载（图能看、框能画，只是导出受限），并提示原因。
   */
  function setImageSrc(src) {
    var img = $('preview');
    var needCors = /^https?:/i.test(src) && isCrossOrigin(src);
    state.tainted = false;

    img.onerror = function () {
      if (img.hasAttribute('crossorigin')) {
        state.tainted = true;
        img.removeAttribute('crossorigin');
        img.src = src;
        toast('图片跨域且服务端未返回 CORS 头：可以正常查看检测结果，但导出结果图会被浏览器限制', 'warn', 5600);
      } else if (src) {
        toast('图片加载失败：地址可能已失效（历史记录建议由后端返回持久化 image_url）', 'error', 5200);
      }
    };

    if (needCors) {
      img.setAttribute('crossorigin', 'anonymous');
    } else {
      img.removeAttribute('crossorigin');
    }
    img.src = src;
  }

  function isCrossOrigin(src) {
    try {
      return new URL(src, location.href).origin !== location.origin;
    } catch (e) {
      return true;
    }
  }

  function resetView() {
    if (state.busy) {
      toast('正在检测中，请等本次结果返回后再清空', 'warn');
      return;
    }
    cancelPending();
    if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
    state.objectUrl = null;
    state.file = null;
    state.result = null;
    state.activeHistoryId = null;

    renderer.clear();
    $('preview').removeAttribute('src');
    $('dropZone').hidden = false;
    $('stageWrap').hidden = true;
    $('btnDownload').disabled = true;
    $('btnReset').disabled = true;
    $('imgMeta').textContent = '';
    renderStats([]);
  }

  /** 让在途请求过期并中断：换图 / 清空 / 切模式时调用，防止旧响应写回新状态 */
  function cancelPending() {
    state.seq += 1;
    if (state.controller) {
      try { state.controller.abort(); } catch (e) { /* 忽略 */ }
      state.controller = null;
    }
    if (state.busy) setBusy(false);
  }

  /* ============================ 推理 ============================ */
  function detect(file) {
    if (state.busy) return;

    // 请求序号 + AbortController 双保险：
    // 序号负责"丢弃过期响应"，AbortController 负责"尽快中断在网络层的请求"
    var seq = ++state.seq;
    var controller = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    state.controller = controller;
    setBusy(true);

    var promise;
    if (state.mode === 'mock') {
      promise = MockData.loadPayload()
        .then(function (payload) { return MockData.delay(780).then(function () { return payload; }); })
        .then(function (payload) { return window.ApiNormalize.detect(payload); });
    } else {
      promise = api.detect(file, controller ? controller.signal : null);
    }

    promise.then(function (result) {
      if (seq !== state.seq) return;          // 期间换过图/清空过，丢弃
      state.result = result;
      setApiState(state.mode === 'mock' ? 'mock' : (videoCapability.supported ? 'ok' : 'warn'));
      renderer.setData(result.detections);
      updateMeta(result);
      afterDetect(result);

      if (!result.detections.length) {
        toast('未检测到目标：可尝试降低置信度阈值，或换一张目标更清晰的图片', 'warn');
      } else {
        toast('检测完成，共 ' + result.detections.length + ' 个目标', 'ok');
      }
    }).catch(function (err) {
      if (seq !== state.seq) return;                // 过期请求的错误也不打扰用户
      if (err && err.name === 'AbortError') return; // 主动中断
      if (state.mode !== 'mock') setApiState('err');
      toast((err && err.message) || '检测失败，请检查后端服务是否启动', 'error', 6000);
    }).then(function () {
      if (seq !== state.seq) return;
      state.controller = null;
      setBusy(false);
    });
  }

  /**
   * 检测成功后的历史记录处理：
   * 只有拿到"后端可访问"的 image_url 才直接写进列表；没给就重新拉 /api/history。
   * 原因：本地 blob: 地址在换图/清空时会被 revoke，写进历史后缩略图必然变白。
   */
  function afterDetect(result) {
    if (result.imageUrl || state.mode === 'mock') {
      prependHistory(result);
      return;
    }
    loadHistory(false);
  }

  function setBusy(busy) {
    state.busy = busy;
    var box = $('loading');
    box.hidden = !busy;

    // 检测期间锁住所有会改变"当前图片"的入口：上传、示例图、清空、模式切换
    $('btnChoose').disabled = busy;
    $('btnDemo').disabled = busy;
    $('btnUpload').disabled = busy;
    $('btnReset').disabled = busy || !$('preview').getAttribute('src');
    $('mockToggle').disabled = busy;
    $('dropZone').classList.toggle('is-busy', busy);
    // 历史列表视觉置灰（仍可点击，点击时由 loadRecord 提示"检测中请稍候"）
    $('historyList').classList.toggle('is-busy', busy);
    $('btnClearImageHistory').disabled = busy || !state.history.length;

    if (busy) {
      state.timerStart = Date.now();
      $('loadingText').textContent = '正在推理…';
      state.timer = setInterval(function () {
        var s = ((Date.now() - state.timerStart) / 1000).toFixed(1);
        $('loadingText').textContent = '正在推理… ' + s + 's';
      }, 100);
    } else if (state.timer) {
      clearInterval(state.timer);
      state.timer = null;
    }
  }

  function updateMeta(result) {
    var img = $('preview');
    var parts = [];
    if (img.naturalWidth) {
      parts.push('原图 ' + img.naturalWidth + ' × ' + img.naturalHeight);
      parts.push('显示 ' + Math.round(img.clientWidth) + ' × ' + Math.round(img.clientHeight));
    }
    if (result) {
      var ms = result.inferenceMs != null ? Number(result.inferenceMs) : null;
      parts.push('推理 ' + (ms != null ? (ms >= 1000 ? (ms / 1000).toFixed(2) + ' s' : ms.toFixed(1) + ' ms') : '—'));
      parts.push(result.detections.length
        ? '目标 ' + result.detections.length + ' 个'
        : '本次未检测到目标（0 个目标）');
      if (result.recordId != null) parts.push('记录 #' + result.recordId);
    }
    $('imgMeta').textContent = parts.join('  ·  ');
  }

  /* ============================ 统计面板 ============================ */
  /**
   * 「这一行是不是被隐藏了」要问当前模式对应的渲染器：
   * 图片模式问 app.js 自己的 renderer，视频模式问 video.js 里那份 renderer。
   * 之前这里写死 renderer.isHidden，结果视频里点类别框消失了、统计行却不变灰；
   * 反过来图片模式隐藏过某类，切到视频模式统计行还会显示成已隐藏。
   */
  function hiddenOf(key) {
    if (mode === 'video' && window.VideoMode && window.VideoMode.isHidden) {
      return window.VideoMode.isHidden(key);
    }
    return renderer.isHidden(key);
  }

  function renderStats(items, totalOverride, hasResult) {
    var list = $('statsList');
    items = items || [];

    var total = totalOverride != null
      ? totalOverride
      : (state.result ? state.result.detections.length : items.length);
    var hasAny = hasResult != null ? hasResult : !!state.result;

    if (!hasAny) {
      list.innerHTML = '<p class="empty">' + (mode === 'video'
        ? '上传视频后显示当前帧各类别数量与平均置信度'
        : '上传图片后显示各类别数量与平均置信度') + '</p>';
      $('totalBadge').textContent = '0 个目标';
      return;
    }

    var agg = {};   // 类别 id -> {count, confSum}
    var unknown = [];
    items.forEach(function (it) {
      var id = it.cls.id;
      if (id < 0) { unknown.push(it); return; }
      if (!agg[id]) agg[id] = { count: 0, confSum: 0 };
      agg[id].count += 1;
      agg[id].confSum += it.conf;
    });

    $('totalBadge').textContent = items.length === total
      ? total + ' 个目标'
      : items.length + ' / ' + total + ' 个目标';

    var html = '';
    TC.list.forEach(function (def) {
      var a = agg[def.id] || { count: 0, confSum: 0 };
      var avg = a.count ? a.confSum / a.count : 0;
      var hidden = hiddenOf(def.id);
      html += rowHtml(def.id, def.zh, def.color, a.count, avg, hidden);
    });
    if (unknown.length) {
      var sum = unknown.reduce(function (s, it) { return s + it.conf; }, 0);
      html += rowHtml(-1, unknown[0].cls.zh + '（未定义类别）', TC.unknownColor, unknown.length, sum / unknown.length, false);
    }

    list.innerHTML = html;
  }

  function rowHtml(key, name, color, count, avg, hidden) {
    var pct = Math.round(avg * 100);
    return '' +
      '<div class="stat' + (hidden ? ' is-off' : '') + '" data-key="' + key + '" title="' +
      (hidden ? '已隐藏，点击恢复显示' : '点击隐藏该类框') + '">' +
        '<span class="stat__dot" style="background:' + color + '"></span>' +
        '<span class="stat__name">' + name +
          '<span class="stat__sub">' + (count ? '平均置信度 ' + avg.toFixed(3) : '本图未检出') + '</span>' +
        '</span>' +
        '<span class="stat__count">' + count + '</span>' +
        '<span class="stat__bar"><i style="width:' + pct + '%;background:' + color + '"></i></span>' +
      '</div>';
  }

  /* ============================ 历史记录 ============================ */
  function loadHistory(showToast) {
    var box = $('historyList');

    if (state.mode === 'mock') {
      MockData.loadPayload().then(function (payload) {
        var items = MockData.history().map(function (it) {
          return {
            id: it.id,
            imageUrl: it.image_url,
            createdAt: it.created_at,
            detections: payload.detections.slice(0, Math.min(it.total, payload.detections.length)),
            total: Math.min(it.total, payload.detections.length)
          };
        });
        state.history = items;
        renderHistory();
        if (showToast) toast('已刷新（离线演示数据）', 'ok');
      });
      return;
    }

    api.history(cfg.HISTORY_LIMIT).then(function (items) {
      state.history = items.slice(0, cfg.HISTORY_LIMIT);
      // 刚检测完的记录高亮选中，用户能看出历史已刷新到最新一条
      if (state.result && state.result.recordId != null) {
        state.activeHistoryId = state.result.recordId;
      }
      renderHistory();
      if (showToast) toast(state.history.length ? '已刷新历史记录' : '暂无历史记录', state.history.length ? 'ok' : 'warn');
    }).catch(function () {
      box.innerHTML = '<li class="empty">历史记录加载失败：后端 /api/history 未就绪</li>';
      $('btnClearImageHistory').disabled = true;
      if (showToast) toast('历史记录加载失败，可先用「离线演示」查看效果', 'error');
    });
  }

  function prependHistory(result) {
    var now = new Date();
    // 注意：这里绝不能用 state.objectUrl（blob:）兜底，
    // 一旦换图/清空触发 revokeObjectURL，历史缩略图与回看都会变成裂图。
    var url = result.imageUrl || (state.mode === 'mock' ? MockData.demoImage : '');
    if (!url) {
      loadHistory(false);   // 交给后端地址
      return;
    }
    var item = {
      id: result.recordId != null ? result.recordId : 'local-' + now.getTime(),
      imageUrl: url,
      createdAt: result.createdAt || fmtTime(now),
      detections: result.detections,
      total: result.detections.length
    };
    state.history = [item].concat(state.history.filter(function (h) { return String(h.id) !== String(item.id); }))
      .slice(0, cfg.HISTORY_LIMIT);
    state.activeHistoryId = item.id;
    renderHistory();
  }

  function renderHistory() {
    var box = $('historyList');
    var clearBtn = $('btnClearImageHistory');
    if (!state.history.length) {
      box.innerHTML = '<li class="empty">暂无记录</li>';
      if (clearBtn) clearBtn.disabled = true;
      return;
    }
    box.innerHTML = state.history.map(function (it) {
      var active = String(it.id) === String(state.activeHistoryId) ? ' is-active' : '';
      var count = it.total != null ? it.total : (it.detections ? it.detections.length : 0);
      return '' +
        '<li class="history__item' + active + '" data-id="' + it.id + '">' +
          '<img class="history__thumb" src="' + (it.imageUrl || '') + '" alt="历史图片" loading="lazy" />' +
          '<span class="history__meta">' +
            '<span class="history__title">记录 #' + it.id + '</span>' +
            '<span class="history__time">' + (it.createdAt || '时间未知') + '</span>' +
          '</span>' +
          '<span class="history__count">' + count + ' 个</span>' +
          '<button class="history__delete" type="button" data-id="' + it.id + '" title="删除记录 #' + it.id +
          '" aria-label="删除记录 #' + it.id + '">×</button>' +
        '</li>';
    }).join('');
    if (clearBtn) clearBtn.disabled = state.busy;

    // 缩略图加载失败（例如历史里存了已失效的地址）时给个占位，别显示裂图
    Array.prototype.forEach.call(box.querySelectorAll('.history__thumb'), function (img) {
      img.addEventListener('error', function () {
        img.classList.add('is-broken');
        img.removeAttribute('src');
        img.alt = '图片已失效';
      });
    });
  }

  function deleteImageHistory(id) {
    if (state.busy || (window.VideoMode && window.VideoMode.isBusy())) {
      toast('正在检测中，请等本次结果返回后再删除历史记录', 'warn');
      return;
    }
    if (!id) return;
    if (state.mode === 'mock') {
      state.history = state.history.filter(function (item) { return String(item.id) !== String(id); });
      if (String(state.activeHistoryId) === String(id)) state.activeHistoryId = null;
      renderHistory();
      toast('已从离线演示列表移除记录', 'ok');
      return;
    }
    if (String(id).indexOf('local-') === 0) {
      state.history = state.history.filter(function (item) { return String(item.id) !== String(id); });
      renderHistory();
      toast('已移除本地未入库记录', 'ok');
      return;
    }
    if (!window.confirm('确定删除图片检测记录 #' + id + ' 吗？')) return;
    api.deleteRecord(id).then(function () {
      state.history = state.history.filter(function (item) { return String(item.id) !== String(id); });
      if (String(state.activeHistoryId) === String(id)) state.activeHistoryId = null;
      renderHistory();
      toast('已删除图片记录 #' + id, 'ok');
    }).catch(function (err) {
      toast((err && err.message) || '删除图片历史失败', 'error', 5200);
    });
  }

  function clearAllImageHistory() {
    if (state.busy || (window.VideoMode && window.VideoMode.isBusy())) {
      toast('正在检测中，请等本次结果返回后再清空历史', 'warn');
      return;
    }
    if (state.mode === 'mock') {
      if (!state.history.length || !window.confirm('确定清空当前离线演示历史列表吗？')) return;
      state.history = [];
      state.activeHistoryId = null;
      renderHistory();
      toast('已清空离线演示历史列表', 'ok');
      return;
    }
    if (!window.confirm('确定清空全部图片检测历史吗？\n这会删除所有图片历史记录，但不会影响已导出的本地文件。')) return;
    var btn = $('btnClearImageHistory');
    btn.disabled = true;
    var deleted = 0;

    function deleteBatch() {
      // 后端单次最多返回 100 条，循环「取一页→删除→再取」直到彻底清空。
      return api.history(100).then(function (items) {
        if (!items.length) return null;
        return Promise.all(items.map(function (item) {
          return api.deleteRecord(item.id).then(function () {
            deleted += 1;
          }).catch(function (err) {
            if (err && err.status === 404) return;
            throw err;
          });
        })).then(deleteBatch);
      });
    }

    deleteBatch().then(function () {
      state.history = [];
      state.activeHistoryId = null;
      renderHistory();
      toast('已清空全部图片历史，共删除 ' + deleted + ' 条', 'ok');
    }).catch(function (err) {
      toast((err && err.message) || '清空图片历史失败，请稍后重试', 'error', 5600);
      loadHistory(false);
    }).finally(function () {
      renderHistory();
    });
  }

  function loadRecord(item) {
    // 检测进行中禁止点历史回看：否则当前请求返回时会把旧图的框盖到历史图片上
    // （loadHistory / afterDetect 也由请求序号兜底，这里从入口直接拦住）
    if (state.busy) {
      toast('正在检测中，请等本次结果返回后再查看历史记录', 'warn');
      return;
    }
    state.activeHistoryId = item.id;
    showImage(item.imageUrl, false);

    if (!Array.isArray(item.detections)) {
      state.result = null;
      renderer.clear();
      updateMeta(null);
      renderStats([], 0, false);
      toast('历史记录数据异常：缺少 detections 检测结果字段，建议更新后端或检查接口返回', 'warn', 5600);
      renderHistory();
      return;
    }
    var dets = item.detections;
    var norm = window.ApiNormalize.detect({ detections: dets, summary: item.summary || null });
    state.result = norm;
    renderer.setData(norm.detections);
    updateMeta(norm);
    renderHistory();
  }

  /* ============================ 下载 ============================ */
  function downloadResult() {
    if (!renderer || !state.result) {
      toast('请先检测一张图片', 'warn');
      return;
    }
    if (state.tainted) {
      toast('该图片来自跨域且服务端未返回 CORS 头，浏览器禁止读取像素。请让后端为 /uploads 返回 Access-Control-Allow-Origin，或改为同域托管前端', 'error', 6800);
      return;
    }
    var off = renderer.exportCanvas();
    if (!off) { toast('导出失败：图片尚未加载完成', 'error'); return; }
    try {
      var a = document.createElement('a');
      var d = new Date();
      var stamp = d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) + '_' + pad(d.getHours()) + pad(d.getMinutes()) + pad(d.getSeconds());
      a.download = 'detect_' + stamp + '.png';
      a.href = off.toDataURL('image/png');
      a.click();
      toast('已导出原图分辨率的结果图', 'ok');
    } catch (e) {
      toast('导出失败：画布被跨域图片污染（SecurityError）。解决办法：后端 /uploads 返回 CORS 头，或前端与后端同域部署', 'error', 6800);
    }
  }

  /* ============================ 杂项 ============================ */
  function loadDemo() {
    if (state.busy) { toast('正在检测中，请等本次结果返回后再换图', 'warn'); return; }
    if (state.mode === 'mock') {
      state.file = null;
      showImage(MockData.demoImage, false);
      detect(null);
      return;
    }
    fetch(MockData.demoImage)
      .then(function (res) { return res.blob(); })
      .then(function (blob) {
        var file = new File([blob], 'demo-traffic.jpg', { type: 'image/jpeg' });
        handleFiles([file]);
      })
      .catch(function () { toast('示例图加载失败，请直接选择本地图片', 'error'); });
  }

  function checkHealth() {
    if (state.mode === 'mock') {
      setVideoCapability(false, '离线演示仅支持图片模式');
      return;
    }
    api.health().then(function (response) {
      if (state.mode === 'mock') return;
      var httpStatus = Number(response && response.httpStatus) || 0;
      var body = response && response.data;
      var model = body && body.model;

      if (httpStatus >= 500 || (body && body.status === 'degraded') ||
          (model && model.loaded === false)) {
        setApiState('err', '模型未加载', '后端在线，但模型没有成功加载，请检查权重文件和后端日志');
        setVideoCapability(false, '模型未加载，视频检测暂不可用');
        return;
      }
      if (!response || httpStatus < 200 || httpStatus >= 500) {
        setApiState('err', '后端不可用', '健康检查失败，请确认 Flask 服务已启动');
        setVideoCapability(false, '后端不可用，请先启动后端服务');
        return;
      }

      var video = body && body.video;
      if (video && video.supported === true) {
        setVideoCapability(true, '', {
          maxMb: video.max_mb,
          sampleFps: video.sample_fps,
          maxFrames: video.max_frames,
          frameLimit: video.frame_limit,
          ext: video.ext
        });
        setApiState('ok');
      } else {
        setVideoCapability(false, '当前后端版本不支持视频检测，请更新并重启后端', video || null);
        setApiState('warn', '接口在线 · 仅图片', '当前后端未声明视频能力，图片检测仍可使用，视频入口已停用');
      }
    }).catch(function () {
      if (state.mode === 'mock') return;
      setApiState('err', '后端不可用', '无法连接 ' + (cfg.API_BASE || location.origin) + '，请确认 Flask 已启动');
      setVideoCapability(false, '后端不可用，请先启动后端服务');
    });
  }

  function setVideoCapability(supported, reason, videoInfo) {
    videoCapability = {
      supported: !!supported,
      known: true,
      reason: reason || (supported ? '' : '当前后端版本不支持视频检测，请更新并重启后端')
    };
    var btn = $('modeVideo');
    if (btn) {
      btn.disabled = !videoCapability.supported;
      btn.setAttribute('aria-disabled', String(!videoCapability.supported));
      btn.title = videoCapability.supported ? '视频抽帧检测' : videoCapability.reason;
    }
    if (window.VideoMode && window.VideoMode.setCapability) {
      var payload = Object.assign({
        supported: videoCapability.supported,
        known: true,
        reason: videoCapability.reason
      }, videoInfo || {});
      window.VideoMode.setCapability(payload);
    }
    if (!videoCapability.supported && mode === 'video' &&
        !(window.VideoMode && window.VideoMode.isBusy())) {
      setMode('image');
    }
    refreshModeHint();
  }

  function markVideoUnsupported(reason) {
    setVideoCapability(false, reason || '当前后端版本不支持视频检测，请更新并重启后端');
    if (mode === 'video') {
      // 检测失败后的 finally 会把 busy 置回 false，下一拍再自动回图片模式。
      setTimeout(function () {
        if (mode === 'video' && !(window.VideoMode && window.VideoMode.isBusy())) setMode('image');
      }, 0);
    }
  }

  function setApiState(kind, text, title) {
    var el = $('apiState');
    var map = {
      idle: ['pill--idle', '接口未连接'],
      ok: ['pill--ok', '接口已连接'],
      err: ['pill--err', '接口未连接'],
      warn: ['pill--warn', '接口在线 · 仅图片'],
      mock: ['pill--mock', '离线演示']
    };
    var cfgItem = map[kind] || map.idle;
    el.className = 'pill ' + cfgItem[0];
    el.textContent = text || cfgItem[1];
    el.title = title || (kind === 'err'
      ? '未能访问 ' + (cfg.API_BASE || location.origin) + '，请确认 Flask 已启动；也可打开「离线演示」'
      : '当前接口：' + (cfg.API_BASE || '同域部署'));
  }

  var toastTimer = null;
  function toast(msg, kind, ms) {
    var el = $('toast');
    el.textContent = msg;
    el.className = 'toast is-show' + (kind ? ' is-' + kind : '');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.className = 'toast'; }, ms || 3200);
  }

  function fmtTime(d) {
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' +
      pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }
  function pad(n) { return (n < 10 ? '0' : '') + n; }

  /**
   * 给 js/video.js 用的最小接口：
   * 视频模式只需要「弹提示 + 往侧边栏统计面板写数据」，不需要知道图片模式的其他状态。
   */
  window.AppUI = {
    toast: toast,
    renderStats: renderStats,
    mode: function () { return mode; },
    isMock: function () { return state.mode === 'mock'; },
    videoUnsupported: markVideoUnsupported
  };
})();
