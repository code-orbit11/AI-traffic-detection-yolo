# -*- coding: utf-8 -*-
"""
后端配置
===========================================================
所有可变项都集中在这里：路径、阈值、端口、上传限制。

优先级：命令行参数 > 环境变量 > 下面的默认值。
这样 E 联调换端口、F 换机器演示、A 把 best.pt 发过来，都只需要改环境变量或
启动参数，不用动代码——换权重时 JSON 格式也不应该变，这是回归测试要守的东西。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# backend/
BASE_DIR = Path(__file__).resolve().parent
# 仓库根目录
PROJECT_ROOT = BASE_DIR.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"

# 官方预训练权重（COCO 80 类，A 的 best.pt 到位前的兜底）
DEFAULT_PRETRAINED = "yolov8n.pt"

# best.pt 的常见放置位置，按顺序找（A 把权重发过来，扔进 backend/weights/ 就能用）
BEST_PT_CANDIDATES = (
    BASE_DIR / "weights" / "best.pt",              # 当前默认：手机视角平衡版 YOLOv8s
    BASE_DIR / "weights" / "phone_light_best.pt",  # 同权重显式副本，便于切换/核对
    PROJECT_ROOT / "weights" / "best.pt",
    BASE_DIR / "best.pt",
)

# 官方预训练权重本地缓存位置
PRETRAINED_CANDIDATES = (
    BASE_DIR / "weights" / "yolov8n.pt",
    PROJECT_ROOT / "yolov8n.pt",
)


def _env_str(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on", "y")


def find_default_model() -> str:
    """没指定 MODEL_PATH 时：先找 best.pt，再找本地缓存的 yolov8n.pt，最后交给 ultralytics 自动下载。"""
    for candidate in BEST_PT_CANDIDATES:
        if candidate.exists():
            return str(candidate)
    for candidate in PRETRAINED_CANDIDATES:
        if candidate.exists():
            return str(candidate)
    return DEFAULT_PRETRAINED


@dataclass
class Config:
    # ---------- 服务 ----------
    host: str = "127.0.0.1"
    port: int = 5000
    debug: bool = False

    # ---------- 模型 ----------
    model_path: str = DEFAULT_PRETRAINED
    device: str = ""            # 空字符串 = 自动（有 CUDA 用 cuda:0，否则 cpu）
    img_size: int = 800            # 与手机视角平衡版权重的 800 评估口径一致
    conf_threshold: float = 0.25
    iou_threshold: float = 0.45
    max_det: int = 300
    warmup: bool = True         # 启动时跑一张空图，避免第一次请求慢到超时

    # ---------- 上传 ----------
    upload_dir: Path = BASE_DIR / "uploads"
    max_upload_mb: int = 10
    allowed_ext: tuple = (".jpg", ".jpeg", ".png", ".webp", ".bmp")

    # ---------- 视频抽帧 ----------
    video_dir: Path = BASE_DIR / "uploads" / "videos"
    frame_dir: Path = BASE_DIR / "uploads" / "frames"
    max_video_mb: int = 200
    allowed_video_ext: tuple = (".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v", ".mpg", ".mpeg")
    video_sample_fps: float = 1.0     # 默认每秒抽 1 帧
    video_max_frames: int = 30        # 单次最多检测多少帧（控制等待时间）
    video_sample_fps_limit: float = 5.0
    video_frame_limit: int = 120      # 单次请求允许的帧数上限（前端可传大一点的值）
    video_max_duration_s: float = 600.0

    # ---------- 数据库 ----------
    db_path: Path = BASE_DIR / "instance" / "detections.db"
    history_default_limit: int = 10
    history_max_limit: int = 100

    # ---------- 静态资源与跨域 ----------
    serve_frontend: bool = True
    frontend_dir: Path = FRONTEND_DIR
    cors_origin: str = "*"

    @classmethod
    def from_env(cls) -> "Config":
        cfg = cls()
        cfg.host = _env_str("HOST", cfg.host)
        cfg.port = _env_int("PORT", cfg.port)
        cfg.debug = _env_bool("DEBUG", cfg.debug)

        cfg.model_path = _env_str("MODEL_PATH", find_default_model())
        cfg.device = _env_str("DEVICE", cfg.device)
        cfg.img_size = _env_int("IMG_SIZE", cfg.img_size)
        cfg.conf_threshold = _env_float("CONF_THRESHOLD", cfg.conf_threshold)
        cfg.iou_threshold = _env_float("IOU_THRESHOLD", cfg.iou_threshold)
        cfg.max_det = _env_int("MAX_DET", cfg.max_det)
        cfg.warmup = _env_bool("WARMUP", cfg.warmup)

        cfg.upload_dir = Path(_env_str("UPLOAD_DIR", str(cfg.upload_dir)))
        cfg.max_upload_mb = _env_int("MAX_UPLOAD_MB", cfg.max_upload_mb)

        cfg.video_dir = Path(_env_str("VIDEO_DIR", str(cfg.video_dir)))
        cfg.frame_dir = Path(_env_str("FRAME_DIR", str(cfg.frame_dir)))
        cfg.max_video_mb = _env_int("MAX_VIDEO_MB", cfg.max_video_mb)
        cfg.video_sample_fps = _env_float("VIDEO_SAMPLE_FPS", cfg.video_sample_fps)
        cfg.video_max_frames = _env_int("VIDEO_MAX_FRAMES", cfg.video_max_frames)
        cfg.video_frame_limit = _env_int("VIDEO_FRAME_LIMIT", cfg.video_frame_limit)
        cfg.video_max_duration_s = _env_float("VIDEO_MAX_DURATION", cfg.video_max_duration_s)

        cfg.db_path = Path(_env_str("DB_PATH", str(cfg.db_path)))
        cfg.history_default_limit = _env_int("HISTORY_LIMIT", cfg.history_default_limit)

        cfg.serve_frontend = _env_bool("SERVE_FRONTEND", cfg.serve_frontend)
        cfg.cors_origin = _env_str("CORS_ORIGIN", cfg.cors_origin)
        return cfg

    # ---------- 便捷属性 ----------
    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_video_bytes(self) -> int:
        return self.max_video_mb * 1024 * 1024

    @property
    def model_display_name(self) -> str:
        """只保留文件名，日志和 /api/health 里好看一点。"""
        return Path(self.model_path).name

    def ensure_dirs(self) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.video_dir.mkdir(parents=True, exist_ok=True)
        self.frame_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
