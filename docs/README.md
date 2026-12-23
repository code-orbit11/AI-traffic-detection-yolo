# 项目文档索引

本目录用于存放项目报告、设计说明、接口文档、操作手册、实验材料及答辩素材。

| 文档 | 负责人 | 状态 |
| --- | --- | --- |
| 需求分析 | F | 待编写 |
| 系统设计说明 | F | 待编写 |
| [API 接口文档](api.md) | B | 已完成 |
| [换 best.pt 回归记录（YOLOv8n）](regression-best-pt.md) | B | 已完成（2026-12-17） |
| [换 YOLOv8s 权重回归记录](regression-yolov8s.md) | B | 已完成（2026-12-18） |
| [手机视角平衡版权重接入与回归记录](regression-phone-light.md) | 集成 | 已完成（2026-12-24） |
| [环境配置文档](environment.md) | D | 已完成（Windows / macOS / Colab，含本机 CUDA 训练实测） |
| [数据说明与探查方法](data.md) | D | 已按最终数据更新（含真实统计、质量发现与报告稿） |
| [数据探查自动报告](data-report.md) | D | 已完成：12,802 张图片、395,786 个实例；含重复/泄漏核查 |
| [前后端联调记录](integration-test.md) | E | 已完成 |
| [报告图表素材索引](figures/README.md) | D / A | 已归档训练、实验和错误分析素材（不含权重） |
| [A 最终实验包口径核查](experiment-assets-audit.md) | D | 已核对；归档副本措辞已修订，一项措辞建议待 A/F 同步 |
| 操作手册与常见问题 | F / E | 待编写 |
| AI 实验报告 | A | 待编写 |

## figures 目录约定

- `dataset/`：类别分布、标注框尺寸分布等数据图表
- `training/`：损失曲线、mAP 曲线、混淆矩阵
- `experiments/`：模型对比图、Mosaic 消融图
- `errors/`：误检与漏检截图
- `system/`：前端页面与系统运行截图

> 大型数据集、模型权重和训练输出不要提交到本目录，应通过网盘、Release 或课程提交包交付。
