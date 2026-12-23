# -*- coding: utf-8 -*-
"""
交通场景目标检测 —— Flask 后端
===========================================================
接口一览（详见 docs/api.md）：

    GET    /api/health          健康检查，顺带报告模型是否真的加载成功
    POST   /api/detect          上传一张图，返回检测结果 JSON（同时落库）
    POST   /api/detect_video    上传一段视频，按 sample_fps 抽帧逐张检测（同时落库）
    GET    /api/video/history   最近 N 次视频检测（不含逐帧明细）
    GET    /api/videos/<id>     单次视频检测详情（含每一帧的检测结果）
    DELETE /api/videos/<id>     删一条视频检测记录
    GET    /api/history?limit=10 最近 N 条检测记录（带 detections，前端可直接重画）
    GET    /api/records/<id>    单条记录详情
    DELETE /api/records/<id>    删一条记录（演示前清场用）
    GET    /uploads/<name>      历史记录里的原图 / 抽帧图，由 Flask 静态托管
    GET    /                   同域托管 frontend/，前端 API_BASE 留空即可联调

整套流程：上传 → 校验（扩展名 / 大小 / 真实解码）→ 推理 → 存图 → 落库 → 返回。
模型在 create_app() 里加载一次，请求里只做推理，不重复读权重。
视频额外多一步「抽帧」：按 sample_fps 抽帧落盘成 JPEG，再逐帧复用同一个模型。

启动：
    cd backend
    python app.py                    # http://127.0.0.1:5000
    python app.py --port 5001 --model weights/best.pt
"""

from __future__ import annotations

import argparse
import atexit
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
from video import VideoDecodeError, detect_video as run_video_detection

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
    # multipart 有额外开销，留 1MB 余量；文件本身的大小在接口里再精确校验
    # 取图片和视频上限中较大的那个，否则视频会在 Flask 层被 413 拦掉
    app.config["MAX_CONTENT_LENGTH"] = max(cfg.max_upload_bytes, cfg.max_video_bytes) + 1024 * 1024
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
    # 连接常驻，进程退出时关掉；测试和工具脚本拿 app.extensions 里的这个对象自己 close()
    app.extensions["record_store"] = rec_store
    atexit.register(rec_store.close)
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
        return error_response(
            f"文件超过大小限制（图片 {cfg.max_upload_mb}MB / 视频 {cfg.max_video_mb}MB），请压缩或截取后再上传",
            413,
        )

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
            "video_count": rec_store.video_count(),
            "video": {
                "supported": True,
                "max_mb": cfg.max_video_mb,
                "sample_fps": cfg.video_sample_fps,
                "max_frames": cfg.video_max_frames,
                "frame_limit": cfg.video_frame_limit,
                "max_duration_s": cfg.video_max_duration_s,
                "ext": list(cfg.allowed_video_ext),
            },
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

    # ------------------------------------------------------------ 视频抽帧检测
    def _parse_num(raw, name: str, default, cast=float):
        """把 query / form 里的字符串安全转成数字，返回 (值, 错误响应)。"""
        if raw is None or raw == "":
            return default, None
        try:
            return cast(raw), None
        except (TypeError, ValueError):
            return None, error_response(f"{name} 必须是数字，收到的是 {raw!r}", 400)

    @app.post("/api/detect_video")
    def api_detect_video():
        """
        上传视频 → 按 sample_fps 抽帧 → 每帧走同一个模型 → 返回时间轴数据。

        可调参数（form 字段或 query 参数都行）：
            sample_fps  每秒抽几帧，默认取配置（1.0），最大 5
            max_frames  最多检测多少帧，默认取配置（30），上限 video_frame_limit
            start_time  只处理 start_time 之后的部分（秒）
            end_time    只处理 end_time 之前的部分（秒）
        """
        upload = request.files.get("video") or request.files.get("file")
        if upload is None:
            return error_response("缺少视频字段：请用 multipart/form-data 上传，字段名 video", 400)
        if not upload.filename:
            return error_response("没有选中文件，请重新选择一段视频", 400)

        ext = os.path.splitext(upload.filename)[1].lower()
        if ext not in cfg.allowed_video_ext:
            return error_response(
                f"视频格式不支持（{ext or '无扩展名'}），请上传 "
                + " / ".join(e.lstrip(".").upper() for e in cfg.allowed_video_ext),
                400,
            )

        data = upload.read()
        if not data:
            return error_response("上传的文件是空的", 400)
        if len(data) > cfg.max_video_bytes:
            return error_response(f"视频超过 {cfg.max_video_mb}MB 限制，请先压缩或截取片段", 413)

        if not det.loaded:
            return error_response(
                f"模型未加载成功：{det.load_error or '未知原因'}。请确认权重文件存在，"
                f"或把 MODEL_PATH 指向 best.pt",
                503,
            )

        source = request.form if request.form else request.args
        sample_fps, err = _parse_num(source.get("sample_fps"), "sample_fps", cfg.video_sample_fps)
        if err:
            return err
        max_frames, err = _parse_num(
            source.get("max_frames"), "max_frames", cfg.video_max_frames, cast=int
        )
        if err:
            return err
        start_time, err = _parse_num(source.get("start_time"), "start_time", 0.0)
        if err:
            return err
        end_time, err = _parse_num(source.get("end_time"), "end_time", None)
        if err:
            return err

        if not (0 < sample_fps <= cfg.video_sample_fps_limit):
            return error_response(f"sample_fps 必须在 0–{cfg.video_sample_fps_limit} 之间", 400)
        if max_frames < 1 or max_frames > cfg.video_frame_limit:
            return error_response(f"max_frames 必须在 1–{cfg.video_frame_limit} 之间", 400)
        if start_time < 0:
            return error_response("start_time 不能小于 0", 400)

        # 原视频也存一份：方便回放、排查"检测框和画面对不上"的问题
        video_name, _ = save_upload(data, ext, cfg.video_dir)
        video_url = f"/media/videos/{video_name}"
        stem = os.path.splitext(video_name)[0]

        started = time.perf_counter()
        try:
            result = run_video_detection(
                det,
                cfg.video_dir / video_name,
                frame_out_dir=cfg.frame_dir / stem,
                frame_url_prefix=f"/media/frames/{stem}",
                sample_fps=sample_fps,
                max_frames=int(max_frames),
                start_time=start_time,
                end_time=end_time,
                max_duration_s=cfg.video_max_duration_s,
                summarize=build_summary,
            )
        except VideoDecodeError as exc:
            return error_response(str(exc), 400)
        except DetectorNotReady as exc:
            return error_response(f"模型未就绪：{exc}", 503)
        except Exception as exc:  # noqa: BLE001
            logger.exception("视频检测失败")
            return error_response(f"视频检测失败：{type(exc).__name__}: {exc}", 500)

        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        payload: Dict[str, Any] = {
            "success": True,
            "created_at": created_at,
            "video": {
                **result["video"],
                "name": video_name,
                "url": video_url,
                "bytes": len(data),
            },
            "frames": result["frames"],
            "summary": result["summary"],
            "model": result["model"],
            "inference_ms": result["inference_ms"],
            "elapsed_ms": elapsed_ms,
            "record_id": None,
        }

        try:
            payload["record_id"] = rec_store.insert_video(
                {
                    "video_name": video_name,
                    "video_url": video_url,
                    "cover": result["frames"][0]["image_url"] if result["frames"] else "",
                    "width": result["video"]["width"],
                    "height": result["video"]["height"],
                    "duration": result["video"]["duration"] or 0,
                    "fps": result["video"]["fps"],
                    "frame_count": result["video"]["frame_count"],
                    "sampled_frames": len(result["frames"]),
                    "frames": result["frames"],
                    "summary": result["summary"],
                    "inference_ms": result["inference_ms"],
                    "elapsed_ms": elapsed_ms,
                    "model": result["model"],
                    "created_at": created_at,
                }
            )
        except Exception as exc:  # noqa: BLE001 - 落库失败不该让整次检测白跑
            logger.exception("视频记录写入失败")
            payload["warning"] = f"检测成功，但视频记录写入失败：{exc}"

        logger.info(
            "视频检测完成：%s 抽帧 %d 张，%d 帧有目标，总耗时 %.1fs → 记录 #%s",
            video_name, len(result["frames"]), result["summary"]["frames_with_targets"],
            elapsed_ms / 1000, payload["record_id"],
        )
        return jsonify(payload), 200

    @app.get("/api/video/history")
    def api_video_history():
        raw_limit = request.args.get("limit", "5")
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            return error_response(f"limit 必须是整数，收到的是 {raw_limit!r}", 400)
        if limit < 1:
            return error_response("limit 至少为 1", 400)
        limit = min(limit, cfg.history_max_limit)

        items = rec_store.recent_videos(limit)
        return jsonify(
            {
                "success": True,
                "limit": limit,
                "total_records": rec_store.video_count(),
                "items": items,
            }
        )

    @app.get("/api/videos/<int:record_id>")
    def api_video_detail(record_id: int):
        item = rec_store.get_video(record_id)
        if item is None:
            return error_response(f"视频记录 #{record_id} 不存在", 404)
        return jsonify({"success": True, "item": item})

    @app.delete("/api/videos/<int:record_id>")
    def api_video_delete(record_id: int):
        if not rec_store.delete_video(record_id):
            return error_response(f"视频记录 #{record_id} 不存在", 404)
        return jsonify({"success": True, "deleted": record_id})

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
                    "detect_video": "POST /api/detect_video（字段名 video，可选 sample_fps / max_frames）",
                    "video_history": "GET /api/video/history?limit=5",
                    "history": "GET /api/history?limit=10",
                },
                "frontend": "未托管（用 --no-frontend 启动，或 frontend/index.html 不存在）",
            }
        )

    @app.get("/uploads/<path:filename>")
    def uploaded_file(filename: str):
        return send_from_directory(cfg.upload_dir, filename)

    # 视频和抽帧图单独走两个路由：它们的目录可以用环境变量指到别处，
    # 不要求和 uploads/ 在同一个目录下（默认还是 uploads/videos、uploads/frames）
    @app.get("/media/videos/<path:filename>")
    def media_video(filename: str):
        return send_from_directory(cfg.video_dir, filename)

    @app.get("/media/frames/<path:filename>")
    def media_frame(filename: str):
        return send_from_directory(cfg.frame_dir, filename)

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
    parser.add_argument("--imgsz", type=int, help="推理尺寸，默认 800（手机平衡版权重口径）")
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
    print(f"  视频接口 : POST http://{cfg.host}:{cfg.port}/api/detect_video（默认 {cfg.video_sample_fps:g} 帧/秒，最多 {cfg.video_max_frames} 帧）")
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
