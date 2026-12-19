# YOLOv8n Mosaic 数据增强消融分析

## 1. 实验设置

| 项目 | Mosaic 开启（A 基线） | Mosaic 关闭（D 消融） |
|---|---|---|
| 模型 | YOLOv8n | YOLOv8n |
| 数据 | 同一份最终 `dataset.zip` | 同一份最终 `dataset.zip` |
| epochs | 50 | 30 |
| best.pt 轮次 | 49 | 27 |
| imgsz | 640 | 640 |
| batch | 16 | 16 |
| workers | 2 | 2 |
| seed | 42 | 42 |
| mosaic | 默认 1.0 | 0.0 |
| 硬件 | Tesla T4 | RTX 4060 Laptop GPU |
| Ultralytics | 8.4.244 | 8.4.240 |

两边使用相同的数据、类别顺序、图像尺寸、batch 和随机种子，核心差异是 Mosaic 开关，但同时存在训练轮数和软件/硬件环境差异。这一点在结论中必须保留。

## 2. 完整模型对比

以下使用 A 的 50 轮 `best.pt` 与 D 的 30 轮 `best.pt` 在同一验证集和测试集上的独立评估结果：

| 子集 | 模型 | Precision | Recall | mAP@0.5 | mAP@0.5:0.95 |
|---|---|---:|---:|---:|---:|
| val | Mosaic 开启（50轮） | 72.16% | 61.47% | 64.20% | 38.94% |
| val | Mosaic 关闭（30轮） | 71.42% | 58.17% | 62.38% | 37.71% |
| test | Mosaic 开启（50轮） | 76.05% | 59.41% | 64.26% | 37.39% |
| test | Mosaic 关闭（30轮） | 70.26% | 56.43% | 60.63% | 34.88% |

直接对比最终权重时，测试集上 Mosaic 关闭组相对开启组：

- Recall 下降 2.98 个百分点；
- mAP@0.5 下降 3.63 个百分点；
- mAP@0.5:0.95 下降 2.51 个百分点；
- Precision 下降 5.79 个百分点。

![测试集总体指标对比](mosaic_overall_test_bar.png)

数据表：`mosaic_overall_comparison.csv`

## 3. 同轮数对比（第 30 轮验证集）

A 的开启组一共训练了 50 轮，而 D 的关闭组训练了 30 轮。为控制训练轮数的影响，这里使用 A 训练日志中的第 30 轮与 D 训练日志中的第 30 轮做同轮数比较：

| 设置 | 轮次 | Precision | Recall | mAP@0.5 | mAP@0.5:0.95 |
|---|---:|---:|---:|---:|---:|
| Mosaic 开启 | 30 | 72.99% | 58.43% | 62.86% | 37.14% |
| Mosaic 关闭 | 30 | 73.33% | 56.98% | 61.77% | 37.21% |
| 关闭 − 开启 | — | +0.34 pp | -1.45 pp | -1.09 pp | +0.07 pp |

![同预算验证集对比](mosaic_same_budget_val_bar.png)

同为第 30 轮时，两组差距明显缩小且方向不一致：关闭 Mosaic 的 Precision 和 mAP@0.5:0.95 略高（+0.34、+0.07 个百分点），Recall 和 mAP@0.5 略低（-1.45、-1.09 个百分点）。因此，完整 50 轮与 30 轮之间较大的总体差异不能全部归因于 Mosaic，训练时间更长是重要因素；而单次 30 轮实验也没有表现出 Mosaic 的显著优势。

数据表：`mosaic_same_budget_val.csv`

## 4. 小目标相关类别的测试集 Recall

最终 YOLO 标签没有保留“遮挡等级”字段，因此这里以非机动车、行人以及小尺寸交通灯类别的分类别 Recall 作为小目标/遮挡场景的代理指标。

| 类别 | Mosaic 开启 Recall | Mosaic 关闭 Recall | 关闭 − 开启 |
|---|---:|---:|---:|
| Motor Vehicle | 63.60% | 64.46% | +0.86 pp |
| Non_motorized Vehicle | 22.30% | 24.50% | +2.20 pp |
| Pedestrian | 27.80% | 29.76% | +1.96 pp |
| Traffic Light-Red Light | 80.90% | 79.98% | -0.92 pp |
| Traffic Light-Yellow Light | 65.00% | 50.00% | -15.00 pp |
| Traffic Light-Green Light | 90.40% | 89.76% | -0.64 pp |
| Traffic Light-Off | 65.80% | 56.58% | -9.22 pp |

![分类别 Recall 对比](mosaic_per_class_recall_test_bar.png)

数据表：`mosaic_per_class_recall_test.csv`

关闭 Mosaic 后：

- 非机动车和行人的 Recall 没有下降，分别提高 2.20 和 1.96 个百分点；但它们的 mAP@0.5 分别下降 2.05 和 1.49 个百分点，说明召回略增但预测排序和精确性变差。
- 黄灯和交通灯关闭的 Recall 分别下降 15.00 和 9.22 个百分点，说明这些少数类受训练轮数/增强策略影响更大，或两次训练的优化轨迹不同。
- 结合同预算总体对比，当前实验不足以支持“关闭 Mosaic 会导致小目标召回明显下降”的强结论。

## 5. 结论

在完整交付的模型上，Mosaic 开启并训练 50 轮的 YOLOv8n 在测试集上的总体 Precision、Recall、mAP@0.5 和 mAP@0.5:0.95 均高于关闭 Mosaic 的 30 轮模型，其中 mAP@0.5 高 3.63 个百分点、总体 Recall 高 2.98 个百分点。

严格取第 30 轮对比时，两组差异缩小到 0.07～1.45 个百分点，且 Precision/mAP@0.5:0.95 与 Recall/mAP@0.5 的方向相反。训练轮数是重要混杂因素，不能将完整差距全部归因于 Mosaic；单次实验下 Mosaic 本身的独立增益有限。关闭 Mosaic 并未降低非机动车和行人的 Recall，却明显降低了黄灯和关闭交通灯的 Recall。

## 6. 局限性

1. A 基线训练 50 轮，D 消融训练 30 轮，训练轮数是重要混杂因素；同轮数比较虽然已使用第 30 轮日志，但仍是单次随机种子且两组 Ultralytics/PyTorch 版本不同，绝对差值不能视为严格因果效应。
2. 两组软件版本和训练硬件不同（Ultralytics 8.4.244/T4 与 8.4.240/RTX 4060），小幅差异可能包含环境波动。
3. 最终标签未保留 VisDrone 原始遮挡等级，因此“遮挡/小目标”使用非机动车、行人和交通灯分类别 Recall 作为代理，而不是严格的遮挡子集统计。
4. D 的数据质量核查发现 3 组内容完全相同但标注不同的图片，其中 1 组跨 train/val；详见 [D 的正式数据探查报告](../../data-report.md) 与 [校验问题明细](../dataset/validation_issues.csv)。为保证 A 基线与 D 消融使用同一份冻结数据，本轮未改动数据，结果在最终报告中应作为局限如实说明。

## 7. 交付文件

- `mosaic_overall_test_bar.png`：完整权重测试集总体指标柱状图
- `mosaic_same_budget_val_bar.png`：同为 30 轮预算的验证集对比图
- `mosaic_per_class_recall_test_bar.png`：测试集分类别 Recall 柱状图
- `mosaic_overall_comparison.csv`
- `mosaic_same_budget_val.csv`
- `mosaic_per_class_recall_test.csv`
- `mosaic_comparison_summary.json`
- D 原始总体/分类别指标、训练曲线和混淆矩阵
