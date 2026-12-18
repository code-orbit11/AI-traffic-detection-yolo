# 权重目录

YOLO 权重不提交到 Git（`.gitignore` 里已忽略 `*.pt`），各人本地放这里即可。

| 文件 | 来源 | 说明 |
| --- | --- | --- |
| `best.pt` | A 的 YOLOv8s 对比实验产出（2026-12-18 到位，21.5 MB；微信转发时署名的号是 iB） | **优先加载，当前部署候选**。放进来重启后端就生效。7 类，类名是英文：`Motor Vehicle` / `Non_motorized Vehicle` / `Pedestrian` / `Traffic Light-Red Light` / `Traffic Light-Yellow Light` / `Traffic Light-Green Light` / `Traffic Light-Off`。测试集 mAP@0.5 0.720 / mAP@0.5:0.95 0.435，Precision +2.65 pp、Recall +6.79 pp（相对 V8n）；RTX 4060 单张端到端 6.6 ms（含前后处理，V8n 为 4.2 ms） |
| `yolov8n_best.pt` | A 的 YOLOv8n 基线产出（50 epoch，2026-12-17） | **轻量备选**（6.2 MB）。测试集 mAP@0.5 0.6426 / mAP@0.5:0.95 0.3739；要回退就把它复制成 `best.pt` 再重启 |
| `data.yaml` | 与两份 best 权重配套 | `nc: 7`，`names` 与权重内部的类名逐项一致；只作对照用，真实数据集目录由 A/D 落地时提交到 `dataset/` |
| `yolov8n.pt` | 官方预训练权重 | 兜底用，COCO 80 类英文名；没有 `best.pt` 时自动下载到这个目录 |

启动时的查找顺序（`config.py`）：

1. `backend/weights/best.pt`
2. `weights/best.pt`（仓库根目录）
3. `backend/best.pt`
4. `backend/weights/yolov8n.pt` → 再不行就交给 ultralytics 自动下载

也可以不搬文件，直接指定路径：

```powershell
python app.py --model "D:\runs\detect\train\weights\best.pt"
```

换完权重跑一遍 `python smoke_test.py --strict-classes`，确认 `/api/health` 里 `classes` 变成 7 类、名字与顺序跟 `data.yaml` 一致，且检测结果结构没变。
实测记录：YOLOv8n 见 [`docs/regression-best-pt.md`](../../docs/regression-best-pt.md)（2026-12-17），YOLOv8s 见 [`docs/regression-yolov8s.md`](../../docs/regression-yolov8s.md)（2026-12-18）。
