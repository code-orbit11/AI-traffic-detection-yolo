#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
前端独立调试用的「假后端」（无第三方依赖，Python 3.8+ 直接跑）
================================================================
作用（对应分工里任务C的第1–3天）：
    在后端 B 的 Flask 还没起来、或者 best.pt 还没换上的时候，
    让前端能完整跑通「上传 → 预览 → 画框 → 统计 → 历史」，
    而且返回的 JSON 结构与真实接口完全一致，后面把地址一换就接上了。

启动：
    cd frontend
    python mock/server.py            # 默认 http://127.0.0.1:5173
    python mock/server.py 8080       # 换端口

提供的接口：
    GET  /                  → 静态页面（index.html）
    GET  /api/health        → 健康检查
    POST /api/detect        → 返回 assets/demo/mock-response.json 的检测结果
    GET  /api/history       → 返回最近若干条记录（内存维护）

注意：这是「假推理」，检测框是预先写死的演示数据，位置不会跟着上传图片变化。
      只用于前端联调/演示兜底，不代表模型真实输出。
"""

import json
import os
import sys
import threading
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # frontend/
MOCK_JSON = os.path.join(ROOT, "assets", "demo", "mock-response.json")
UPLOAD_DIR = os.path.join(ROOT, "mock", "uploads")
MAX_BYTES = 10 * 1024 * 1024

_lock = threading.Lock()
_history = []          # [{id, image_url, created_at, detections, total}]
_counter = {"id": 0}


def load_payload():
    with open(MOCK_JSON, "r", encoding="utf-8") as f:
        return json.load(f)


def now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def save_upload(body, content_type):
    """从 multipart 里抠出第一个文件并落盘，返回可访问的相对 URL。

    只做最简解析：找 filename="..." 的段，取其后第一个空行到下一个 boundary 的数据。
    真实后端由 Flask 处理，这里只是为了演示时历史记录能显示自己上传的图。
    """
    marker = b'filename="'
    idx = body.find(marker)
    if idx == -1:
        return None
    start_name = idx + len(marker)
    end_name = body.find(b'"', start_name)
    if end_name == -1:
        return None
    filename = body[start_name:end_name].decode("utf-8", "ignore")

    # 跳过该段的头部，找到空行后的二进制起点
    head_end = body.find(b"\r\n\r\n", end_name)
    if head_end == -1:
        return None
    data_start = head_end + 4

    # 结束边界：下一个 \r\n--boundary
    boundary = b"\r\n--"
    data_end = body.find(boundary, data_start)
    if data_end == -1:
        data_end = len(body)
    data = body[data_start:data_end]

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    ext = os.path.splitext(filename or "")[1].lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
        ext = ".jpg"
    name = uuid.uuid4().hex[:12] + ext
    with open(os.path.join(UPLOAD_DIR, name), "wb") as f:
        f.write(data)
    return "/mock/uploads/" + name


class Handler(SimpleHTTPRequestHandler):
    server_version = "MockBackend/1.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    # ---------- 公共响应 ----------
    def _cors(self):
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def end_headers(self):
        """
        所有响应都带 CORS 头（包括 /assets 静态图片）。
        前后端分端口调试时，图片来自另一个源，画到 canvas 上会把画布标记为污染，
        导出 PNG 会抛 SecurityError；带上这个头前端加 crossorigin 后就能正常导出。
        真实后端（Flask）也要对 /uploads 静态目录做同样处理。
        """
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def _json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    # ---------- 路由 ----------
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            return self._json({"status": "ok", "mode": "mock", "time": now_str()})
        if path == "/api/history":
            qs = parse_qs(urlparse(self.path).query)
            limit = int(qs.get("limit", ["10"])[0])
            with _lock:
                items = list(_history)[:limit]
            return self._json({"success": True, "items": items})
        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/detect":
            return self._json({"success": False, "message": "未知接口 " + path}, 404)

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return self._json({"success": False, "message": "请求体为空"}, 400)
        if length > MAX_BYTES + 4096:
            return self._json({"success": False, "message": "图片超过 10MB 限制"}, 413)

        body = self.rfile.read(length)
        image_url = save_upload(body, self.headers.get("Content-Type", ""))

        payload = load_payload()
        with _lock:
            _counter["id"] += 1
            record = {
                "id": _counter["id"],
                "image_url": image_url or "/assets/demo/demo-traffic.jpg",
                "created_at": now_str(),
                "detections": payload["detections"],
                "total": len(payload["detections"]),
                "summary": payload.get("summary"),
            }
            _history.insert(0, record)
            del _history[10:]

        payload["record_id"] = record["id"]
        payload["created_at"] = record["created_at"]
        payload["image_url"] = record["image_url"]
        payload["inference_ms"] = round(35 + (time.time() % 1) * 25, 1)
        return self._json(payload)

    def log_message(self, fmt, *args):
        sys.stderr.write("[mock] %s - %s\n" % (self.address_string(), fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5173
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("=" * 58)
    print("  前端调试服务已启动（假后端）")
    print("  页面地址: http://127.0.0.1:%d/" % port)
    print("  接口地址: http://127.0.0.1:%d/api/detect" % port)
    print("  停止服务: Ctrl + C")
    print("=" * 58)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()