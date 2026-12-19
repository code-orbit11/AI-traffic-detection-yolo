# YOLOv8n 错误分析

## 1. 分析对象与方法

- 模型：YOLOv8n，`best.pt`（第 49 轮，测试集 mAP@0.5 = 0.6426，mAP@0.5:0.95 = 0.3739）。
- 官方测试指标：Precision = 0.7605，Recall = 0.5941。
- 验证集混淆矩阵来自训练产物 `confusion_matrix.png`。
- 为挑选可视化案例，使用 `best.pt` 对全部 1922 张测试图做了一次推理，参数为 `imgsz=640`、`conf=0.25`、`iou=0.7`、CPU，预测框与真实框按 IoU >= 0.5 匹配。
- 该 `conf=0.25` 统计用于解释错误类型，不等同于 Ultralytics 计算 mAP 时使用的验证协议。

## 2. 混淆矩阵结论

### 验证集混淆矩阵

最严重的类别间混淆集中在 VisDrone 的三类目标：

| 真实类别 | 被预测为 | 数量 |
|---|---|---:|
| Non_motorized Vehicle | Pedestrian | 1254 |
| Pedestrian | Non_motorized Vehicle | 1058 |
| Non_motorized Vehicle | Motor Vehicle | 472 |
| Motor Vehicle | Non_motorized Vehicle | 283 |

因此，**非机动车与行人之间的互相混淆是第一大问题**（双向共 2312 个），其次是**非机动车与机动车**（双向共 755 个）。

被预测为背景的主要漏检数量为：

| 真实类别 | 预测为背景 |
|---|---:|
| Pedestrian | 8483 |
| Motor Vehicle | 5622 |
| Non_motorized Vehicle | 2807 |

交通灯类别之间也存在规模较小的混淆：

- 黄灯与红灯：真黄灯被预测为红灯 11 个，真红灯被预测为黄灯 9 个。
- 关闭与绿灯：真关闭被预测为绿灯 8 个，真绿灯被预测为关闭 7 个。
- 真关闭被预测为红灯 1 个。

### 测试集可见错误统计（`conf=0.25`）

| 真实类别 | 预测类别 | 数量 |
|---|---|---:|
| Non_motorized Vehicle | Pedestrian | 241 |
| Non_motorized Vehicle | Motor Vehicle | 205 |
| Pedestrian | Non_motorized Vehicle | 120 |
| Motor Vehicle | Non_motorized Vehicle | 42 |
| Pedestrian | Motor Vehicle | 39 |
| Motor Vehicle | Pedestrian | 5 |
| Traffic Light-Off | Traffic Light-Red Light | 5 |
| Traffic Light-Yellow Light | Traffic Light-Red Light | 3 |
| Traffic Light-Off | Traffic Light-Green Light | 3 |
| Traffic Light-Green Light | Traffic Light-Off | 2 |

同一协议下漏检数量最多的是行人 11979 个、机动车 10103 个、非机动车 5649 个。大量漏检集中在 VisDrone 的远距离、小尺寸、拥挤和遮挡场景。

详细统计见：

- `test_error_summary.json`
- `test_confusion_counts.csv`
- `test_false_negative_counts.csv`

## 3. 典型错误案例

### 案例 1：骑行者被误判为行人

- 图片：`0000327_00001_d_0000711.jpg`（测试集）
- 错误类型：类别混淆
- 真实类别：Non_motorized Vehicle
- 预测结果：Pedestrian，置信度 0.26，预测框与真实框 IoU = 0.774

![案例 1 局部放大](error_cases/case1_nonmotor_as_pedestrian_zoom.png)

[完整标注图](error_cases/case1_nonmotor_as_pedestrian_full.png)

该图中模型共有 4 处非机动车被预测为行人、1 处非机动车被预测为机动车。放大图里的目标是一名与自行车同框的骑行者，但人物躯干占据主要区域，自行车车架和车轮颜色较浅、轮廓细，在俯拍和低分辨率下不够明显，模型主要依据直立人形给出了“行人”。

### 案例 2：低对比、遮挡的小行人漏检

- 图片：`0000301_00201_d_0000157.jpg`（测试集）
- 错误类型：漏检
- 真实类别：Pedestrian，连续 3 个目标
- 预测结果：在 `conf=0.25` 阈值下无匹配预测

![案例 2 局部放大](error_cases/case2_small_pedestrian_missed_zoom.png)

[完整标注图](error_cases/case2_small_pedestrian_missed_full.png)

这 3 名行人原本的像素框约为 26×36、17×32、17×32，在 1360×765 图像中占比很小；输入缩放到 640 后有效像素进一步减少。目标衣着偏深，与路面和阴影对比弱，彼此重叠，并紧邻/部分被白色车辆遮挡，导致模型没有在 `conf=0.25` 上检出。该图共有 50 个漏检，其中 33 个是归一化面积小于 0.001 的小行人。

### 案例 3：关闭的交通灯被误判为红灯

- 图片：`s2tld720_004103.jpg`（测试集）
- 错误类型：类别混淆
- 真实类别：Traffic Light-Off，共 2 个
- 预测结果：两个都被预测为 Traffic Light-Red Light，置信度分别为 0.43 和 0.34

![案例 3 局部放大](error_cases/case3_traffic_off_as_red_zoom.png)

[完整标注图](error_cases/case3_traffic_off_as_red_full.png)

放大图中两个信号灯灯面均未点亮，但模型把暗色灯面判成了红灯。主要原因是目标尺寸小（约 18×48 像素），亮天空背景下灯面形成低对比暗区；同时训练集中红灯目标数远多于关闭状态，模型容易偏向多数类。暗灯面没有明显颜色证据时，模型可能更多依赖灯壳形状和类别先验。

## 4. 原因归纳

1. **小目标像素不足**：VisDrone 中行人和非机动车经常只有十几到几十像素，缩放到 `imgsz=640` 后轮廓和关键部件丢失。背景漏检中行人最多，与该现象一致。
2. **非机动车、行人、机动车的视觉边界不稳定**：骑行者、推车者、站立的人和停放的两轮车在俯拍视角下容易混淆；轮子、车架等辨识部件较细，容易被低对比、遮挡和运动模糊淹没。非机动车被误判为机动车，则常发生在电动摩托/三轮车与小型汽车轮廓接近时。
3. **类别不平衡**：训练集中机动车框 205,663 个，而非机动车 55,935 个、交通灯关闭仅 507 个。模型对少数类和相近子类更容易产生偏置。
4. **交通灯颜色线索弱**：黄灯在夜间暖光下容易偏红；关闭的灯在强日照或远距离下只剩暗色小块，容易与红灯或被误认为绿灯。

## 5. 改进方向

1. **提高小目标和密集场景分辨率**：将输入尺寸从 640 提高到 960/1280，或在推理阶段使用切片/分块检测，减少缩放导致的细节损失。
2. **补充针对性数据**：增加低照度、逆光、遮挡、骑行者、推车者和远距离小目标的样本；补充不同天气、白天/夜间和不同灯壳形状的黄灯与关闭交通灯样本。
3. **调整训练策略**：增加侧重小目标的增强手段（缩放、遮挡、混合场景）；针对黄灯和关闭灯采用类别加权、损失重加权或其他类别平衡策略，而不是复制测试样本。
4. **按类别调节推理阈值**：在保证整体精度的前提下，对行人、非机动车和关闭交通灯单独校准置信度阈值，提高召回率并观察误报变化。

## 6. 使用限制

- 错误计数采用 `conf=0.25` 的推理协议，置信度阈值变化会改变漏检和误报数量。
- 全量测试图匹配统计保留原始标签，包含测试集中 1 个重复标注；Ultralytics 官方评估会自动去除它。
- 最终数据存在 D 核查发现的 3 组同图不同标注样本（1 组 train↔val、1 组 val 内、1 组 test 内），因此不能将测试结果表述为完全无数据泄漏；详见 [D 的正式数据探查报告](../../data-report.md) 与 [校验问题明细](../dataset/validation_issues.csv)。
- CPU 与 GPU 推理的个别极低置信度框可能略有差异，但三个典型案例的类别混淆均已通过图像和框坐标人工核对。
