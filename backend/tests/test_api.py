# -*- coding: utf-8 -*-
"""
接口单测（不需要 torch / 权重，秒级跑完）
===========================================================
用一个假检测器替换真实模型，专门守「接口契约」这件事：
字段名、状态码、中文提示、bbox 是像素坐标、历史记录带 detections。

为什么值得单独写：分工里 B 第 4–7 天要求「A 的 best.pt 到位后回归测试一遍，
确认换权重后 JSON 格式不变」。权重换了模型输出会变，但接口结构必须不变，这套用例守的就是这个。

边界说清楚：所有用例都注入 StubDetector（假检测器），不加载、不校验真实权重。
所以单测全绿只能证明「接口的序列化契约没被改坏」，不能证明 backend/weights/best.pt 里的
类名是对的——后者要靠 `backend/smoke_test.py --strict-classes` 打活服务的 /api/health 来验。

跑法（在 backend 目录）：
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import Config  # noqa: E402
from detector import ImageDecodeError  # noqa: E402
from app import build_summary, create_app  # noqa: E402

PNG_HEADER = b"\x89PNG\r\n\x1a\n"
JPEG_HEADER = b"\xff\xd8\xff"


class StubDetector:
    """假检测器：结构上跟 YoloDetector 一致，输出固定，方便断言。"""

    def __init__(self, loaded: bool = True, detections=None, names=None):
        self.loaded = loaded
        self.load_error = "" if loaded else "FileNotFoundError: best.pt 不存在"
        self.device = "cpu"
        self.load_seconds = 0.12
        self.names = names if names is not None else {0: "机动车", 1: "行人", 3: "红灯"}
        # detections=None 用默认固定结果；传 [] 就是"这张图什么都没检出"
        self._detections = detections

    def info(self):
        return {
            "path": "stub.pt",
            "name": "stub.pt",
            "loaded": self.loaded,
            "device": self.device,
            "img_size": 640,
            "conf_threshold": 0.25,
            "iou_threshold": 0.45,
            "classes": {str(k): v for k, v in self.names.items()},
            "load_seconds": self.load_seconds,
            "error": self.load_error,
        }

    def predict_bytes(self, data: bytes):
        if not (data.startswith(PNG_HEADER) or data.startswith(JPEG_HEADER)):
            raise ImageDecodeError("图片解码失败")
        if self._detections is not None:
            detections = list(self._detections)
        else:
            detections = [
                {"class_id": 0, "class_name": "机动车", "confidence": 0.9412, "bbox": [10, 20, 110, 120]},
                {"class_id": 1, "class_name": "行人", "confidence": 0.8031, "bbox": [200, 60, 240, 200]},
                {"class_id": 0, "class_name": "机动车", "confidence": 0.5555, "bbox": [300, 100, 420, 240]},
            ]
        return {
            "detections": detections,
            "inference_ms": 12.5,
            "image": {"width": 640, "height": 480},
            "model": "stub.pt",
        }


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        self.cfg = Config()
        self.cfg.upload_dir = tmp_path / "uploads"
        self.cfg.db_path = tmp_path / "instance" / "test.db"
        self.cfg.serve_frontend = False
        self.cfg.warmup = False
        self.detector = StubDetector()
        self.app = create_app(self.cfg, detector=self.detector)
        self.client = self.app.test_client()

    def tearDown(self):
        # RecordStore 复用一条常驻连接，不关的话 Windows 上临时目录删不掉
        self.app.extensions["record_store"].close()
        self.tmp.cleanup()

    # ------------------------------------------------------------ 工具
    def _post_image(self, content: bytes, filename: str = "street.png", field: str = "image"):
        return self.client.post(
            "/api/detect",
            data={field: (io.BytesIO(content), filename)},
            content_type="multipart/form-data",
        )

    # ------------------------------------------------------------ 健康检查
    def test_health_ok(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["model"]["loaded"])
        self.assertIn("机动车", body["model"]["classes"].values())

    # ------------------------------------------------------------ 参数校验
    def test_detect_requires_image_field(self):
        resp = self.client.post("/api/detect", data={}, content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.get_json()["success"])
        self.assertIn("缺少图片字段", resp.get_json()["message"])

    def test_detect_rejects_bad_extension(self):
        resp = self._post_image(b"hello", filename="notes.txt")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("格式不支持", resp.get_json()["message"])

    def test_detect_rejects_empty_file(self):
        resp = self._post_image(b"", filename="empty.png")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("空", resp.get_json()["message"])

    def test_detect_rejects_oversized_file(self):
        too_big = PNG_HEADER + b"0" * (self.cfg.max_upload_bytes + 1024)
        resp = self._post_image(too_big)
        self.assertEqual(resp.status_code, 413)
        self.assertIn("10MB", resp.get_json()["message"])

    def test_detect_rejects_undecodable_image(self):
        resp = self._post_image(b"not really an image", filename="fake.png")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("无法解析", resp.get_json()["message"])

    def test_detect_accepts_file_field_name(self):
        """前端如果把字段名叫 file，后端也应吃下（少一次联调往返）。"""
        resp = self._post_image(PNG_HEADER + b"x" * 64, field="file")
        self.assertEqual(resp.status_code, 200)

    # ------------------------------------------------------------ 成功响应结构
    def test_detect_response_shape(self):
        resp = self._post_image(PNG_HEADER + b"x" * 128, filename="street.png")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()

        for key in ("success", "record_id", "created_at", "image", "image_url",
                    "inference_ms", "detections", "summary", "model"):
            self.assertIn(key, body, f"响应缺少字段 {key}")

        self.assertTrue(body["success"])
        self.assertIsInstance(body["record_id"], int)
        self.assertEqual(body["image"]["width"], 640)
        self.assertEqual(body["image"]["height"], 480)
        self.assertTrue(body["image_url"].startswith("/uploads/"))

        self.assertEqual(len(body["detections"]), 3)
        for det in body["detections"]:
            self.assertIn("class_id", det)
            self.assertIn("class_name", det)
            self.assertIn("confidence", det)
            self.assertIn("bbox", det)
            self.assertIsInstance(det["class_id"], int)
            self.assertGreaterEqual(det["confidence"], 0.0)
            self.assertLessEqual(det["confidence"], 1.0)
            self.assertEqual(len(det["bbox"]), 4)
            for value in det["bbox"]:
                self.assertIsInstance(value, int)      # 像素坐标，不是归一化浮点
            x1, y1, x2, y2 = det["bbox"]
            self.assertLess(x1, x2)
            self.assertLess(y1, y2)
            self.assertLessEqual(x2, 640)              # 不越界
            self.assertLessEqual(y2, 480)

    def test_summary_matches_detections(self):
        body = self._post_image(PNG_HEADER + b"x" * 64).get_json()
        summary = body["summary"]
        self.assertEqual(summary["total"], len(body["detections"]))
        self.assertEqual(summary["counts"]["机动车"], 2)
        self.assertEqual(summary["counts"]["行人"], 1)
        self.assertAlmostEqual(summary["avg_confidence"]["行人"], 0.8031, places=4)

    def test_empty_detection_stays_empty_list(self):
        """没检出目标时 detections 必须是 []（不能是 null 或缺字段），历史和检测接口都一样。"""
        client = create_app(self.cfg, detector=StubDetector(detections=[]), store=self.app.extensions["record_store"]).test_client()
        resp = client.post(
            "/api/detect",
            data={"image": (io.BytesIO(PNG_HEADER + b"x"), "blank.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["detections"], [])
        self.assertEqual(body["summary"]["total"], 0)
        self.assertEqual(body["summary"]["counts"], {})

        newest = client.get("/api/history?limit=1").get_json()["items"][0]
        self.assertIsInstance(newest["detections"], list)
        self.assertEqual(newest["detections"], [])
        self.assertEqual(newest["total"], 0)

    def test_uploaded_image_saved_and_served(self):
        body = self._post_image(PNG_HEADER + b"x" * 64).get_json()
        saved = self.cfg.upload_dir / body["image"]["filename"]
        self.assertTrue(saved.exists())
        served = self.client.get(body["image_url"])
        self.assertEqual(served.status_code, 200)
        served.close()

    # ------------------------------------------------------------ 历史记录
    def test_history_returns_detections_and_image_url(self):
        first = self._post_image(PNG_HEADER + b"a" * 64).get_json()
        self._post_image(PNG_HEADER + b"b" * 64)

        body = self.client.get("/api/history?limit=10").get_json()
        self.assertTrue(body["success"])
        self.assertEqual(body["total_records"], 2)
        self.assertEqual(len(body["items"]), 2)

        newest = body["items"][0]
        for key in ("id", "image_url", "created_at", "total", "detections", "summary", "width", "height"):
            self.assertIn(key, newest)
        self.assertEqual(len(newest["detections"]), 3)        # E 联调最常见的缺口
        self.assertTrue(newest["image_url"].startswith("/uploads/"))
        self.assertEqual(body["items"][1]["id"], first["record_id"])

    def test_history_limit(self):
        for index in range(3):
            self._post_image(PNG_HEADER + bytes([index]))
        body = self.client.get("/api/history?limit=2").get_json()
        self.assertEqual(len(body["items"]), 2)
        self.assertEqual(body["limit"], 2)

    def test_history_rejects_bad_limit(self):
        resp = self.client.get("/api/history?limit=abc")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("limit", resp.get_json()["message"])

    def test_history_clamps_huge_limit(self):
        body = self.client.get("/api/history?limit=9999").get_json()
        self.assertEqual(body["limit"], self.cfg.history_max_limit)

    # ------------------------------------------------------------ 详情与删除
    def test_record_detail_and_delete(self):
        created = self._post_image(PNG_HEADER + b"x" * 32).get_json()
        record_id = created["record_id"]

        detail = self.client.get(f"/api/records/{record_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.get_json()["item"]["id"], record_id)

        self.assertEqual(self.client.delete(f"/api/records/{record_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/records/{record_id}").status_code, 404)
        self.assertEqual(self.client.get("/api/history").get_json()["total_records"], 0)

    # ------------------------------------------------------------ 模型异常
    def test_detect_returns_503_when_model_missing(self):
        broken = StubDetector(loaded=False)
        app = create_app(self.cfg, detector=broken, store=self.app.extensions["record_store"])
        client = app.test_client()
        resp = client.post(
            "/api/detect",
            data={"image": (io.BytesIO(PNG_HEADER + b"x"), "a.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 503)
        self.assertIn("模型未加载", resp.get_json()["message"])

    def test_health_returns_503_when_model_missing(self):
        """模型不可用时 health 必须给 503，否则只看状态码的前端会显示"接口已连接"。"""
        broken = StubDetector(loaded=False)
        client = create_app(self.cfg, detector=broken, store=self.app.extensions["record_store"]).test_client()
        resp = client.get("/api/health")
        self.assertEqual(resp.status_code, 503)
        body = resp.get_json()
        self.assertEqual(body["status"], "degraded")
        self.assertFalse(body["model"]["loaded"])
        self.assertTrue(body["model"]["error"])          # 原因要能看见

    def test_health_returns_200_when_model_ready(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "ok")

    # ------------------------------------------------------------ 纯函数
    def test_build_summary_on_empty(self):
        self.assertEqual(build_summary([]), {"total": 0, "counts": {}, "avg_confidence": {}})


class DetectorDegradeTestCase(unittest.TestCase):
    """warmup 挂掉时必须把模型一并置空，只记 load_error 会让 health 继续说 loaded=true。"""

    @staticmethod
    def _exploding_detector():
        from config import Config as RealConfig
        from detector import YoloDetector

        class ExplodingModel:
            def predict(self, *args, **kwargs):
                raise RuntimeError("CUDA out of memory")

        det = YoloDetector(RealConfig())
        det.model = ExplodingModel()      # 假装权重已经读进来了
        det.names = {0: "机动车"}
        det.device = "cuda:0"
        return det

    def test_warmup_failure_degrades_detector(self):
        det = self._exploding_detector()
        self.assertTrue(det.loaded)

        det.warmup()

        self.assertFalse(det.loaded, "warmup 失败后 model 必须置空")
        self.assertIn("warmup", det.load_error)
        self.assertFalse(det.info()["loaded"])

    def test_degraded_detector_makes_health_503_and_detect_503(self):
        det = self._exploding_detector()
        det.warmup()                      # 走到降级

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config()
            cfg.upload_dir = Path(tmp) / "uploads"
            cfg.db_path = Path(tmp) / "instance" / "t.db"
            cfg.serve_frontend = False
            cfg.warmup = False
            app = create_app(cfg, detector=det)
            client = app.test_client()
            try:
                health = client.get("/api/health")
                self.assertEqual(health.status_code, 503)
                self.assertEqual(health.get_json()["status"], "degraded")
                self.assertIn("warmup", health.get_json()["model"]["error"])

                resp = client.post(
                    "/api/detect",
                    data={"image": (io.BytesIO(PNG_HEADER + b"x"), "a.png")},
                    content_type="multipart/form-data",
                )
                self.assertEqual(resp.status_code, 503)
                self.assertIn("模型未加载", resp.get_json()["message"])
            finally:
                # 常驻连接不关，Windows 上这个临时目录删不掉
                app.extensions["record_store"].close()


class SevenClassContractTestCase(unittest.TestCase):
    """用 StubDetector 把 A 的 best.pt 那套 7 类钉死——守的是序列化契约，不是真实权重。

    它证明的是：detector 提供哪 7 个类名、按什么顺序，接口就原样序列化出来——
    `/api/health` 的 `model.classes` 是这 7 个、`detections[]` 里 `class_id` 和 `class_name`
    的配对不错位、`summary.counts` / `avg_confidence` 的键就是这 7 个类名。
    类名或顺序一变，前端 `classes.js` 的颜色和图例就会错位（第 7 类画成第 3 类的颜色），
    统计也会串，所以这条线要钉住。

    它不能证明的事：全程用的都是 StubDetector，没有加载也没有校验真实的
    `backend/weights/best.pt`，换任何一套 7 类权重它都会通过。真实权重的类名和顺序对不对，
    靠 `smoke_test.py --strict-classes` 打活服务的 `/api/health` 来验（那里读的才是真实模型）。

    NAMES 与 `backend/weights/data.yaml` 的 names 顺序一致；2026-12-17 换 best.pt 时按真实类名写死。
    """

    NAMES = {
        0: "Motor Vehicle",
        1: "Non_motorized Vehicle",
        2: "Pedestrian",
        3: "Traffic Light-Red Light",
        4: "Traffic Light-Yellow Light",
        5: "Traffic Light-Green Light",
        6: "Traffic Light-Off",
    }

    @classmethod
    def _detections(cls):
        return [
            {"class_id": cid, "class_name": name, "confidence": round(0.95 - 0.1 * cid, 4),
             "bbox": [10 + 20 * cid, 10, 40 + 20 * cid, 60]}
            for cid, name in cls.NAMES.items()
        ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        self.cfg = Config()
        self.cfg.upload_dir = tmp_path / "uploads"
        self.cfg.db_path = tmp_path / "instance" / "test.db"
        self.cfg.serve_frontend = False
        self.cfg.warmup = False
        self.app = create_app(
            self.cfg,
            detector=StubDetector(detections=self._detections(), names=dict(self.NAMES)),
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions["record_store"].close()
        self.tmp.cleanup()

    def test_health_lists_expected_seven_classes(self):
        body = self.client.get("/api/health").get_json()
        classes = body["model"]["classes"]
        self.assertEqual(len(classes), 7)
        for cid, name in self.NAMES.items():
            self.assertEqual(classes[str(cid)], name)

    def test_detect_keeps_class_id_and_name_pairing(self):
        resp = self.client.post(
            "/api/detect",
            data={"image": (io.BytesIO(PNG_HEADER + b"x" * 64), "street.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        detections = resp.get_json()["detections"]
        pairs = sorted((d["class_id"], d["class_name"]) for d in detections)
        self.assertEqual(pairs, sorted(self.NAMES.items()))

    def test_summary_keys_are_class_names_of_the_model(self):
        body = self.client.post(
            "/api/detect",
            data={"image": (io.BytesIO(PNG_HEADER + b"x" * 64), "street.png")},
            content_type="multipart/form-data",
        ).get_json()
        self.assertEqual(sorted(body["summary"]["counts"]), sorted(self.NAMES.values()))
        self.assertEqual(sorted(body["summary"]["avg_confidence"]), sorted(self.NAMES.values()))
        for value in body["summary"]["counts"].values():
            self.assertIsInstance(value, int)
        for value in body["summary"]["avg_confidence"].values():
            self.assertIsInstance(value, float)


class ContractTestCase(unittest.TestCase):
    """把 docs/samples 里的示例响应与真实接口对一遍，防止文档漂移。"""

    def test_sample_file_matches_contract_keys(self):
        sample_path = Path(__file__).resolve().parents[2] / "docs" / "samples" / "detect-response.example.json"
        if not sample_path.exists():
            self.skipTest("示例响应文件不存在")
        sample = json.loads(sample_path.read_text(encoding="utf-8"))
        for key in ("success", "detections", "summary", "image", "inference_ms"):
            self.assertIn(key, sample)
        for det in sample["detections"]:
            self.assertEqual(sorted(det.keys()), ["bbox", "class_id", "class_name", "confidence"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
