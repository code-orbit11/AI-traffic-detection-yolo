# 换 best.pt 回归记录（B）

> 目的：A 的 YOLOv8n 权重到位后，确认「接口 JSON 格式不变」这条不变量，让前端不用改。
> 结论先说：**结构没变（22 个字段路径完全一致），只有类名文字和检测内容变了；前端有一处别名表 bug 需要 C 修，见第 6 节。**

- 回归时间：2026-12-17
- 回归人：B
- 权重来源：A 训练产出（Google Drive `AI-traffic/AI_results_A/yolov8n_baseline/`，经微信转发）
- 运行环境：Windows 11（AMD Ryzen 7 8845H，13.8 GB 内存，CPU 推理）、Python 3.14.3、ultralytics 8.4.23、torch 2.10.0+cpu、Flask 3.1.3

---

## 1. 权重信息

| 项 | 值 |
| --- | --- |
| 文件 | `backend/weights/best.pt` |
| 大小 | 6,496,490 字节（6.2 MB，与 `yolov8n.pt` 同量级，确认为 n 规模） |
| task | `detect` |
| 类别数 | 7 |
| 训练轮数 | 50 epoch（A 提供） |
| 配套标注 | `data.yaml`（`nc: 7`，与权重内部 `names` 逐项一致） |

权重内部保存的类别名（**英文，不是中文**）：

| class_id | class_name |
| --- | --- |
| 0 | `Motor Vehicle` |
| 1 | `Non_motorized Vehicle` |
| 2 | `Pedestrian` |
| 3 | `Traffic Light-Red Light` |
| 4 | `Traffic Light-Yellow Light` |
| 5 | `Traffic Light-Green Light` |
| 6 | `Traffic Light-Off` |

> 注意：原计划按「7 类中文类名」验收，实际权重里存的是上表英文名。接口原样返回模型自带的类名（不做翻译），中文显示由前端 `frontend/js/classes.js` 的别名表负责。`docs/api.md` 已按实际值更正。

## 2. 代码改动

**业务代码没改。** `backend/config.py` 的查找顺序本来就把 `backend/weights/best.pt` 放在第一位，把文件放进去、重启后端就生效：

```powershell
copy best.pt backend\weights\best.pt
cd backend; python app.py          # 日志里会打印实际加载的权重路径
```

生效证据（`GET /api/health`）：

```json
"model": { "path": "D:\\AI-traffic-detection-yolo\\backend\\weights\\best.pt",
           "name": "best.pt", "loaded": true, "device": "cpu", "img_size": 640 }
```

本次随回归一起提交的改动只有测试和文档：

- `backend/tests/test_api.py`：新增 3 条 `SevenClassContractTestCase`，把 A 这套 7 类的类名和顺序写死，以后再换权重跑一遍就知道契约有没有被破坏；
- `backend/weights/data.yaml`：A 给的标注配置留档（`nc: 7`，类名与权重一致），方便对照；
- `backend/weights/README.md`、`docs/api.md`：按实际英文类名更正说明；
- 本文件：回归记录。

## 3. 换权重前后对比（同一张 `frontend/assets/demo/demo-traffic.jpg`）

| 指标 | 换之前（`yolov8n.pt`，COCO 80 类） | 换之后（`best.pt`，7 类） |
| --- | --- | --- |
| `/api/health` 类别数 | 80 | 7（上表） |
| 模型加载耗时 | 63.78 s（含首次 import torch） | 20.08 s |
| 检出目标数 | 20 | 49 |
| 推理耗时 | 157.2 ms | 175.9 ms（同一次冒烟）/ 117.3 ms（紧接着第二次请求） |
| `model` 字段 | `yolov8n.pt` | `best.pt` |
| `summary.counts` | `car` 10、`person` 6、`motorcycle` 2… | `Motor Vehicle` 30、`Pedestrian` 12、`Non_motorized Vehicle` 7 |
| `summary.avg_confidence` | — | 机动车 0.5489、行人 0.4564、非机动车 0.4415 |
| 置信度最高目标 | `bus` 0.9309 | `Motor Vehicle` 0.8937，bbox `[1001, 649, 1283, 744]`（原图 2047×1152 像素） |
| `smoke_test.py` | 全部通过 | 全部通过 |
| 接口单测 23 条（本次新增 3 条 7 类契约用例后共 26 条） | OK | OK |

推理耗时是 CPU 单张、单次观测，只说明「同一张图耗时同量级」，不要当基准数据写进报告。

## 4. JSON 结构对比怎么做的

不是肉眼比，是拿两次响应做递归签名比对（每个字段路径 + 值的类型）：

```python
def sig(obj, prefix="", out=None):
    out = out if out is not None else {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            sig(v, f"{prefix}.{k}", out)
    elif isinstance(obj, list):
        out[prefix + "[]"] = "list"
        if obj:
            sig(obj[0], prefix + "[]", out)
    else:
        out[prefix] = type(obj).__name__
    return out
```

基线取仓库里冻结的 `docs/samples/detect-response.example.json`（`yolov8n.pt` 的真实输出），新响应取 `/api/detect` 的实时返回：

- 字段路径数：**新 22 / 旧 22，完全一致**
- 差异 12 条，**全部落在 `summary.counts.*` 和 `summary.avg_confidence.*` 的动态键名上**（旧的 `car/person/bus`，新的 `Motor Vehicle/...`）——这是「键的取值随类名变」，不是结构变化
- 顶层键：`success`、`record_id`、`created_at`、`image`、`image_url`、`model`、`inference_ms`、`detections`、`summary`，一个不多一个不少
- 单目标键：`class_id`、`class_name`、`confidence`、`bbox`，同上

## 5. 复现命令

```powershell
cd backend
python app.py --port 5050 --device cpu          # 另开一个窗口
python smoke_test.py -u http://127.0.0.1:5050   # 全部通过，退出码 0
python -m unittest discover -s tests            # Ran 26 tests, OK
```

## 6. 回归时发现的问题（需要 C 处理，后端不用改）

用 `frontend/js/classes.js` 的 `TrafficClasses.resolve()` 逐个跑这 7 个类名：

| class_id | class_name | 解析结果 | 是否正确 |
| --- | --- | --- | --- |
| 0 | `Motor Vehicle` | id=0 机动车 | ✅ |
| 1 | `Non_motorized Vehicle` | **id=0 机动车** | ❌ 应为 id=1 非机动车 |
| 2 | `Pedestrian` | id=2 行人 | ✅ |
| 3 | `Traffic Light-Red Light` | id=3 红灯 | ✅ |
| 4 | `Traffic Light-Yellow Light` | id=4 黄灯 | ✅ |
| 5 | `Traffic Light-Green Light` | id=5 绿灯 | ✅ |
| 6 | `Traffic Light-Off` | id=6 交通灯关闭 | ✅ |

原因：`classes.js` 里机动车（DEFS[0]）的 `keys` 含 `'motor'`，而别名匹配策略是「精确匹配 → 包含匹配（按 DEFS 顺序）→ class_id 兜底」。`'non_motorized vehicle'` 精确匹配不到 `'non_motor'`，进入包含匹配后被排在前面的 `'motor'` 先命中，直接返回机动车，`class_id` 兜底轮不到。

两种改法（任选其一，都是一两行）：

1. 把 `'motor'` 从 DEFS[0] 的 `keys` 里去掉（`'motorcycle'` 已单独在 DEFS[1]，不受影响）；
2. 包含匹配改成「长度最长的 key 优先」，或在 `class_name` 命中后若与 `class_id` 兜底结果冲突，以 `class_id` 为准。

影响：非机动车会被画成机动车的蓝色框、统计里也归到机动车，答辩演示一眼能看出来。

## 7. 结论

- 换权重后 `/api/detect`、`/api/history`、`/api/health` 的字段名、字段类型、状态码都没变，**前端逻辑不用改**；
- 唯一的前端问题就是上面那一处别名表，修掉之后 7 类全对；
- 权重文件本身不进 Git（`.gitignore` 忽略 `*.pt`），各人本地放到 `backend/weights/best.pt` 即可。
