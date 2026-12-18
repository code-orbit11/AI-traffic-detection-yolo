# 交通场景目标检测可视化系统环境配置

本文面向第一次拿到仓库的组员、后端与数据文档维护者以及答辩演示人员。按本文配置一套根目录虚拟环境后，可以运行后端推理、数据探查脚本和本地 YOLO 训练；前端是原生 HTML、CSS 与 JavaScript，不需要安装 Node.js 或执行构建。

本项目锁定 **64 位 CPython 3.12**。截至 2026-12-16，基础解释器校验使用 Python 3.12.7；其他 Python 版本不在本次依赖锁定范围内。

## 1. 准备内容与文件约定

| 文件或目录 | 是否需要安装 | 用途 |
| --- | --- | --- |
| `requirements.in` | 否 | 统一依赖的源清单，只写直接依赖和版本范围 |
| `requirements.txt` | 是 | 由 uv 实际解析生成的跨平台锁定清单，包含 66 个直接与间接依赖 |
| `backend/requirements.txt` | 否 | 后端模块自己的最小范围清单，保留给 B 独立维护 |
| `frontend/` | 否 | 原生前端，浏览器直接访问由 Flask 托管的页面 |
| `dataset/` | 数据到位后需要 | 训练与数据探查输入，体积大，不提交 Git |
| `runs/`、`*.pt` | 训练后生成 | 训练输出和权重，不提交 Git；按课程提交要求另行交付 |

日常安装以仓库根目录的 `requirements.txt` 为准。`requirements.in` 是给维护者改版本范围用的，不要直接把它当成可复现锁定结果。Python 依赖已经由 uv 解析成功；不同平台安装时 pip 会按锁定文件中的环境标记自动选择对应发行包。

## 2. 安装 Python 3.12

Windows 从 [python.org](https://www.python.org/downloads/windows/) 安装 64 位 Python 3.12，并在安装界面勾选 “Add python.exe to PATH”。macOS 从 [python.org](https://www.python.org/downloads/macos/) 安装通用安装包，或使用已配置好的 Homebrew Python 3.12。Linux 与 Colab 使用发行版或运行时自带的 Python 3.12 即可。

打开新的终端，确认版本：

```powershell
# Windows PowerShell
python --version
```

```bash
# macOS / Linux
python3.12 --version
```

输出应以 `Python 3.12.` 开头。不要直接向系统 Python 或 Anaconda base 环境安装本项目的全部依赖，下面统一建立项目虚拟环境。

## 3. 创建虚拟环境并安装依赖

### 3.1 Windows PowerShell

```powershell
cd AI-traffic-detection-yolo
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

若 PowerShell 拒绝执行激活脚本，可只对当前窗口临时放开，无需修改全局策略：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

也可以改用传统 `cmd.exe`：

```bat
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 3.2 macOS 与 Linux

```bash
cd AI-traffic-detection-yolo
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

macOS 没有 NVIDIA CUDA，后端可在 CPU 上运行，带 Apple Silicon 的机器也可显式尝试 `DEVICE=mps`；训练算力通常不如带独立显卡的 Windows 主机或 Colab。Linux 若 `import cv2` 报缺少 `libGL.so.1`，先安装系统图形库：

```bash
sudo apt-get update
sudo apt-get install -y libgl1 libglib2.0-0 fonts-noto-cjk
```

`fonts-noto-cjk` 只用于数据图表中文显示，不参与模型推理。macOS 可使用系统自带的苹方字体，Windows 可使用微软雅黑或黑体。

### 3.3 可选：用 uv 安装与更新锁定文件

组员使用 pip 即可。负责维护依赖的组员若已安装 uv，可用下面的命令获得更快的安装，并在 `requirements.in` 变更后重建锁文件：

```bash
uv pip install -r requirements.txt
uv pip compile requirements.in --universal --python-version 3.12 -o requirements.txt
```

锁文件由命令重新生成，不要手工改动其中版本。升级依赖后应至少执行第 4 节的环境检查、后端单元与冒烟测试，以及数据脚本的单元测试。

## 4. 检查依赖与 GPU

先在仓库根目录运行环境检查脚本。它会验证九个关键包是否“装得上且 import 得动”，并单独报告 PyTorch CUDA：

```bash
python scripts/verify_environment.py
```

九个关键包全部可用时退出码为 0，并明确区分“CPU 环境就绪、GPU 训练尚未就绪”与“CUDA 训练可用”；缺包或导入失败时退出码为 1，会列出失败原因。`nvidia-smi` 有输出不代表第二步已通过，必须同时看脚本的 PyTorch CUDA 段。需要把结果贴给 E 排障时，可输出机器可读版本：

```bash
python scripts/verify_environment.py --json
```

也可以直接做最核心的 GPU 判断：

```bash
nvidia-smi
```

```bash
python -c "import torch; print('torch:', torch.__version__); print('CUDA可用:', torch.cuda.is_available()); print('设备数:', torch.cuda.device_count()); print('设备:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else '无')"
```

判断口径：

- `nvidia-smi` 能列出显卡，只说明驱动可见；还必须满足 `torch.cuda.is_available()` 为 `True`，YOLO 才能用 GPU 训练。
- 若 `torch` 的 CUDA build 为 `None`，但机器有 NVIDIA 显卡，说明安装到了 CPU 版或与驱动不匹配的版本。按 [PyTorch 官方安装选择器](https://pytorch.org/get-started/locally/) 选择与本机驱动兼容的 wheel 重新安装；若改动 `torch` / `torchvision` 版本，负责依赖的组员应同步更新 `requirements.in` 与 `requirements.txt`。
- 后端默认 `DEVICE` 为空，会自动选择 `cuda:0` 或 `cpu`。需要强制 CPU 时运行 `python app.py --device cpu`。
- 没有本地 NVIDIA GPU、CUDA 不可用或显存不足时，仍可完成 CPU 推理、数据统计和文档工作；模型训练使用第 7 节的 Colab。

### 4.1 Windows 实机验证记录

2026-12-16 至 2026-12-18 在一台 Windows 11、AMD64、Python 3.12.7 的机器上完成了以下实测。测试机有 NVIDIA GeForce RTX 4060 Laptop GPU（8 GB 显存，驱动 617.71）。首次按锁文件安装得到 CPU 版 PyTorch；随后为实际 GPU 训练替换了同版本官方 CUDA 13.2 wheel，最终环境与训练结果如下。

| 验证项 | 实际结果 |
| --- | --- |
| 锁定依赖安装 | 在仓库根目录创建 `.venv`，`uv pip install -r requirements.txt` 成功安装 46 个包；虚拟环境约 940 MB |
| 关键包导入 | Flask 3.1.3、Ultralytics 8.4.240、OpenCV 5.1.0.95、NumPy 2.5.5、Pillow 13.0.0、PyYAML 6.0.5、Matplotlib 3.11.2 均可导入 |
| 初次安装的 PyTorch | 直接按 `requirements.txt` 在本机 Windows 安装得到 `torch 2.15.0+cpu`、`torchvision 0.29.2+cpu`；此时 CUDA 不可用，仅 CPU 推理/分析就绪。这是 Windows 复现时需要注意的锁文件边界 |
| 最终 PyTorch CUDA | 人工替换为同版本官方 `torch 2.15.0+cu132`、`torchvision 0.29.2+cu132` 后，`scripts/verify_environment.py` 输出“**环境就绪，PyTorch CUDA 训练可用**”：CUDA 13.2，1 张 RTX 4060 Laptop GPU（8.0 GB）；CUDA 矩阵乘法实测通过 |
| 后端单元测试 | 在 `.venv` 中运行 23 项测试，全部通过 |
| 数据脚本单元测试 | 在 `.venv` 的锁定依赖中运行 3 项测试，全部通过 |
| 后端真实推理 | 显式指定 `--device cpu`，加载官方 `yolov8n.pt`（6,549,796 字节，COCO 80 类）；模型加载 2.33 秒，预热 184.2 毫秒 |
| 真实接口冒烟 | 使用仓库 2047×1152、3.37 MB 的交通演示图，上传检测返回 20 个目标、单次 `inference_ms=57.8`；健康检查、JSON 字段、原图坐标、类别统计、SQLite 历史回看、上传原图和错误格式校验全部通过 |
| 本地 GPU 训练 | 在最终 CUDA 环境中完成 YOLOv8n 关闭 Mosaic 组 30/30 轮：`mosaic=0.0`、`imgsz=640`、`batch=16`、`workers=2`、`seed=42`；`results.csv` 30 行完整，验证/测试与权重正常生成 |

这里的 57.8 毫秒是首次 CPU 环境中的一次真实推理观测值，不是重复测量的模型对比延迟；官方 COCO 权重也只用于验证系统链路，其 80 类结果不能填入项目的 7 类模型效果表。冒烟测试生成的上传图片与 SQLite 记录已清理，官方权重保留在本地 `backend/weights/yolov8n.pt` 供后续复验，权重与虚拟环境均不提交 Git。

截至 2026-12-18，本机最终 `.venv` 已完成 GPU 版 PyTorch 替换，并实际完成上述 30 轮 RTX 4060 训练；`docs/data.md` 中“RTX 4060 CUDA 训练环境可用、D 已完成 30 轮关闭 Mosaic”的结论与本记录一致。由于 `requirements.txt` 在 Windows 的干净安装仍可能得到 CPU 版，其他成员本地训练时须按上一节安装匹配驱动的 CUDA wheel，并重新运行 `scripts/verify_environment.py` 确认输出“PyTorch CUDA 训练可用”。Colab 流程仍未由 D 在本机之外实测，不写成已验证。

## 5. 启动系统

后端由 Flask 同时提供 REST 接口与 `frontend/` 静态页面，所以演示只需启动一个服务。打开一个已激活 `.venv` 的终端：

```powershell
cd backend
python app.py
```

浏览器打开 <http://127.0.0.1:5000/>。首次没有 `best.pt` 且没有本地官方权重时，Ultralytics 会下载约 6 MB 的 `yolov8n.pt` 作为兜底；这只能验证系统链路，不代表 7 类交通模型效果。A 的 `best.pt` 到位后放到 `backend/weights/best.pt` 并重启，或使用 `--model` 指向权重绝对路径。

再开一个激活同一虚拟环境的终端做接口自检：

```powershell
cd backend
python -m unittest discover -s tests -v
python smoke_test.py
```

`smoke_test.py` 需要后端已经启动。换网络端口时用 `python app.py --port 5001`，并给自检脚本传 `-u http://127.0.0.1:5001`。前端支持拖拽或粘贴截图；“离线演示”只用于无后端时检查画框，不会调用模型，报告中不要把离线演示截图当成真实推理结果。

纯静态或假后端预览不需要安装任何包：

```powershell
cd frontend
python mock/server.py
```

访问 <http://127.0.0.1:5173/> 即可。

## 6. 运行数据探查与验证脚本

数据探查只读 `dataset/`，不会修改标注，也不需要 GPU 或模型权重。A 按仓库约定放好 `images/{train,val,test}`、`labels/{train,val,test}` 与 `dataset/data.yaml` 后，在仓库根目录执行：

```powershell
python scripts/analyze_dataset.py --dataset dataset --strict
```

默认写出 `docs/data-report.md` 与 `docs/figures/dataset/` 下的两张 PNG、四份 CSV 和一份 JSON。`--strict` 表示有 ERROR 级问题（例如跨子集图片内容重复、标注越界、孤立标注）时返回退出码 2，文件仍会生成供排查；不加时即使有 ERROR 也返回 0。只重建表格和报告、不画图时加 `--no-charts`。

不依赖真实数据集即可验证分析脚本：

```powershell
python -m unittest tests.test_analyze_dataset -v
```

三个测试用临时合成小样本验证类别实例数、COCO 面积分档、跨子集改名重复识别、非法标注行、报告与图表文件生成。它们只证明统计程序行为正确，不代表项目真实数据的统计结果。

## 7. 本地 GPU 训练与 Colab

### 7.1 本地 NVIDIA GPU

先完成第 3、4 节并确认 CUDA 可用，再让 `data.yaml` 与实际数据目录匹配。下面只是环境层面的启动示例，模型、轮数、早停和增强参数以 A 的实验方案为准：

```powershell
yolo checks
yolo detect train model=yolov8n.pt data=dataset/data.yaml imgsz=640 batch=16 epochs=100 patience=25 device=0 project=runs/detect name=yolov8n
```

常见显存适配：8 GB 显存通常可从 `batch=16` 起步；若出现 `CUDA out of memory`，改为 `batch=8` 或更小并记录实际值。Windows 数据加载若遇到多进程问题，可降低 `workers`。训练输出在 `runs/detect/`，不要把 `.pt` 或整个 `runs/` 提交 Git；把 `best.pt`、指标 CSV、曲线和混淆矩阵按 F 的归档规则另行交付。

### 7.2 没有本地 GPU 时使用 Colab

1. 把数据集上传到网盘或作为 Release 附件，不要提交到 GitHub。Colab 打开后选择 **Runtime → Change runtime type → T4 GPU**，保存并确认右上角运行时为 GPU。
2. 新开代码单元检查 GPU：

   ```python
   !nvidia-smi
   ```

3. 获取仓库。公开仓库可直接克隆；若网络不稳定，也可把仓库 ZIP 上传到 `/content` 后解压：

   ```python
   !git clone https://github.com/code-orbit11/AI-traffic-detection-yolo.git
   %cd AI-traffic-detection-yolo
   ```

4. 安装锁定依赖。Linux 的锁定文件会带上 PyTorch 所需的 CUDA 运行时包，安装体积较大，完成后按提示必要时重启运行时：

   ```python
   !python -m pip install -r requirements.txt
   ```

5. 把 A 提供的数据集压缩包放到 Google Drive 或临时上传，解压到 `/content/AI-traffic-detection-yolo/dataset`，并确认 `dataset/data.yaml` 的 `path` 指向 Colab 上真实位置。下面命令用于确认目录，不要把占位路径当成真实下载地址：

   ```python
   !ls dataset
   !ls dataset/images
   !ls dataset/labels
   ```

6. 在 Colab 内检查环境与 GPU，然后跑数据探查或训练：

   ```python
   !python scripts/verify_environment.py
   !python scripts/analyze_dataset.py --dataset dataset --strict
   !yolo detect train model=yolov8n.pt data=dataset/data.yaml imgsz=640 batch=16 epochs=100 patience=25 device=0 project=runs/detect name=yolov8n
   ```

   T4 显存不足时把 `batch` 调小，并在一次显存不足错误后重启运行时清空显存；调整值应记入实验记录。

7. Colab 运行时会回收，训练完立即把 `best.pt`、`results.csv`、曲线、混淆矩阵和报告图表复制到 Google Drive。建议在单独单元挂载并复制：

   ```python
   from google.colab import drive
   drive.mount('/content/drive')
   # 示例目标目录需先在 Drive 中创建；按 A 的命名约定修改。
   !mkdir -p /content/drive/MyDrive/traffic-yolo-outputs
   !cp -r runs/detect/yolov8n /content/drive/MyDrive/traffic-yolo-outputs/
   ```

Colab 需要 Google 账号与网络；课程提交包仍必须包含训练好的模型文件或课程认可的下载方式，不能只留一个会过期的 Colab 链接。

## 8. 常见问题速查

| 现象 | 处理 |
| --- | --- |
| PowerShell 报“禁止运行脚本” | 仅在当前窗口执行 `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` 后再激活 |
| `python` 不是 3.12 或找不到命令 | 用 `py -0p`（Windows）查看已装版本，或显式用 Python 3.12 的完整路径创建虚拟环境 |
| `verify_environment.py` 报缺包 | 确认提示符前有 `(.venv)`，再执行 `python -m pip install -r requirements.txt` |
| `torch.cuda.is_available()` 为 `False` | 先看 `nvidia-smi` 是否正常，再看 PyTorch 是否为匹配驱动的 CUDA build；不要只凭显卡型号判断 |
| Linux `import cv2` 报 `libGL.so.1` | 安装 `libgl1 libglib2.0-0` 后重开终端 |
| 图表中文显示方框 | 安装中文字体并清理 Matplotlib 字体缓存，再重跑数据脚本；Windows 通常已有微软雅黑 |
| 后端 5000 端口被占 | 加 `--port 5001`；自检脚本同步加 `-u http://127.0.0.1:5001`，前端用 `?api=http://127.0.0.1:5001` |
| 首次检测很慢或启动卡在下载 | 等待官方 `yolov8n.pt` 下载或由 A/B 提供本地权重；A 的 `best.pt` 到位后优先加载它 |
| 数据脚本报告 `nc` 不一致或找不到目录 | 先修 `data.yaml` 的 `nc/names` 和约定目录，不要直接修改脚本绕开校验 |
| Colab 训练中断 | 缩小 `batch` 或换更低开销配置后重跑；输出必须及时复制到 Drive |

环境类问题先保留 `python scripts/verify_environment.py --json` 的完整输出和命令原文，再交给 E 排查；这样能区分缺包、版本冲突、系统库缺失与 GPU 驱动问题。
