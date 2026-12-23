# 权重目录

YOLO 权重不提交到 Git（`.gitignore` 已忽略 `*.pt`），各人本地放这里即可。

| 文件 | 来源 / 角色 | 说明 |
| --- | --- | --- |
| `best.pt` | **当前默认：手机视角平衡版 YOLOv8s**（2026-12-24 接入） | 7 类英文类名，`img_size=800` 评估口径；SHA-256 `0df9ec8eb25047c2e5984fe2fdd4c1c7e7ca0ec48f8e72d36088f03bd698978d`。手机 3 折 OOF mAP@0.5 = 0.6672、Recall = 0.5985；原测试集 mAP@0.5 = 0.7453（相对道路试点模型 0.7521，仅 -0.68pp）；KITTI val mAP@0.5 = 0.7955。详见 [`docs/regression-phone-light.md`](../../docs/regression-phone-light.md) |
| `phone_light_best.pt` | 手机视角平衡版权重显式副本 | 与当前 `best.pt` 内容一致（SHA-256 相同）；用于 `--model weights/phone_light_best.pt` 显式选择或核对 |
| `yolov8s_original_best.pt` | 原最终 YOLOv8s（2026-12-18，回退对照） | 22,510,122 B，SHA-256 `62c025f737499b8fbd80eb765d1b3037404904904a86815d15f1240d102d2069`。测试集 mAP@0.5 0.720 / mAP@0.5:0.95 0.435；回退时复制为 `best.pt` 并以 `--imgsz 640` 启动 |
| `data.yaml` | 7 类配置留档 | `nc: 7`，`names` 与权重内部类名逐项一致；只作类别顺序核对 |
| `yolov8n_best.pt` / `yolov8n.pt` | 可选轻量备选 / 官方兜底 | 若本地存在则可用；仅当所有 `best.pt` 候选都不存在时才退回官方 `yolov8n.pt`（COCO 80 类） |

当前默认权重查找顺序（`backend/config.py`）：

1. `backend/weights/best.pt`
2. `backend/weights/phone_light_best.pt`
3. `weights/best.pt`（仓库根目录）
4. `backend/best.pt`
5. `backend/weights/yolov8n.pt` → 再不行由 ultralytics 自动下载

也可以不搬文件，直接指定路径：

```powershell
python app.py --model "weights/phone_light_best.pt" --imgsz 800
```

回退到原 YOLOv8s：

```powershell
copy weights/yolov8s_original_best.pt weights/best.pt
python app.py --imgsz 640
```

换权重后跑一遍校验：

```powershell
python smoke_test.py --strict-classes
```

回归记录：[手机视角平衡版权重接入与回归记录](../../docs/regression-phone-light.md)。
