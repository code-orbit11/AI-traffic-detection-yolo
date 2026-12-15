# -*- coding: utf-8 -*-
"""从真实服务抓一次检测响应，裁剪成文档样例（前 5 个目标，summary 同步重算）。"""
import json
import re
import pathlib
import sys
import urllib.request
import uuid

sys.stdout.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[2]   # 仓库根目录
IMG = ROOT / "frontend" / "assets" / "demo" / "demo-traffic.jpg"
OUT = ROOT / "docs" / "samples" / "detect-response.example.json"

boundary = "----sample" + uuid.uuid4().hex
head = (
    f"--{boundary}\r\n"
    f'Content-Disposition: form-data; name="image"; filename="{IMG.name}"\r\n'
    f"Content-Type: image/jpeg\r\n\r\n"
).encode("utf-8")
body = head + IMG.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")

req = urllib.request.Request(
    "http://127.0.0.1:5000/api/detect",
    data=body,
    method="POST",
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
)
with urllib.request.urlopen(req, timeout=120) as resp:
    data = json.loads(resp.read().decode("utf-8"))

dets = data["detections"][:5]
counts, acc = {}, {}
for d in dets:
    counts[d["class_name"]] = counts.get(d["class_name"], 0) + 1
    acc[d["class_name"]] = acc.get(d["class_name"], 0) + d["confidence"]

sample = {
    "success": True,
    "record_id": data["record_id"],
    "created_at": data["created_at"],
    "image": data["image"],
    "image_url": data["image_url"],
    "model": data["model"],
    "inference_ms": data["inference_ms"],
    "detections": dets,
    "summary": {
        "total": len(dets),
        "counts": counts,
        "avg_confidence": {k: round(v / counts[k], 4) for k, v in acc.items()},
    },
}
OUT.parent.mkdir(parents=True, exist_ok=True)
text = json.dumps(sample, ensure_ascii=False, indent=2)
# bbox 拆成多行太占地方，压回一行好看
text = re.sub(
    r'"bbox": \[\s*([\d,\s]+?)\s*\]',
    lambda m: '"bbox": [' + ", ".join(part.strip() for part in m.group(1).split(",")) + "]",
    text,
)
OUT.write_text(text + "\n", encoding="utf-8")
print("written", OUT, "| 样例目标数", len(dets), "| 原始检出", len(data["detections"]))
print(json.dumps(sample, ensure_ascii=False, indent=2))

