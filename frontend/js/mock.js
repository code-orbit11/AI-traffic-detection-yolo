/**
 * 离线演示数据（假 JSON）
 * -----------------------------------------------------------
 * 用途（对应分工「第1–3天：不等后端，用一段手写的假 JSON 把 Canvas 画框逻辑调通」）：
 * · 后端没起、接口 404、或者答辩现场网络/服务出问题时，打开「离线演示」开关，
 *   页面用这份数据完整跑通「预览 → 画框 → 统计」流程，不会开天窗。
 * · 数据坐标是相对原图（2047×1152）的像素坐标，和真实接口完全同一套格式。
 *
 * 数据来源优先级：
 *   1. 优先 fetch assets/demo/mock-response.json（和接口样例报文保持同一份，避免两处维护）
 *   2. 用 file:// 直接双击打开时 fetch 会被 CORS 拦，回退到下面的内联兜底数据
 */
(function () {
  var DEMO_IMAGE = 'assets/demo/demo-traffic.jpg';

  // 内联兜底：3 个目标即可验证画框与缩放（分工文档要求 2–3 个框先调通）
  var FALLBACK = {
    success: true,
    image: { width: 2047, height: 1152 },
    inference_ms: 38.6,
    detections: [
      { class_id: 0, class_name: '机动车', confidence: 0.942, bbox: [4, 646, 690, 1150] },
      { class_id: 2, class_name: '行人', confidence: 0.883, bbox: [1012, 976, 1098, 1152] },
      { class_id: 3, class_name: '红灯', confidence: 0.771, bbox: [296, 412, 348, 476] }
    ]
  };

  var cache = null;

  function loadPayload() {
    if (cache) return Promise.resolve(cache);
    return fetch('assets/demo/mock-response.json', { cache: 'no-store' })
      .then(function (res) {
        if (!res.ok) throw new Error('mock json ' + res.status);
        return res.json();
      })
      .then(function (json) {
        cache = json;
        return json;
      })
      .catch(function () {
        // file:// 或文件缺失时的兜底，保证演示永远可用
        cache = FALLBACK;
        return FALLBACK;
      });
  }

  window.MockData = {
    demoImage: DEMO_IMAGE,
    loadPayload: loadPayload,
    history: function () {
      var now = Date.now();
      function t(minAgo) {
        var d = new Date(now - minAgo * 60000);
        function p(n) { return (n < 10 ? '0' : '') + n; }
        return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' +
          p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
      }
      return [
        { id: 3, image_url: DEMO_IMAGE, created_at: t(2), total: 12 },
        { id: 2, image_url: DEMO_IMAGE, created_at: t(76), total: 10 },
        { id: 1, image_url: DEMO_IMAGE, created_at: t(184), total: 8 }
      ];
    },
    /** 模拟推理延迟，让「加载状态」在演示时也能看见 */
    delay: function (ms) {
      return new Promise(function (resolve) { setTimeout(resolve, ms || 700); });
    }
  };
})();