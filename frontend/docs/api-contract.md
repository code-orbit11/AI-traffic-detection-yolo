# 接口约定（前端 ↔ 后端）

> 用途：C（前端）与 B（后端）对齐字段、E（联调）排错时对照。
> 前端已对结构做容错，但**以本约定为准**可以省掉 90% 的联调时间。

---

## 1. 检测接口

### 请求

```
POST /api/detect
Content-Type: multipart/form-data
```

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `image` | file | 是 | 单张图片，JPG / PNG / WEBP / BMP，≤ 10MB |

前端实现：`js/api.js` 的 `ApiClient.detect()`，字段名取自 `js/config.js` 的 `UPLOAD_FIELD`（默认 `image`）。
若后端用的是 `file`，改配置即可，不用动逻辑。

### 成功响应

```json
{
  "success": true,
  "record_id": 12,
  "created_at": "2026-12-14 21:05:12",
  "image": { "width": 2047, "height": 1152 },
  "inference_ms": 38.6,
  "detections": [
    { "class_id": 0, "class_name": "机动车", "confidence": 0.942, "bbox": [4, 646, 690, 1150] },
    { "class_id": 2, "class_name": "行人",   "confidence": 0.901, "bbox": [1012, 976, 1098, 1152] }
  ],
  "summary": {
    "total": 2,
    "counts": { "机动车": 1, "行人": 1 },
    "avg_confidence": { "机动车": 0.942, "行人": 0.901 }
  }
}
```

| 字段 | 说明 |
| --- | --- |
| `detections[].class_name` | 类别名，中文（机动车/非机动车/行人/红灯/黄灯/绿灯/交通灯关闭）或英文均可 |
| `detections[].class_id` | 0~6，顺序与 `data.yaml` 一致；`class_name` 缺失时前端用它兜底 |
| `detections[].confidence` | 0~1 的浮点数 |
| `detections[].bbox` | `[x1, y1, x2, y2]`，**原图像素坐标**（左上/右下），不是归一化值 |
| `summary` | 可选。缺了前端会自己按 `detections` 统计，不影响显示 |
| `inference_ms` | 可选。有就显示在图片下方，便于报告里写"推理延迟" |
| `record_id` | 可选。有就显示"记录 #12"，并用于历史列表去重 |
| `image_url` | **建议返回**。本次图片的持久化地址（如 `/uploads/20261215_101500.jpg`）。历史缩略图与回看都用它；可以是相对路径，前端与 `/api/history` 一样用 `ApiNormalize.resolveImageUrl()` 拼上 `API_BASE`。不返回时前端会改为重新请求 `/api/history` 刷新列表，否则只能拿本地 `blob:` 地址——那个地址在换图/清空时就被浏览器释放了，缩略图必然失效 |

### 失败响应

```json
{ "success": false, "message": "图片格式不支持" }
```

HTTP 状态码按语义给：`400` 参数错误、`413` 文件过大、`500` 推理异常。
前端会把 `message` 直接弹在底部提示条里，所以**文字尽量写给用户看**（"请上传 JPG/PNG 图片"比 "invalid mime" 有用）。

### 前端容错范围（后端不必刻意迁就，但知道这些能少改代码）

| 情况 | 前端行为 |
| --- | --- |
| 返回字段叫 `objects` / `results` / `data` | 自动识别为检测列表 |
| 置信度叫 `score` / `conf` | 自动识别 |
| 框写成 `{x, y, w, h}` 或 `x1,y1,x2,y2` 平铺 | 自动转换 |
| 框是 0~1 归一化坐标 | 自动按原图尺寸放大 |
| 类别名是英文（`car` / `pedestrian` / `red_light`…，以及 `best.pt` 的 `Motor Vehicle` / `Non_motorized Vehicle` / `Traffic Light-Red Light` 等） | 按别名表归一到中文 7 类，颜色统计都不乱；包含匹配取最长命中，`Non_motorized Vehicle` 不会误判成机动车 |
| 该图没有目标 | 显示"未检测到目标"提示，不算错误 |

---

## 2. 历史记录接口

### 请求

```
GET /api/history?limit=10
```

### 响应

```json
{
  "success": true,
  "items": [
    {
      "id": 12,
      "image_url": "/uploads/20261214_210512.jpg",
      "created_at": "2026-12-14 21:05:12",
      "total": 2,
      "detections": [
        { "class_id": 0, "class_name": "机动车", "confidence": 0.942, "bbox": [4, 646, 690, 1150] }
      ]
    }
  ]
}
```

要点：

1. `image_url` 可以是相对路径（`/uploads/x.jpg`），前端会拼上 `API_BASE`（与 `/api/detect` 共用 `ApiNormalize.resolveImageUrl()`）；也可以是完整 URL；
2. **建议把 `detections` 一起返回**。前端点历史记录时会直接重画，不必再跑一次推理；
   如果不返回，前端只能显示图片并提示"该记录缺少检测结果"——这是 E 联调时最常见的缺口；
3. 列表按时间倒序，前端默认只取前 10 条；
4. 图片目录建议由 Flask 通过 `/uploads/<name>` 静态托管，前端 `<img>` 直接引用。

---

## 3. 跨域（CORS）与图片导出

前后端分端口部署（页面 `:5174`、Flask `:5000`）时，有两个东西会受跨域限制：

1. **接口请求**：需要 Flask 返回 CORS 头，否则浏览器直接拦掉 fetch。
   ```python
   # pip install flask-cors
   from flask_cors import CORS
   CORS(app)                                    # 或 CORS(app, resources={r"/api/*": {"origins": "*"}})
   ```
2. **图片与 canvas 导出**：`/uploads/<name>` 里的图会被画到 canvas 上，浏览器只要发现图片是跨域来的，
   就把画布标记为"被污染"，`toDataURL()` 抛 `SecurityError`，导出直接失败。
   - 前端处理：对跨域图片自动加 `crossorigin="anonymous"`，并且**在服务端返回 CORS 头时**才能正常导出；
   - 服务端需要：`/uploads` 也要带回 `Access-Control-Allow-Origin: *`（静态目录同样要覆盖，不只是 `/api`）；
   - 若服务端没配，前端会自动降级（图照常显示、框照常画），点击导出时提示"跨域未开 CORS"，不会白屏。

**最省事的方案**：让 Flask 直接托管 `frontend/` 目录（同域部署），上面两类问题一起消失：

```python
app = Flask(__name__, static_folder='../frontend', static_url_path='')

@app.route('/')
def index():
    return app.send_static_file('index.html')
```

## 4. 健康检查（可选）

```
GET /api/health
→ 200 { "status": "ok", "model": "yolov8n.pt" }
```

前端用它显示右上角"接口已连接"胶囊。没实现也不影响，任何 HTTP 响应都会被判定为"服务在跑"（404 不算断连）。

---

## 5. 联调自测命令

```bash
# 1. 检测接口
curl -X POST http://127.0.0.1:5000/api/detect -F "image=@test.jpg"

# 2. 历史接口
curl http://127.0.0.1:5000/api/history?limit=5

# 3. 健康检查
curl http://127.0.0.1:5000/api/health
```

Windows PowerShell 里 `curl` 是 `Invoke-WebRequest` 的别名，建议显式用 `curl.exe`：

```powershell
curl.exe -X POST http://127.0.0.1:5000/api/detect -F "image=@E:\aihomework\test.jpg"
```

---

## 6. 前后端联调顺序建议（E 用）

1. 先只验接口：`curl` 拿到合法 JSON → 说明后端通了；
2. 前端用 `?api=http://127.0.0.1:5000` 打开，上传同一张图 → 看框是否出现；
3. 框出现了但位置偏 → 检查 `bbox` 是像素坐标还是归一化坐标、是否是 `[x,y,w,h]`；
4. 统计数字和框数量不一致 → 看 `summary` 是否与 `detections` 对不上（前端以画面为准，`summary` 只作参考）；
5. 历史点不进去 → 看 `/api/history` 是否带 `detections` 与 `image_url`。
---

## 7. 视频抽帧检测接口（2026-12-23 新增）

> 这一节与后端 `docs/api.md` 的「1.1 视频抽帧检测接口」对应，字段以那边为准；这里只列前端要用的部分。

### 请求

```
POST /api/detect_video
Content-Type: multipart/form-data
```

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `video` | file | 是 | MP4 / AVI / MOV / MKV / WEBM / M4V / MPG / MPEG，默认 ≤ 200MB |
| `sample_fps` | number | 否 | 每秒抽几帧，默认 1，上限 5 |
| `max_frames` | number | 否 | 最多检测多少帧，默认 30，上限 120 |
| `start_time` / `end_time` | number | 否 | 只处理这段区间（秒） |

前端实现：`js/api.js` 的 `ApiClient.detectVideo()`，字段名与默认值取自 `js/config.js`（`VIDEO_FIELD`、`VIDEO_SAMPLE_FPS`、`VIDEO_MAX_FRAMES`、`VIDEO_TIMEOUT`）。

### 成功响应（省略中间帧）

```json
{
  "success": true,
  "record_id": 3,
  "video": {
    "name": "20261223_201056_6d8fbbf1.mp4",
    "url": "/media/videos/20261223_201056_6d8fbbf1.mp4",
    "width": 1280, "height": 720, "fps": 10.0, "frame_count": 40,
    "duration": 4.0, "sample_fps": 1.0, "frame_step": 10
  },
  "frames": [
    {
      "index": 0,
      "frame_index": 0,
      "timestamp": 0.0,
      "time_label": "00:00",
      "image_url": "/media/frames/20261223_201056_6d8fbbf1/frame_0001.jpg",
      "width": 1280, "height": 720,
      "detections": [
        { "class_id": 0, "class_name": "Motor Vehicle", "confidence": 0.9021, "bbox": [318, 402, 486, 512] }
      ],
      "summary": { "total": 41, "counts": { "Motor Vehicle": 33 }, "avg_confidence": { "Motor Vehicle": 0.627 } },
      "inference_ms": 195.7
    }
  ],
  "summary": {
    "total_sampled_frames": 4, "frames_with_targets": 4, "frames_without_targets": 0,
    "max_objects_per_frame": 49, "avg_objects_per_frame": 45.25, "total_detections": 181,
    "counts": { "Motor Vehicle": 134, "Non_motorized Vehicle": 19, "Pedestrian": 28 },
    "covered_until": 3.0, "sample_fps": 1.0, "frame_step": 10, "truncated": false
  },
  "model": "best.pt",
  "inference_ms": 568.1,
  "elapsed_ms": 726.4
}
```

要点：

- `frames[].detections` 与单图接口**结构完全一致**，`bbox` 是原视频像素坐标，画框直接复用 `DetectionRenderer`；
- `frames[].image_url` 是已落盘的抽帧图，可直接当时间轴缩略图，不用再从视频里截；
- 前端用 `frames[].timestamp` 和 `video.url` 做联动（点缩略图 → `video.currentTime = timestamp`）；
- `summary.counts` 的键是类名，和单图接口一样会跟着权重变。

### 历史接口

```
GET    /api/video/history?limit=5   → { success, items: [ { id, video_name, video_url, cover, duration, fps, frame_count, sampled_frames, summary, created_at } ] }
GET    /api/videos/<id>             → { success, item: { ...同上, frames: [...] } }
DELETE /api/videos/<id>             → { success, deleted: <id> }
```

列表不带 `frames`（避免响应过大），点某条回看时再请求详情。
`/media/frames/...`、`/media/videos/...` 是静态路由，和 `/uploads/...` 一样会带 CORS 头。
