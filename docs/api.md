# 后端接口文档（任务 B）

> 一页讲完：请求格式、返回字段、错误码、联调命令。
> 前端实现见 `frontend/docs/api-contract.md`，两份内容一致；有冲突以本文为准（后端是实际实现的一方）。

服务默认地址：`http://127.0.0.1:5000`（`backend/app.py` 启动后同时托管 `frontend/`，前端 `API_BASE` 留空即可同域联调）。

---

## 1. 检测接口

```
POST /api/detect
Content-Type: multipart/form-data
```

| 表单字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `image` | file | 是 | 单张图片，`.jpg/.jpeg/.png/.webp/.bmp`，≤ 10MB。字段名写 `file` 也能兼容 |

**成功响应 200**

```json
{
  "success": true,
  "record_id": 12,
  "created_at": "2026-12-15 19:47:00",
  "image": { "width": 2047, "height": 1152, "filename": "20261215_194700_05dee4d9.jpg", "bytes": 3533766 },
  "image_url": "/uploads/20261215_194700_05dee4d9.jpg",
  "model": "yolov8n.pt",
  "inference_ms": 124.9,
  "detections": [
    { "class_id": 5, "class_name": "bus", "confidence": 0.9309, "bbox": [1, 621, 664, 1141] }
  ],
  "summary": {
    "total": 20,
    "counts": { "car": 10, "person": 6, "motorcycle": 2, "bus": 1, "traffic light": 1 },
    "avg_confidence": { "bus": 0.9309, "person": 0.4876 }
  }
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `success` | bool | 固定 `true`；失败时是 `false` 并带 `message` |
| `record_id` | int \| null | 本次记录在 SQLite 里的编号，历史列表用它去重；落库失败时为 `null` 并多一个 `warning` |
| `created_at` | string | 服务器本地时间 `YYYY-MM-DD HH:MM:SS` |
| `image` | object | 原图宽高（像素）、落盘文件名、字节数 |
| `image_url` | string | 原图访问路径，`/uploads/<文件名>`，Flask 静态托管 |
| `model` | string | 本次使用的权重文件名，换 `best.pt` 后这里会变，用于报告里标注 |
| `inference_ms` | float | 纯推理耗时（预处理 + 前向 + NMS），不含上传和落库，可直接写进"推理延迟" |
| `detections[]` | array | 检测目标，按置信度从高到低排序 |
| `detections[].class_id` | int | 类别序号，与 `data.yaml` 顺序一致 |
| `detections[].class_name` | string | 类别名，原样返回模型自带的类名，后端不翻译。**`best.pt` 是 7 类英文名（`Motor Vehicle` / `Non_motorized Vehicle` / `Pedestrian` / `Traffic Light-Red Light` / `Traffic Light-Yellow Light` / `Traffic Light-Green Light` / `Traffic Light-Off`）；`yolov8n.pt` 是 COCO 英文名（car/person/bus…）**。中文显示由前端 `frontend/js/classes.js` 的别名表负责 |
| `detections[].confidence` | float | 0~1，4 位小数 |
| `detections[].bbox` | int[4] | `[x1, y1, x2, y2]`，**原图像素坐标**，已裁剪到图内，不是归一化值 |
| `summary` | object | `total` 目标总数、`counts` 各类数量、`avg_confidence` 各类平均置信度（前端也会自己算，这里给报告用） |

> 换权重后字段和类型都不会变，只有 `class_name` 的文字、`model`、检测结果内容会变——这是回归测试要守住的不变量。
> `summary.counts` / `summary.avg_confidence` 的**键**是类名，所以键名会跟着类名一起变，但类型（数量是 int、平均置信度是 float）不变。
> 2026-12-17 换 `best.pt` 的实测记录见 [`regression-best-pt.md`](regression-best-pt.md)：22 个字段路径逐一对齐，无结构差异。
> 2026-12-24 手机视角平衡版接入后的回归见 [`regression-phone-light.md`](regression-phone-light.md)：默认 `best.pt` 为手机平衡版，默认 `img_size=800`，接口字段完全不变。

完整样例见 [`samples/detect-response.example.json`](samples/detect-response.example.json)：取自 `yolov8n.pt` 对 `frontend/assets/demo/demo-traffic.jpg` 的真实输出，
为便于阅读只保留前 5 个目标（`summary` 已同步重算）。C 可以直接拿它调画框，字段和真实接口完全一致。

---

## 1.1 视频抽帧检测接口

```
POST /api/detect_video
Content-Type: multipart/form-data
```

不逐帧检测：按固定间隔抽帧（默认每秒 1 帧、单次最多 30 帧），每张抽帧图复用同一个已加载的模型推理一次。
1 分钟 25FPS 的视频有 1500 帧，逐帧检测在 CPU 上要十几分钟，历史记录也会被上千条结果撑爆，所以做成抽样。

| 表单字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `video` | file | 是 | `.mp4/.avi/.mov/.mkv/.webm/.m4v/.mpg/.mpeg`，默认 ≤ 200MB。字段名写 `file` 也兼容 |
| `sample_fps` | float | 否 | 每秒抽几帧，默认 1，上限 5。0.5 表示每 2 秒 1 帧 |
| `max_frames` | int | 否 | 最多检测多少帧，默认 30，上限 120 |
| `start_time` | float | 否 | 只处理该秒之后的部分 |
| `end_time` | float | 否 | 只处理该秒之前的部分 |

参数既可以放在 form 里，也可以挂在 query 上。视频时长默认不能超过 600 秒（`VIDEO_MAX_DURATION`）。

**成功响应 200**（省略了中间帧，`frames` 里每帧结构一致）

```json
{
  "success": true,
  "record_id": 3,
  "created_at": "2026-12-23 20:10:56",
  "video": {
    "name": "20261223_201056_6d8fbbf1.mp4",
    "url": "/media/videos/20261223_201056_6d8fbbf1.mp4",
    "bytes": 784844,
    "width": 1280,
    "height": 720,
    "fps": 10.0,
    "frame_count": 40,
    "duration": 4.0,
    "sample_fps": 1.0,
    "frame_step": 10,
    "start_time": 0.0,
    "end_time": null
  },
  "frames": [
    {
      "index": 0,
      "frame_index": 0,
      "timestamp": 0.0,
      "time_label": "00:00",
      "image_url": "/media/frames/20261223_201056_6d8fbbf1/frame_0001.jpg",
      "width": 1280,
      "height": 720,
      "detections": [
        { "class_id": 0, "class_name": "Motor Vehicle", "confidence": 0.9021, "bbox": [318, 402, 486, 512] }
      ],
      "summary": { "total": 41, "counts": { "Motor Vehicle": 33 }, "avg_confidence": { "Motor Vehicle": 0.627 } },
      "inference_ms": 195.7
    }
  ],
  "summary": {
    "total_sampled_frames": 4,
    "frames_with_targets": 4,
    "frames_without_targets": 0,
    "max_objects_per_frame": 49,
    "avg_objects_per_frame": 45.25,
    "total_detections": 181,
    "counts": { "Motor Vehicle": 134, "Non_motorized Vehicle": 19, "Pedestrian": 28 },
    "covered_until": 3.0,
    "sample_fps": 1.0,
    "frame_step": 10,
    "truncated": false
  },
  "model": "best.pt",
  "inference_ms": 568.1,
  "elapsed_ms": 726.4
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `video.url` | string | 原视频访问路径 `/media/videos/<文件名>`，前端可以边看视频边对时间 |
| `video.frame_step` | int | 每多少原始帧取 1 张（10 FPS、每秒 1 帧 → 10） |
| `video.duration` | float \| null | 时长（秒）。部分 WebM 读不到帧数时为 `null` |
| `frames[].timestamp` | float | 该帧在原视频里的秒数，前端时间轴和视频 seek 都用它 |
| `frames[].time_label` | string | 给人看的 `mm:ss` |
| `frames[].image_url` | string | 抽帧图 `/media/frames/<视频名>/frame_0001.jpg`，已落盘，可直接当缩略图 |
| `frames[].detections` | array | 与 `/api/detect` 完全相同的结构，坐标是**原视频像素坐标** |
| `summary.total_detections` | int | 全片累计目标数（各帧相加，不是去重后的车辆数） |
| `summary.truncated` | bool | 达到 `max_frames` 但视频还没取完时为 `true`，`covered_until` 是实际覆盖到的时间 |

配套的历史接口（列表不返回逐帧明细，避免响应过大）：

```
GET    /api/video/history?limit=5      → { success, limit, total_records, items:[{id, video_name, video_url, cover, width, height, duration, fps, frame_count, sampled_frames, summary, inference_ms, elapsed_ms, model, created_at}] }
GET    /api/videos/3                   → { success, item:{ ...同上, frames:[...] } }
DELETE /api/videos/3                   → { success, deleted: 3 }
```

`cover` 是第一张抽帧图的地址，可以直接当历史列表的缩略图。
`/api/health` 里新增 `video` 字段（`sample_fps` / `max_frames` / `frame_limit` / `max_duration_s` / `ext`），前端据此显示可用参数。

> 抽帧图落在 `backend/uploads/frames/<视频名>/`，原视频落在 `backend/uploads/videos/`；两者都可以用 `FRAME_DIR` / `VIDEO_DIR` 环境变量改到别处，路由 `/media/frames/...`、`/media/videos/...` 会跟着走。

---

## 2. 历史记录接口

```
GET /api/history?limit=10
```

`limit` 默认 10，最小 1，超过 100 按 100 处理（上限见 `config.py` 的 `history_max_limit`）。

```json
{
  "success": true,
  "limit": 10,
  "total_records": 12,
  "items": [
    {
      "id": 12,
      "image_url": "/uploads/20261215_194700_05dee4d9.jpg",
      "image_name": "20261215_194700_05dee4d9.jpg",
      "created_at": "2026-12-15 19:47:00",
      "width": 2047,
      "height": 1152,
      "total": 20,
      "inference_ms": 124.9,
      "model": "yolov8n.pt",
      "detections": [ { "class_id": 5, "class_name": "bus", "confidence": 0.9309, "bbox": [1, 621, 664, 1141] } ],
      "summary": { "total": 20, "counts": { "car": 10 }, "avg_confidence": { "car": 0.5851 } }
    }
  ]
}
```

要点：**按时间倒序**，`items[].detections` 一定带回来（前端点历史可以直接重画，不用再跑一次推理）。

单条记录与删除（演示前清场用，非必需）：

```
GET    /api/records/12   → { "success": true, "item": { ...同上... } }
DELETE /api/records/12   → { "success": true, "deleted": 12 }
```

---

## 3. 健康检查

```
GET /api/health
```

```json
{
  "status": "ok",
  "model": {
    "path": "backend/weights/best.pt",
    "name": "best.pt",
    "loaded": true,
    "device": "cpu",
    "img_size": 800,
    "conf_threshold": 0.25,
    "iou_threshold": 0.45,
    "classes": {
      "0": "Motor Vehicle",
      "1": "Non_motorized Vehicle",
      "2": "Pedestrian",
      "3": "Traffic Light-Red Light",
      "4": "Traffic Light-Yellow Light",
      "5": "Traffic Light-Green Light",
      "6": "Traffic Light-Off"
    },
    "load_seconds": 2.4,
    "error": ""
  },
  "history_count": 12,
  "video_count": 3,
  "video": {
    "supported": true,
    "max_mb": 200,
    "sample_fps": 1.0,
    "max_frames": 30,
    "frame_limit": 120,
    "max_duration_s": 600.0,
    "ext": [".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v", ".mpg", ".mpeg"]
  },
  "uptime_s": 128.4,
  "server_time": "2026-12-15 19:49:08"
}
```

模型没加载成功（缺权重、权重损坏、warmup 跑不动）时 `status` 为 `degraded`、`model.loaded` 为 `false`、`model.error` 里是原因。

**状态码约定：**

| 情况 | HTTP | body 特征 |
| --- | --- | --- |
| 模型可用 | `200` | `status: "ok"`，`model.loaded: true` |
| 服务在、模型不可用 | `503` | `status: "degraded"`，`model.loaded: false`，`model.error` 带原因 |

给 503 而不是 200 是刻意的：前端只按状态码判断（`app.js` 里 `status < 500` 才算已连接），
模型坏了还回 200，界面会显示"接口已连接"，用户传了图才发现跑不了。
想进一步区分"服务完全没起"和"服务在、模型坏了"，前端可以再读 body 的 `model.loaded`。

---

## 4. 错误码

失败响应统一结构，`message` 是给最终用户看的中文，前端会直接弹在提示条里：

```json
{ "success": false, "error": "图片格式不支持（.txt），请上传 JPG / PNG / WEBP / BMP", "message": "同上" }
```

| HTTP | 场景 | 示例 message |
| --- | --- | --- |
| 400 | 没带 `image` 字段 | 缺少图片字段：请用 multipart/form-data 上传，字段名 image |
| 400 | 扩展名不支持 | 图片格式不支持（.txt），请上传 JPG / PNG / WEBP / BMP |
| 400 | 文件为空 | 上传的文件是空的 |
| 400 | 字节不是图片 / 已损坏 | 这张图片无法解析，可能已损坏或不是真正的图片文件 |
| 400 | `limit` 不是整数或小于 1 | limit 必须是整数，收到的是 'abc' |
| 400 | 视频没带 `video` 字段 | 缺少视频字段：请用 multipart/form-data 上传，字段名 video |
| 400 | 视频扩展名不支持 | 视频格式不支持（.gif），请上传 MP4 / AVI / MOV / MKV / WEBM … |
| 400 | 视频解不出帧 / 不是真视频 | 视频无法解码，请确认格式（MP4 / AVI / MOV / MKV / WebM） |
| 400 | 视频超过 600 秒 | 视频时长 750.0s 超过限制 600s，请先截取一段再上传 |
| 400 | `start_time` 超出视频长度 | 开始时间 90.0s 超出了视频时长 30.0s |
| 400 | `end_time` ≤ `start_time` | 结束时间必须大于开始时间 |
| 400 | 一帧都没抽到（空文件/损坏） | 没有抽到任何帧，视频可能已损坏或是空文件 |
| 400 | `sample_fps` / `max_frames` 越界 | sample_fps 必须在 0–5.0 之间 / max_frames 必须在 1–120 之间 |
| 404 | 记录不存在 / 接口路径不存在 | 记录 #99 不存在 |
| 413 | 图片超过 10MB | 图片超过 10MB 限制，请压缩后再上传 |
| 413 | 视频超过 200MB | 视频超过 200MB 限制，请先压缩或截取片段 |
| 500 | 推理或服务内部异常 | 推理失败：RuntimeError: ...（详细堆栈在后端控制台） |
| 503 | 模型不可用（`/api/detect` 与 `/api/health` 都会返回这个） | 模型未加载成功：FileNotFoundError: ... |

跨域：所有响应都带 `Access-Control-Allow-Origin: *`，前端另起端口或用 `file://` 打开都能连。

---

## 5. 联调命令

```bash
# 健康检查（先看这个，确认模型真的加载了）
curl http://127.0.0.1:5000/api/health

# 检测
curl -X POST http://127.0.0.1:5000/api/detect -F "image=@test.jpg"

# 历史
curl "http://127.0.0.1:5000/api/history?limit=5"
```

Windows PowerShell 里 `curl` 是 `Invoke-WebRequest` 的别名，要显式写 `curl.exe`：

```powershell
curl.exe -X POST http://127.0.0.1:5000/api/detect -F "image=@D:\pics\test.jpg"
```

视频抽帧（Windows 下 `curl.exe` 传文件用 `@`，路径带空格要加引号）：

```powershell
# 默认每秒 1 帧、最多 30 帧
curl.exe -X POST http://127.0.0.1:5000/api/detect_video -F "video=@D:\videos\crossing.mp4"

# 每秒 2 帧、最多 20 帧、只看前 15 秒
curl.exe -X POST "http://127.0.0.1:5000/api/detect_video?sample_fps=2&max_frames=20&end_time=15" -F "video=@D:\videos\crossing.mp4"
```

更省事的是仓库自带的免依赖自检脚本（检查结构、字段类型、历史记录完整性、错误分支）：

```powershell
cd backend
python smoke_test.py                 # 默认打 127.0.0.1:5000 + 演示图
python smoke_test.py -u http://127.0.0.1:5001 -i D:\pics\night.jpg
python smoke_test.py --strict-classes  # 额外断言 7 个英文类名和顺序与 data.yaml 完全一致
```

全绿输出 `全部通过，前后端可以直接联调`，退出码 0；有问题会逐条打 `[失败]`。

---

## 6. 换 best.pt 之后怎么回归

```powershell
# 1. 把 A 发来的权重放到 backend/weights/best.pt（默认就会优先加载它）
copy best.pt backend\weights\best.pt

# 2. 重启服务，确认类别变成 7 类（英文名），模型路径指向 best.pt
curl.exe http://127.0.0.1:5000/api/health

# 3. 跑自检：JSON 结构 + 字段类型，加 --strict-classes 还会校验真实权重的 7 个英文类名
python backend\smoke_test.py --strict-classes

# 4. 再跑一遍接口单测（不依赖权重，秒级；用的是 StubDetector，守的是序列化契约）
cd backend; python -m unittest discover -s tests -v
```

两步的分工别搞混：第 3 步的 `--strict-classes` 读的是真实服务 `/api/health` 返回的 `model.classes`，7 个类名和顺序必须与 `backend/weights/data.yaml` 完全一致，这才是在验权重文件；第 4 步全程用 `StubDetector`，只证明「接口会把 detector 给的 7 个类名和顺序原样序列化出去」，换什么权重都能过，不能拿它证明真实权重是对的。

结论：**接口字段和调用方式不变，前端请求逻辑无需改**。唯一需要动前端的是 `classes.js` 的类别别名表——回归时 `Non_motorized Vehicle` 会被 `'motor'` / `'vehicle'` 抢先判成机动车，已由 C 在 PR #8（`d4783d1`）修复（完整类名精确别名 + 包含匹配最长命中优先），现在 7 类全部解析正确，详见 [`regression-best-pt.md`](regression-best-pt.md) 第 6 节。

2026-12-17 已按这个流程跑过一次（`best.pt`，50 epoch，7 类）：`smoke_test` 全绿、单测 26 条 OK、
演示图检出 49 个目标（机动车 30 / 行人 12 / 非机动车 7），字段路径 22/22 与旧响应一致。
完整数据、复现命令和回归时发现的前端别名表问题见 [`regression-best-pt.md`](regression-best-pt.md)。
