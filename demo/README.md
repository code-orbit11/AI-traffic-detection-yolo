# E 答辩演示素材

本目录用于保存答辩现场必须演示的 3 张交通场景图片，以及演示顺序和录屏备用方案。

## 1. 演示图片

| 文件 | 场景 | 实测结果（YOLOv8s / RTX 4060） |
| --- | --- | --- |
| `images/01_dense_traffic.jpg` | 多目标密集路口 | 53 个目标：机动车 34、非机动车 7、行人 11、黄灯 1 |
| `images/02_night_scene.jpg` | 夜间路口 | 19 个目标：机动车 17、非机动车 1、行人 1 |
| `images/03_traffic_light.jpg` | 交通灯特写 | 2 个目标：绿灯 2 |

三张图片均已通过真实 YOLOv8s 后端 `/api/detect` 验证，可在答辩现场按顺序上传。

## 2. 推荐演示顺序

1. **多目标密集路口**  
   打开页面 → 上传 `01_dense_traffic.jpg` → 展示画框、类别标签、右侧 7 类统计面板。
2. **夜间路口**  
   重新上传 `02_night_scene.jpg` → 说明模型在低照度下仍能稳定检测机动车、非机动车和行人。
3. **交通灯特写**  
   重新上传 `03_traffic_light.jpg` → 展示绿灯类别映射、置信度和统计结果。

每次检测后可以点击右侧历史记录，说明图片、检测框、时间和目标数已保存到 SQLite，并可回看。

## 3. 约 1 分钟录屏流程

1. 启动后端并打开 `http://127.0.0.1:5000/`。
2. 确认右上角显示“接口已连接”、离线演示开关关闭。
3. 上传 `01_dense_traffic.jpg`，等待检测完成，展示 53 个目标和统计面板。
4. 上传 `02_night_scene.jpg`，展示夜间场景 19 个目标。
5. 上传 `03_traffic_light.jpg`，展示 2 个绿灯目标。
6. 点击一条历史记录回看。
7. 点击“下载结果图”，确认导出原分辨率 PNG。

录屏建议保存为 `demo/demo_backup.mp4`。视频文件体积较大时不提交 Git，单独放入最终提交包或共享网盘。

## 4. 演示前清空历史

如需从 0 条历史开始演示，先停止后端，再执行：

```powershell
Remove-Item "backend\instance\detections.db*" -Force -ErrorAction SilentlyContinue
Remove-Item "backend\uploads\*" -Recurse -Force -ErrorAction SilentlyContinue
```

然后重新启动：

```powershell
cd backend
& "D:\AI\traffic-yolo\venv\Scripts\python.exe" app.py
```

## 5. 现场检查清单

- [ ] 笔记本接电源，关闭休眠
- [ ] 后端日志显示模型加载成功、7 类、`cuda:0`
- [ ] 浏览器打开 `http://127.0.0.1:5000/`
- [ ] 三张演示图片均能稳定上传并出结果
- [ ] 统计面板、历史记录、结果下载正常
- [ ] `demo_backup.mp4` 已准备，可在现场故障时播放
