# 交通场景目标检测与可视化系统

基于 YOLOv8 的交通场景目标检测 Web 应用，面向交通路口图片的智能分析场景。

> 当前状态：项目骨架已初始化，功能代码、实验数据和文档正在持续补充。

## 项目简介

系统支持用户上传交通场景图片，由后端加载 YOLOv8 模型完成目标检测，并在前端原图上绘制边界框、类别、置信度及统计结果；检测记录可保存至 SQLite 并在历史记录中回看。

另外支持上传视频做**抽帧检测**：按固定间隔抽帧（默认每秒 1 帧、单次最多 30 帧），逐帧复用同一个模型推理，前端用时间轴缩略图 + 折线图展示各类目标随时间的变化，并可与原视频进度联动。

## 功能规划

- [ ] 图片上传、格式校验与本地预览
- [ ] YOLOv8 交通场景目标检测
- [ ] Canvas 边界框、类别及置信度可视化
- [ ] 各类别数量与平均置信度统计
- [ ] 检测历史记录保存与回看
- [ ] 视频上传、抽帧检测与时间轴回看
- [ ] 完整的前后端 RESTful API 联调
- [ ] 模型对比、Mosaic 消融与错误分析

## 技术栈

| 模块 | 技术 |
| --- | --- |
| 前端 | HTML + CSS + JavaScript + Canvas |
| 后端 | Python + Flask |
| AI 模型 | Ultralytics YOLOv8n / YOLOv8s |
| 数据库 | SQLite |
| 通信方式 | HTTP RESTful API |

## 目录结构

```text
AI-traffic-detection-yolo/
├── README.md
├── .gitignore
├── backend/          # Flask 后端、模型推理与数据库
├── frontend/         # 页面、上传交互与 Canvas 可视化
└── docs/
    ├── README.md     # 项目文档索引
    └── figures/      # 数据图表、训练曲线、混淆矩阵与截图
```

## 数据集

> 2026-12-17 已收到 A 交付的最终数据集并在本地完成核验：12,802 张图片、395,786 个实例、7 类。原始数据与权重不入库；真实统计、图表与质量核查见 [docs/data-report.md](docs/data-report.md)，接入约定与报告稿见 [docs/data.md](docs/data.md)。最终包仍存在少量重复图片/标注问题，已在报告中如实列出，未擅自修改原始数据。

预期采用 7 类 YOLO 格式交通场景数据集：

```text
dataset/
├── images/
│   ├── train/
│   ├── val/
│   └── test/
├── labels/
│   ├── train/
│   ├── val/
│   └── test/
└── data.yaml
```

`data.yaml` 需要提交到仓库；原始数据集、训练权重和训练输出不提交到 Git。

## AI 实验

### 模型对比

| 模型 | mAP@0.5 | mAP@0.5:0.95 | 推理延迟（ms/张） | 备注 |
| --- | ---: | ---: | ---: | --- |
| YOLOv8n | 待补充 | 待补充 | 待补充 | 基线模型 |
| YOLOv8s | 待补充 | 待补充 | 待补充 | 对比模型 |

### 手机视角适配模型（平衡版）

> 2026-12-24 已将手机视角平衡版 YOLOv8s 接入 `backend/weights/best.pt`，默认推理尺寸 `800`。

| 评估口径 | 道路试点模型 | 手机平衡版 |
| --- | ---: | ---: |
| 手机 131 张三折 OOF mAP@0.5 | 0.6428 | **0.6672** |
| 手机 131 张三折 OOF Recall | 0.5720 | **0.5985** |
| 原测试集 mAP@0.5（imgsz=800） | 0.7521 | 0.7453（-0.68pp） |
| KITTI 验证集 mAP@0.5（imgsz=800） | 0.7988 | 0.7955（-0.33pp） |

手机标签为多模型候选 + 视觉复核的 AI 辅助核验版，不是独立人工双盲金标；黄灯为 0 个可确认样本、关闭交通灯仅 5 个实例，结果需结合这些局限理解。详见 [手机视角平衡版回归记录](docs/regression-phone-light.md)。

### Mosaic 消融实验

> 待补充开启/关闭 Mosaic 后的 Recall 对比、柱状图和结论。

### 错误分析

> 待补充典型误检、漏检截图及原因分析。

## 快速开始

> 完整的环境安装（含 Colab、CUDA 检查）见 D 的环境配置文档；下面是后端跑通的最小步骤。

```bash
# 1. 克隆仓库
git clone https://github.com/code-orbit11/AI-traffic-detection-yolo.git
cd AI-traffic-detection-yolo

# 2. 创建并激活虚拟环境
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # macOS/Linux: source .venv/bin/activate

# 3. 安装依赖
pip install -r requirements.txt

# 4. 启动后端（同时托管 frontend/，无需另起前端服务）
python app.py

# 5. 浏览器打开
#    http://127.0.0.1:5000/
```

权重：默认加载 `backend/weights/best.pt`，当前为**手机视角平衡版 YOLOv8s**（7 类，默认 `IMG_SIZE=800`）；原 YOLOv8s 备份在 `backend/weights/yolov8s_original_best.pt`，回退时复制成 `best.pt` 并以 `--imgsz 640` 启动。权重不入库，需从团队共享包获取；没有权重时退回官方 `yolov8n.pt`。详见 [手机视角平衡版回归记录](docs/regression-phone-light.md)。
接口细节见 [docs/api.md](docs/api.md)，联调自检用 `python backend/smoke_test.py`。

## 团队分工

| 成员 | 主要职责 |
| --- | --- |
| A | AI 训练、模型对比、消融实验与错误分析 |
| B | Flask 后端、检测接口、SQLite 历史记录 |
| C | 前端上传、Canvas 画框与统计面板 |
| D | 数据探查、环境文档、数据材料归档 |
| E | 前后端联调、问题排查与演示保障 |
| F | 项目文档、操作手册、PPT 与最终打包 |

## 文档

- [文档索引](docs/README.md)
- [API 接口文档](docs/api.md)（B 已完成）
- [环境配置文档](docs/environment.md)（D 已完成首版，含 Windows、macOS 与 Colab）
- [数据说明与探查方法](docs/data.md)（D 已按最终数据更新）
- [真实数据探查报告](docs/data-report.md)（D 已完成统计、图表与划分核验）
- [手机视角平衡版权重接入与回归记录](docs/regression-phone-light.md)（已完成，2026-12-24）
- 需求分析与系统设计：待补充
- 操作手册：待补充

## 提交检查

- [ ] 完整可运行的 `backend/` 与 `frontend/` 源码
- [ ] `requirements.txt`、环境配置文档和运行说明
- [ ] `best.pt`、`data.yaml`、训练曲线与实验图表
- [ ] 项目报告、答辩 PPT 和系统文档
- [ ] 按课程要求将材料打包为“组号_学号1---学号5.zip”
