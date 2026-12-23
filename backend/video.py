# -*- coding: utf-8 -*-
"""
视频抽帧检测
===========================================================
把「视频」拆成「一串按时间排好的图片」，再逐帧复用同一个 YOLOv8 模型推理。

为什么不逐帧检测：
1 分钟 25FPS 的视频有 1500 帧，逐帧推理在 CPU 上要十几分钟，
历史记录和前端时间轴也会被上千条结果撑爆。所以按 sample_fps 抽帧，
默认每秒 1 帧、单次最多 30 帧 —— 一段 30 秒的路口视频正好覆盖全程。

实现上的几个取舍：
1. 用 cap.grab() 跳过不需要的帧，只在要检测的那一帧 cap.retrieve() 解码。
   grab 只移动读指针不做解码，比逐帧 read() 快很多；
2. 抽出来的帧落盘成 JPEG，前端时间轴缩略图、检测框叠加都直接用它，
   不依赖浏览器在本地重新解码视频；
3. 帧的坐标就是原视频像素坐标，前端画框逻辑（渲染器）可以完全复用图片检测那套；
4. 视频可能没有 frame_count / fps（部分 webm、流式封装），
   所以 fps 兜底 25，时长未知时不做时长校验，靠 max_frames 和最大解码帧数兜底。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_FPS = 25.0
# 未知时长视频的保护：最多解码 max_frames * step * 2 + 该余量 帧就强制收工
DECODE_MARGIN = 300


class VideoDecodeError(ValueError):
    """视频打不开、解不出帧、或者超出时长限制。"""


def _require_cv2():
    try:
        import cv2  # 延迟导入：单测只验接口结构时不需要真正解码视频
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise RuntimeError("缺少 opencv-python，无法处理视频：pip install opencv-python") from exc
    return cv2


def probe_video(path: Path) -> Dict[str, Any]:
    """只读元信息，不抽帧。给 /api/health 或排查视频打不开时用。"""
    cv2 = _require_cv2()
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        cap.release()
        raise VideoDecodeError("视频无法解码，请确认格式（MP4 / AVI / MOV / MKV / WebM）")
    try:
        return _read_meta(cap)
    finally:
        cap.release()


def _read_meta(cap) -> Dict[str, Any]:
    cv2 = _require_cv2()
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    if fps <= 0 or fps > 240:
        fps = DEFAULT_FPS
    duration = round(frame_count / fps, 3) if frame_count > 0 else None
    return {
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "frame_count": frame_count,
        "duration": duration,
    }


def _time_label(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    total = int(round(seconds))
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _default_summary(detections) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    conf_sum: Dict[str, float] = {}
    for det in detections:
        name = det["class_name"]
        counts[name] = counts.get(name, 0) + 1
        conf_sum[name] = conf_sum.get(name, 0.0) + float(det["confidence"])
    avg = {name: round(conf_sum[name] / counts[name], 4) for name in counts}
    return {"total": len(detections), "counts": counts, "avg_confidence": avg}


def detect_video(
    detector,
    path: Path,
    *,
    frame_out_dir: Path,
    frame_url_prefix: str,
    sample_fps: float = 1.0,
    max_frames: int = 30,
    start_time: float = 0.0,
    end_time: Optional[float] = None,
    max_duration_s: Optional[float] = None,
    summarize=None,
) -> Dict[str, Any]:
    """
    抽帧 + 逐帧检测。

    detector 需要提供 predict_array(ndarray)（YoloDetector 有）或 predict_bytes(bytes)（单测的假检测器只有它）。
    frame_out_dir 下会生成 frame_0001.jpg 这类文件，URL 由 frame_url_prefix 拼出来。
    """
    cv2 = _require_cv2()
    summarize = summarize or _default_summary
    started = time.perf_counter()

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        cap.release()
        raise VideoDecodeError("视频无法解码，请确认格式（MP4 / AVI / MOV / MKV / WebM）")

    try:
        meta = _read_meta(cap)
        fps = meta["fps"] or DEFAULT_FPS
        duration = meta["duration"]

        if max_duration_s and duration and duration > max_duration_s:
            raise VideoDecodeError(
                f"视频时长 {duration:.1f}s 超过限制 {max_duration_s:.0f}s，请先截取一段再上传"
            )

        sample_fps = max(0.05, float(sample_fps or 1.0))
        step = max(1, int(round(fps / sample_fps)))
        start_frame = max(0, int(round(max(0.0, start_time) * fps)))
        end_frame = None
        if end_time is not None:
            end_frame = int(round(float(end_time) * fps))
            if end_frame <= start_frame:
                raise VideoDecodeError("结束时间必须大于开始时间")
        if duration and start_frame >= int(duration * fps):
            raise VideoDecodeError(f"开始时间 {start_time:.1f}s 超出了视频时长 {duration:.1f}s")

        # 跳到开始位置：用 grab 逐帧推指针，比依赖 POS_FRAMES 的 seek 行为更稳
        idx = 0
        while idx < start_frame:
            if not cap.grab():
                break
            idx += 1

        frame_out_dir.mkdir(parents=True, exist_ok=True)
        max_decode = int(max_frames) * step * 2 + DECODE_MARGIN

        frames: List[Dict[str, Any]] = []
        decoded = 0
        truncated = False
        total_inference_ms = 0.0
        total_objects = 0
        frames_with_targets = 0
        max_objects = 0
        counts_total: Dict[str, int] = {}

        while len(frames) < int(max_frames):
            if end_frame is not None and idx > end_frame:
                break
            if decoded >= max_decode:
                truncated = True
                break
            if not cap.grab():
                break

            keep = (idx - start_frame) % step == 0
            decoded += 1
            if keep:
                ok, frame = cap.retrieve()
                if not ok:
                    idx += 1
                    continue

                height, width = frame.shape[:2]
                jpeg_ok, jpeg_buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
                if not jpeg_ok:
                    idx += 1
                    continue
                frame_bytes = jpeg_buf.tobytes()

                no = len(frames) + 1
                file_name = f"frame_{no:04d}.jpg"
                (frame_out_dir / file_name).write_bytes(frame_bytes)

                # YoloDetector 走 predict_array（不重复编解码）；假检测器只有 predict_bytes
                if hasattr(detector, "predict_array"):
                    result = detector.predict_array(frame)
                else:
                    result = detector.predict_bytes(frame_bytes)

                detections = result["detections"]
                summary = summarize(detections)
                timestamp = round(idx / fps, 3)
                frames.append(
                    {
                        "index": len(frames),
                        "frame_index": idx,
                        "timestamp": timestamp,
                        "time_label": _time_label(timestamp),
                        "image_url": f"{frame_url_prefix.rstrip('/')}/{file_name}",
                        "width": width,
                        "height": height,
                        "detections": detections,
                        "summary": summary,
                        "inference_ms": result["inference_ms"],
                    }
                )

                total_inference_ms += float(result["inference_ms"])
                n_obj = len(detections)
                total_objects += n_obj
                if n_obj:
                    frames_with_targets += 1
                max_objects = max(max_objects, n_obj)
                for name, n in summary["counts"].items():
                    counts_total[name] = counts_total.get(name, 0) + int(n)
            idx += 1

        if not frames:
            raise VideoDecodeError("没有抽到任何帧，视频可能已损坏或是空文件")

        # 帧数达到上限但还有剩余内容时才标记截断（避免本来就这么长也提示截断）
        if len(frames) >= int(max_frames) and not truncated:
            if duration is None or idx / fps < duration - step / fps:
                truncated = True

        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        last_ts = frames[-1]["timestamp"]
        return {
            "video": {
                "width": meta["width"],
                "height": meta["height"],
                "fps": meta["fps"],
                "frame_count": meta["frame_count"],
                "duration": duration,
                "sample_fps": round(fps / step, 3),
                "frame_step": step,
                "start_time": round(start_frame / fps, 3),
                "end_time": round(end_frame / fps, 3) if end_frame is not None else None,
            },
            "frames": frames,
            "summary": {
                "total_sampled_frames": len(frames),
                "frames_with_targets": frames_with_targets,
                "frames_without_targets": len(frames) - frames_with_targets,
                "max_objects_per_frame": max_objects,
                "avg_objects_per_frame": round(total_objects / len(frames), 2),
                "total_detections": total_objects,
                "counts": counts_total,
                "covered_until": last_ts,
                "sample_fps": round(fps / step, 3),
                "frame_step": step,
                "truncated": truncated,
            },
            "inference_ms": round(total_inference_ms, 1),
            "elapsed_ms": elapsed_ms,
            "model": getattr(detector, "config", None).model_display_name
            if getattr(detector, "config", None) is not None
            else "",
        }
    finally:
        cap.release()
