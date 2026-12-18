# -*- coding: utf-8 -*-
"""数据探查脚本的回归测试（只用标准库 unittest 与合成小样本）。"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import analyze_dataset as analysis_tool  # noqa: E402


CLASS_NAMES = ["机动车", "非机动车", "行人", "红灯", "黄灯", "绿灯", "交通灯关闭"]


def _make_dataset(root: Path, images: dict[str, tuple[int, int, tuple[int, int, int]]]) -> None:
    for split in analysis_tool.SPLITS:
        (root / "images" / split).mkdir(parents=True)
        (root / "labels" / split).mkdir(parents=True)
    lines = ["path: .", "train: images/train", "val: images/val", "test: images/test", "nc: 7", "names:"]
    lines.extend(f"  {index}: {name}" for index, name in enumerate(CLASS_NAMES))
    (root / "data.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for relative, (width, height, color) in images.items():
        image_path = root / "images" / relative
        image_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (width, height), color).save(image_path, format="PNG")


def _write_label(root: Path, split: str, stem: str, rows: list[str]) -> None:
    (root / "labels" / split / f"{stem}.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")


class AnalyzeDatasetTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="traffic-data-test-")
        self.root = Path(self.temp.name) / "dataset"
        self.output = Path(self.temp.name) / "figures"
        self.report = Path(self.temp.name) / "data-report.md"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _clean_dataset(self) -> None:
        _make_dataset(
            self.root,
            {
                "train/img_a.png": (100, 100, (30, 90, 180)),
                "train/img_b.png": (200, 100, (180, 90, 30)),
                "val/img_c.png": (100, 100, (30, 180, 90)),
                "test/img_d.png": (100, 100, (90, 30, 180)),
            },
        )
        _write_label(
            self.root,
            "train",
            "img_a",
            ["0 0.5 0.5 0.8 0.8", "1 0.5 0.5 0.1 0.1", "0 0.2 0.2 0.1 0.1"],
        )
        _write_label(self.root, "train", "img_b", ["2 0.5 0.5 0.5 0.5", "6 0.5 0.5 0.8 0.8"])
        _write_label(self.root, "val", "img_c", ["0 0.5 0.5 0.4 0.2", "1 0.5 0.5 0.2 0.2"])
        _write_label(self.root, "test", "img_d", ["6 0.5 0.5 0.2 0.2"])

    def test_clean_dataset_statistics_and_generated_files(self) -> None:
        self._clean_dataset()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = analysis_tool.main(
                [
                    "--dataset",
                    str(self.root),
                    "--output-dir",
                    str(self.output),
                    "--report",
                    str(self.report),
                    "--strict",
                ]
            )
        self.assertEqual(code, 0, stdout.getvalue())

        summary = json.loads((self.output / "analysis_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["class_names"], CLASS_NAMES)
        self.assertEqual(summary["total_images"], 4)
        self.assertEqual(summary["total_instances"], 8)
        self.assertEqual(summary["total_sized_instances"], 8)
        self.assertEqual(summary["split_box_totals"], {"train": 5, "val": 2, "test": 1})

        counts = {row["class_name"]: row for row in summary["class_counts"]}
        self.assertEqual((counts["机动车"]["train"], counts["机动车"]["val"], counts["机动车"]["test"]), (2, 1, 0))
        self.assertEqual(counts["非机动车"]["total"], 2)
        self.assertEqual(counts["行人"]["total"], 1)
        self.assertEqual(counts["交通灯关闭"]["total"], 2)
        self.assertEqual(counts["红灯"]["total"], 0)
        self.assertEqual(summary["long_tail"]["most_frequent_classes"], ["机动车"])
        self.assertEqual(summary["long_tail"]["least_frequent_classes"], ["行人"])
        self.assertAlmostEqual(summary["long_tail"]["max_min_ratio"], 3.0)

        size = summary["bbox_size"]["overall"]
        self.assertEqual((size["small"], size["medium"], size["large"]), (5, 2, 1))
        self.assertAlmostEqual(size["small_pct"], 5 / 8 * 100)
        per_class = {row["class_name"]: row for row in summary["bbox_size"]["per_class"]}
        self.assertEqual((per_class["机动车"]["small"], per_class["机动车"]["medium"]), (2, 1))
        self.assertEqual((per_class["行人"]["medium"], per_class["交通灯关闭"]["large"]), (1, 1))
        self.assertAlmostEqual(per_class["机动车"]["small_pct"], 2 / 3 * 100)

        validation = summary["validation"]
        self.assertEqual(validation["cross_split_image_hash_duplicates"], [])
        self.assertEqual(validation["filename_overlaps"], [])
        self.assertEqual(validation["invalid_label_line_count"], 0)
        self.assertEqual(validation["unreadable_image_count"], 0)

        for filename in (
            "class_distribution.png",
            "bbox_size_distribution.png",
            "class_counts.csv",
            "split_class_proportions.csv",
            "bbox_size_summary.csv",
            "validation_issues.csv",
            "analysis_summary.json",
        ):
            file_path = self.output / filename
            self.assertTrue(file_path.is_file(), filename)
            self.assertGreater(file_path.stat().st_size, 0, filename)
        self.assertTrue(self.report.is_file())
        report_text = self.report.read_text(encoding="utf-8")
        self.assertIn("未发现同一图片内容跨子集重复", report_text)
        self.assertIn("最少的是 **行人**", report_text)
        self.assertNotIn("待测", report_text)

        with (self.output / "class_counts.csv").open(encoding="utf-8", newline="") as stream:
            csv_counts = list(csv.DictReader(stream))
        self.assertEqual(len(csv_counts), 7)
        self.assertEqual(csv_counts[0]["class_name"], "机动车")

    def test_detects_cross_split_duplicate_renamed_and_invalid_labels(self) -> None:
        _make_dataset(
            self.root,
            {
                "train/original.png": (120, 80, (25, 70, 140)),
                "val/renamed_copy.png": (120, 80, (200, 200, 200)),
                "test/other.png": (100, 100, (40, 140, 70)),
            },
        )
        # val 的图片内容与 train 完全相同，只是文件名和目录变了；覆盖其占位图。
        shutil.copyfile(self.root / "images/train/original.png", self.root / "images/val/renamed_copy.png")
        _write_label(self.root, "train", "original", ["0 0.5 0.5 0.5 0.5", "0 0.5 0.5 0.5 0.5"])
        _write_label(self.root, "val", "renamed_copy", ["1 0.5 0.5 0.2 0.2"])
        _write_label(
            self.root,
            "test",
            "other",
            [
                "6 0.5 0.5 0.1 0.1",
                "7 0.5 0.5 0.1 0.1",
                "0 0.2 0.5 0.8 0.2",
                "0 0.95 0.5 0.2 0.2",
            ],
        )
        # 另写一行列数错误，验证报告仍生成且该行不计入。
        with (self.root / "labels/test/other.txt").open("a", encoding="utf-8") as stream:
            stream.write("0 0.5 0.5 0.2\n")

        result = analysis_tool.analyze_dataset(self.root, self.root / "data.yaml")
        validation = result.summary["validation"]
        self.assertEqual(len(validation["cross_split_image_hash_duplicates"]), 1)
        overlap = validation["cross_split_image_hash_duplicates"][0]
        self.assertEqual(overlap["splits"], ["train", "val"])
        self.assertEqual(len(overlap["files"]), 2)
        self.assertEqual(validation["filename_overlaps"], [])
        # 类别越界 1 行 + 出界 2 行 + 列数错误 1 行；train 另有一个与首行相同的重复有效框。
        self.assertEqual(validation["invalid_label_line_count"], 4)
        self.assertEqual(result.summary["total_instances"], 4)
        self.assertEqual(validation["duplicate_label_box_count"], 1)
        self.assertEqual(validation["duplicate_label_box_file_count"], 1)
        self.assertEqual(validation["duplicate_label_box_by_split"], {"train": 1, "val": 0, "test": 0})
        categories = {issue.category for issue in result.issues}
        self.assertIn("split_overlap_image_hash", categories)
        self.assertIn("class_id_out_of_range", categories)
        self.assertIn("box_out_of_bounds", categories)
        self.assertIn("invalid_label_format", categories)
        self.assertIn("duplicate_label_box", categories)

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = analysis_tool.main(
                [
                    "--dataset",
                    str(self.root),
                    "--output-dir",
                    str(self.output),
                    "--report",
                    str(self.report),
                    "--no-charts",
                    "--strict",
                ]
            )
        self.assertEqual(code, 2)
        report_text = self.report.read_text(encoding="utf-8")
        self.assertIn("发现跨子集内容重复", report_text)
        self.assertIn("1 个重复标注框", report_text)
        self.assertFalse((self.output / "class_distribution.png").exists())
        with (self.output / "validation_issues.csv").open(encoding="utf-8", newline="") as stream:
            issues = list(csv.DictReader(stream))
        self.assertEqual(sum(1 for item in issues if item["category"] == "box_out_of_bounds"), 2)

    def test_data_yaml_rejects_mismatched_nc_and_noncontiguous_names(self) -> None:
        yaml_path = Path(self.temp.name) / "bad.yaml"
        yaml_path.write_text("nc: 2\nnames: [a, b, c]\n", encoding="utf-8")
        with self.assertRaisesRegex(analysis_tool.DatasetError, "nc=2"):
            analysis_tool.load_class_names(yaml_path)
        yaml_path.write_text("nc: 2\nnames: {0: a, 2: b}\n", encoding="utf-8")
        with self.assertRaisesRegex(analysis_tool.DatasetError, "从 0 开始且连续"):
            analysis_tool.load_class_names(yaml_path)


if __name__ == "__main__":
    unittest.main()
