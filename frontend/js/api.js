/**
 * 后端接口封装
 * ===========================================================
 * 设计要点（联调时最有用）：
 * 1. 统一超时：AbortController + setTimeout，避免接口卡死时页面一直转圈；
 * 2. 统一错误：网络错误 / 非 2xx / JSON 解析失败，都转成 {ok:false, message}
 *    的中文提示，交给 UI 弹 toast，不用在每个调用处写 try-catch；
 * 3. 结构兼容：后端字段名可能叫 detections / objects / results，
 *    置信度可能叫 confidence / score / conf —— 这里做一次归一化，
 *    后端只要有一个能吃上的字段，页面就能跑起来，联调当天能省几小时。
 */
(function () {
  var cfg = window.APP_CONFIG;

  function url(path) {
    return (cfg.API_BASE || '') + path;
  }

  function withTimeout(promiseFactory, ms) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, ms);
    return promiseFactory(controller.signal).finally(function () { clearTimeout(timer); });
  }

  /** 合并两个 AbortSignal（超时信号 + 业务侧取消信号） */
  function mergeSignals(a, b) {
    if (!a) return b;
    if (!b) return a;
    if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.any === 'function') {
      return AbortSignal.any([a, b]);
    }
    var ctrl = new AbortController();
    function onAbort() { ctrl.abort(); }
    if (a.aborted || b.aborted) { ctrl.abort(); return ctrl.signal; }
    a.addEventListener('abort', onAbort);
    b.addEventListener('abort', onAbort);
    return ctrl.signal;
  }

  /**
   * 把常见 HTTP 状态码翻译成面向用户的中文。
   * 后端 JSON 里如果已经给了中文 message，会优先保留后端原文。
   */
  function statusFallbackMessage(status, context) {
    if (status === 405) {
      return context === 'video'
        ? '当前后端版本不支持视频检测（HTTP 405），请更新并重启后端'
        : '当前后端不支持该请求（HTTP 405）';
    }
    if (status === 404) {
      return context === 'video'
        ? '视频接口未部署或与当前后端版本不匹配（HTTP 404），请更新并重启后端'
        : '请求的接口不存在（HTTP 404）';
    }
    if (status === 413) return '文件超过大小限制（HTTP 413），请压缩或截取后重试';
    if (status === 415) return '后端不支持当前文件格式（HTTP 415）';
    if (status === 503) return '模型未加载或检测服务暂不可用（HTTP 503），请检查后端权重';
    if (status >= 500) return '后端内部错误（HTTP ' + status + '），请查看后端日志';
    if (status >= 400) return (context === 'video' ? '视频请求失败' : '请求失败') + '（HTTP ' + status + '）';
    return '';
  }

  /** 从 HTTP 状态码 + 响应文本构造中文错误，保留后端给出的中文业务提示。 */
  function makeHttpError(status, text, fallback, context) {
    var msg = '';
    if (text) {
      try {
        var body = JSON.parse(text);
        msg = body && (body.message || body.msg || body.error);
      } catch (e) {
        // Flask 默认错误页是 HTML。只有其中没有中文时才用状态码映射覆盖。
        msg = text.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 160);
      }
    }
    var mapped = statusFallbackMessage(status, context);
    if (!msg || !/[\u4e00-\u9fff]/.test(msg)) {
      msg = mapped || msg || fallback || ('请求失败（HTTP ' + status + '）');
    }
    var err = new Error(msg);
    err.status = status;
    return err;
  }

  /**
   * 读取错误响应体里的提示文案。
   * 接口约定是 4xx/5xx 返回 {success:false, message:"..."}，
   * 直接抛 "HTTP 400" 会把后端给用户看的中文提示丢掉；英文 405 等则转成中文。
   */
  function readErrorMessage(res, fallback, context) {
    return res.text().then(function (text) {
      return makeHttpError(res.status, text, fallback, context);
    });
  }

  function toNumber(v, fallback) {
    var n = Number(v);
    return isNaN(n) ? (fallback === undefined ? 0 : fallback) : n;
  }

  /**
   * 把后端返回的图片地址补全成浏览器可直接访问的地址。
   * 后端（Flask）一般返回 /uploads/xxx.jpg 这类相对地址：
   * - 同域部署（API_BASE 为空）→ 保持 /uploads/xxx.jpg，按当前源解析；
   * - 分端口部署（index.html?api=http://127.0.0.1:5000）→ 拼上 API_BASE，
   *   否则页面在 5174 时会把 /uploads/xxx.jpg 指到 5174，刚检测完的
   *   历史缩略图和回看全都会 404，刷新后才恢复。
   * 已经是 http(s):// / data: / blob: 的地址原样返回。
   */
  function resolveImageUrl(rawUrl) {
    if (!rawUrl || typeof rawUrl !== 'string') return '';
    var u = rawUrl.trim();
    if (!u) return '';
    if (/^(https?:|data:|blob:)/i.test(u)) return u;
    var base = (cfg.API_BASE || '').replace(/\/+$/, '');
    // 统一成 base + '/' + 去掉前导 ./ 或 / 的路径，避免拼出 5000uploads/xxx.jpg
    return base + '/' + u.replace(/^(\.\/|\/)+/, '');
  }

  /** 单个检测目标归一化 */
  function normalizeDetection(d) {
    var cls = window.TrafficClasses.resolve(d);
    var conf = d.confidence;
    if (conf == null) conf = d.score;
    if (conf == null) conf = d.conf;
    return {
      raw: d,
      class_id: d.class_id != null ? d.class_id : d.cls_id,
      class_name: cls.zh,
      class_color: cls.color,
      class_key: cls.id,
      confidence: toNumber(conf, 0),
      bbox: d.bbox || d.box || (d.x1 != null ? [d.x1, d.y1, d.x2, d.y2] : null)
    };
  }

  /** 类别统计（后端没给 summary 时前端自己算） */
  function buildSummary(dets) {
    var counts = {};
    var confSum = {};
    dets.forEach(function (d) {
      var k = d.class_name;
      counts[k] = (counts[k] || 0) + 1;
      confSum[k] = (confSum[k] || 0) + d.confidence;
    });
    var avg = {};
    Object.keys(counts).forEach(function (k) {
      avg[k] = +(confSum[k] / counts[k]).toFixed(4);
    });
    return { total: dets.length, counts: counts, avg_confidence: avg };
  }

  /**
   * 归一化 /api/detect 返回
   * 期望结构（已写进 docs/api-contract.md）：
   * { success, image:{width,height}, detections:[{class_name,confidence,bbox}], summary:{}, inference_ms }
   */
  function normalizeDetect(raw) {
    var list = raw.detections || raw.objects || raw.results || raw.data || raw.predictions;
    if (!Array.isArray(list) && raw.data && Array.isArray(raw.data.detections)) {
      list = raw.data.detections;
    }
    if (!Array.isArray(list)) list = [];

    var dets = list.map(normalizeDetection).filter(function (d) { return !!d.bbox; });
    var summary = raw.summary && typeof raw.summary === 'object' ? raw.summary : buildSummary(dets);

    return {
      detections: dets,
      summary: {
        total: toNumber(summary.total, dets.length),
        counts: summary.counts || buildSummary(dets).counts,
        avg_confidence: summary.avg_confidence || summary.avg_conf || buildSummary(dets).avg_confidence
      },
      inferenceMs: raw.inference_ms != null ? raw.inference_ms
        : (raw.inferenceMs != null ? raw.inferenceMs : (raw.elapsed_ms != null ? raw.elapsed_ms : null)),
      image: raw.image || raw.image_size || null,
      recordId: raw.record_id != null ? raw.record_id : (raw.id != null ? raw.id : null),
      createdAt: raw.created_at || raw.createdAt || raw.timestamp || null,
      // 与历史记录共用同一套补全逻辑：相对路径 /uploads/xxx.jpg 也要拼上 API_BASE
      imageUrl: resolveImageUrl(raw.image_url || raw.imageUrl || '') || null
    };
  }

  /** 秒数 → mm:ss / h:mm:ss */
  function formatTime(sec) {
    var s = Math.max(0, Math.round(Number(sec) || 0));
    var h = Math.floor(s / 3600);
    var m = Math.floor((s % 3600) / 60);
    var r = s % 60;
    function p(n) { return (n < 10 ? '0' : '') + n; }
    return h ? (h + ':' + p(m) + ':' + p(r)) : (p(m) + ':' + p(r));
  }

  /**
   * 归一化 /api/detect_video 返回
   * 期望结构（见 docs/api.md）：
   * { success, video:{duration,fps,...}, frames:[{timestamp,image_url,detections,summary}], summary:{...} }
   */
  function normalizeVideo(raw) {
    var v = raw.video || {};
    var framesRaw = Array.isArray(raw.frames) ? raw.frames : [];

    var frames = framesRaw.map(function (f, idx) {
      var list = Array.isArray(f.detections) ? f.detections : [];
      var dets = list.map(normalizeDetection).filter(function (d) { return !!d.bbox; });
      var ts = toNumber(f.timestamp, 0);
      return {
        index: f.index != null ? f.index : idx,
        frameIndex: f.frame_index != null ? f.frame_index : null,
        timestamp: ts,
        timeLabel: f.time_label || formatTime(ts),
        imageUrl: resolveImageUrl(f.image_url || f.imageUrl || ''),
        width: f.width,
        height: f.height,
        detections: dets,
        total: dets.length,
        summary: f.summary || buildSummary(dets),
        inferenceMs: f.inference_ms != null ? f.inference_ms : null
      };
    });

    var sm = raw.summary || {};
    var counts = sm.counts || {};
    if (!Object.keys(counts).length) {
      frames.forEach(function (f) {
        f.detections.forEach(function (d) {
          counts[d.class_name] = (counts[d.class_name] || 0) + 1;
        });
      });
    }

    return {
      video: {
        name: v.name || '',
        url: resolveImageUrl(v.url || ''),
        width: toNumber(v.width),
        height: toNumber(v.height),
        duration: v.duration != null ? toNumber(v.duration, null) : null,
        fps: toNumber(v.fps),
        frameCount: toNumber(v.frame_count),
        sampleFps: toNumber(v.sample_fps),
        frameStep: toNumber(v.frame_step),
        bytes: v.bytes || 0
      },
      frames: frames,
      summary: {
        sampled: toNumber(sm.total_sampled_frames, frames.length),
        framesWithTargets: toNumber(sm.frames_with_targets, 0),
        framesWithoutTargets: toNumber(sm.frames_without_targets, 0),
        maxObjects: toNumber(sm.max_objects_per_frame, 0),
        avgObjects: toNumber(sm.avg_objects_per_frame, 0),
        totalDetections: toNumber(sm.total_detections, 0),
        counts: counts,
        coveredUntil: toNumber(sm.covered_until, 0),
        truncated: !!sm.truncated
      },
      recordId: raw.record_id != null ? raw.record_id : null,
      createdAt: raw.created_at || null,
      inferenceMs: raw.inference_ms != null ? raw.inference_ms : null,
      elapsedMs: raw.elapsed_ms != null ? raw.elapsed_ms : null,
      model: raw.model || ''
    };
  }

  /** 归一化视频历史列表（不含逐帧明细） */
  function normalizeVideoHistory(raw) {
    var items = raw.items || raw.records || [];
    if (!Array.isArray(items)) items = [];
    return items.map(function (it) {
      return {
        id: it.id,
        videoName: it.video_name || '',
        videoUrl: resolveImageUrl(it.video_url || ''),
        cover: resolveImageUrl(it.cover || ''),
        createdAt: it.created_at || '',
        duration: it.duration != null ? it.duration : null,
        sampled: it.sampled_frames != null ? it.sampled_frames : 0,
        totalDetections: (it.summary && it.summary.total_detections) || 0
      };
    });
  }

  function normalizeHistory(raw) {    var items = raw.items || raw.records || raw.history || raw.data || raw.results;
    if (items && !Array.isArray(items) && Array.isArray(items.items)) items = items.items;
    if (!Array.isArray(items)) items = [];

    return items.map(function (it, idx) {
      // 注意：[] 是合法的「本次未检测到目标」，null 才表示接口没有返回 detections 字段。
      var dets = Array.isArray(it.detections) ? it.detections
        : (Array.isArray(it.result && it.result.detections) ? it.result.detections : null);
      var url = resolveImageUrl(it.image_url || it.imageUrl || it.image_path || it.image || it.path || '');
      return {
        id: it.id != null ? it.id : (it.record_id != null ? it.record_id : idx),
        imageUrl: url,
        createdAt: it.created_at || it.createdAt || it.timestamp || it.time || '',
        detections: dets,
        total: it.total != null
          ? it.total
          : (it.summary && it.summary.total != null ? it.summary.total : (dets ? dets.length : 0)),
        summary: it.summary || null
      };
    });
  }

  function ApiClient() {}

  ApiClient.prototype.detect = function (file, externalSignal) {
    var form = new FormData();
    form.append(cfg.UPLOAD_FIELD, file, file.name || 'upload.jpg');

    var ctrl = new AbortController();
    var timedOut = false;
    var timer = setTimeout(function () {
      timedOut = true;
      ctrl.abort();
    }, cfg.REQUEST_TIMEOUT);

    return fetch(url(cfg.DETECT_PATH), {
      method: 'POST',
      body: form,
      signal: mergeSignals(ctrl.signal, externalSignal)
    }).then(function (res) {
      if (!res.ok) {
        // 先读后端的中文 message，再抛；避免 400/413/500 的真实原因被 "HTTP xxx" 盖住
        var fallback = '检测接口返回 HTTP ' + res.status +
          (res.status === 413 ? '（图片超过后端大小限制）' : (res.status === 400 ? '（请求参数有误）' : ''));
        return readErrorMessage(res, fallback).then(function (err) { throw err; });
      }
      return res.json();
    }).then(function (raw) {
      if (raw && raw.success === false) {
        throw new Error(raw.message || raw.error || '后端返回失败');
      }
      var data = normalizeDetect(raw || {});
      if (!data.detections.length) {
        // 不是错误，只是这一张图没检出目标，交给 UI 提示
        data.empty = true;
      }
      return data;
    }).catch(function (err) {
      if (err && err.name === 'AbortError') {
        if (timedOut) {
          var e = new Error('推理超时（' + Math.round(cfg.REQUEST_TIMEOUT / 1000) + 's），请确认后端已加载模型');
          e.name = 'TimeoutError';
          throw e;
        }
        // 业务侧主动取消（换图/清空）：原样抛出，由调用方按请求序号静默丢弃
        throw err;
      }
      throw err;
    }).finally(function () {
      clearTimeout(timer);
    });
  };

  /**
   * 视频抽帧检测
   * options: { sampleFps, maxFrames, startTime, endTime, timeout }
   * 视频要抽帧逐张推理，默认超时比图片长得多（cfg.VIDEO_TIMEOUT）
   */
  ApiClient.prototype.detectVideo = function (file, options, externalSignal) {
    var opts = options || {};
    var form = new FormData();
    form.append(cfg.VIDEO_FIELD, file, file.name || 'upload.mp4');
    if (opts.sampleFps) form.append('sample_fps', String(opts.sampleFps));
    if (opts.maxFrames) form.append('max_frames', String(opts.maxFrames));
    if (opts.startTime != null) form.append('start_time', String(opts.startTime));
    if (opts.endTime != null) form.append('end_time', String(opts.endTime));

    var timeout = opts.timeout || cfg.VIDEO_TIMEOUT;
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      var settled = false;
      var timedOut = false;
      var timer = null;

      function cleanup() {
        if (timer) { clearTimeout(timer); timer = null; }
        if (externalSignal) externalSignal.removeEventListener('abort', onExternalAbort);
      }
      function makeAbortError() {
        var err = new Error('视频检测已取消');
        err.name = 'AbortError';
        return err;
      }
      function onExternalAbort() {
        try { xhr.abort(); } catch (e) { /* 忽略 */ }
      }
      function finishReject(err) {
        if (settled) return;
        settled = true;
        cleanup();
        reject(err);
      }
      function finishResolve(value) {
        if (settled) return;
        settled = true;
        cleanup();
        resolve(value);
      }

      if (externalSignal && externalSignal.aborted) {
        reject(makeAbortError());
        return;
      }
      xhr.open('POST', url(cfg.VIDEO_DETECT_PATH), true);
      if (externalSignal) externalSignal.addEventListener('abort', onExternalAbort, { once: true });
      timer = setTimeout(function () {
        timedOut = true;
        try { xhr.abort(); } catch (e) { /* 忽略 */ }
      }, timeout);

      if (xhr.upload) {
        if (typeof opts.onUploadProgress === 'function') {
          xhr.upload.onprogress = function (evt) {
            if (evt.lengthComputable) opts.onUploadProgress(evt.loaded, evt.total);
          };
        }
        xhr.upload.onload = function () {
          if (typeof opts.onStage === 'function') opts.onStage('sampling');
        };
      }

      xhr.onload = function () {
        if (settled) return;
        if (xhr.status >= 200 && xhr.status < 300) {
          var raw;
          try {
            raw = JSON.parse(xhr.responseText || '{}');
          } catch (e) {
            finishReject(new Error('后端返回的视频结果不是合法 JSON'));
            return;
          }
          if (raw && raw.success === false) {
            var failed = new Error(raw.message || raw.error || '后端返回失败');
            failed.status = xhr.status;
            finishReject(failed);
            return;
          }
          if (typeof opts.onStage === 'function') opts.onStage('finalizing');
          try {
            var data = normalizeVideo(raw || {});
            if (!data.frames.length) data.empty = true;
            finishResolve(data);
          } catch (e) {
            finishReject(e);
          }
          return;
        }
        var fallback = '视频检测接口返回 HTTP ' + xhr.status;
        finishReject(makeHttpError(xhr.status, xhr.responseText || '', fallback, 'video'));
      };
      xhr.onerror = function () {
        if (settled) return;
        var err = new Error('无法连接后端，请确认 Flask 服务已启动');
        err.code = 'NETWORK';
        finishReject(err);
      };
      xhr.onabort = function () {
        if (settled) return;
        if (timedOut) {
          var err = new Error('视频检测超时（' + Math.round(timeout / 1000) + 's）：可把「最多帧数」调小，或缩短视频再试');
          err.name = 'TimeoutError';
          finishReject(err);
        } else {
          finishReject(makeAbortError());
        }
      };

      if (typeof opts.onStage === 'function') {
        opts.onStage('uploading', { loaded: 0, total: file.size || 0 });
      }
      try {
        xhr.send(form);
      } catch (e) {
        finishReject(e);
      }
    });
  };

  /** 最近视频检测列表 */
  ApiClient.prototype.videoHistory = function (limit) {
    var n = limit || cfg.VIDEO_HISTORY_LIMIT;
    return withTimeout(function (signal) {
      return fetch(url(cfg.VIDEO_HISTORY_PATH) + '?limit=' + n, { signal: signal });
    }, 15000).then(function (res) {
      if (!res.ok) {
        return readErrorMessage(res, '视频历史接口返回 HTTP ' + res.status, 'video')
          .then(function (err) { throw err; });
      }
      return res.json();
    }).then(normalizeVideoHistory);
  };

  /** 单条视频检测详情（含逐帧结果，用于从历史里回看） */
  ApiClient.prototype.videoRecord = function (id) {
    return withTimeout(function (signal) {
      return fetch(url(cfg.VIDEO_RECORD_PATH) + '/' + encodeURIComponent(id), { signal: signal });
    }, 20000).then(function (res) {
      if (!res.ok) {
        return readErrorMessage(res, '视频详情返回 HTTP ' + res.status, 'video')
          .then(function (err) { throw err; });
      }
      return res.json();
    }).then(function (raw) {
      if (raw && raw.success === false) {
        throw new Error(raw.message || raw.error || '后端返回失败');
      }
      var item = (raw && raw.item) || {};
      // 详情接口的字段是扁平结构：name/url 在 item 上，帧在 item.frames 里
      return normalizeVideo({
        video: {
          name: item.video_name,
          url: item.video_url,
          width: item.width,
          height: item.height,
          duration: item.duration,
          fps: item.fps,
          frame_count: item.frame_count,
          sample_fps: (item.summary && item.summary.sample_fps) || 0,
          frame_step: (item.summary && item.summary.frame_step) || 0
        },
        frames: item.frames || [],
        summary: item.summary || {},
        record_id: item.id,
        created_at: item.created_at,
        inference_ms: item.inference_ms,
        elapsed_ms: item.elapsed_ms,
        model: item.model
      });
    });
  };

  ApiClient.prototype.history = function (limit) {    var n = limit || cfg.HISTORY_LIMIT;
    return withTimeout(function (signal) {
      return fetch(url(cfg.HISTORY_PATH) + '?limit=' + n, { signal: signal });
    }, 15000).then(function (res) {
      if (!res.ok) {
        return readErrorMessage(res, '历史接口返回 HTTP ' + res.status)
          .then(function (err) { throw err; });
      }
      return res.json();
    }).then(normalizeHistory);
  };

  /**
   * 连通性探测：返回状态码和响应 JSON。
   * 不只会判断「服务在不在」，还让页面读取 video.supported 等能力字段，
   * 避免旧后端返回 200 但实际没有视频接口时，页面仍误显示「全部正常」。
   */
  ApiClient.prototype.health = function () {
    return withTimeout(function (signal) {
      return fetch(url(cfg.HEALTH_PATH), { signal: signal, cache: 'no-store' });
    }, 5000).then(function (res) {
      return res.text().then(function (text) {
        var body = null;
        if (text) {
          try { body = JSON.parse(text); } catch (e) { body = null; }
        }
        return { httpStatus: res.status, ok: res.ok, data: body };
      });
    });
  };

  /** 删除单条图片历史 */
  ApiClient.prototype.deleteRecord = function (id) {
    return deleteResource(url(cfg.RECORD_PATH) + '/' + encodeURIComponent(id), '图片历史');
  };

  /** 删除单条视频历史 */
  ApiClient.prototype.deleteVideo = function (id) {
    return deleteResource(url(cfg.VIDEO_RECORD_PATH) + '/' + encodeURIComponent(id), '视频历史');
  };

  function deleteResource(target, label) {
    return withTimeout(function (signal) {
      return fetch(target, { method: 'DELETE', signal: signal });
    }, 15000).then(function (res) {
      if (!res.ok) {
        return readErrorMessage(res, label + '删除接口返回 HTTP ' + res.status)
          .then(function (err) { throw err; });
      }
      return res.json().catch(function () { return { success: true }; });
    }).then(function (raw) {
      if (raw && raw.success === false) throw new Error(raw.message || (label + '删除失败'));
      return raw;
    }).catch(function (err) {
      if (err && err.name === 'TypeError') {
        var e = new Error('无法连接后端，请确认 Flask 服务已启动');
        e.code = 'NETWORK';
        throw e;
      }
      throw err;
    });
  }

  window.ApiClient = ApiClient;
  window.ApiNormalize = {
    detect: normalizeDetect,
    video: normalizeVideo,
    videoHistory: normalizeVideoHistory,
    history: normalizeHistory,
    resolveImageUrl: resolveImageUrl
  };
})();
