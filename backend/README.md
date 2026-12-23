# Backend（任务 B）

Flask + Ultralytics YOLOv8 的推理服务：上传图片 → 校验 → 推理 → 存图 → 落库 → 返回 JSON，
同时把 `frontend/` 静态托管在同一个端口，开一个地址前后端就都跑起来了。

```
backend/
├── app.py                 # Flask 应用：路由、参数校验、错误处理、静态托管、命令行入口
├── detector.py            # YOLOv8 封装：启动加载一次权重，请求里只推理
├── video.py               # 视频抽帧 + 逐帧检测（独立模块，不动单图链路）
├── database.py            # SQLite 历史记录（图片表 + 视频表：建表、写入、查询、删除）
├── config.py              # 全部可配置项（环境变量可覆盖）
├── requirements.txt       # 后端依赖
├── smoke_test.py          # 联调自检脚本（免第三方依赖，只用标准库）
├── tools/make_sample.py   # 从真实服务抓一次响应，生成文档里的样例 JSON
├── tests/test_api.py      # 接口单测（假检测器，不需要 torch 和权重）
├── tests/test_video.py    # 视频抽帧单测（现合成小视频，跑真实解码与抽帧）
├── weights/               # 放 best.pt / yolov8n.pt（*.pt 已被 .gitignore 忽略）
├── uploads/               # 上传的原图，以及 videos/ 原视频、frames/ 抽帧图（自动创建，不进 Git）
└── instance/              # SQLite 数据库（自动创建，不进 Git）
```

---

## 1. 跑起来

```powershell
cd backend

# 建虚拟环境（已有环境可跳过）
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 装依赖
pip install -r requirements.txt

# 启动
python app.py
```

打开 <http://127.0.0.1:5000/> 就是前端页面，`API_BASE` 留空、同域直连，不需要另配跨域。

首次启动如果 `backend/weights/` 里没有权重，ultralytics 会自动下载 `yolov8n.pt`（约 6MB），
控制台会刷下载进度条，属于正常现象。

**换 A 训练好的权重**：把 `best.pt` 放到 `backend/weights/best.pt`，重启即可，`config.py` 会优先加载它。当前 `backend/weights/best.pt` 已接入**手机视角平衡版 YOLOv8s**（7 类，默认 `IMG_SIZE=800`）；原 YOLOv8s 留在 `backend/weights/yolov8s_original_best.pt`，回退时复制成 `best.pt` 并以 `--imgsz 640` 启动。详见 [手机视角平衡版回归记录](../docs/regression-phone-light.md)。
接口结构不变，只有 `class_name` 从 COCO 英文名变成 `data.yaml` 里的 7 类英文名（前端别名表负责显示中文）。

启动参数（都等价于同名环境变量）：

```powershell
python app.py --port 5001 --model weights/phone_light_best.pt --imgsz 800 --device cpu --conf 0.35
python app.py --host 0.0.0.0           # 让同局域网的其他电脑（比如答辩教室）能访问
python app.py --no-frontend            # 只跑接口，不管前端
```

## 2. 配置项

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `HOST` / `PORT` | `127.0.0.1` / `5000` | 监听地址与端口 |
| `MODEL_PATH` | 自动找 `weights/best.pt` → `weights/phone_light_best.pt` → `weights/yolov8n.pt` → `yolov8n.pt` | 权重路径 |
| `DEVICE` | 自动（有 CUDA 用 `cuda:0`，否则 `cpu`） | 推理设备 |
| `IMG_SIZE` | `800` | 推理输入尺寸（手机视角平衡版权重口径；回退旧权重时用 640） |
| `CONF_THRESHOLD` / `IOU_THRESHOLD` | `0.25` / `0.45` | 置信度与 NMS 阈值 |
| `MAX_UPLOAD_MB` | `10` | 单张图片大小上限 |
| `VIDEO_DIR` | `uploads/videos/` | 上传原视频落盘目录 |
| `FRAME_DIR` | `uploads/frames/` | 抽帧图落盘目录 |
| `MAX_VIDEO_MB` | `200` | 单个视频大小上限 |
| `VIDEO_SAMPLE_FPS` | `1.0` | 默认每秒抽几帧（上限 5） |
| `VIDEO_MAX_FRAMES` | `30` | 默认最多检测多少帧（硬上限 `VIDEO_FRAME_LIMIT`=120） |
| `VIDEO_MAX_DURATION` | `600` | 视频时长上限（秒） |
| `DB_PATH` | `instance/detections.db` | SQLite 路径 |
| `UPLOAD_DIR` | `uploads/` | 原图落盘目录 |
| `SERVE_FRONTEND` | `true` | 是否托管 `frontend/` |
| `CORS_ORIGIN` | `*` | 允许的跨域来源 |

## 3. 接口

完整字段、错误码、curl 命令见 [`docs/api.md`](../docs/api.md)。速查：

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查 + 模型加载状态 + 类别表 |
| POST | `/api/detect` | 上传 `image`，返回检测结果并落库 |
| GET | `/api/history?limit=10` | 最近记录（带 `detections` 和 `image_url`） |
| GET | `/api/records/<id>` | 单条记录详情 |
| DELETE | `/api/records/<id>` | 删除一条记录 |
| POST | `/api/detect_video` | 上传 `video`，按间隔抽帧逐帧检测，返回每帧结果 + 全片汇总 |
| GET | `/api/video/history?limit=5` | 最近视频检测记录（不含逐帧明细） |
| GET | `/api/videos/<id>` | 单条视频记录详情（带 `frames`） |
| DELETE | `/api/videos/<id>` | 删除一条视频记录 |
| GET | `/uploads/<name>` | 历史记录里的原图 |
| GET | `/media/videos/<path>`、`/media/frames/<path>` | 原视频与抽帧图（独立路由，目录可用环境变量指到别处） |

## 4. 数据表

```sql
CREATE TABLE detect_records (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    image_name   TEXT NOT NULL,     -- 落盘文件名
    image_url    TEXT NOT NULL,     -- /uploads/xxx.jpg
    width        INTEGER,           -- 原图宽高（像素）
    height       INTEGER,
    total        INTEGER,           -- 目标数
    detections   TEXT NOT NULL,     -- 检测结果 JSON 原文
    summary      TEXT NOT NULL,     -- 类别统计 JSON
    inference_ms REAL,
    model        TEXT,              -- 哪份权重跑出来的（对比实验时有用）
    created_at   TEXT NOT NULL      -- YYYY-MM-DD HH:MM:SS
);
```

检测结果整体存 JSON 列而不拆明细表：前端点历史要的是"一次拿回全部框重画"，拆表只会多一次 join。

视频记录同理，另建一张表（`frames` 里是每帧的检测结果 JSON 数组）：

```sql
CREATE TABLE video_records (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    video_name    TEXT NOT NULL,    -- 落盘文件名
    video_url     TEXT NOT NULL,    -- /media/videos/xxx.mp4
    cover         TEXT,             -- 第一张抽帧图，当列表缩略图
    width         INTEGER,
    height        INTEGER,
    duration      REAL,
    fps           REAL,
    frame_count   INTEGER,          -- 原视频总帧数
    sampled_frames INTEGER,         -- 实际抽了几帧
    frames        TEXT NOT NULL,    -- 每帧的检测结果 JSON
    summary       TEXT NOT NULL,    -- 全片汇总 JSON
    inference_ms  REAL,
    elapsed_ms    REAL,
    model         TEXT,
    created_at    TEXT NOT NULL
);
```

## 5. 测试

```powershell
# 接口单测：假检测器，不加载权重，秒级，守的是接口契约
python -m unittest discover -s tests -v

# 视频抽帧单测：现场合成一段 32 帧 / 10FPS 的小视频，真跑解码与抽帧，约十几秒
python -m unittest tests.test_video -v

# 联调自检：需要服务已启动，会真的上传图片、验结构、验历史、验错误分支
python smoke_test.py
python smoke_test.py -u http://127.0.0.1:5001 -i D:\pics\night.jpg
```

换权重后的标准动作：`smoke_test.py` + 单测都过 → 说明 JSON 没变，前端不用动。

## 6. 常见问题

| 现象 | 原因 / 处理 |
| --- | --- |
| 启动报 `Address already in use` / `10048` | 5000 端口被占。`--port 5001` 换端口，或 `netstat -ano \| findstr :5000` 找到 PID 后 `taskkill /PID <pid> /F` |
| `/api/detect` 返回 503「模型未加载成功」 | 权重路径不对、文件损坏，或 warmup 跑不动（显存/算子）。看 `/api/health` 里的 `model.error`，或 `--model` 指定绝对路径 |
| `/api/health` 返回 503 | 服务在、模型不可用（按约定故意给 503，避免前端误显示"接口已连接"）。body 里 `status: degraded` 和 `model.error` 说明原因 |
| 第一次请求特别慢（十几秒） | 模型冷启动。已内置 warmup，若仍慢可确认磁盘不是机械盘 / 是否在跑 CPU 推理 |
| 前端页面打开了但上传没反应 | 浏览器 F12 看请求地址。跨端口打开时用 `index.html?api=http://127.0.0.1:5000` |
| 框的位置整体偏移 | 后端返回的是原图像素坐标 `[x1,y1,x2,y2]`，检查前端是否又按显示比例缩放过一次 |
| 历史记录图片显示不出来 | `/uploads/` 路由由 Flask 托管，确认 `uploads/` 目录存在且文件名一致 |

## 7. 已知边界

- 单进程多线程，推理外层加了锁保证不串结果，所以并发上传会排队；答辩演示够用，不做队列化。
- 上传原图只落盘不清理，长期跑会占空间；演示前可删掉 `uploads/` 和 `instance/detections.db` 重来。
- 历史记录只提供"最近 N 条 + 单条详情 + 删除"，不做分页搜索——分工里的压缩取舍。
- 视频是**抽帧**不是逐帧：默认每秒 1 帧、最多 30 帧，目的是让一次请求能在 CPU 上十几秒内返回；要更密的采样就调 `sample_fps` / `max_frames`，代价是请求更慢。抽帧图不自动清理，长期跑会攒 `uploads/frames/` 下一堆 JPG，演示前可整个目录删掉。
