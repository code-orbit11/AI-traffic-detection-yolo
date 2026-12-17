# 换 best.pt 回归记录（B）

> 目的：A 的 YOLOv8n 权重到位后，确认「接口 JSON 格式不变」这条不变量，让前端请求逻辑不用改。
> 结论先说：**结构没变（22 个字段路径完全一致），只有类名文字和检测内容变了。接口字段和调用方式不需要改，前端请求逻辑无需改；唯一动过前端的是 `classes.js` 的类别别名表——回归时发现的 `Non_motorized Vehicle` 误判已由 C 在 PR #8（`d4783d1`）修复，见第 6 节。**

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

- `backend/tests/test_api.py`：新增 3 条 `SevenClassContractTestCase`，用 `StubDetector` 把这套 7 类的类名和顺序写死。它守的是**序列化契约**：`/api/health` 的 `model.classes`、`detections[]` 里 `class_id` 与 `class_name` 的配对、`summary.counts` / `avg_confidence` 的键，都要按 detector 给出的 7 个名字原样吐出来。它**不加载、也不校验真实权重文件**——换任何 7 类权重它都会过，真实权重的类名对不对要看 `smoke_test.py --strict-classes` 打活服务的 `/api/health`；
- `backend/smoke_test.py`：新增可选参数 `--strict-classes`，服务启动后断言 `/api/health` 返回的 7 个类名和顺序与 `backend/weights/data.yaml` 完全一致；不带这个参数时行为与原来一致；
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

## 6. 回归时发现的前端问题（已由 C 在 PR #8 修复）

用 `frontend/js/classes.js` 的 `TrafficClasses.resolve()` 逐个跑这 7 个类名，修复前 / 修复后对比：

| class_id | class_name | 修复前 | 修复后（PR #8 之后） |
| --- | --- | --- | --- |
| 0 | `Motor Vehicle` | id=0 机动车 ✅ | id=0 机动车 ✅ |
| 1 | `Non_motorized Vehicle` | **id=0 机动车 ❌** | id=1 非机动车 ✅ |
| 2 | `Pedestrian` | id=2 行人 ✅ | id=2 行人 ✅ |
| 3 | `Traffic Light-Red Light` | id=3 红灯 ✅ | id=3 红灯 ✅ |
| 4 | `Traffic Light-Yellow Light` | id=4 黄灯 ✅ | id=4 黄灯 ✅ |
| 5 | `Traffic Light-Green Light` | id=5 绿灯 ✅ | id=5 绿灯 ✅ |
| 6 | `Traffic Light-Off` | id=6 交通灯关闭 ✅ | id=6 交通灯关闭 ✅ |

原因：`classes.js` 里机动车（DEFS[0]）的 `keys` 含 `'motor'` 和 `'vehicle'`，而旧策略是「精确匹配 → 包含匹配（按 DEFS 顺序，先到先得）→ class_id 兜底」。`'non_motorized vehicle'` 精确匹配不到 `'non_motor'`，进包含匹配后被排在前面的 `'motor'` 直接命中，返回机动车，`class_id` 兜底轮不到。影响是非机动车被画成蓝色机动车框、统计里也归到机动车，答辩演示一眼能看出来。

**只删 `'motor'` 不够**：`Non_motorized Vehicle` 里还带着 `'vehicle'`，0 类的 `keys` 同样有 `'vehicle'`，删掉 `'motor'` 之后仍然会命中机动车。根因是「包含匹配按类别顺序先到先得」，不改策略就治不好。

C 在 PR #8（`d4783d1`，"修复类别别名误判——Non_motorized Vehicle 不再被判成机动车"）里最终采用「完整类名精确别名 + 包含匹配最长命中优先」，具体三件事：

1. **完整类名精确别名**：把 `data.yaml` 的 7 个真实类名（`Motor Vehicle`、`Non_motorized Vehicle`、`Traffic Light-Red Light` … `Traffic Light-Off`）原样加进各对应类别的 `keys`，在第一步精确匹配就命中，根本不进包含匹配；
2. **包含匹配改为最长命中优先**：遍历所有类别所有 key，取「在归一化后的类名里出现过、且长度最长」的那个，而不是按类别顺序先到先得。`non motorized vehicle` 里 `'non motor'`（9 字符）比 `'motor'`（5）、`'vehicle'`（7）都长，于是落到 1 类非机动车；`'car_1'`、`'traffic light (red)'` 这类旧场景不受影响；
3. **归一化统一分隔符**：空格 / 下划线 / 连字符都归一成单个空格，`Non_motorized Vehicle`、`non-motorized vehicle`、`Non Motorized Vehicle` 三种写法等价，别名表写一份即可。

修复后的验证分两处，别混着看：

- **前端**：`frontend/tests/test_classes.js`（`node frontend/tests/test_classes.js`，零依赖）。第一组只给 `class_name`、故意不给 `class_id`，逐个断言 7 个真实类名解析到的 id 和中文名；第二组覆盖大小写和分隔符变体；第三组是原有的中文 / 英文别名和包含匹配，防止改策略改出新回归。这是唯一真正执行 `classes.js` 的测试。
- **后端**：`smoke_test.py --strict-classes` 打活服务的 `/api/health`，断言 7 个类名和顺序与 `backend/weights/data.yaml` 完全一致。它保证后端吐出来的就是前端别名表认得的名字。

两边合起来才闭环：后端负责「原样吐出真实类名」，前端负责「认得这 7 个名字」。`SevenClassContractTestCase` 不在这条链上——它用的是 `StubDetector`，只证明接口会把 detector 给的 7 个名字和顺序原样序列化。

## 7. 结论

- 换权重后 `/api/detect`、`/api/history`、`/api/health` 的字段名、字段类型、状态码都没变，**接口字段和调用方式不需要改，前端请求逻辑无需改**；
- 前端唯一改动是 `classes.js` 的类别别名表（`Non_motorized Vehicle` 曾误判成机动车），已由 C 在 PR #8（`d4783d1`）修复，并由 `frontend/tests/test_classes.js` 覆盖 7 类真实类名；
- 后端测试的分工：`SevenClassContractTestCase` 用 `StubDetector` 守序列化契约、不碰权重；真实权重的 7 类英文名靠 `smoke_test.py --strict-classes` 验；
- 权重文件本身不进 Git（`.gitignore` 忽略 `*.pt`），各人本地放到 `backend/weights/best.pt` 即可。
