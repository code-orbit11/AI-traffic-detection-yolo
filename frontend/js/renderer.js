/**
 * DetectionRenderer —— Canvas 画框核心（任务C最关键的模块）
 * ===========================================================
 * 解决的唯一难题：图片被 CSS 缩放后，框必须跟着按同一比例缩放。
 *
 * 实现思路（答辩可直接讲）：
 * 1. <img> 用 max-width:100% 自适应容器宽度，所以它的「显示尺寸」和
 *    「原始像素尺寸」(naturalWidth/naturalHeight) 通常不相等；
 * 2. 画布 canvas 绝对定位盖在 img 上方，CSS 尺寸固定为 100%×100%，
 *    即画布的「显示尺寸」永远等于 img 的显示尺寸；
 * 3. 每次渲染读取 img.getBoundingClientRect() 得到实时显示尺寸，
 *    再按 devicePixelRatio 设置 canvas 的位图尺寸（防模糊），
 *    然后 ctx.setTransform(dpr,0,0,dpr,0,0)，之后所有绘制都用 CSS 像素坐标；
 * 4. 坐标换算：sx = 显示宽 / 原图宽，sy = 显示高 / 原图高，
 *    框的 x* sx、y* sy，就把「原图像素坐标」映射到「显示坐标」；
 * 5. 窗口缩放 / 侧边栏收起导致容器变化时，ResizeObserver 触发重绘，
 *    框永远贴在目标上，不会偏移。
 *
 * 注意：canvas 的 CSS 尺寸不能手动设置，必须由 CSS 100% 决定，
 *       否则会和 JS 计算的位图尺寸打架，造成 2 倍/0.5 倍错位。
 */
(function () {
  var MIN_LINE = 2;
  var MAX_LINE = 6;

  function clamp(v, min, max) { return Math.min(Math.max(v, min), max); }

  function DetectionRenderer(imageEl, canvasEl) {
    this.img = imageEl;
    this.canvas = canvasEl;
    this.ctx = canvasEl.getContext('2d');
    this.detections = [];   // 原始检测结果（未过滤）
    this.visible = [];      // 当前实际绘制的目标
    this.hidden = {};       // 被图例隐藏的类别 key
    this.threshold = 0;
    this.onRendered = null; // 渲染完成回调（用于更新统计数字）
    this.dpr = Math.min(window.devicePixelRatio || 1, 2);

    var self = this;
    this.img.addEventListener('load', function () { self.render(); });
    window.addEventListener('resize', function () { self.render(); });
    if (window.ResizeObserver) {
      // 容器宽度变化（窗口缩放、分栏变化）时重绘，避免框错位
      this._ro = new ResizeObserver(function () { self.render(); });
      this._ro.observe(this.img);
    }
  }

  DetectionRenderer.prototype.setData = function (detections) {
    this.detections = Array.isArray(detections) ? detections : [];
    this.render();
  };

  DetectionRenderer.prototype.setThreshold = function (v) {
    this.threshold = Number(v) || 0;
    this.render();
  };

  DetectionRenderer.prototype.toggleClass = function (key, forceHide) {
    if (forceHide === true) { this.hidden[key] = true; }
    else if (forceHide === false) { delete this.hidden[key]; }
    else if (this.hidden[key]) { delete this.hidden[key]; }
    else { this.hidden[key] = true; }
    this.render();
  };

  DetectionRenderer.prototype.isHidden = function (key) { return !!this.hidden[key]; };

  DetectionRenderer.prototype.clear = function () {
    this.detections = [];
    this.visible = [];
    this.ctx.setTransform(1, 0, 0, 1, 0, 0);
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    if (this.onRendered) this.onRendered([]);
  };

  /** 把各种可能的 bbox 写法统一成原图像素坐标 [x1,y1,x2,y2] */
  DetectionRenderer.prototype.normalizeBox = function (det, natW, natH) {
    var b = det.bbox || det.box || det.xyxy;
    var x1, y1, x2, y2;

    if (Array.isArray(b) && b.length >= 4) {
      x1 = +b[0]; y1 = +b[1]; x2 = +b[2]; y2 = +b[3];
    } else if (b && typeof b === 'object') {
      if (b.x1 != null) {
        x1 = +b.x1; y1 = +b.y1; x2 = +b.x2; y2 = +b.y2;
      } else if (b.x != null) {
        x1 = +b.x; y1 = +b.y; x2 = x1 + (+b.w || 0); y2 = y1 + (+b.h || 0);
      }
    }
    // 兼容后端直接平铺 x1/y1/x2/y2 的情况
    if (x1 == null && det.x1 != null) {
      x1 = +det.x1; y1 = +det.y1; x2 = +det.x2; y2 = +det.y2;
    }
    if (x1 == null) { return null; }

    // 归一化坐标（0~1）自动识别：后端返回相对坐标也能正常画
    if (Math.max(x1, y1, x2, y2) <= 1.001 && natW > 1) {
      x1 *= natW; x2 *= natW; y1 *= natH; y2 *= natH;
    }
    // 允许传成 [x, y, w, h]（w/h 为较小的正值时）——仅当 x2 <= x1 时纠正
    if (x2 <= x1 || y2 <= y1) {
      x2 = x1 + Math.abs(x2 - x1 || 0);
      y2 = y1 + Math.abs(y2 - y1 || 0);
    }
    // 裁到图像范围内
    x1 = clamp(x1, 0, natW); x2 = clamp(x2, 0, natW);
    y1 = clamp(y1, 0, natH); y2 = clamp(y2, 0, natH);

    if (x2 - x1 < 2 || y2 - y1 < 2) { return null; }
    return [x1, y1, x2, y2];
  };

  /** 过滤：阈值 + 图例隐藏 */
  DetectionRenderer.prototype.filter = function () {
    var self = this;
    var out = [];
    this.detections.forEach(function (d) {
      var cls = window.TrafficClasses.resolve(d);
      var conf = Number(d.confidence != null ? d.confidence : (d.score != null ? d.score : d.conf));
      if (isNaN(conf)) conf = 0;
      if (conf < self.threshold - 1e-9) return;
      if (self.hidden[cls.id]) return;
      out.push({ det: d, cls: cls, conf: conf });
    });
    return out;
  };

  DetectionRenderer.prototype.render = function () {
    var img = this.img;
    if (!img || !img.complete || !img.naturalWidth) return;

    var cssW = img.clientWidth;
    var cssH = img.clientHeight;
    if (!cssW || !cssH) return;

    var dpr = this.dpr;
    var bmpW = Math.round(cssW * dpr);
    var bmpH = Math.round(cssH * dpr);
    if (this.canvas.width !== bmpW) this.canvas.width = bmpW;
    if (this.canvas.height !== bmpH) this.canvas.height = bmpH;

    var ctx = this.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);   // 之后按 CSS 像素作图
    ctx.clearRect(0, 0, cssW, cssH);

    var natW = img.naturalWidth;
    var natH = img.naturalHeight;
    var sx = cssW / natW;
    var sy = cssH / natH;

    this.visible = this.filter();
    var items = [];
    for (var i = 0; i < this.visible.length; i++) {
      var it = this.visible[i];
      var box = this.normalizeBox(it.det, natW, natH);
      if (!box) continue;
      items.push({ box: box, cls: it.cls, conf: it.conf });
    }

    this._paint(ctx, items, sx, sy, cssW, cssH);

    if (this.onRendered) this.onRendered(items);
    return items;
  };

  /** 实际绘制：CSS 像素坐标系下作图 */
  DetectionRenderer.prototype._paint = function (ctx, items, sx, sy, viewW, viewH) {
    var lineW = clamp(viewW / 260, MIN_LINE, MAX_LINE);
    var fontPx = clamp(viewW / 58, 11, 17);
    var placed = [];        // 已占用的标签矩形，用于避让（密集场景不糊成一团）

    ctx.lineJoin = 'round';
    ctx.textBaseline = 'middle';

    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      var b = it.box;
      var x = b[0] * sx;
      var y = b[1] * sy;
      var w = (b[2] - b[0]) * sx;
      var h = (b[3] - b[1]) * sy;
      var color = it.cls.color;

      // --- 框 ---
      ctx.strokeStyle = color;
      ctx.lineWidth = lineW;
      // 小目标框内再补一层浅色外发光，避免细框在复杂路面上看不清
      ctx.shadowColor = 'rgba(0,0,0,0.45)';
      ctx.shadowBlur = lineW * 1.4;
      ctx.strokeRect(x + lineW / 2, y + lineW / 2, Math.max(w - lineW, 1), Math.max(h - lineW, 1));
      ctx.shadowBlur = 0;
      ctx.shadowColor = 'transparent';

      // --- 标签：类别 + 置信度 ---
      var text = it.cls.zh + ' ' + (it.conf * 100).toFixed(1) + '%';
      ctx.font = '600 ' + fontPx + 'px "Segoe UI", "Microsoft YaHei", system-ui, sans-serif';
      var padX = fontPx * 0.5;
      var padY = fontPx * 0.32;
      var textW = ctx.measureText(text).width;
      var bgW = textW + padX * 2;
      var bgH = fontPx + padY * 2;

      var bgX = Math.min(x, Math.max(0, viewW - bgW - 1));   // 右侧越界就左移
      // 候选位置：框上方 → 框内顶部 → 框下方；都不行就退回框上方（密集场景）
      var candidates = [
        y - bgH - lineW * 0.5,
        y + lineW * 0.5,
        y + h + lineW * 0.5
      ];
      var bgY = candidates[0];
      for (var c = 0; c < candidates.length; c++) {
        var top = candidates[c];
        if (top < 0 || top + bgH > viewH) { continue; }
        if (!overlaps(placed, bgX, top, bgW, bgH)) { bgY = top; break; }
      }
      placed.push({ x: bgX, y: bgY, w: bgW, h: bgH });

      ctx.fillStyle = color;
      this._roundRect(ctx, bgX, bgY, bgW, bgH, Math.min(4, bgH / 3));
      ctx.fill();

      ctx.fillStyle = '#ffffff';
      ctx.fillText(text, bgX + padX, bgY + bgH / 2 + 0.5);
    }
  };

  /** 矩形相交判断（标签避让用） */
  function overlaps(list, x, y, w, h) {
    for (var i = 0; i < list.length; i++) {
      var r = list[i];
      if (x < r.x + r.w && x + w > r.x && y < r.y + r.h && y + h > r.y) return true;
    }
    return false;
  }

  DetectionRenderer.prototype._roundRect = function (ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r);
    ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  };

  /**
   * 导出「原图分辨率」的结果图（PNG）
   * 画布截图只能拿到显示尺寸，导出会糊；所以这里另起一块
   * naturalWidth × naturalHeight 的离屏画布重新绘制一遍。
   */
  DetectionRenderer.prototype.exportCanvas = function () {
    var img = this.img;
    if (!img || !img.naturalWidth) return null;
    var natW = img.naturalWidth;
    var natH = img.naturalHeight;

    var off = document.createElement('canvas');
    off.width = natW;
    off.height = natH;
    var ctx = off.getContext('2d');
    ctx.drawImage(img, 0, 0, natW, natH);

    var items = [];
    for (var i = 0; i < this.visible.length; i++) {
      var it = this.visible[i];
      var box = this.normalizeBox(it.det, natW, natH);
      if (box) items.push({ box: box, cls: it.cls, conf: it.conf });
    }
    this._paint(ctx, items, 1, 1, natW, natH);
    return off;
  };

  window.DetectionRenderer = DetectionRenderer;
})();