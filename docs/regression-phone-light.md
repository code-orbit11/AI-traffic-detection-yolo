# 手机视角平衡版权重接入与回归记录

> 目的：把手机视角平衡版 YOLOv8s 接入后端，确认手机场景指标提升的同时，原测试集与 KITTI 场景没有明显退化，并验证换权重后接口契约不变。
>
> 结论先说：**全部通过。** 当前 `backend/weights/best.pt` 已为手机视角平衡版权重；`/api/health` 报 7 类、`img_size=800`、模型已加载；真实手机场景图片 `09985b6b...jpg` 在 CPU 上完成上传检测并落库；`smoke_test.py --strict-classes` 退出码 0；后端 37 条单测、数据脚本 3 条单测全部通过。原 YOLOv8s 权重保留为 `yolov8s_original_best.pt`，可随时回退。

- 回归时间：2026-12-24
- 运行环境：Windows 11，Python 3.12.7，Ultralytics 8.4.240，PyTorch 2.16.0+cu132，Flask 3.1.3，CPU 推理回归
- 当前默认权重：`backend/weights/best.pt`
- 同权重显式副本：`backend/weights/phone_light_best.pt`
- 原 YOLOv8s 备份：`backend/weights/yolov8s_original_best.pt`

## 1. 权重信息与回退

| 文件 | 角色 | 大小 | SHA-256 |
| --- | --- | ---: | --- |
| `backend/weights/best.pt` | 手机视角平衡版 YOLOv8s（当前默认） | 22,492,074 B | `0df9ec8eb25047c2e5984fe2fdd4c1c7e7ca0ec48f8e72d36088f03bd698978d` |
| `backend/weights/phone_light_best.pt` | 同一平衡版权重的显式副本 | 22,492,074 B | `0df9ec8eb25047c2e5984fe2fdd4c1c7e7ca0ec48f8e72d36088f03bd698978d` |
| `backend/weights/yolov8s_original_best.pt` | 原最终 YOLOv8s，用于回退对照 | 22,510,122 B | `62c025f737499b8fbd80eb765d1b3037404904904a86815d15f1240d102d2069` |

回退到原 YOLOv8s：

```powershell
copy backend\weights\yolov8s_original_best.pt backend\weights\best.pt
python backend\app.py --imgsz 640
```

> 权重文件仍被 `.gitignore` 的 `*.pt` 忽略，不进入 Git；团队成员需要通过共享文件/Release 获取权重后放入 `backend/weights/`。

## 2. 代码与配置变更

只做了最小接入修改，接口业务代码未改：

1. `backend/config.py` 的默认 `img_size` 从 `640` 调整为 `800`，与平衡版权重训练/评估口径一致；
2. `BEST_PT_CANDIDATES` 增加 `backend/weights/phone_light_best.pt` 作为 `best.pt` 不存在时的第二候选；
3. `backend/app.py` 的 `--imgsz` 帮助文字同步为默认 `800`；
4. `frontend/` 未改，7 类英文名与既有别名表兼容。

## 3. 手机场景离线评估摘要（imgsz=800）

手机 131 张采用 AI 辅助核验标签，按场景/近重复关系分为 3 折；以下为 OOF 交叉验证宏平均：

| 模型 | Precision | Recall | mAP@0.5 | mAP@0.5:0.95 |
| --- | ---: | ---: | ---: | ---: |
| 原 YOLOv8s | 0.5773 | 0.3745 | 0.3573 | 0.2462 |
| 道路试点模型 | 0.6133 | 0.5720 | 0.6428 | 0.4589 |
| **手机平衡版（2x/6 轮/冻结 14）** | **0.6871** | **0.5985** | **0.6672** | **0.4720** |

相对道路试点模型：Precision +7.38pp、Recall +2.65pp、mAP@0.5 +2.44pp、mAP@0.5:0.95 +1.31pp。

防退化检查：

| 数据集 / 模型 | mAP@0.5 | mAP@0.5:0.95 |
| --- | ---: | ---: |
| 原测试集 / 道路试点模型 | 0.7521 | 0.4562 |
| 原测试集 / 手机平衡版 | 0.7453 | 0.4562 |
| KITTI val / 道路试点模型 | 0.7988 | 0.5076 |
| KITTI val / 手机平衡版 | 0.7955 | 0.5003 |

- 原测试集 mAP@0.5 下降 0.68pp，控制在 0.5–1pp 防退化门槛内；
- KITTI 验证集 mAP@0.5 仅下降 0.33pp；
- 手机指标来自多模型候选 + 视觉复核标签的 3 折 OOF，不是独立人工双盲金标；黄灯为 0 个可确认样本，关闭交通灯仅 5 个实例，需在报告中如实说明。

## 4. 真实服务回归结果（CPU，imgsz=800）

| # | 检查项 | 结果 |
| --- | --- | --- |
| 1 | `/api/health` | HTTP 200，`status=ok`，`model.loaded=true`，`device=cpu`，`img_size=800`，`load_seconds=3.57`，`warmup=171.4ms` |
| 2 | 类别表 | 恰好 7 类，0–6 顺序与 `backend/weights/data.yaml` 完全一致 |
| 3 | 手机图片 `/api/detect` | 使用 `09985b6b...jpg`（1200×1201，0.57 MB）成功返回；检出 17 个目标：机动车 13、红灯 2、关闭灯 1、非机动车 1；CPU 推理 `80.1ms`；`model=best.pt` |
| 4 | bbox 语义 | 像素整数 `[x1,y1,x2,y2]`，均在 1200×1201 图内 |
| 5 | 历史记录 | `/api/history` 返回最新记录，含 `detections`（17 个）、`image_url` 与 `created_at`，原图 URL HTTP 200 可访问 |
| 6 | 错误分支 | 上传 `.txt` 返回 HTTP 400 和中文格式提示 |
| 7 | `smoke_test.py --strict-classes` | 全部通过，退出码 0 |
| 8 | 后端单测 | `Ran 37 tests ... OK` |
| 9 | 数据脚本单测 | `Ran 3 tests ... OK` |

接口字段名、字段类型、状态码、历史记录结构和 bbox 语义均未改变；前端无需改动。

## 5. 复现命令

```powershell
# 单元测试
cd backend
python -m unittest discover -s tests -v

# 启动真实服务（默认加载 best.pt，默认 img_size=800）
python app.py --port 5055 --device cpu

# 用真实手机场景图片做接口自检
python smoke_test.py -u http://127.0.0.1:5055 -i ..\..\phone_131_verified\final\images\09985b6b4a16e9f424b0007eb5754d30.jpg --strict-classes
```

> 最后一条路径是本机产物示例；只要换成任一手机交通图片路径即可。

## 6. 结论

手机视角平衡版已接入后端并通过真实 CPU 服务回归。它在手机 OOF 指标上相对道路试点继续提升，同时把原测试集 mAP@0.5 降幅控制在 0.68pp、KITTI 降幅控制在 0.33pp；前端与接口调用方零改动。权重文件不入 Git，部署机需从共享包取得 `best.pt` 或 `phone_light_best.pt`。
