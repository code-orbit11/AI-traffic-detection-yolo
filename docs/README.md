# 项目文档索引

本目录用于存放项目报告、设计说明、接口文档、操作手册、实验材料及答辩素材。

| 文档 | 负责人 | 状态 |
| --- | --- | --- |
| 需求分析 | F | 待编写 |
| 系统设计说明 | F | 待编写 |
| [API 接口文档](api.md) | B | 已完成 |
| [换 best.pt 回归记录（YOLOv8n）](regression-best-pt.md) | B | 已完成（2026-12-17） |
| [换 YOLOv8s 权重回归记录](regression-yolov8s.md) | B | 已完成（2026-12-18） |
| [环境配置文档](environment.md) | D | 已完成首版（Windows / macOS / Colab） |
| [数据说明与探查方法](data.md) | D | 已完成（接入约定、统计口径、报告草稿） |
| 数据探查自动报告 | D | 脚本已完成；待 A 提供真实 `dataset/` 后运行生成 `data-report.md` |
| 操作手册与常见问题 | F / E | 待编写 |
| AI 实验报告 | A | 待编写 |

## figures 目录约定

- `dataset/`：类别分布、标注框尺寸分布等数据图表
- `training/`：损失曲线、mAP 曲线、混淆矩阵
- `experiments/`：模型对比图、Mosaic 消融图
- `errors/`：误检与漏检截图
- `system/`：前端页面与系统运行截图

> 大型数据集、模型权重和训练输出不要提交到本目录，应通过网盘、Release 或课程提交包交付。
