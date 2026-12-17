# -*- coding: utf-8 -*-
"""
联调自检脚本（只用标准库，不需要装 requests）
===========================================================
给 E 用，也给 B 自己用：换完 best.pt 之后跑一遍，看三件事——
1. 服务是不是活着、模型是不是真的加载了；
2. 检测接口返回的 JSON 结构有没有变（字段名/类型，这是前端能不能直接用的关键）；
3. 历史记录里有没有带上 detections 和 image_url（联调最容易缺的两个字段）。

用法（在 backend 目录，服务已经启动的前提下）：

    python smoke_test.py
    python smoke_test.py -u http://127.0.0.1:5001
    python smoke_test.py -i D:\\pics\\night.jpg
    python smoke_test.py -i ../frontend/assets/demo/demo-traffic.jpg --limit 5
    python smoke_test.py --strict-classes      # 额外断言 7 个英文类名与 data.yaml 完全一致

全部检查通过，退出码 0；任何一项不通过，退出码 1——可以直接塞进流水线。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urljoin

DEFAULT_BASE = "http://127.0.0.1:5000"
DEFAULT_IMAGE = Path(__file__).resolve().parent.parent / "frontend" / "assets" / "demo" / "demo-traffic.jpg"

# --strict-classes 用的期望值，必须与 backend/weights/data.yaml 的 names 顺序一致。
# 改了 data.yaml 或换了权重，这里要一起改；前端 frontend/js/classes.js 的别名表也认这套名字。
EXPECTED_SEVEN_CLASSES = (
    "Motor Vehicle",
    "Non_motorized Vehicle",
    "Pedestrian",
    "Traffic Light-Red Light",
    "Traffic Light-Yellow Light",
    "Traffic Light-Green Light",
    "Traffic Light-Off",
)

REQUIRED_TOP_KEYS = ("success", "detections", "summary", "image", "inference_ms")
REQUIRED_DET_KEYS = ("class_id", "class_name", "confidence", "bbox")

OK = "[通过]"
FAIL = "[失败]"


def _request(url: str, method: str = "GET", body: bytes | None = None, headers: dict | None = None):
    """
    返回 (状态码, JSON)。

    4xx/5xx 不抛异常：健康检查在模型不可用时正常返回 503，
    如果这里把 503 当"连不上服务"，就分不清是服务没起还是模型坏了。
    """
    request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            raw = response.read().decode("utf-8", "ignore")
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "ignore")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"message": raw[:300]}


def _multipart(image_path: Path):
    """手搓 multipart，省掉一个第三方依赖。"""
    boundary = "----smoke" + uuid.uuid4().hex
    mime = mimetypes.guess_type(image_path.name)[0] or "application/octet-stream"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{image_path.name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = head + image_path.read_bytes() + tail
    return body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def check(condition: bool, message: str) -> bool:
    print(("  " + (OK if condition else FAIL) + " " + message))
    return condition


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="后端接口自检")
    parser.add_argument("-u", "--url", default=DEFAULT_BASE, help=f"服务地址，默认 {DEFAULT_BASE}")
    parser.add_argument("-i", "--image", default=str(DEFAULT_IMAGE), help="用于检测的图片")
    parser.add_argument("--limit", type=int, default=5, help="历史记录条数，默认 5")
    parser.add_argument(
        "--strict-classes",
        action="store_true",
        help="断言 /api/health 返回的 7 个英文类名和顺序与 data.yaml 完全一致（校验真实权重用）",
    )
    args = parser.parse_args(argv)

    base = args.url.rstrip("/")
    image = Path(args.image)
    passed = True

    print("=" * 62)
    print(f"  目标服务：{base}")
    print(f"  测试图片：{image}")
    print("=" * 62)

    # ---------------- 1. 健康检查 ----------------
    print("\n[1] 健康检查 GET /api/health")
    try:
        status, health = _request(base + "/api/health")
    except Exception as exc:  # noqa: BLE001
        print(f"  {FAIL} 连不上服务：{exc}")
        print("\n先确认后端已启动：cd backend && python app.py")
        return 1

    model = health.get("model") or {}
    loaded = bool(model.get("loaded"))
    passed &= check(status == 200 and loaded, f"HTTP {status}，模型 loaded={loaded}")
    if not loaded:
        # 模型不可用时后端按约定返回 503，这里要如实报失败并把原因打出来
        print(f"  {FAIL} 模型不可用：{model.get('error') or health.get('message') or '未知原因'}")
        print("  HTTP 503 = 服务在、模型坏了（前端会显示接口异常），不是断连")
        print("\n先把模型修好再联调：把 best.pt 放到 backend/weights/，或用 --model 指定路径")
        print("=" * 62)
        return 1

    names = list((model.get("classes") or {}).values())
    passed &= check(len(names) > 0, f"类别数 {len(names)}：{names[:8]}{'...' if len(names) > 8 else ''}")
    passed &= check(model.get("device") not in (None, ""), f"推理设备 {model.get('device')}")
    if len(names) == 7:
        print("  提示：当前是 7 类交通模型（best.pt 已生效）")
    else:
        print(f"  提示：当前类别数为 {len(names)}，不是项目的 7 类——说明还在用官方预训练权重，"
              f"前端靠别名表兜底，换 best.pt 后会自动变回 data.yaml 里的类名")

    if args.strict_classes:
        # 这一项才是"验真实权重"：类名和顺序错了，前端 classes.js 会按名字把类别认错
        # （例如 Non_motorized Vehicle 被判成机动车），所以名字必须逐项对齐 data.yaml。
        by_id = {}
        for key, value in (model.get("classes") or {}).items():
            try:
                by_id[int(key)] = value
            except (TypeError, ValueError):
                continue
        actual = [by_id.get(index) for index in range(len(EXPECTED_SEVEN_CLASSES))]
        expected = list(EXPECTED_SEVEN_CLASSES)
        names_ok = actual == expected
        passed &= check(names_ok, "7 个类名和顺序与 data.yaml 一致" if names_ok
                        else "7 个类名或顺序与 data.yaml 不一致")
        if not names_ok:
            for index, (got, want) in enumerate(zip(actual, expected)):
                if got != want:
                    print(f"      [{index}] 实际 {got!r}，期望 {want!r}")
        passed &= check(
            len(model.get("classes") or {}) == len(EXPECTED_SEVEN_CLASSES),
            f"类别数正好 {len(EXPECTED_SEVEN_CLASSES)}（实际 {len(model.get('classes') or {})}）",
        )

    # ---------------- 2. 检测接口 ----------------
    print("\n[2] 检测接口 POST /api/detect")
    if not image.exists():
        print(f"  {FAIL} 测试图片不存在：{image}")
        return 1
    body, headers = _multipart(image)
    print(f"  图片大小：{len(body) / 1024 / 1024:.2f} MB")
    status, data = _request(base + "/api/detect", method="POST", body=body, headers=headers)

    if not check(status == 200, f"HTTP {status}"):
        print(f"  后端返回：{data.get('message') or data}")
        return 1
    passed &= check(data.get("success") is True, "success = true")
    missing = [key for key in REQUIRED_TOP_KEYS if key not in data]
    passed &= check(not missing, f"顶层字段齐全（缺：{missing or '无'}）")

    detections = data.get("detections") or []
    print(f"  检出目标：{len(detections)} 个，推理耗时 {data.get('inference_ms')} ms")
    passed &= check(isinstance(detections, list), "detections 是数组")

    if detections:
        first = detections[0]
        missing = [key for key in REQUIRED_DET_KEYS if key not in first]
        passed &= check(not missing, f"单个目标字段齐全（缺：{missing or '无'}）")
        bbox = first.get("bbox") or []
        passed &= check(len(bbox) == 4, f"bbox 是 4 个数字：{bbox}")
        passed &= check(all(isinstance(v, int) for v in bbox), "bbox 是像素整数（不是 0~1 归一化）")
        width = (data.get("image") or {}).get("width")
        height = (data.get("image") or {}).get("height")
        if len(bbox) == 4 and width and height:
            inside = 0 <= bbox[0] < bbox[2] <= width and 0 <= bbox[1] < bbox[3] <= height
            passed &= check(inside, f"bbox 在图内（{width}x{height}）")
        conf = first.get("confidence")
        passed &= check(isinstance(conf, (int, float)) and 0 <= conf <= 1, f"confidence 在 0~1：{conf}")

    summary = data.get("summary") or {}
    passed &= check(summary.get("total") == len(detections), f"summary.total = {summary.get('total')} 与目标数一致")
    print(f"  类别统计：{json.dumps(summary.get('counts'), ensure_ascii=False)}")

    if data.get("record_id") is None:
        print(f"  {FAIL} 没拿到 record_id（历史记录可能没写进库，看看有没有 warning）")
        passed = False
    else:
        print(f"  记录编号：#{data['record_id']}")

    print("\n  返回 JSON（前 600 字符）：")
    print("  " + json.dumps(data, ensure_ascii=False)[:600].replace("\n", "\n  "))

    # ---------------- 3. 历史记录 ----------------
    print(f"\n[3] 历史记录 GET /api/history?limit={args.limit}")
    status, history = _request(f"{base}/api/history?limit={args.limit}")
    passed &= check(status == 200, f"HTTP {status}")
    items = history.get("items") or []
    passed &= check(len(items) > 0, f"返回 {len(items)} 条记录")
    if items:
        newest = items[0]
        # 注意：detections 合法为空数组也是正常的（这一张图确实没检出目标），
        # 所以判断"字段在不在、类型对不对"，不要判断真假值。
        dets = newest.get("detections")
        passed &= check(
            isinstance(dets, list),
            f"记录里带 detections 且是数组（{len(dets) if isinstance(dets, list) else '非数组'} 个，允许为空）",
        )
        raw_url = newest.get("image_url") or ""
        passed &= check(bool(raw_url), f"记录里带 image_url：{raw_url or '缺失'}")
        passed &= check(bool(newest.get("created_at")), f"记录里带 created_at：{newest.get('created_at')}")
        # 顺带验一下图片能不能访问，历史记录点进去白图基本都是这里挂了
        if raw_url:
            image_url = urljoin(base + "/", raw_url)
            try:
                with urllib.request.urlopen(image_url, timeout=15) as response:
                    passed &= check(response.status == 200, f"原图可访问 GET {image_url}")
            except Exception as exc:  # noqa: BLE001
                passed &= check(False, f"原图访问失败 {image_url}：{exc}")

    # ---------------- 4. 错误分支 ----------------
    print("\n[4] 参数校验（错的分支也要给中文提示）")
    status, payload = _request(
        base + "/api/detect",
        method="POST",
        body=b"--x\r\nContent-Disposition: form-data; name=\"image\"; filename=\"a.txt\"\r\n\r\nhello\r\n--x--\r\n",
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )
    passed &= check(status == 400, f"上传 txt → HTTP {status}")
    passed &= check(bool(payload.get("message")), f"中文提示：{payload.get('message')}")

    print("\n" + "=" * 62)
    print("  全部通过，前后端可以直接联调" if passed else "  有检查未通过，按上面的 [失败] 逐条排查")
    print("=" * 62)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
