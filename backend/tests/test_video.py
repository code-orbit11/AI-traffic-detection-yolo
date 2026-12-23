# -*- coding: utf-8 -*-
"""
视频抽帧接口单测
===========================================================
同样不碰真实权重：StubDetector 直接返回固定检测框，专门验「抽帧逻辑 + 接口契约」。

合成视频用 OpenCV 现场生成（32 帧、10FPS、3 秒），这样不依赖任何外部视频文件。
没装 cv2 或写不出 mp4 的环境自动跳过，不会把别人的测试跑红。

跑法（在 backend 目录）：
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import Config  # noqa: E402
from app import create_app  # noqa: E402
from tests.test_api import StubDetector  # noqa: E402

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None
    np = None


def make_video(path: Path, frames: int = 32, fps: int = 10, size=(96, 64)) -> bool:
    """写一段能正常解码的小视频；编码器不可用时返回 False 让用例 skip。"""
    if cv2 is None:
        return False
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    if not writer.isOpened():
        return False
    for i in range(frames):
        img = np.full((size[1], size[0], 3), 40, dtype=np.uint8)
        cv2.rectangle(img, (4 + i, 8), (28 + i, 34), (0, 0, 220), -1)
        writer.write(img)
    writer.release()
    return path.exists() and path.stat().st_size > 0


@unittest.skipIf(cv2 is None, "未安装 opencv-python，跳过视频用例")
class VideoApiTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        self.cfg = Config()
        self.cfg.upload_dir = tmp_path / "uploads"
        self.cfg.video_dir = self.cfg.upload_dir / "videos"
        self.cfg.frame_dir = self.cfg.upload_dir / "frames"
        self.cfg.db_path = tmp_path / "instance" / "test.db"
        self.cfg.serve_frontend = False
        self.cfg.warmup = False
        self.detector = StubDetector()
        self.app = create_app(self.cfg, detector=self.detector)
        self.client = self.app.test_client()

        self.video_path = tmp_path / "clip.mp4"
        if not make_video(self.video_path):
            self.skipTest("当前环境无法用 OpenCV 生成测试视频")

    def tearDown(self):
        # RecordStore 复用一条常驻连接，不关的话 Windows 上临时目录删不掉
        self.app.extensions["record_store"].close()
        self.tmp.cleanup()

    # ------------------------------------------------------------ 工具
    def _post_video(self, data: bytes | None = None, filename: str = "clip.mp4", **form):
        if data is None:
            data = self.video_path.read_bytes()
        payload = dict(form)
        return self.client.post(
            "/api/detect_video",
            data={"video": (io.BytesIO(data), filename), **payload},
            content_type="multipart/form-data",
        )

    # ------------------------------------------------------------ 参数校验
    def test_requires_video_field(self):
        resp = self.client.post("/api/detect_video", data={}, content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("video", resp.get_json()["message"])

    def test_rejects_unsupported_ext(self):
        resp = self._post_video(filename="clip.gif")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("格式不支持", resp.get_json()["message"])

    def test_rejects_bad_sample_fps(self):
        resp = self._post_video(sample_fps="99")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("sample_fps", resp.get_json()["message"])

    def test_rejects_bad_max_frames(self):
        resp = self._post_video(max_frames="0")
        self.assertEqual(resp.status_code, 400)

    def test_rejects_fake_video(self):
        resp = self._post_video(data=b"not a real video" * 10)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("视频", resp.get_json()["message"])

    # ------------------------------------------------------------ 正常流程
    def test_detect_video_ok(self):
        # 32 帧 / 10FPS / 每秒抽 1 帧 → 抽到 0s、1s、2s、3s 共 4 帧
        resp = self._post_video(sample_fps="1", max_frames="10")
        self.assertEqual(resp.status_code, 200, resp.get_json())
        body = resp.get_json()

        self.assertTrue(body["success"])
        self.assertEqual(len(body["frames"]), 4)
        self.assertEqual([f["timestamp"] for f in body["frames"]], [0.0, 1.0, 2.0, 3.0])
        self.assertEqual(body["video"]["fps"], 10.0)
        self.assertEqual(body["video"]["frame_step"], 10)
        self.assertAlmostEqual(body["video"]["duration"], 3.2, places=1)
        self.assertIsInstance(body["record_id"], int)

        first = body["frames"][0]
        self.assertTrue(first["image_url"].startswith("/media/frames/"))
        self.assertEqual(len(first["detections"]), 3)
        self.assertEqual(first["summary"]["total"], 3)
        self.assertEqual(first["summary"]["counts"]["机动车"], 2)

        # 抽帧图真的落盘了，前端时间轴缩略图才能显示
        frame_file = Path(self.cfg.frame_dir) / first["image_url"].replace("/media/frames/", "", 1)
        self.assertTrue(frame_file.exists())
        self.assertGreater(frame_file.stat().st_size, 0)

        # 抽帧图能被 Flask 静态托管出去
        resp_img = self.client.get(first["image_url"])
        self.assertEqual(resp_img.status_code, 200)
        resp_img.close()

        summary = body["summary"]
        self.assertEqual(summary["total_sampled_frames"], 4)
        self.assertEqual(summary["frames_with_targets"], 4)
        self.assertEqual(summary["total_detections"], 12)
        self.assertEqual(summary["counts"]["机动车"], 8)
        self.assertFalse(summary["truncated"])

    def test_sample_fps_two(self):
        # 每秒 2 帧 → step=5，4 秒内应抽到 7 帧（0,0.5,...,3.0）
        resp = self._post_video(sample_fps="2", max_frames="20")
        body = resp.get_json()
        self.assertEqual(resp.status_code, 200, body)
        self.assertEqual(len(body["frames"]), 7)
        self.assertEqual(body["video"]["frame_step"], 5)

    def test_max_frames_truncates(self):
        resp = self._post_video(sample_fps="2", max_frames="3")
        body = resp.get_json()
        self.assertEqual(resp.status_code, 200, body)
        self.assertEqual(len(body["frames"]), 3)
        self.assertTrue(body["summary"]["truncated"])

    def test_time_range(self):
        # 只处理 1s–2s：应抽到 1s、2s 两帧
        resp = self._post_video(sample_fps="1", max_frames="10", start_time="1", end_time="2")
        body = resp.get_json()
        self.assertEqual(resp.status_code, 200, body)
        self.assertEqual([f["timestamp"] for f in body["frames"]], [1.0, 2.0])

    # ------------------------------------------------------------ 历史记录
    def test_video_history_and_detail(self):
        created = self._post_video(sample_fps="1", max_frames="5").get_json()
        record_id = created["record_id"]

        hist = self.client.get("/api/video/history?limit=5").get_json()
        self.assertTrue(hist["success"])
        self.assertEqual(hist["total_records"], 1)
        self.assertEqual(hist["items"][0]["id"], record_id)
        self.assertEqual(hist["items"][0]["sampled_frames"], 4)
        self.assertNotIn("frames", hist["items"][0])   # 列表不返回逐帧明细，避免响应过大

        detail = self.client.get(f"/api/videos/{record_id}").get_json()
        self.assertEqual(len(detail["item"]["frames"]), 4)
        self.assertEqual(detail["item"]["summary"]["total_detections"], 12)

        deleted = self.client.delete(f"/api/videos/{record_id}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get(f"/api/videos/{record_id}").status_code, 404)

    def test_health_reports_video_capability(self):
        body = self.client.get("/api/health").get_json()
        self.assertTrue(body["video"]["supported"])
        self.assertEqual(body["video"]["sample_fps"], 1.0)
        self.assertIn(".mp4", body["video"]["ext"])


if __name__ == "__main__":
    unittest.main()
