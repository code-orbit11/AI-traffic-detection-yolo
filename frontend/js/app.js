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

  var state = {
    mode: 'api',              // 'api' | 'mock'
    file: null,
    objectUrl: null,          // 本地预览用的 blob URL，换图时要 revoke 掉
    result: null,             // 归一化后的推理结果
    history: [],
    activeHistoryId: null,
    busy: false,
    timer: null,
    timerStart: 0
  };

  document.addEventListener('DOMContentLoaded', init);

  function init() {
    renderer = new DetectionRenderer($('preview'), $('overlay'));
    renderer.onRendered = function (items) { renderStats(items); };
    renderer.setThreshold(cfg.DEFAULT_THRESHOLD);
    $('thVal').textContent = cfg.DEFAULT_THRESHOLD.toFixed(2);
    $('threshold').value = cfg.DEFAULT_THRESHOLD;
    $('apiInfo').textContent = cfg.API_BASE
      ? cfg.API_BASE
      : (location.protocol === 'file:' ? 'file:// 打开（无法调接口）' : location.origin);

    bindEvents();

    // 演示直达：index.html?demo=1（可选 &mock=1 强制离线演示）
    // 用途：答辩时一个链接直接出结果；做报告截图时也不用每次手动点。
    // 注意：这段必须在 loadHistory 之前，否则 mock 模式下会被接口返回的历史覆盖（竞态）。
    var params = new URLSearchParams(location.search);
    if (params.get('mock') === '1') {
      $('mockToggle').checked = true;
      state.mode = 'mock';
      setApiState('mock');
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

    $('btnUpload').addEventListener('click', function () { $('fileInput').click(); });
    $('btnDemo').addEventListener('click', function (e) { e.stopPropagation(); loadDemo(); });
    $('btnReset').addEventListener('click', resetView);
    $('btnDownload').addEventListener('click', downloadResult);
    $('btnRefresh').addEventListener('click', function () { loadHistory(true); });

    $('threshold').addEventListener('input', function (e) {
      var v = parseFloat(e.target.value) || 0;
      $('thVal').textContent = v.toFixed(2);
      renderer.setThreshold(v);
    });

    $('mockToggle').addEventListener('change', function (e) {
      state.mode = e.target.checked ? 'mock' : 'api';
      if (state.mode === 'mock') {
        setApiState('mock');
        toast('已切换为离线演示：使用手写假 JSON，不依赖后端', 'ok');
        if (!state.result) loadDemo();
        else loadHistory();
      } else {
        setApiState('idle');
        toast('已切回真实接口模式', 'ok');
        checkHealth();
        loadHistory();
      }
    });

    // 统计面板：点击类别行隐藏/恢复该类
    $('statsList').addEventListener('click', function (e) {
      var row = e.target.closest('.stat');
      if (!row) return;
      var key = row.getAttribute('data-key');
      if (key === null) return;
      renderer.toggleClass(Number(key));
    });

    // 历史记录点击回看
    $('historyList').addEventListener('click', function (e) {
      var li = e.target.closest('.history__item');
      if (!li) return;
      var id = li.getAttribute('data-id');
      var item = state.history.filter(function (h) { return String(h.id) === String(id); })[0];
      if (item) loadRecord(item);
    });

    // 整页拖拽上传
    var dragDepth = 0;
    window.addEventListener('dragenter', function (e) {
      if (!hasFile(e)) return;
      e.preventDefault();
      dragDepth++;
      $('dropZone').classList.add('is-dragover');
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
      handleFiles(e.dataTransfer.files);
    });

    // Ctrl+V 粘贴截图/图片
    window.addEventListener('paste', function (e) {
      if (!e.clipboardData) return;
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

  /* ============================ 上传与校验 ============================ */
  function handleFiles(files) {
    if (!files || !files.length) return;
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
    img.src = src;

    $('dropZone').hidden = true;
    $('stageWrap').hidden = false;
    $('btnDownload').disabled = false;
    $('btnReset').disabled = false;

    // 换图先清空旧框，避免旧结果叠在新图上（视觉 bug，答辩时很扎眼）
    renderer.clear();
    state.result = null;
    updateMeta();
  }

  function resetView() {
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

  /* ============================ 推理 ============================ */
  function detect(file) {
    if (state.busy) return;
    setBusy(true);

    var promise;
    if (state.mode === 'mock') {
      promise = MockData.loadPayload()
        .then(function (payload) { return MockData.delay(780).then(function () { return payload; }); })
        .then(function (payload) { return window.ApiNormalize.detect(payload); });
    } else {
      promise = api.detect(file);
    }

    promise.then(function (result) {
      state.result = result;
      setApiState(state.mode === 'mock' ? 'mock' : 'ok');
      renderer.setData(result.detections);
      updateMeta(result);
      prependHistory(result);

      if (!result.detections.length) {
        toast('未检测到目标：可尝试降低置信度阈值，或换一张目标更清晰的图片', 'warn');
      } else {
        toast('检测完成，共 ' + result.detections.length + ' 个目标', 'ok');
      }
    }).catch(function (err) {
      if (state.mode !== 'mock') setApiState('err');
      toast((err && err.message) || '检测失败，请检查后端服务是否启动', 'error', 6000);
    }).then(function () {
      setBusy(false);
    });
  }

  function setBusy(busy) {
    state.busy = busy;
    var box = $('loading');
    box.hidden = !busy;
    $('btnChoose').disabled = busy;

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
      parts.push('目标 ' + result.detections.length + ' 个');
      if (result.recordId != null) parts.push('记录 #' + result.recordId);
    }
    $('imgMeta').textContent = parts.join('  ·  ');

    // 图片加载完成后尺寸才准，再补一次
    if (img.complete) return;
    img.onload = function () { updateMeta(state.result); };
  }

  /* ============================ 统计面板 ============================ */
  function renderStats(items) {
    var list = $('statsList');
    items = items || [];

    if (!items.length && !state.result) {
      list.innerHTML = '<p class="empty">上传图片后显示各类别数量与平均置信度</p>';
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

    var total = state.result ? state.result.detections.length : items.length;
    $('totalBadge').textContent = items.length === total
      ? total + ' 个目标'
      : items.length + ' / ' + total + ' 个目标';

    var html = '';
    TC.list.forEach(function (def) {
      var a = agg[def.id] || { count: 0, confSum: 0 };
      var avg = a.count ? a.confSum / a.count : 0;
      var hidden = renderer.isHidden(def.id);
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
      renderHistory();
      if (showToast) toast(state.history.length ? '已刷新历史记录' : '暂无历史记录', state.history.length ? 'ok' : 'warn');
    }).catch(function () {
      box.innerHTML = '<li class="empty">历史记录加载失败：后端 /api/history 未就绪</li>';
      if (showToast) toast('历史记录加载失败，可先用「离线演示」查看效果', 'error');
    });
  }

  function prependHistory(result) {
    var now = new Date();
    var item = {
      id: result.recordId != null ? result.recordId : 'local-' + now.getTime(),
      imageUrl: result.imageUrl || state.objectUrl || $('preview').src,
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
    if (!state.history.length) {
      box.innerHTML = '<li class="empty">暂无记录</li>';
      return;
    }
    box.innerHTML = state.history.map(function (it) {
      var active = String(it.id) === String(state.activeHistoryId) ? ' is-active' : '';
      return '' +
        '<li class="history__item' + active + '" data-id="' + it.id + '">' +
          '<img class="history__thumb" src="' + (it.imageUrl || '') + '" alt="历史图片" loading="lazy" />' +
          '<span class="history__meta">' +
            '<span class="history__title">记录 #' + it.id + '</span>' +
            '<span class="history__time">' + (it.createdAt || '时间未知') + '</span>' +
          '</span>' +
          '<span class="history__count">' + (it.total != null ? it.total : it.detections.length) + ' 个</span>' +
        '</li>';
    }).join('');
  }

  function loadRecord(item) {
    state.activeHistoryId = item.id;
    showImage(item.imageUrl, false);

    var dets = item.detections && item.detections.length ? item.detections : null;
    if (!dets) {
      toast('该记录没有返回检测结果：建议历史接口带上 detections 字段（见 docs/api-contract.md）', 'warn', 5200);
      renderHistory();
      return;
    }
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
      toast('导出失败：图片与页面不同源时 Canvas 被浏览器保护，无法读取像素', 'error', 5600);
    }
  }

  /* ============================ 杂项 ============================ */
  function loadDemo() {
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
    if (state.mode === 'mock') return;
    api.health().then(function (status) {
      setApiState(status && status < 500 ? 'ok' : 'err');
    }).catch(function () { setApiState('err'); });
  }

  function setApiState(kind) {
    var el = $('apiState');
    var map = {
      idle: ['pill--idle', '接口未连接'],
      ok: ['pill--ok', '接口已连接'],
      err: ['pill--err', '接口未连接'],
      mock: ['pill--mock', '离线演示']
    };
    var cfgItem = map[kind] || map.idle;
    el.className = 'pill ' + cfgItem[0];
    el.textContent = cfgItem[1];
    el.title = kind === 'err'
      ? '未能访问 ' + (cfg.API_BASE || location.origin) + '，请确认 Flask 已启动；也可打开「离线演示」'
      : '当前接口：' + (cfg.API_BASE || '同域部署');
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
})();