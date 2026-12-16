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
   * 读取错误响应体里的提示文案。
   * 接口约定是 4xx/5xx 返回 {success:false, message:"..."}，
   * 直接抛 "HTTP 400" 会把后端给用户看的中文提示丢掉，这里先解析再抛。
   */
  function readErrorMessage(res, fallback) {
    return res.text().then(function (text) {
      var msg = '';
      if (text) {
        try {
          var body = JSON.parse(text);
          msg = body && (body.message || body.msg || body.error);
        } catch (e) {
          // 不是 JSON（例如 Flask 默认 HTML 错误页）：剥掉标签取一小段可读文本
          msg = text.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 120);
        }
      }
      var err = new Error(msg || fallback);
      err.status = res.status;
      return err;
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

  function normalizeHistory(raw) {
    var items = raw.items || raw.records || raw.history || raw.data || raw.results;
    if (items && !Array.isArray(items) && Array.isArray(items.items)) items = items.items;
    if (!Array.isArray(items)) items = [];

    return items.map(function (it, idx) {
      var dets = Array.isArray(it.detections) ? it.detections
        : (Array.isArray(it.result && it.result.detections) ? it.result.detections : []);
      var url = resolveImageUrl(it.image_url || it.imageUrl || it.image_path || it.image || it.path || '');
      return {
        id: it.id != null ? it.id : (it.record_id != null ? it.record_id : idx),
        imageUrl: url,
        createdAt: it.created_at || it.createdAt || it.timestamp || it.time || '',
        detections: dets,
        total: it.total != null ? it.total : (it.summary && it.summary.total) || dets.length,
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

  ApiClient.prototype.history = function (limit) {
    var n = limit || cfg.HISTORY_LIMIT;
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
   * 连通性探测：只要拿到了 HTTP 响应就说明服务在跑。
   * 返回状态码，404 表示「服务在、但没实现 /api/health」，不应误判为断连。
   */
  ApiClient.prototype.health = function () {
    return withTimeout(function (signal) {
      return fetch(url(cfg.HEALTH_PATH), { signal: signal, cache: 'no-store' });
    }, 5000).then(function (res) {
      return res.status;
    });
  };

  window.ApiClient = ApiClient;
  window.ApiNormalize = { detect: normalizeDetect, history: normalizeHistory, resolveImageUrl: resolveImageUrl };
})();