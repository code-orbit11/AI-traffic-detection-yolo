# 视频抽帧检测的测试素材

这三个 mp4 是给 `POST /api/detect_video`（视频抽帧检测）做联调和演示用的，**不是训练数据**，不进 `datasets/`。

| 文件 | 画面 | 规格 | 体积 | 用来测什么 |
| --- | --- | --- | --- | --- |
| `traffic-busy-avenue-vegas.mp4` | 拉斯维加斯大道俯拍，白天密集车流 | 1920×1080 / 30fps / 9.6s | 27.7MB | 主演示素材，单帧 60~80 个目标 |
| `traffic-junction-crowd.mp4` | 涩谷十字路口俯拍，人流+车流+红绿灯 | 1920×1080 / 30fps / 19.8s | 71.1MB | 密集行人场景，首帧 241 个框，贴近 `max_det=300` 上限 |
| `traffic-night-two-avenues.mp4` | 夜间双向车道，轿车+摩托车，竖屏 | 1080×1920 / 23.98fps / 8.3s | 30MB | 夜间低光 + 非机动车类别 |

## 来源与许可

素材来自 [Mixkit 免费交通视频合集](https://mixkit.co/free-stock-video/traffic/)，遵循 Mixkit License：可免费用于商业和非商业项目，无需署名。
仓库里保留它们只是为了联调和答辩演示可复现，涉及第三方版权，不要再往别的产品里二次分发。

## 怎么跑

```powershell
cd backend
D:\App\Python\python.exe app.py      # 本机默认 python 3.13 没装 cv2/ultralytics，要用 3.14 这个
# 打开 http://127.0.0.1:5000  → 切到「视频抽帧检测」→ 选本目录下的 mp4
```

默认参数：每秒抽 1 帧、单次最多 30 帧。三段视频都短于 30 秒，不会触发截断。
想覆盖更多时间就调大「最多帧数」，想更细就调大「每秒帧数」（上限 5）。

## Git LFS

`*.mp4` 等视频后缀已写进根目录 `.gitattributes`，走 Git LFS 托管。

```powershell
git lfs install      # 新机器克隆前先装一次
git lfs pull         # 拉取真实的视频内容，否则拿到的是指针文件
```
