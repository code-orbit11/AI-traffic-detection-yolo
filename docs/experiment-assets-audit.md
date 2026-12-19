# A 最终实验包口径与素材归档核查

核查人：D。核查对象：`AI_results_A_final_20261219.zip`。

## 1. 包版本与不可变内容

- 新最终包 SHA-256：`45a4f248eac9491107c3747a8cc15fb482a166e28f1e4ca3b10099f40ac07ccf`；ZIP CRC 通过。
- 包内 `SHA256SUMS.txt` 共 79 项，逐项重算全部一致。
- 旧包 `AI_results_A_final.zip` 的 SHA-256 为 `903100541155466d9940624d8fbe4952f8e932f2959eb70723e1518b84e22240`；新包已取代旧包。
- 新旧包逐文件比较显示仅 7 个说明、对比表、同预算图/JSON 发生内容变化，并新增 `MANIFEST.md`、`SHA256SUMS.txt`、删除旧 `model_comparison.csv.bak`。两份权重哈希未变：
  - YOLOv8n `best.pt`：`311f2a3371292ee8bd7c16df20401a87fa48576a2a81747057eedb99c7af4a13`
  - YOLOv8s `best.pt`：`62c025f737499b8fbd80eb765d1b3037404904904a86815d15f1240d102d2069`
- 原训练日志、PR/混淆矩阵、YOLOv8n 测试指标及 Mosaic 关闭组原始指标文件内容未变。本库只归档图片、CSV/JSON 和说明，不提交权重。

## 2. `model_comparison.csv`：训练 batch 与测速 batch

核查通过：

- YOLOv8n 基线训练 batch=16，Tesla T4；RTX 4060 测试集复评/测速统一 batch=8，单次 1,922 张逐图平均推理 1.9 ms、含前后处理 4.2 ms。
- YOLOv8s 训练 batch=8；RTX 4060 复评/测速 batch=8，推理 4.2 ms、含前后处理 6.6 ms。
- CSV 备注明确区分 train batch 与 eval/speed batch，并明确 RTX 延迟不是多次重复测量的均值或中位数。
- A 原 T4 的 2.8 ms 推理/约 5.2 ms 总耗时被标成历史硬件口径，不能直接与 RTX 4060 数值比较。
- Mosaic 关闭组两行与 D 原始结果一致：验证 Recall 0.5817、mAP@0.5 0.6238、mAP@0.5:0.95 0.3771；测试 Recall 0.5643、mAP@0.5 0.6063、mAP@0.5:0.95 0.3488。

## 3. Mosaic 同轮数对照与结论限制

核查通过的主体：

- 完整权重对比保留“开启组 50 轮、关闭组 30 轮”的轮数不同限制，同时列出软件/硬件差异。
- 新增/修订的同轮数比较取双方各训练日志第 30 轮验证指标：
  - 开启：P 72.99%、R 58.43%、mAP@0.5 62.86%、mAP@0.5:0.95 37.14%。
  - 关闭：P 73.33%、R 56.98%、mAP@0.5 61.77%、mAP@0.5:0.95 37.21%。
  - 差值范围 0.07～1.45 个百分点，方向不一致。
- 文档保留单次 seed、版本/硬件差异、无原始遮挡等级标签以及“关闭 Mosaic 不必然降低小目标 Recall”的限制。

核查发现及处理：

1. `yolov8n_baseline/training_record.md` 同时写了“无跨子集分组泄漏”和后面的“1 组 train↔val 同图重复”。前者容易被读者理解为完全无泄漏，建议改成“分组清单未发现组 ID 交叉；后续 SHA-256 核查发现 1 组同图跨 train/val，以该限制为准”。
2. A 原包 `mosaic_ablation.md` 与 `experiment_notes.md` 的“完整差距主要来自更长训练”因果语气偏强。单次 30 轮对照不能把差距定量归因。D 对仓库内的归档副本 `docs/figures/experiments/mosaic_ablation.md` 已改为“训练轮数是重要混杂因素，不能将完整差距全部归因于 Mosaic”，并修复仓库相对链接、清除行尾空格；A 的冻结源包未修改，最终正文应采用修订后的表述。

## 4. 与 D 的最终数据报告一致性

核查通过：

- 图片 12,802；原始有效实例 395,786；train/val/test 图片 8,959 / 1,921 / 1,922；7 类及顺序一致。
- 类别数、小目标 61.06%、最多/最少类比例等均与 D 的 `data-report.md` 一致。
- A 的 `dataset_quality_findings.md` 保留 D 查出的 3 组同图不同标注（其中 1 组 train↔val、1 组 val 内、1 组 test 内）和 7 张图各 1 个重复标注框（train 5、val 1、test 1）。
- A 已复核哈希并说明 `dataset_report.json` 的精确重复统计只覆盖 S2TLD；最终冻结数据未修改。报告必须写“存在重复/交叉，不是完全无泄漏”，并说明 Ultralytics 评估时在缓存层去除重复标注框。

## 5. 归档结论

- A 新包可作为后续报告、PPT、提交的唯一 A 实验口径来源；旧包不再引用。
- 本仓库 `docs/figures/training/`、`experiments/`、`errors/` 的素材均取自该新包；新增的 YOLOv8n/YOLOv8s 柱状图由冻结 `model_comparison.csv` 重绘，没有新增实验或改指标。
- D 未修改 A 的冻结源包、权重、原始数据，也未重跑实验；仅对仓库内说明副本做可追溯的路径和不改变数值的措辞修订。
- 第一项“无跨子集分组泄漏”建议仍应同步 A/F；第二项已在仓库归档副本中修正。修订不改变数值、图表、权重和实验结论方向，但可避免“完全无泄漏”或“已证明因果”的过度表述。
