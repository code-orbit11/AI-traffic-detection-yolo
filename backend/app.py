# -*- coding: utf-8 -*-
"""
交通场景目标检测 —— Flask 后端（任务 B）
===========================================================
接口一览（详见 docs/api.md）：

    GET    /api/health          健康检查，顺带报告模型是否真的加载成功
    POST   /api/detect          上传一张图，返回检测结果 JSON（同时落库）
    GET    /api/history?limit=10 最近 N 条检测记录（带 detections，前端可直接重画）
    GET    /api/records/<id>    单条记录详情
    DELETE /api/records/<id>    删一条记录（演示前清场用）
    GET    /uploads/<name>      历史记录里的原图，由 Flask 静态托管
    GET    /                   同域托管 frontend/，前端 API_BASE 留空即可联调

整套流程：上传 → 校验（扩展名 / 大小 / 真实解码）→ 推理 → 存图 → 落库 → 返回。
模型在 create_app() 里加载一次，请求里只做推理，不重复读权重。

启动：
    cd backend
    python app.py                    # http://127.0.0.1:5000
    python app.py --port 5001 --model weights/best.pt
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from flask import Flask, jsonify, request, send_from_directory

from config import Config
from database import RecordStore
from detector import DetectorNotReady, ImageDecodeError, YoloDetector

logger = logging.getLogger("traffic.backend")

STARTED_AT = time.time()


# ====================================================================== 工具
def build_summary(detections) -> Dict[str, Any]:
    """按类别统计数量与平均置信度。前端也会自己算，但接口给出更省事。"""
    counts: Dict[str, int] = {}
    conf_sum: Dict[str, float] = {}
    for det in detections:
        name = det["class_name"]
        counts[name] = counts.get(name, 0) + 1
        conf_sum[name] = conf_sum.get(name, 0.0) + float(det["confidence"])
    avg = {name: round(conf_sum[name] / counts[name], 4) for name in counts}
    return {"total": len(detections), "counts": counts, "avg_confidence": avg}


def save_upload(data: bytes, ext: str, upload_dir) -> Tuple[str, str]:
    """落盘成 uploads/20261215_101500_ab12cd34.jpg，返回 (文件名, 访问路径)。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"{stamp}_{uuid.uuid4().hex[:8]}{ext}"
    upload_dir.mkdir(parents=True, exist_ok=True)
    with open(upload_dir / name, "wb") as handle:
        handle.write(data)
    return name, f"/uploads/{name}"


def error_response(message: str, status: int = 400):
    return jsonify({"success": False, "error": message, "message": message}), status


# ====================================================================== 应用
def create_app(
    config: Optional[Config] = None,
    detector: Optional[YoloDetector] = None,
    store: Optional[RecordStore] = None,
) -> Flask:
    """
    detector / store 可注入，单测里塞一个假的，就不用装 torch 也能验接口结构。
    """
    cfg = config or Config.from_env()
    cfg.ensure_dirs()

    static_kwargs: Dict[str, Any] = {"static_folder": None}
    if cfg.serve_frontend and cfg.frontend_dir.exists():
        # static_url_path="" → 访问 / 直接给 frontend/index.html，前后端同域，不用配 CORS
        static_kwargs = {"static_folder": str(cfg.frontend_dir), "static_url_path": ""}
    app = Flask(__name__, **static_kwargs)

    app.json.ensure_ascii = False          # 中文直接输出，不转 \uXXXX
    app.json.sort_keys = False
    # multipart 有额外开销，留 512KB 余量；文件本身的大小在接口里再精确校验
    app.config["MAX_CONTENT_LENGTH"] = cfg.max_upload_bytes + 512 * 1024
    app.config["JSON_AS_ASCII"] = False

    # 模型：整个进程只加载这一次
    det = detector if detector is not None else YoloDetector(cfg)
    if detector is None:
        det.load()
        # warmup 失败会把模型置空降级，所以 loaded 要在 warmup 之后再判断一次
        warmup_ms = det.warmup() if (det.loaded and cfg.warmup) else 0.0
        if det.loaded:
            logger.info(
                "模型已加载：%s（%d 类，设备 %s，加载 %.2fs，warmup %.1fms）",
                cfg.model_display_name, len(det.names), det.device or "-",
                det.load_seconds, warmup_ms,
            )
        else:
            logger.warning(
                "模型不可用：%s（/api/detect 与 /api/health 都会返回 503）", det.load_error
            )

    rec_store = store if store is not None else RecordStore(cfg.db_path)
    logger.info("历史记录库：%s（已有 %d 条）", cfg.db_path, rec_store.count())

    # ------------------------------------------------------------ 统一响应处理
    @app.after_request
    def _after(response):
        # 前端可能用 file:// 或另起一个端口打开，这里统一放开跨域
        response.headers["Access-Control-Allow-Origin"] = cfg.cors_origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(413)
    def _too_large(_):
        return error_response(f"图片超过 {cfg.max_upload_mb}MB 限制，请压缩后再上传", 413)

    @app.errorhandler(404)
    def _not_found(_):
        if request.path.startswith("/api/"):
            return error_response(f"接口不存在：{request.path}", 404)
        return error_response("页面不存在，请确认前端目录已就位", 404)

    @app.errorhandler(500)
    def _server_error(_):
        logger.exception("未处理的异常：%s", request.path)
        return error_response("服务器内部错误，请查看后端控制台日志", 500)

    # ------------------------------------------------------------ 健康检查
    @app.get("/api/health")
    def api_health():
        payload = {
            "status": "ok" if det.loaded else "degraded",
            "model": det.info(),
            "history_count": rec_store.count(),
            "uptime_s": round(time.time() - STARTED_AT, 1),
            "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        # 模型不可用时给 503，而不是 200：
        # 前端只看状态码（status < 500 判定为"接口已连接"），
        # 返回 200 会让界面显示正常，用户传了图才发现跑不了。
        # 想区分"服务挂了"和"服务在、模型坏了"，前端可以再读 body 里的 model.loaded。
        return jsonify(payload), (200 if det.loaded else 503)

    # ------------------------------------------------------------ 检测
    @app.post("/api/detect")
    def api_detect():
        upload = request.files.get("image")
        if upload is None:
            # 兼容前端把字段名叫 file 的情况，省一次联调往返
            upload = request.files.get("file")
        if upload is None:
            return error_response("缺少图片字段：请用 multipart/form-data 上传，字段名 image", 400)
        if not upload.filename:
            return error_response("没有选中文件，请重新选择一张图片", 400)

        ext = os.path.splitext(upload.filename)[1].lower()
        if ext not in cfg.allowed_ext:
            return error_response(
                f"图片格式不支持（{ext or '无扩展名'}），请上传 JPG / PNG / WEBP / BMP", 400
            )

        data = upload.read()
        if not data:
            return error_response("上传的文件是空的", 400)
        if len(data) > cfg.max_upload_bytes:
            return error_response(f"图片超过 {cfg.max_upload_mb}MB 限制，请压缩后再上传", 413)

        if not det.loaded:
            return error_response(
                f"模型未加载成功：{det.load_error or '未知原因'}。请确认权重文件存在，"
                f"或把 MODEL_PATH 指向 best.pt",
                503,
            )

        try:
            result = det.predict_bytes(data)
        except ImageDecodeError:
            return error_response("这张图片无法解析，可能已损坏或不是真正的图片文件", 400)
        except DetectorNotReady as exc:
            return error_response(f"模型未就绪：{exc}", 503)
        except Exception as exc:  # noqa: BLE001
            logger.exception("推理失败")
            return error_response(f"推理失败：{type(exc).__name__}: {exc}", 500)

        detections = result["detections"]
        summary = build_summary(detections)
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        image_name, image_url = save_upload(data, ext, cfg.upload_dir)

        payload: Dict[str, Any] = {
            "success": True,
            "created_at": created_at,
            "image": {
                "width": result["image"]["width"],
                "height": result["image"]["height"],
                "filename": image_name,
                "bytes": len(data),
            },
            "image_url": image_url,
            "model": result["model"],
            "inference_ms": result["inference_ms"],
            "detections": detections,
            "summary": summary,
            "record_id": None,
        }

        try:
            payload["record_id"] = rec_store.insert(
                {
                    "image_name": image_name,
                    "image_url": image_url,
                    "width": result["image"]["width"],
                    "height": result["image"]["height"],
                    "total": len(detections),
                    "detections": detections,
                    "summary": summary,
                    "inference_ms": result["inference_ms"],
                    "model": result["model"],
                    "created_at": created_at,
                }
            )
        except Exception as exc:  # noqa: BLE001 - 落库失败不该让整次检测白跑
            logger.exception("历史记录写入失败")
            payload["warning"] = f"检测成功，但历史记录写入失败：{exc}"

        logger.info(
            "检测完成：%s %dx%d 目标 %d 个，%.1fms → 记录 #%s",
            image_name, result["image"]["width"], result["image"]["height"],
            len(detections), result["inference_ms"], payload["record_id"],
        )
        return jsonify(payload), 200

    # ------------------------------------------------------------ 历史记录
    @app.get("/api/history")
    def api_history():
        raw_limit = request.args.get("limit", str(cfg.history_default_limit))
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            return error_response(f"limit 必须是整数，收到的是 {raw_limit!r}", 400)
        if limit < 1:
            return error_response("limit 至少为 1", 400)
        limit = min(limit, cfg.history_max_limit)

        items = rec_store.recent(limit)
        return jsonify(
            {
                "success": True,
                "limit": limit,
                "total_records": rec_store.count(),
                "items": [
                    {
                        "id": item["id"],
                        "image_url": item["image_url"],
                        "image_name": item["image_name"],
                        "created_at": item["created_at"],
                        "width": item["width"],
                        "height": item["height"],
                        "total": item["total"],
                        "inference_ms": item["inference_ms"],
                        "model": item["model"],
                        "detections": item["detections"],
                        "summary": item["summary"],
                    }
                    for item in items
                ],
            }
        )

    @app.get("/api/records/<int:record_id>")
    def api_record_detail(record_id: int):
        item = rec_store.get(record_id)
        if item is None:
            return error_response(f"记录 #{record_id} 不存在", 404)
        return jsonify({"success": True, "item": item})

    @app.delete("/api/records/<int:record_id>")
    def api_record_delete(record_id: int):
        if not rec_store.delete(record_id):
            return error_response(f"记录 #{record_id} 不存在", 404)
        return jsonify({"success": True, "deleted": record_id})

    # ------------------------------------------------------------ 静态资源
    @app.get("/")
    def index():
        """同域托管时直接给前端首页；只跑接口时回一个自述 JSON，方便浏览器点开确认服务活着。"""
        index_file = cfg.frontend_dir / "index.html"
        if cfg.serve_frontend and index_file.exists():
            return send_from_directory(cfg.frontend_dir, "index.html")
        return jsonify(
            {
                "service": "交通场景目标检测后端",
                "status": "ok",
                "endpoints": {
                    "health": "GET /api/health",
                    "detect": "POST /api/detect（multipart/form-data，字段名 image）",
                    "history": "GET /api/history?limit=10",
                },
                "frontend": "未托管（用 --no-frontend 启动，或 frontend/index.html 不存在）",
            }
        )

    @app.get("/uploads/<path:filename>")
    def uploaded_file(filename: str):
        return send_from_directory(cfg.upload_dir, filename)

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)

    return app


# ====================================================================== CLI
def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="交通场景目标检测 Flask 后端")
    parser.add_argument("--host", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, help="端口，默认 5000")
    parser.add_argument("--model", help="权重路径（best.pt 或 yolov8n.pt）")
    parser.add_argument("--device", help="cpu / cuda:0，默认自动")
    parser.add_argument("--conf", type=float, help="置信度阈值，默认 0.25")
    parser.add_argument("--iou", type=float, help="NMS IoU 阈值，默认 0.45")
    parser.add_argument("--imgsz", type=int, help="推理尺寸，默认 640")
    parser.add_argument("--no-frontend", action="store_true", help="不托管 frontend 目录")
    parser.add_argument("--debug", action="store_true", help="Flask 调试模式（改代码自动重载）")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    # Windows 控制台默认 GBK，日志里有中文/权重路径，避免 UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    args = parse_args(argv)
    cfg = Config.from_env()
    if args.host:
        cfg.host = args.host
    if args.port:
        cfg.port = args.port
    if args.model:
        cfg.model_path = args.model
    if args.device:
        cfg.device = args.device
    if args.conf is not None:
        cfg.conf_threshold = args.conf
    if args.iou is not None:
        cfg.iou_threshold = args.iou
    if args.imgsz:
        cfg.img_size = args.imgsz
    if args.no_frontend:
        cfg.serve_frontend = False
    if args.debug:
        cfg.debug = True

    app = create_app(cfg)

    print("=" * 62)
    print("  交通场景目标检测后端已启动")
    print(f"  页面地址 : http://{cfg.host}:{cfg.port}/")
    print(f"  检测接口 : POST http://{cfg.host}:{cfg.port}/api/detect")
    print(f"  历史接口 : GET  http://{cfg.host}:{cfg.port}/api/history?limit=10")
    print(f"  权重文件 : {cfg.model_path}")
    print(f"  上传目录 : {cfg.upload_dir}")
    print(f"  数据库   : {cfg.db_path}")
    print("  停止服务 : Ctrl + C")
    print("=" * 62)

    app.run(host=cfg.host, port=cfg.port, debug=cfg.debug, threaded=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
