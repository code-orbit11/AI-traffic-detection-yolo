# 前后端真实联调记录（任务 E）

## 1. 联调环境

- 后端：Flask
- 模型：YOLOv8s `best.pt`（7 类）
- 模型加载设备：CUDA (`cuda:0`)
- 前端：原生 HTML + CSS + JavaScript + Canvas
- 访问地址：`http://127.0.0.1:5000/`

## 2. 联调结果

已完成 YOLOv8s 前后端真实联调。后端在 CUDA 上成功加载 7 类 `best.pt`，`/api/health`、`/api/detect`、`/api/history` 和 `/uploads` 均正常。Chrome 页面上传示例图后成功显示 53 个检测框，统计结果与接口返回一致，`Non_motorized Vehicle` 正确显示为紫色“非机动车”，历史记录缩略图和回看正常。未发现阻塞问题。

## 3. 验证明细

| 检查项 | 结果 |
| --- | --- |
| `/api/health` | 通过：`status=ok`、`loaded=true`、7 类 |
| `/api/detect` | 通过：示例图检出 53 个目标 |
| 类别名称 | 通过：7 类名称与 `data.yaml` 一致 |
| 类别映射 | 通过：`Non_motorized Vehicle` 显示为“非机动车” |
| 统计面板 | 通过：各类别数量合计 53，与接口一致 |
| `/api/history` | 通过：记录包含 `image_url` 和 `detections` |
| 历史回看 | 通过：缩略图和记录回看正常 |
| `/uploads/<name>` | 通过：HTTP 200，图片可访问 |
| 前端页面 | 通过：接口状态显示“接口已连接” |
| `smoke_test.py` | 通过：检测接口、汇总统计、历史记录、原图访问、异常参数校验全部通过 |

示例图检测结果：

- 机动车：34
- 非机动车：7
- 行人：11
- 红灯：0
- 黄灯：1
- 绿灯：0
- 交通灯关闭：0
- 合计：53

## 4. 测试数据说明

测试过程中在以下位置生成了 3 条演示记录：

```text
backend\instance\detections.db
backend\uploads\
```

如需清空历史重新演示，请先停止后端，再删除上述数据库文件和上传目录中的测试图片，重新启动后端即可。

## 5. 结论

YOLOv8s 已完成真实模型接入和页面联调，核心链路“上传 → 推理 → 画框 → 统计 → 历史”验证通过。最终运行 `smoke_test.py`，检测接口、汇总统计、历史记录、原图访问和异常参数校验全部通过，无阻塞问题。
