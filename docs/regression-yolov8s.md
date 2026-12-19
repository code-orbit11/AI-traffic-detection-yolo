# 换 YOLOv8s 权重回归记录（B）

> 目的：A 的 YOLOv8s 对比实验完成后，把 `backend/weights/best.pt` 从 YOLOv8n 换成 YOLOv8s，
> 确认**接口契约一条没变**（字段名、字段类型、状态码、bbox 语义），前端与调用方不用改。
>
> 结论先说：**全部通过。`/api/health` 报 7 类且模型已加载；`/api/detect` 的 `class_name` 是 `data.yaml` 的 7 个英文类名；bbox 仍是原图像素 `[x1, y1, x2, y2]`；`smoke_test.py --strict-classes` 退出码 0；后端单测 26 条全绿；`/api/history` 仍带 `detections` 与 `image_url`。业务代码零改动，只有权重文件换了。**

- 回归时间：2026-12-18
- 回归人：B
- 权重来源：A（微信转发时署名的号是 iB）的 YOLOv8s 对比实验产出（`yolov8s_best.pt`）
- 运行环境：Windows 11、Python 3.14.3（`D:\App\Python`）、ultralytics 8.4.23、torch 2.10.0+cpu、Flask、**CPU 推理**

## 1. 权重信息

| 项 | YOLOv8s（本次生效） | YOLOv8n（基线，留档） |
| --- | --- | --- |
| 文件 | `backend/weights/best.pt` | `backend/weights/yolov8n_best.pt` |
| 大小 | 22,510,122 字节（21.5 MB） | 6,496,490 字节（6.2 MB） |
| SHA256 | `62C025F7…D2069` | `311F2A33…4A13` |
| task | `detect` | `detect` |
| 类别数 | 7 | 7 |
| 测试集 mAP@0.5 | 0.720（A 实测） | 0.6426（A 实测） |
| 测试集 mAP@0.5:0.95 | 0.435（A 实测） | 0.3739（A 实测） |
| 测试集 Precision | **0.787**（A 实测，比 V8n **+2.65 pp**） | **0.7605**（A 实测，基线） |
| 测试集 Recall | **0.662**（A 实测，比 V8n **+6.79 pp**） | **0.5941**（A 实测，基线） |
| RTX 4060 单张耗时，**纯推理**（A 实测） | **4.2 ms**（约 2.21 倍） | **1.9 ms** |
| RTX 4060 单张耗时，**含前后处理**（A 实测） | **6.6 ms**（1.3 预处理 + 4.2 推理 + 1.1 后处理，约 1.57 倍） | **4.2 ms** |

权重内部 `names` 与 `backend/weights/data.yaml` 逐项一致（0–6）：

| class_id | class_name |
| --- | --- |
| 0 | `Motor Vehicle` |
| 1 | `Non_motorized Vehicle` |
| 2 | `Pedestrian` |
| 3 | `Traffic Light-Red Light` |
| 4 | `Traffic Light-Yellow Light` |
| 5 | `Traffic Light-Green Light` |
| 6 | `Traffic Light-Off` |

> 时延口径（**两组都成立，别混**）：4.2 ms 在两组里都出现，纯属巧合，不是同一个含义。
> - **纯推理对比**：YOLOv8n 1.9 ms → YOLOv8s 4.2 ms，4.2 ÷ 1.9 ≈ **2.21 倍**；
> - **含前后处理对比**：YOLOv8n 4.2 ms → YOLOv8s 6.6 ms，6.6 ÷ 4.2 ≈ **1.57 倍**；其中 YOLOv8s 的 6.6 ms = 预处理 1.3 + 纯推理 4.2 + 后处理 1.1。
>
> 上表时延的统一口径：同一台 RTX 4060（CUDA 版 torch）、同一测试集（1,922 张图）、**单次 Ultralytics 验证**的逐图平均耗时，
> warmup 之后统计，**不是多次重复测量的均值或中位数**。测试集复评统一 `batch=8`；训练时 batch 为 YOLOv8n=16、YOLOv8s=8（与推理口径不同，别混用）。
>
> 本次回归这台机器没有 NVIDIA 显卡（只有 AMD Radeon 780M 集显），装的是 `torch 2.10.0+cpu`，
> `/api/health` 里 `device` 就是 `cpu`，同一张 demo 图单次推理 449.1 ms。这个数只是**本机单次观测**（含 Flask 请求里的预处理与 NMS），
> 不能当基准，也不能跟 1.9 / 4.2 / 6.6 ms 折算加速比。Precision / Recall 用 A 给的绝对值（0.7605 → 0.787、0.5941 → 0.662），
> 本机没有测试集，未复算、也未反推。

## 2. 代码改动

**业务代码零改动。** `config.py` 的查找顺序第一位就是 `backend/weights/best.pt`，换文件 + 重启即生效：

```powershell
copy yolov8s_best.pt backend\weights\best.pt
cd backend; python app.py            # 默认 127.0.0.1:5000
```

权重不进 Git（`.gitignore` 第 50 行 `*.pt`），已用 `git check-ignore -v` 确认
`best.pt` / `yolov8n_best.pt` / `yolov8n.pt` 都被忽略，`git status` 无残留。

## 3. 回归结果（5 项逐一核对）

| # | 检查项 | 结果 |
| --- | --- | --- |
| 1 | `/api/health` 的 `model.loaded` | `true`，`status: ok`，HTTP 200，`load_seconds: 25.42` |
| 1 | `/api/health` 的类别数 | 7，键 `0`–`6`，值即上表 7 个英文类名 |
| 2 | `/api/detect` 的 `class_name` | `Motor Vehicle` / `Non_motorized Vehicle` / `Pedestrian` / `Traffic Light-Red Light` / `Traffic Light-Yellow Light` / `Traffic Light-Green Light` / `Traffic Light-Off`（`--strict-classes` 逐项断言通过） |
| 3 | bbox 语义 | `[x1, y1, x2, y2]` 原图像素整数，落在 `2047×1152` 图内；例 `[1003, 645, 1284, 743]` |
| 4 | `smoke_test.py --strict-classes` | 全部通过，退出码 0 |
| 4 | 后端单测 `python -m unittest discover -s tests` | `Ran 26 tests … OK` |
| 5 | `/api/history` | 每条带 `detections`（数组，元素 53 个）与 `image_url`（`/uploads/…jpg`，HTTP 200 可访问），`created_at` 正常 |

同一张 `frontend/assets/demo/demo-traffic.jpg`（3.37 MB，2047×1152）的实测：

| 指标 | YOLOv8n（2026-12-17 记录） | YOLOv8s（本次） |
| --- | --- | --- |
| 检出目标数 | 49 | 53 |
| 推理耗时（本机 CPU，单次观测，非基准） | 175.9 ms | 449.1 ms |
| `summary.counts` | 机动车 30 / 行人 12 / 非机动车 7 | 机动车 34 / 行人 11 / 非机动车 7 / 黄灯 1 |
| 置信度最高目标 | `Motor Vehicle` 0.8937 | `Motor Vehicle` 0.8992，bbox `[1003, 645, 1284, 743]` |
| `smoke_test.py` | 通过 | 通过 |
| 后端单测 | 26 条 OK | 26 条 OK |

## 4. 没做的一步：本机没有测试集

`yolov8s_best.pt` 的 mAP / Precision / Recall 是 A 在训练环境里跑测试集得出的结果，本仓库不含
`dataset/`（`.gitignore` 忽略，`data.yaml` 里的 `path` 是 Colab 的 `/content/datasets/traffic`），
所以本机**没有复算 mAP**，只做了"换权重后接口契约不变"的回归。

真要本地复算，把测试集按 `images/test` + `labels/test` 放到项目根 `dataset/` 下，然后：

```powershell
cd backend
python -c "from ultralytics import YOLO; m=YOLO('weights/best.pt'); print(m.val(data='weights/data.yaml', split='test', imgsz=640, device='cpu'))"
```

（CPU 上跑全测试集会比较久，答辩前有时间再补。）

## 5. 结论

- 部署候选按 A 的实验结论定为 **YOLOv8s**：mAP@0.5 +0.0774、mAP@0.5:0.95 +0.0611、Precision 0.7605 → 0.787（+2.65 pp）、Recall 0.5941 → 0.662（+6.79 pp）；
  代价是权重 6.2 MB → 21.5 MB、RTX 4060 上单张端到端（含前后处理）4.2 ms → 6.6 ms（约 1.57 倍），纯推理 1.9 ms → 4.2 ms（约 2.21 倍）；
- 换权重后 `/api/health`、`/api/detect`、`/api/history` 的字段名、字段类型、状态码、bbox 语义全部不变，**前端与调用方零改动**；
- 轻量备选留在 `backend/weights/yolov8n_best.pt`，要回退只需把它复制成 `best.pt` 再重启；
- 权重文件不进 Git，各人本地放置。
