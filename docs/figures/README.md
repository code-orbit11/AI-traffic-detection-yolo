# 报告与 PPT 图表素材索引

本目录只保存报告、PPT 和答辩所需的图片、表格及说明；原始数据集、训练权重 `.pt` 和完整训练输出不进入 Git。

## dataset

由 D 的 `scripts/analyze_dataset.py` 从最终冻结 `dataset.zip` 只读生成：

- `class_distribution.png`：七类实例分布与稀有类局部放大。
- `bbox_size_distribution.png`：小/中/大目标尺寸分布。
- `class_counts.csv`、`split_class_proportions.csv`、`bbox_size_summary.csv`。
- `validation_issues.csv`：重复图片与 7 个重复标注框明细。
- `analysis_summary.json`：完整统计与图片内容指纹。

正式报告见 [`../data-report.md`](../data-report.md)。

## training

从 A 最终统一实验包 `AI_results_A_final_20261219.zip` 机械归档，未修改图片或 CSV：

| 文件前缀 | 来源 | 说明 |
| --- | --- | --- |
| `yolov8n_baseline_*` | `AI_results_A/yolov8n_baseline/` | YOLOv8n 基线训练曲线、PR 曲线、混淆矩阵和 `results.csv`；Tesla T4、50 轮、训练 batch=16 |
| `yolov8s_*` | `AI_results_A/yolov8s_comparison/` | YOLOv8s 对比训练曲线、PR 曲线、混淆矩阵和 `results.csv`；RTX 4060、50 轮、训练 batch=8 |

`*_confusion_matrix_normalized.png` 是行归一化版本。训练曲线用于展示损失与验证指标随 epoch 的变化；PR 曲线和混淆矩阵用于模型效果与错误分析。不同硬件的训练耗时或延迟不可直接混用。

## experiments

均来自最终统一实验包；其中 `yolov8n_vs_yolov8s_test_metrics.png` 是 D 从包内冻结的 `model_comparison.csv` 重新绘图，不含新指标：

- `model_comparison.csv`：YOLOv8n、YOLOv8s、Mosaic 关闭组最终对比表。训练 batch 与 RTX 4060 测速 batch 已在备注中区分。
- `yolov8n_vs_yolov8s_test_metrics.png`：同一测试集上两模型的 Precision、Recall、mAP@0.5、mAP@0.5:0.95 对比。
- `mosaic_ablation.md`、`mosaic_overall_comparison.csv`、`mosaic_same_budget_val.csv`、`mosaic_per_class_recall_test.csv`、`mosaic_comparison_summary.json`：Mosaic 开启/关闭分析。
- `mosaic_overall_test_bar.png`：最终权重测试集对比；须保留“开启 50 轮、关闭 30 轮”的轮数限制。
- `mosaic_same_budget_val_bar.png`：双方均取各自第 30 轮验证指标的同轮数比较。
- `mosaic_per_class_recall_test_bar.png`：最终权重各类别测试 Recall；50 轮对 30 轮，仅作描述性对比，不能单独归因于 Mosaic。

`mosaic_ablation.md` 和实验记录明确说明：两组软件版本、硬件、训练轮数不同，且只有单次随机种子，不能作严格因果结论；原始标签未保留 VisDrone 遮挡等级，非机动车/行人与交通灯只作为小目标相关的代理类别。

仓库内说明副本为适配路径和避免口径冲突做了最小文字修订：清除 `mosaic_ablation.md` 的行尾空格；将两处不存在的 `dataset_quality_findings.md` 相对链接改到 D 的正式报告 `../../data-report.md` 与校验明细 `../dataset/validation_issues.csv`；把 Mosaic 结论统一为“训练轮数是重要混杂因素，不能将完整差距全部归因于 Mosaic”。图片、CSV、JSON、指标与 A 原始冻结包均未改动。

## errors

从最终实验包的 `AI_results_A/yolov8n_baseline/` 归档：

- `error_analysis.md`：分析对象、混淆矩阵结论、3 个典型案例、原因和改进方向。
- `error_cases/`：3 个案例的完整标注图与局部放大图，Markdown 中的图片链接保持有效。
- `test_error_summary.json`、`test_confusion_counts.csv`、`test_false_negative_counts.csv`：`conf=0.25` 推理协议下的测试错误统计，不等同于 Ultralytics 计算 mAP 的协议。
- 错误分析必须保留的数据限制：最终数据存在 3 组同图不同标注，其中 1 组跨 train/val；7 张图各含 1 个重复标注框。

## 版本来源

- 唯一有效的 A 实验源包：`AI_results_A_final_20261219.zip`，SHA-256 `45a4f248eac9491107c3747a8cc15fb482a166e28f1e4ca3b10099f40ac07ccf`。
- 旧包 `AI_results_A_final.zip` 已由 A 标记为历史版本，不再用于报告。
- 本目录不保存 `best.pt`；完整权重只保留在 A 最终包或课程提交材料中。
- 逐项口径核查见 [`../experiment-assets-audit.md`](../experiment-assets-audit.md)。
