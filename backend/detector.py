# -*- coding: utf-8 -*-
"""
YOLOv8 推理封装
===========================================================
分工里 B 的第 1–3 天第一条要求就是「模型在应用启动时加载一次，不要每次请求重复加载」，
所以这里做成一个长生命周期的对象：

    detector = YoloDetector(config)   # 进程启动时 new 一次
    detector.load()                   # 只在这里读一次权重
    detector.predict_bytes(data)      # 每个请求调这个，不再碰磁盘

模型加载失败不让整个服务挂掉：进程照样起来，/api/detect 返回 503 并带上原因，
/api/health 里 model.loaded = false —— 联调时一眼能看出是权重问题还是接口问题。

另外两点是踩过的坑：
1. 用 cv2.imdecode 从字节流解码，不用 cv2.imread——
   这样中文路径、临时目录、非 ASCII 文件名都不会静默返回 None；
2. ultralytics 的 infer 不是严格线程安全的，Flask 默认多线程，
   所以推理外面套一把锁，宁可排队也不能串结果。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List

import numpy as np

from config import Config


class ImageDecodeError(ValueError):
    """上传的字节流不是一张能解码的图片。"""


class DetectorNotReady(RuntimeError):
    """模型没加载成功（缺权重、ultralytics 没装、CUDA 报错等）。"""


class YoloDetector:
    def __init__(self, config: Config):
        self.config = config
        self.model = None
        self.names: Dict[int, str] = {}
        self.device = config.device or None
        self.load_error: str = ""
        self.load_seconds: float = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ 加载
    @property
    def loaded(self) -> bool:
        return self.model is not None

    def load(self) -> "YoloDetector":
        """读权重。整个进程只调一次。"""
        started = time.perf_counter()
        try:
            from ultralytics import YOLO  # 延迟导入：不跑推理的场景（如单测）不需要它

            model = YOLO(self.config.model_path)
            self.names = {int(k): str(v) for k, v in dict(model.names).items()}
            if not self.device:
                self.device = self._guess_device(model)
            self.model = model
            self.load_error = ""
        except Exception as exc:  # noqa: BLE001 - 任何原因都只记录，不让服务起不来
            self.model = None
            self.load_error = f"{type(exc).__name__}: {exc}"
        finally:
            self.load_seconds = round(time.perf_counter() - started, 2)
        return self

    def _guess_device(self, model) -> str:
        """有 CUDA 就用 GPU，否则 CPU。显式给了 DEVICE 就不猜。"""
        try:
            import torch

            return "cuda:0" if torch.cuda.is_available() else "cpu"
        except Exception:  # noqa: BLE001
            return "cpu"

    def warmup(self) -> float:
        """
        空跑一张图，把 BN/内存分配这些一次性开销吃掉，返回耗时（ms）。

        warmup 失败说明权重能读出来、但实际跑不动（显存不够、算子不支持、CUDA 初始化失败等）。
        这种情况必须把模型一起置空降级，只记 load_error 是不行的：
        /api/health 会继续报 loaded=true，前端以为能检测，用户传图才吃 500。
        """
        if not self.loaded:
            return 0.0
        dummy = np.zeros((self.config.img_size, self.config.img_size, 3), dtype=np.uint8)
        started = time.perf_counter()
        with self._lock:
            try:
                self.model.predict(
                    dummy,
                    imgsz=self.config.img_size,
                    conf=self.config.conf_threshold,
                    iou=self.config.iou_threshold,
                    device=self.device,
                    verbose=False,
                )
            except Exception as exc:  # noqa: BLE001
                self.model = None
                self.load_error = f"warmup 失败，模型已降级为不可用：{type(exc).__name__}: {exc}"
        return round((time.perf_counter() - started) * 1000, 1)

    # ------------------------------------------------------------------ 推理
    def predict_bytes(self, data: bytes) -> Dict[str, Any]:
        """
        入参：图片原始字节。
        返回：{"detections": [...], "inference_ms": float, "image": {...}, "model": str}
        detections 里每项：
            class_id   类别序号（与 data.yaml 顺序一致）
            class_name 类别名（best.pt 里是中文，官方权重里是英文）
            confidence 0~1
            bbox       [x1, y1, x2, y2] 原图像素坐标
        """
        if not self.loaded:
            raise DetectorNotReady(self.load_error or "模型未加载")

        import cv2

        buffer = np.frombuffer(data, dtype=np.uint8)
        image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
        if image is None:
            raise ImageDecodeError("图片解码失败")
        return self.predict_array(image)

    def predict_array(self, image, meta: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """
        入参：BGR ndarray（cv2.imdecode / VideoCapture.read 的返回值都可直接传）。
        视频抽帧检测走这个入口，抽出来的帧不用再编码成 JPEG 又解码一遍。

        meta 用于回传帧的额外信息（如视频帧序号、时间戳），会原样带在返回值里。
        """
        if not self.loaded:
            raise DetectorNotReady(self.load_error or "模型未加载")
        if image is None or getattr(image, "size", 0) == 0:
            raise ImageDecodeError("图片解码失败")

        height, width = image.shape[:2]

        started = time.perf_counter()
        with self._lock:
            results = self.model.predict(
                image,
                imgsz=self.config.img_size,
                conf=self.config.conf_threshold,
                iou=self.config.iou_threshold,
                max_det=self.config.max_det,
                device=self.device,
                verbose=False,
            )
        inference_ms = round((time.perf_counter() - started) * 1000, 1)

        detections = self._serialize(results[0], width, height)
        detections.sort(key=lambda d: d["confidence"], reverse=True)
        payload = {
            "detections": detections,
            "inference_ms": inference_ms,
            "image": {"width": width, "height": height},
            "model": self.config.model_display_name,
        }
        if meta:
            payload["meta"] = meta
        return payload

    def _serialize(self, result, width: int, height: int) -> List[Dict[str, Any]]:
        """把 ultralytics 的 Results 拍平成纯 Python 结构，坐标转回原图像素并裁剪到图内。"""
        boxes = getattr(result, "boxes", None)
        if boxes is None or len(boxes) == 0:
            return []

        names = {int(k): str(v) for k, v in dict(getattr(result, "names", self.names) or {}).items()}
        xyxy = boxes.xyxy.cpu().numpy()
        confs = boxes.conf.cpu().numpy()
        classes = boxes.cls.cpu().numpy().astype(int)

        items: List[Dict[str, Any]] = []
        for (x1, y1, x2, y2), conf, cls_id in zip(xyxy, confs, classes):
            left = int(round(max(0.0, min(float(x1), width - 1))))
            top = int(round(max(0.0, min(float(y1), height - 1))))
            right = int(round(max(0.0, min(float(x2), width - 1))))
            bottom = int(round(max(0.0, min(float(y2), height - 1))))
            if right <= left or bottom <= top:
                continue  # 退化框，画出来只有一个点，直接丢掉
            items.append(
                {
                    "class_id": int(cls_id),
                    "class_name": names.get(int(cls_id), str(cls_id)),
                    "confidence": round(float(conf), 4),
                    "bbox": [left, top, right, bottom],
                }
            )
        return items

    # ------------------------------------------------------------------ 元信息
    def info(self) -> Dict[str, Any]:
        return {
            "path": self.config.model_path,
            "name": self.config.model_display_name,
            "loaded": self.loaded,
            "device": self.device or "-",
            "img_size": self.config.img_size,
            "conf_threshold": self.config.conf_threshold,
            "iou_threshold": self.config.iou_threshold,
            "classes": {str(k): v for k, v in sorted(self.names.items())},
            "load_seconds": self.load_seconds,
            "error": self.load_error,
        }
