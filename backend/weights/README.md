# 权重目录

YOLO 权重不提交到 Git（`.gitignore` 里已忽略 `*.pt`），各人本地放这里即可。

| 文件 | 来源 | 说明 |
| --- | --- | --- |
| `best.pt` | A 训练产出（第 1 周末） | **优先加载**。放进来重启后端就生效，7 类中文类名 |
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

换完权重跑一遍 `python smoke_test.py`，确认 `/api/health` 里 `classes` 变成 7 类中文，且检测结果结构没变。
