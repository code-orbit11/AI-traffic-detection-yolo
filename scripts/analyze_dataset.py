#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
YOLO 检测数据集探查、划分核验与报告素材生成（任务 D）。

只依赖 data.yaml、图片和 YOLO 检测标注，不加载模型，也不改动原始数据。
默认输出：
  docs/figures/dataset/class_distribution.png
  docs/figures/dataset/bbox_size_distribution.png
  docs/figures/dataset/class_counts.csv
  docs/figures/dataset/split_class_proportions.csv
  docs/figures/dataset/bbox_size_summary.csv
  docs/figures/dataset/validation_issues.csv
  docs/figures/dataset/analysis_summary.json
  docs/data-report.md

用法（在仓库根目录）：
  python scripts/analyze_dataset.py --dataset dataset
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml
from PIL import Image


SPLITS = ("train", "val", "test")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
SMALL_AREA_PX2 = 32**2  # COCO 口径：area < 32^2 为小目标
MEDIUM_AREA_PX2 = 96**2  # 32^2 <= area < 96^2 为中目标
EDGE_TOLERANCE = 1e-6
SCHEMA_VERSION = 2

SPLIT_COLORS = {"train": "#2563EB", "val": "#F59E0B", "test": "#10B981"}
SIZE_COLORS = {"small": "#EF4444", "medium": "#3B82F6", "large": "#10B981"}
CJK_FONTS = (
    "Microsoft YaHei",
    "Noto Sans SC",
    "Noto Sans CJK SC",
    "PingFang SC",
    "WenQuanYi Micro Hei",
    "SimHei",
    "Arial Unicode MS",
)


class DatasetError(RuntimeError):
    """数据结构或 data.yaml 无法继续分析。"""


@dataclass(frozen=True)
class Issue:
    level: str
    category: str
    split: str
    file: str
    line: int | None
    message: str


@dataclass(frozen=True)
class ImageInfo:
    split: str
    key: str
    path: Path
    sha256: str
    width: int | None
    height: int | None
    readable: bool


@dataclass(frozen=True)
class Box:
    split: str
    key: str
    class_id: int
    area_px2: float | None
    side_px: float | None


@dataclass
class Analysis:
    summary: dict[str, Any]
    issues: list[Issue]
    sides_px: list[float]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_class_names(data_yaml: Path) -> list[str]:
    """读取并校验 data.yaml 的 names，返回按 class_id 排序的类别名。"""
    if not data_yaml.is_file():
        raise DatasetError(f"找不到 data.yaml：{data_yaml}")
    try:
        config = yaml.safe_load(data_yaml.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise DatasetError(f"无法读取 data.yaml：{exc}") from exc
    if not isinstance(config, dict):
        raise DatasetError("data.yaml 顶层必须是映射（mapping）")

    raw_names = config.get("names")
    if isinstance(raw_names, dict):
        try:
            ordered = sorted((int(key), value) for key, value in raw_names.items())
        except (TypeError, ValueError) as exc:
            raise DatasetError("data.yaml 的 names 键必须是连续的整数类别 id") from exc
        expected_ids = list(range(len(ordered)))
        if [item[0] for item in ordered] != expected_ids:
            raise DatasetError("data.yaml 的 names 键必须从 0 开始且连续")
        names = [str(value).strip() for _, value in ordered]
    elif isinstance(raw_names, list):
        names = [str(value).strip() for value in raw_names]
    else:
        raise DatasetError("data.yaml 缺少 names 列表或映射")

    if not names or any(not name for name in names):
        raise DatasetError("data.yaml 的 names 不能为空，且类别名不能为空白")
    if len(set(names)) != len(names):
        raise DatasetError("data.yaml 的 names 存在重复类别名")
    if "nc" in config:
        try:
            nc = int(config["nc"])
        except (TypeError, ValueError) as exc:
            raise DatasetError("data.yaml 的 nc 不是整数") from exc
        if nc != len(names):
            raise DatasetError(f"data.yaml 中 nc={nc}，但 names 有 {len(names)} 项")
    return names


def _index_files(directory: Path, extensions: set[str]) -> dict[str, Path]:
    files: dict[str, Path] = {}
    duplicates: list[Path] = []
    if not directory.is_dir():
        return files
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in extensions:
            continue
        relative = path.relative_to(directory).with_suffix("").as_posix()
        if relative in files:
            duplicates.append(path)
            continue
        files[relative] = path
    return files


def _add_issue(
    issues: list[Issue],
    level: str,
    category: str,
    message: str,
    *,
    split: str = "",
    file: str = "",
    line: int | None = None,
) -> None:
    issues.append(Issue(level, category, split, file, line, message))


def _parse_label_file(
    label_path: Path,
    split: str,
    key: str,
    names: Sequence[str],
    image: ImageInfo | None,
    issues: list[Issue],
) -> list[Box]:
    """解析一份 YOLO 检测标注；格式不合法的行进入问题清单，不计入统计。"""
    boxes: list[Box] = []
    rel = f"labels/{split}/{key}.txt"
    first_seen: dict[tuple[int, float, float, float, float], int] = {}
    try:
        lines = label_path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        _add_issue(
            issues,
            "ERROR",
            "invalid_label_encoding",
            f"标注文件无法按 UTF-8 读取：{exc}",
            split=split,
            file=rel,
        )
        return boxes

    for line_no, raw in enumerate(lines, start=1):
        text = raw.strip()
        if not text:
            continue
        tokens = text.split()
        if len(tokens) != 5:
            _add_issue(
                issues,
                "ERROR",
                "invalid_label_format",
                f"检测标注应为 5 列（class_id x_center y_center width height），实际 {len(tokens)} 列",
                split=split,
                file=rel,
                line=line_no,
            )
            continue
        try:
            class_id = int(tokens[0])
        except ValueError:
            _add_issue(
                issues,
                "ERROR",
                "invalid_class_id",
                f"class_id 不是整数：{tokens[0]!r}",
                split=split,
                file=rel,
                line=line_no,
            )
            continue
        if not 0 <= class_id < len(names):
            _add_issue(
                issues,
                "ERROR",
                "class_id_out_of_range",
                f"class_id={class_id} 超出 data.yaml 的 0..{len(names) - 1}",
                split=split,
                file=rel,
                line=line_no,
            )
            continue
        try:
            x_center, y_center, width, height = (float(token) for token in tokens[1:])
        except ValueError:
            _add_issue(
                issues,
                "ERROR",
                "invalid_coordinate",
                "坐标列不是数字",
                split=split,
                file=rel,
                line=line_no,
            )
            continue
        if not all(math.isfinite(value) for value in (x_center, y_center, width, height)):
            _add_issue(
                issues,
                "ERROR",
                "invalid_coordinate",
                "坐标包含 NaN 或 Inf",
                split=split,
                file=rel,
                line=line_no,
            )
            continue
        if not (0.0 <= x_center <= 1.0 and 0.0 <= y_center <= 1.0):
            _add_issue(
                issues,
                "ERROR",
                "box_out_of_bounds",
                f"中心点超出 [0, 1]：x_center={x_center}, y_center={y_center}",
                split=split,
                file=rel,
                line=line_no,
            )
            continue
        if not (0.0 < width <= 1.0 and 0.0 < height <= 1.0):
            _add_issue(
                issues,
                "ERROR",
                "box_out_of_bounds",
                f"宽高必须位于 (0, 1]：width={width}, height={height}",
                split=split,
                file=rel,
                line=line_no,
            )
            continue
        x1 = x_center - width / 2.0
        y1 = y_center - height / 2.0
        x2 = x_center + width / 2.0
        y2 = y_center + height / 2.0
        if (
            x1 < -EDGE_TOLERANCE
            or y1 < -EDGE_TOLERANCE
            or x2 > 1.0 + EDGE_TOLERANCE
            or y2 > 1.0 + EDGE_TOLERANCE
        ):
            _add_issue(
                issues,
                "ERROR",
                "box_out_of_bounds",
                f"换算后的边界超出图片归一化范围：({x1:.6f}, {y1:.6f}, {x2:.6f}, {y2:.6f})",
                split=split,
                file=rel,
                line=line_no,
            )
            continue

        area_px2: float | None = None
        side_px: float | None = None
        if image is not None and image.readable and image.width and image.height:
            area_px2 = width * image.width * height * image.height
            side_px = math.sqrt(area_px2)
        box_key = (class_id, x_center, y_center, width, height)
        if box_key in first_seen:
            _add_issue(
                issues,
                "WARN",
                "duplicate_label_box",
                f"与第 {first_seen[box_key]} 行的类别和归一化坐标完全相同，属于重复标注框；"
                "本报告保留原始统计，不修改冻结标注",
                split=split,
                file=rel,
                line=line_no,
            )
        else:
            first_seen[box_key] = line_no
        boxes.append(Box(split, key, class_id, area_px2, side_px))
    return boxes


def analyze_dataset(dataset_root: Path, data_yaml: Path) -> Analysis:
    """执行完整探查。原始图片与标注只读。"""
    dataset_root = dataset_root.resolve()
    data_yaml = data_yaml.resolve()
    if not dataset_root.is_dir():
        raise DatasetError(f"数据集目录不存在：{dataset_root}")

    names = load_class_names(data_yaml)
    nc = len(names)
    issues: list[Issue] = []
    image_indexes: dict[str, dict[str, Path]] = {}
    label_indexes: dict[str, dict[str, Path]] = {}

    for split in SPLITS:
        image_dir = dataset_root / "images" / split
        label_dir = dataset_root / "labels" / split
        if not image_dir.is_dir():
            raise DatasetError(f"缺少图片目录：{image_dir}")
        if not label_dir.is_dir():
            raise DatasetError(f"缺少标注目录：{label_dir}")
        image_indexes[split] = _index_files(image_dir, IMAGE_EXTENSIONS)
        label_indexes[split] = _index_files(label_dir, {".txt"})

        if not image_indexes[split]:
            _add_issue(
                issues,
                "ERROR",
                "empty_split",
                "该子集没有可识别的图片文件",
                split=split,
                file=f"images/{split}",
            )

        # rglob 下同一相对路径若出现两种扩展名，后者会被上面的同键合并规则漏报；
        # 因此单独按词干扫描一次，确保 0001.jpg 与 0001.png 也会被指出。
        stem_to_files: dict[str, list[Path]] = defaultdict(list)
        for path in sorted(image_dir.rglob("*")):
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
                key = path.relative_to(image_dir).with_suffix("").as_posix()
                stem_to_files[key].append(path)
        for key, paths in sorted(stem_to_files.items()):
            if len(paths) > 1:
                _add_issue(
                    issues,
                    "ERROR",
                    "duplicate_image_stem",
                    "同一子集存在多个扩展名相同词干的图片：" + "、".join(p.name for p in paths),
                    split=split,
                    file=f"images/{split}/{key}.*",
                )

    # 读取图片头信息并计算内容哈希。哈希用于判断改名后是否仍发生跨子集泄漏。
    image_infos: dict[tuple[str, str], ImageInfo] = {}
    hash_groups: dict[str, list[ImageInfo]] = defaultdict(list)
    for split in SPLITS:
        for key, path in sorted(image_indexes[split].items()):
            digest = _sha256_file(path)
            width: int | None = None
            height: int | None = None
            readable = True
            try:
                with Image.open(path) as image:
                    width, height = image.size
                    image.verify()
            except Exception as exc:  # Pillow 对损坏文件可能抛出多种异常
                readable = False
                width = None
                height = None
                _add_issue(
                    issues,
                    "ERROR",
                    "unreadable_image",
                    f"图片无法通过完整性校验：{type(exc).__name__}: {exc}",
                    split=split,
                    file=f"images/{split}/{path.relative_to(dataset_root / 'images' / split).as_posix()}",
                )
            info = ImageInfo(
                split=split,
                key=key,
                path=path,
                sha256=digest,
                width=width,
                height=height,
                readable=readable,
            )
            image_infos[(split, key)] = info
            hash_groups[digest].append(info)

    # 跨子集检查 1：相对路径/词干完全相同。
    filename_overlaps: list[dict[str, Any]] = []
    for key in sorted(set().union(*(set(image_indexes[s]) for s in SPLITS))):
        present = [split for split in SPLITS if key in image_indexes[split]]
        if len(present) > 1:
            filename_overlaps.append(
                {
                    "key": key,
                    "splits": present,
                    "files": [f"images/{split}/{key}{image_indexes[split][key].suffix.lower()}" for split in present],
                }
            )
            _add_issue(
                issues,
                "WARN",
                "filename_overlap",
                f"相同相对路径/词干出现在多个子集：{', '.join(present)}",
                file=key,
            )

    # 跨子集检查 2：文件内容完全一致（能抓出改名后的重复图片）。
    hash_overlaps: list[dict[str, Any]] = []
    duplicate_within_split: list[dict[str, Any]] = []
    for digest, group in sorted(hash_groups.items()):
        if len(group) < 2:
            continue
        present = sorted({item.split for item in group}, key=SPLITS.index)
        item = {
            "sha256": digest,
            "splits": present,
            "files": [f"images/{info.split}/{info.key}{info.path.suffix.lower()}" for info in group],
        }
        if len(present) > 1:
            hash_overlaps.append(item)
            _add_issue(
                issues,
                "ERROR",
                "split_overlap_image_hash",
                f"发现内容完全相同（SHA-256 一致）的图片跨子集出现：{', '.join(present)}",
                file=", ".join(item["files"]),
            )
        else:
            duplicate_within_split.append(item)
            _add_issue(
                issues,
                "WARN",
                "duplicate_image_within_split",
                f"{present[0]} 内存在内容完全相同的重复图片 {len(group)} 张",
                split=present[0],
                file=", ".join(item["files"]),
            )

    # 标注与图片对齐，并逐行校验。
    all_boxes: list[Box] = []
    boxes_by_split: dict[str, list[Box]] = {split: [] for split in SPLITS}
    images_with_class: dict[str, list[set[int]]] = {
        split: [set() for _ in range(nc)] for split in SPLITS
    }
    unlabeled_examples: dict[str, list[str]] = {}
    unlabeled_counts: dict[str, int] = {}
    orphan_label_counts: dict[str, int] = {}
    label_file_counts: dict[str, int] = {}
    nonempty_label_counts: dict[str, int] = {}

    for split in SPLITS:
        images = image_indexes[split]
        labels = label_indexes[split]
        orphan_keys = sorted(set(labels) - set(images))
        missing_keys = sorted(set(images) - set(labels))
        orphan_label_counts[split] = len(orphan_keys)
        unlabeled_counts[split] = len(missing_keys)
        unlabeled_examples[split] = [
            f"images/{split}/{key}{images[key].suffix.lower()}" for key in missing_keys[:10]
        ]
        for key in orphan_keys:
            _add_issue(
                issues,
                "ERROR",
                "orphan_label",
                "存在标注文件但没有同名图片，未计入类别和尺寸统计",
                split=split,
                file=f"labels/{split}/{key}.txt",
            )

        label_file_counts[split] = len(labels)
        nonempty = 0
        for key in sorted(set(images) & set(labels)):
            boxes = _parse_label_file(
                labels[key],
                split,
                key,
                names,
                image_infos.get((split, key)),
                issues,
            )
            if boxes:
                nonempty += 1
            for box in boxes:
                boxes_by_split[split].append(box)
                all_boxes.append(box)
                images_with_class[split][box.class_id].add(key)
        nonempty_label_counts[split] = nonempty

    # 类别实例数、拆分占比与长尾指标。
    class_counts: list[dict[str, Any]] = []
    for class_id, name in enumerate(names):
        row_counts = {
            split: sum(1 for box in boxes_by_split[split] if box.class_id == class_id)
            for split in SPLITS
        }
        total = sum(row_counts.values())
        class_counts.append(
            {
                "class_id": class_id,
                "class_name": name,
                "train": row_counts["train"],
                "val": row_counts["val"],
                "test": row_counts["test"],
                "total": total,
                "train_images": len(images_with_class["train"][class_id]),
                "val_images": len(images_with_class["val"][class_id]),
                "test_images": len(images_with_class["test"][class_id]),
                "total_images": sum(len(images_with_class[s][class_id]) for s in SPLITS),
            }
        )

    total_instances = sum(row["total"] for row in class_counts)
    for row in class_counts:
        row["share_pct"] = _ratio_pct(row["total"], total_instances)

    split_box_totals = {split: len(boxes_by_split[split]) for split in SPLITS}
    split_shares = {split: _ratio(split_box_totals[split], total_instances) for split in SPLITS}
    proportions: list[dict[str, Any]] = []
    for row in class_counts:
        prop: dict[str, Any] = {
            "class_id": row["class_id"],
            "class_name": row["class_name"],
            "total": row["total"],
        }
        deviations: list[float] = []
        for split in SPLITS:
            share = _ratio(row[split], row["total"])
            prop[f"{split}_share"] = share
            if share is None or split_shares[split] is None:
                prop[f"{split}_deviation_pp"] = None
            else:
                deviation = (share - split_shares[split]) * 100.0
                prop[f"{split}_deviation_pp"] = deviation
                deviations.append(abs(deviation))
        prop["max_abs_deviation_pp"] = max(deviations) if deviations else None
        proportions.append(prop)

    positive_counts = [(row["class_name"], row["total"]) for row in class_counts if row["total"] > 0]
    if positive_counts:
        max_count = max(count for _, count in positive_counts)
        min_count = min(count for _, count in positive_counts)
        most = [name for name, count in positive_counts if count == max_count]
        least = [name for name, count in positive_counts if count == min_count]
        max_min_ratio: float | None = max_count / min_count if min_count else None
    else:
        max_count = min_count = 0
        most, least = [], []
        max_min_ratio = None

    # 标注框尺寸：使用原始图片像素尺寸计算面积，按 COCO 的 32^2 / 96^2 阈值分档。
    sides_px = [box.side_px for box in all_boxes if box.side_px is not None]
    size_summary: list[dict[str, Any]] = []
    for class_id, name in enumerate(names):
        areas = [
            box.area_px2
            for box in all_boxes
            if box.class_id == class_id and box.area_px2 is not None and box.side_px is not None
        ]
        sides = [math.sqrt(area) for area in areas]
        small = sum(1 for area in areas if area < SMALL_AREA_PX2)
        medium = sum(1 for area in areas if SMALL_AREA_PX2 <= area < MEDIUM_AREA_PX2)
        large = sum(1 for area in areas if area >= MEDIUM_AREA_PX2)
        sized = len(areas)
        size_summary.append(
            {
                "class_id": class_id,
                "class_name": name,
                "sized_instances": sized,
                "small": small,
                "medium": medium,
                "large": large,
                "small_pct": _ratio_pct(small, sized),
                "medium_pct": _ratio_pct(medium, sized),
                "large_pct": _ratio_pct(large, sized),
                "median_area_px2": statistics.median(areas) if areas else None,
                "median_side_px": statistics.median(sides) if sides else None,
                "p95_side_px": _percentile(sides, 0.95),
            }
        )

    overall_small = sum(1 for side in sides_px if side < 32.0)
    overall_medium = sum(1 for side in sides_px if 32.0 <= side < 96.0)
    overall_large = sum(1 for side in sides_px if side >= 96.0)
    overall_size = {
        "sized_instances": len(sides_px),
        "small": overall_small,
        "medium": overall_medium,
        "large": overall_large,
        "small_pct": _ratio_pct(overall_small, len(sides_px)),
        "medium_pct": _ratio_pct(overall_medium, len(sides_px)),
        "large_pct": _ratio_pct(overall_large, len(sides_px)),
        "median_area_px2": statistics.median([side * side for side in sides_px]) if sides_px else None,
        "median_side_px": statistics.median(sides_px) if sides_px else None,
    }

    issue_counts = dict(sorted(Counter((issue.level, issue.category) for issue in issues).items()))
    invalid_label_categories = {
        "invalid_label_encoding",
        "invalid_label_format",
        "invalid_class_id",
        "class_id_out_of_range",
        "invalid_coordinate",
        "box_out_of_bounds",
    }
    invalid_label_lines = sum(1 for issue in issues if issue.category in invalid_label_categories)
    unreadable_count = sum(1 for issue in issues if issue.category == "unreadable_image")
    unsized_boxes = sum(1 for box in all_boxes if box.side_px is None)
    duplicate_box_issues = [issue for issue in issues if issue.category == "duplicate_label_box"]
    duplicate_box_groups = Counter((issue.split, issue.file) for issue in duplicate_box_issues)
    duplicate_box_files = [
        {"split": split, "file": file, "duplicate_boxes": count}
        for (split, file), count in sorted(duplicate_box_groups.items())
    ]
    duplicate_box_by_split = {
        split: sum(1 for issue in duplicate_box_issues if issue.split == split) for split in SPLITS
    }

    fingerprint_source = "\n".join(
        f"{split}:{key}:{image_infos[(split, key)].sha256}"
        for split in SPLITS
        for key in sorted(image_indexes[split])
    )
    fingerprint = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()

    split_summary: dict[str, dict[str, Any]] = {}
    for split in SPLITS:
        infos = [image_infos[(split, key)] for key in sorted(image_indexes[split])]
        split_summary[split] = {
            "image_files": len(image_indexes[split]),
            "readable_images": sum(1 for info in infos if info.readable),
            "label_files": label_file_counts[split],
            "nonempty_label_files": nonempty_label_counts[split],
            "unlabeled_images": unlabeled_counts[split],
            "orphan_labels": orphan_label_counts[split],
            "valid_instances": split_box_totals[split],
        }

    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "dataset_name": dataset_root.name,
        "image_content_fingerprint_sha256": fingerprint,
        "class_names": names,
        "total_images": sum(len(image_indexes[split]) for split in SPLITS),
        "total_label_files": sum(label_file_counts.values()),
        "total_instances": total_instances,
        "total_sized_instances": len(sides_px),
        "splits": split_summary,
        "split_box_totals": split_box_totals,
        "split_shares": split_shares,
        "class_counts": class_counts,
        "class_split_proportions": proportions,
        "long_tail": {
            "most_frequent_classes": most,
            "max_class_count": max_count,
            "least_frequent_classes": least,
            "min_positive_class_count": min_count,
            "max_min_ratio": max_min_ratio,
        },
        "bbox_size": {
            "area_thresholds_px2": {
                "small_lt": SMALL_AREA_PX2,
                "medium_lt": MEDIUM_AREA_PX2,
            },
            "overall": overall_size,
            "per_class": size_summary,
        },
        "validation": {
            "filename_overlaps": filename_overlaps,
            "cross_split_image_hash_duplicates": hash_overlaps,
            "within_split_image_hash_duplicates": duplicate_within_split,
            "unlabeled_image_counts": unlabeled_counts,
            "unlabeled_image_examples": unlabeled_examples,
            "orphan_label_counts": orphan_label_counts,
            "unreadable_image_count": unreadable_count,
            "invalid_label_line_count": invalid_label_lines,
            "duplicate_label_box_count": len(duplicate_box_issues),
            "duplicate_label_box_file_count": len(duplicate_box_files),
            "duplicate_label_box_files": duplicate_box_files,
            "duplicate_label_box_by_split": duplicate_box_by_split,
            "valid_boxes_without_pixel_size": unsized_boxes,
            "issue_counts": [
                {"level": level, "category": category, "count": count}
                for (level, category), count in issue_counts.items()
            ],
        },
    }
    return Analysis(summary=summary, issues=issues, sides_px=sides_px)


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _ratio_pct(numerator: float, denominator: float) -> float | None:
    value = _ratio(numerator, denominator)
    return value * 100.0 if value is not None else None


def _percentile(values: Sequence[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def _write_csv(path: Path, rows: Iterable[dict[str, Any]], fieldnames: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "" if row.get(key) is None else row.get(key) for key in fieldnames})


def write_tables_and_json(analysis: Analysis, output_dir: Path) -> None:
    summary = analysis.summary
    output_dir.mkdir(parents=True, exist_ok=True)

    _write_csv(
        output_dir / "class_counts.csv",
        summary["class_counts"],
        [
            "class_id",
            "class_name",
            "train",
            "val",
            "test",
            "total",
            "share_pct",
            "train_images",
            "val_images",
            "test_images",
            "total_images",
        ],
    )
    _write_csv(
        output_dir / "split_class_proportions.csv",
        summary["class_split_proportions"],
        [
            "class_id",
            "class_name",
            "total",
            "train_share",
            "val_share",
            "test_share",
            "train_deviation_pp",
            "val_deviation_pp",
            "test_deviation_pp",
            "max_abs_deviation_pp",
        ],
    )
    _write_csv(
        output_dir / "bbox_size_summary.csv",
        summary["bbox_size"]["per_class"],
        [
            "class_id",
            "class_name",
            "sized_instances",
            "small",
            "small_pct",
            "medium",
            "medium_pct",
            "large",
            "large_pct",
            "median_area_px2",
            "median_side_px",
            "p95_side_px",
        ],
    )
    _write_csv(
        output_dir / "validation_issues.csv",
        (asdict(issue) for issue in analysis.issues),
        ["level", "category", "split", "file", "line", "message"],
    )
    (output_dir / "analysis_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _configure_matplotlib():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    available = {font.name for font in font_manager.fontManager.ttflist}
    chosen = next((font for font in CJK_FONTS if font in available), None)
    if chosen is None:
        print(
            "警告：未找到常见中文字体，图表中文可能显示为方框。"
            "Windows 可安装微软雅黑，Linux 可安装 fonts-noto-cjk。",
            file=sys.stderr,
        )
        chosen = "DejaVu Sans"
    matplotlib.rcParams["font.sans-serif"] = [chosen, "DejaVu Sans"]
    matplotlib.rcParams["axes.unicode_minus"] = False
    return plt


def plot_class_distribution(analysis: Analysis, output_path: Path, plt: Any) -> None:
    summary = analysis.summary
    rows = summary["class_counts"]
    names = summary["class_names"]
    total_instances = summary["total_instances"]
    long_tail = summary["long_tail"]

    # 横向条形为较长的英文类别名留出空间；当类别数量差异悬殊时，
    # 再在右下角空白处嵌入稀有类别放大图，避免小柱在主图中不可读。
    max_total = max((row["total"] for row in rows), default=0)
    positions = list(range(len(names)))
    wrapped_names = [
        str(name).replace("Traffic Light-", "Traffic Light-\n") if len(str(name)) > 20 else str(name)
        for name in names
    ]

    fig, ax = plt.subplots(figsize=(11.6, 6.8), dpi=200)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    def draw_stacked(
        target: Any, target_rows: Sequence[dict[str, Any]], scale_max: int, label_threshold: float
    ) -> None:
        local_lefts = [0.0] * len(target_rows)
        local_positions = list(range(len(target_rows)))
        for split in SPLITS:
            values = [row[split] for row in target_rows]
            bars = target.barh(
                local_positions,
                values,
                left=local_lefts,
                height=0.62,
                color=SPLIT_COLORS[split],
                edgecolor="#FFFFFF",
                linewidth=0.9,
                label=split,
                zorder=3,
            )
            for bar, value, left in zip(bars, values, local_lefts):
                # 仅在色块足够宽时显示内部数字，极窄色块改由柱端合计表达。
                if value > 0 and value / scale_max >= label_threshold:
                    target.text(
                        left + value / 2,
                        bar.get_y() + bar.get_height() / 2,
                        f"{value:,}",
                        ha="center",
                        va="center",
                        color="#FFFFFF",
                        fontsize=8.3,
                        fontweight="bold",
                        zorder=4,
                    )
            local_lefts = [left + value for left, value in zip(local_lefts, values)]

    draw_stacked(ax, rows, max_total, label_threshold=0.055)
    for y, row in zip(positions, rows):
        ax.text(
            max(row["total"], 0) + max_total * 0.018,
            y,
            f"{row['total']:,}  ({_fmt_pct(row['share_pct'])})",
            ha="left",
            va="center",
            color="#111827",
            fontsize=9,
            fontweight="bold",
        )

    ax.set_yticks(positions, wrapped_names)
    ax.invert_yaxis()
    ax.set_xlim(0, max_total * 1.28 if max_total else 1)
    ax.set_xlabel("标注实例数（个）", color="#374151", labelpad=10)
    ax.set_ylabel("目标类别", color="#374151", labelpad=10)
    ax.grid(axis="x", color="#E5E7EB", linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(colors="#374151", labelsize=8.8)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#D1D5DB")
    ax.spines["bottom"].set_color("#D1D5DB")
    ax.xaxis.set_major_locator(plt.MaxNLocator(nbins=7, integer=True))
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda value, _pos: f"{int(value):,}"))

    ax.set_title(
        f"{len(names)} 类交通目标实例分布",
        loc="left",
        fontsize=19,
        fontweight="bold",
        color="#111827",
        pad=34,
    )
    subtitle = (
        f"按 train / val / test 堆叠 · 有效标注实例 {total_instances:,} 个 · "
        f"图片 {summary['total_images']:,} 张"
    )
    if long_tail["max_min_ratio"] is not None and long_tail["least_frequent_classes"]:
        subtitle += f" · 最多/最少类实例比 {long_tail['max_min_ratio']:.2f}"
    ax.text(0, 1.025, subtitle, transform=ax.transAxes, ha="left", va="bottom", fontsize=10, color="#6B7280")
    legend = ax.legend(
        title="数据子集",
        loc="upper right",
        bbox_to_anchor=(1.0, 1.16),
        ncol=3,
        frameon=False,
        fontsize=9,
        title_fontsize=9,
        handlelength=1.2,
        columnspacing=1.2,
    )
    legend.get_title().set_color("#374151")

    rare_rows = [row for row in rows if 0 < row["total"] < max_total * 0.10]
    if len(rare_rows) >= 2:
        inset = ax.inset_axes([0.52, 0.12, 0.45, 0.38], zorder=6)
        inset.set_facecolor("#F9FAFB")
        for spine in inset.spines.values():
            spine.set_color("#CBD5E1")
            spine.set_linewidth(0.8)
        rare_max = max(row["total"] for row in rare_rows)
        draw_stacked(inset, rare_rows, rare_max, label_threshold=0.085)
        for y, row in enumerate(rare_rows):
            inset.text(
                row["total"] + rare_max * 0.025,
                y,
                f"{row['total']:,}",
                ha="left",
                va="center",
                color="#111827",
                fontsize=7.8,
                fontweight="bold",
            )
        inset.set_yticks(list(range(len(rare_rows))), [row["class_name"].replace("Traffic Light-", "") for row in rare_rows])
        inset.invert_yaxis()
        inset.set_xlim(0, rare_max * 1.20)
        inset.tick_params(axis="y", labelsize=7.7, colors="#374151", length=0, pad=4)
        inset.tick_params(axis="x", labelsize=7, colors="#6B7280")
        inset.grid(axis="x", color="#E5E7EB", linewidth=0.65, zorder=0)
        inset.set_axisbelow(True)
        inset.xaxis.set_major_locator(plt.MaxNLocator(nbins=4, integer=True))
        inset.xaxis.set_major_formatter(plt.FuncFormatter(lambda value, _pos: f"{int(value):,}"))
        inset.set_title("稀有类别局部放大（各自线性刻度）", loc="left", fontsize=8.8, color="#374151", pad=6)

    fig.text(
        0.012,
        0.012,
        "统计口径：有效标注框实例数；条端为三类合计及占全部实例比例。数据源：data.yaml 与 YOLO 标注。",
        fontsize=8.5,
        color="#6B7280",
    )
    fig.tight_layout(rect=(0.012, 0.045, 0.99, 0.98))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)


def plot_bbox_size_distribution(analysis: Analysis, output_path: Path, plt: Any) -> None:
    import numpy as np
    from matplotlib.patches import Patch

    sides = np.asarray(analysis.sides_px, dtype=float)
    overall = analysis.summary["bbox_size"]["overall"]

    fig, ax = plt.subplots(figsize=(10.6, 6.2), dpi=200)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    if sides.size:
        left = max(float(sides.min()) * 0.85, 1e-4)
        right = max(float(sides.max()) * 1.12, 128.0)
        bin_count = min(42, max(14, int(math.sqrt(len(sides)) * 1.8)))
        bins = np.geomspace(left, right, bin_count + 1)
        # 让 32 px 与 96 px 正好落在分箱边界，避免同一根柱跨越两个尺寸档而被单色误标。
        thresholds = [value for value in (32.0, 96.0) if left < value < right]
        if thresholds:
            bins = np.unique(np.concatenate((bins, np.asarray(thresholds, dtype=float))))
        counts, edges, patches = ax.hist(
            sides,
            bins=bins,
            edgecolor="#FFFFFF",
            linewidth=0.55,
            zorder=3,
        )
        for patch, lower, upper in zip(patches, edges[:-1], edges[1:]):
            center = math.sqrt(float(lower) * float(upper))
            if center < 32:
                patch.set_facecolor(SIZE_COLORS["small"])
            elif center < 96:
                patch.set_facecolor(SIZE_COLORS["medium"])
            else:
                patch.set_facecolor(SIZE_COLORS["large"])

        ax.set_xscale("log")
        ax.set_xlim(left, right)
        for threshold, label in ((32, "32 px"), (96, "96 px")):
            if left < threshold < right:
                ax.axvline(threshold, color="#374151", linestyle=(0, (4, 3)), linewidth=1.1, zorder=4)
                ax.text(
                    threshold * 1.03,
                    ax.get_ylim()[1] * 0.97,
                    label,
                    ha="left",
                    va="top",
                    fontsize=8.5,
                    color="#374151",
                )
        ticks = [tick for tick in (4, 8, 16, 32, 64, 96, 128, 256, 512, 1024) if left <= tick <= right]
        if ticks:
            ax.set_xticks(ticks, [str(tick) for tick in ticks])
        ax.set_xlabel("标注框等效边长 √面积（像素，对数刻度）", color="#374151", labelpad=10)
        ax.set_ylabel("标注实例数（个）", color="#374151", labelpad=10)
    else:
        ax.text(0.5, 0.5, "没有可计算像素尺寸的有效标注框", ha="center", va="center", transform=ax.transAxes)
        ax.set_xticks([])
        ax.set_yticks([])

    ax.grid(axis="y", color="#E5E7EB", linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(colors="#374151", labelsize=10)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#D1D5DB")
    ax.spines["bottom"].set_color("#D1D5DB")
    ax.yaxis.set_major_locator(plt.MaxNLocator(integer=True))

    ax.set_title(
        "标注框尺寸分布",
        loc="left",
        fontsize=19,
        fontweight="bold",
        color="#111827",
        pad=34,
    )
    subtitle = (
        f"按原始图片像素计算面积 · 可计算尺寸的实例 {overall['sized_instances']:,} 个 · "
        f"小目标 {_fmt_pct(overall['small_pct'])} · 中目标 {_fmt_pct(overall['medium_pct'])} · "
        f"大目标 {_fmt_pct(overall['large_pct'])}"
    )
    ax.text(0, 1.025, subtitle, transform=ax.transAxes, ha="left", va="bottom", fontsize=10, color="#6B7280")
    legend_handles = [
        Patch(facecolor=SIZE_COLORS["small"], label=f"小目标  area < 32² px²  ({overall['small']:,})"),
        Patch(facecolor=SIZE_COLORS["medium"], label=f"中目标  32² ≤ area < 96² px²  ({overall['medium']:,})"),
        Patch(facecolor=SIZE_COLORS["large"], label=f"大目标  area ≥ 96² px²  ({overall['large']:,})"),
    ]
    ax.legend(
        handles=legend_handles,
        loc="upper right",
        bbox_to_anchor=(1.0, 1.16),
        ncol=3,
        frameon=False,
        fontsize=8.5,
        handlelength=1.1,
        columnspacing=1.1,
    )
    fig.text(
        0.012,
        0.012,
        "分档采用 COCO 面积阈值；等效边长 = √(归一化宽×图宽×归一化高×图高)。",
        fontsize=8.5,
        color="#6B7280",
    )
    fig.tight_layout(rect=(0.012, 0.045, 0.99, 0.98))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)


def _md_escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    lines = [
        "| " + " | ".join(_md_escape(item) for item in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_md_escape(item) for item in row) + " |")
    return lines


def _fmt_int(value: Any) -> str:
    return f"{int(value):,}" if value is not None else "—"


def _fmt_pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}%"


def _fmt_num(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:,.{digits}f}"


def render_markdown_report(analysis: Analysis, figure_prefix: str = "figures/dataset") -> str:
    summary = analysis.summary
    names = summary["class_names"]
    rows = summary["class_counts"]
    splits = summary["splits"]
    validation = summary["validation"]
    overall_size = summary["bbox_size"]["overall"]
    long_tail = summary["long_tail"]

    lines: list[str] = [
        "<!-- 本文件由 scripts/analyze_dataset.py 根据真实数据自动生成；修改统计逻辑后请重新运行脚本。 -->",
        "# 交通场景目标检测数据探查与划分核验报告",
        "",
        f"本报告统计仓库约定格式下的 YOLO 检测数据集，回答三个问题：{len(names)} 类目标各有多少标注、"
        "小目标占比是否偏高、train/val/test 是否存在重复或类别分配失衡。全部数字来自标注文件、"
        "data.yaml 与原始图片像素尺寸，不涉及模型训练或测试集推理。",
        "",
        "## 数据版本与复现方式",
        "",
        f"- 数据集目录名：`{summary['dataset_name']}`",
        f"- 类别数：{len(names)}；类别顺序（class_id 从 0 开始）：{'、'.join(f'{i}={name}' for i, name in enumerate(names))}",
        f"- 图片内容指纹（SHA-256）：`{summary['image_content_fingerprint_sha256']}`。图片内容、所在子集或文件名变化后指纹会变化，可用于确认报告对应哪一版数据。",
        "- 复现命令：`python scripts/analyze_dataset.py --dataset dataset`。脚本只读原始数据，所有图表、CSV、JSON 与本报告可由该命令重建。",
        "",
        "## 数据规模与子集完整性",
        "",
    ]
    overview_rows = []
    for split in SPLITS:
        item = splits[split]
        overview_rows.append(
            [
                split,
                _fmt_int(item["image_files"]),
                _fmt_int(item["readable_images"]),
                _fmt_int(item["label_files"]),
                _fmt_int(item["nonempty_label_files"]),
                _fmt_int(item["unlabeled_images"]),
                _fmt_int(item["orphan_labels"]),
                _fmt_int(item["valid_instances"]),
            ]
        )
    lines.extend(
        _md_table(
            ["子集", "图片数", "可读图片", "标注文件数", "非空标注文件", "无标注文件图片", "孤立标注文件", "有效实例数"],
            overview_rows,
        )
    )
    lines.extend(
        [
            "",
            f"全数据集合计 {summary['total_images']:,} 张图片、{summary['total_instances']:,} 个有效标注实例。"
            "有效实例指通过类别 id、五列格式、有限数值和归一化边界检查的检测框；一个实例是图片中的一个被标注目标，"
            "不等同于一张独立样本。",
        ]
    )
    unlabeled_total = sum(validation["unlabeled_image_counts"].values())
    if unlabeled_total:
        lines.extend(
            [
                "",
                f"共有 {unlabeled_total} 张图片没有同名 `.txt`。YOLO 通常把这类图片当作背景负样本，"
                "但也可能是漏标；脚本保留该计数而不擅自补标。A 需确认这些图片确实是背景图，否则应在训练前补齐标注。",
            ]
        )

    lines.extend(
        [
            "",
            f"## {len(names)} 类实例分布与长尾",
            "",
            f"类别分布图见 [class_distribution.png]({figure_prefix}/class_distribution.png)，"
            "图中每根横向条形按 train/val/test 堆叠，条端标注三类合计与占比；"
            "当类别数量差异悬殊时，右下角嵌图单独放大稀有类别。",
            "",
        ]
    )
    class_rows = []
    for row in rows:
        class_rows.append(
            [
                row["class_id"],
                row["class_name"],
                _fmt_int(row["train"]),
                _fmt_int(row["val"]),
                _fmt_int(row["test"]),
                _fmt_int(row["total"]),
                _fmt_pct(row["share_pct"]),
                _fmt_int(row["total_images"]),
            ]
        )
    lines.extend(
        _md_table(
            ["id", "类别", "train 实例", "val 实例", "test 实例", "合计实例", "实例占比", "含该类图片数"],
            class_rows,
        )
    )
    lines.append("")
    if long_tail["max_min_ratio"] is None or not long_tail["least_frequent_classes"]:
        lines.append("没有可用于判断长尾的正实例类别，请先检查标注类别 id 是否与 data.yaml 对齐。")
    else:
        zero_classes = [row["class_name"] for row in rows if row["total"] == 0]
        most_text = "、".join(long_tail["most_frequent_classes"])
        least_text = "、".join(long_tail["least_frequent_classes"])
        ratio = long_tail["max_min_ratio"]
        ratio_text = f"{ratio:.2f}" if ratio is not None else "—（最少类为 0）"
        lines.append(
            f"实例数最多的是 **{most_text}**（{long_tail['max_class_count']:,} 个），"
            f"正实例数最少的是 **{least_text}**（{long_tail['min_positive_class_count']:,} 个），"
            f"最多/最少比为 **{ratio_text}**。"
        )
        if zero_classes:
            lines.append("")
            lines.append(f"以下类别在全部子集中均为 0 个有效实例：**{'、'.join(zero_classes)}**，应优先核对标注、类别映射或数据完整性。")
        lines.append("")
        lines.append(
            "该比值只描述本数据集的数量不均衡程度。稀有类别在验证/测试中的单类指标方差通常更大，"
            "不能仅凭实例数较少就断言模型对该类召回一定低；后者需由 A 的分层召回率或混淆矩阵验证。"
        )

    lines.extend(
        [
            "",
            "## 标注框尺寸分布",
            "",
            f"直方图见 [bbox_size_distribution.png]({figure_prefix}/bbox_size_distribution.png)。"
            "对每个标注框先按原始图片宽高还原像素面积，再按 COCO 常用阈值分档："
            "小目标为 area < 32² px²，中目标为 32² ≤ area < 96² px²，大目标为 area ≥ 96² px²。"
            "横轴为等效边长 √area 并采用对数刻度，虚线标出 32 px 与 96 px 边界。",
            "",
            f"可计算像素尺寸的实例共 {overall_size['sized_instances']:,} 个："
            f"小目标 {overall_size['small']:,} 个（{_fmt_pct(overall_size['small_pct'])}），"
            f"中目标 {overall_size['medium']:,} 个（{_fmt_pct(overall_size['medium_pct'])}），"
            f"大目标 {overall_size['large']:,} 个（{_fmt_pct(overall_size['large_pct'])}）；"
            f"等效边长中位数为 {_fmt_num(overall_size['median_side_px'])} px。",
            "",
        ]
    )
    size_rows = []
    for item in summary["bbox_size"]["per_class"]:
        size_rows.append(
            [
                item["class_name"],
                _fmt_int(item["sized_instances"]),
                f"{_fmt_int(item['small'])}（{_fmt_pct(item['small_pct'])}）",
                f"{_fmt_int(item['medium'])}（{_fmt_pct(item['medium_pct'])}）",
                f"{_fmt_int(item['large'])}（{_fmt_pct(item['large_pct'])}）",
                _fmt_num(item["median_side_px"]),
            ]
        )
    lines.extend(
        _md_table(
            ["类别", "可计算尺寸实例", "小目标", "中目标", "大目标", "等效边长中位数 px"],
            size_rows,
        )
    )
    if overall_size["sized_instances"] == 0:
        lines.extend(["", "没有有效实例可用于尺寸统计。若 data.yaml 与标签均正常，请检查图片是否可读。"])
    else:
        lines.extend(
            [
                "",
                f"小目标占全部可计算尺寸实例的 **{_fmt_pct(overall_size['small_pct'])}**。"
                "该比例可作为是否提高输入分辨率、启用多尺度训练或单独复核小目标标注的依据；"
                "是否真的提升召回仍需 A 的对照实验，不能由尺寸分布单独下结论。",
            ]
        )
    if validation["valid_boxes_without_pixel_size"]:
        lines.append(
            f"另有 {validation['valid_boxes_without_pixel_size']} 个格式有效的框因对应图片不可读而计入类别实例、"
            "但未计入尺寸统计。"
        )

    lines.extend(
        [
            "",
            "## 子集划分核验",
            "",
            "### 重复与泄漏检查",
            "",
        ]
    )
    check_rows = [
        ["跨子集图片内容重复（SHA-256）", _fmt_int(len(validation["cross_split_image_hash_duplicates"])), "组；同一内容即使改名也会被识别"],
        ["跨子集相对路径或词干重复", _fmt_int(len(validation["filename_overlaps"])), "项；同名不等于同图，需结合内容哈希判断"],
        ["子集内图片内容重复", _fmt_int(len(validation["within_split_image_hash_duplicates"])), "组；建议去重，避免同一目标被重复计权"],
        ["不可读或损坏图片", _fmt_int(validation["unreadable_image_count"]), "张；对应标注不纳入有效统计"],
        ["孤立标注文件（无图片）", _fmt_int(sum(validation["orphan_label_counts"].values())), "个；其标注不纳入统计"],
        ["格式或边界不合法的标注行", _fmt_int(validation["invalid_label_line_count"]), "行；明细见 validation_issues.csv"],
        [
            "标注文件内重复标注框",
            _fmt_int(validation["duplicate_label_box_count"]),
            "个；同一 TXT 内类别和归一化坐标完全相同，原文件未修改",
        ],
    ]
    lines.extend(_md_table(["检查项", "数量", "说明"], check_rows))
    lines.append("")
    if validation["cross_split_image_hash_duplicates"]:
        lines.append(
            "**结论：发现跨子集内容重复，当前划分未通过无泄漏检查。** "
            "本报告按冻结数据如实记录，不修改原始图片、标注或划分；若后续数据版本允许治理，"
            "应由数据责任方评估去重或重新分组后重跑本脚本。"
        )
        lines.append("")
        lines.append("跨子集内容重复示例（最多列前 10 组）：")
        lines.append("")
        for item in validation["cross_split_image_hash_duplicates"][:10]:
            lines.append(f"- `{item['sha256'][:12]}`：{'、'.join(item['files'])}")
        if len(validation["cross_split_image_hash_duplicates"]) > 10:
            lines.append(f"- 其余 {len(validation['cross_split_image_hash_duplicates']) - 10} 组见 analysis_summary.json。")
    else:
        lines.append(
            "**结论：未发现同一图片内容跨子集重复。** 该结论覆盖 SHA-256 完全一致的重复文件；"
            "脚本不计算感知哈希，也不能识别同一段视频的相邻帧或轻微裁剪/压缩版本，这些近似重复仍需抽查。"
        )
    if validation["filename_overlaps"] and not validation["cross_split_image_hash_duplicates"]:
        lines.extend(
            [
                "",
                "存在同名但内容不同的图片。它们不构成本脚本定义的内容重复，但应确认不是不同版本的同一样本；"
                "完整清单见 analysis_summary.json。",
            ]
        )
    duplicate_box_count = validation["duplicate_label_box_count"]
    if duplicate_box_count:
        by_split = validation["duplicate_label_box_by_split"]
        lines.extend(
            [
                "",
                f"此外，冻结标注中发现 **{duplicate_box_count} 个重复标注框**，涉及 "
                f"**{validation['duplicate_label_box_file_count']} 份 TXT**"
                f"（train {by_split['train']} 个、val {by_split['val']} 个、test {by_split['test']} 个）。"
                "重复框指同一标注文件中类别与归一化坐标数值完全相同的重复行；脚本只记录 WARN，"
                "不修改原始 TXT，本报告的有效实例与类别分布仍按原始有效行统计。"
                "本项目使用的 Ultralytics 8.4.240 在建立训练/评估缓存时会去除这些重复框，"
                f"因此其实际参与建模的框数比原始有效实例少 {duplicate_box_count} 个；"
                "详细文件与行号见 validation_issues.csv 和 analysis_summary.json。",
            ]
        )

    overall_share_text = {}
    for split in SPLITS:
        share = summary["split_shares"][split]
        overall_share_text[split] = _fmt_pct(None if share is None else share * 100)
    lines.extend(
        [
            "",
            "### 各类别在三子集中的比例一致性",
            "",
            f"全部有效实例在 train / val / test 中的总体占比为 "
            f"**{overall_share_text['train']} / {overall_share_text['val']} / {overall_share_text['test']}**。"
            "下表对每个类别计算其自身实例在三子集中的占比，并给出相对总体占比的最大绝对偏差（百分点）。",
            "",
        ]
    )
    prop_rows = []
    for item in summary["class_split_proportions"]:
        prop_rows.append(
            [
                item["class_name"],
                _fmt_int(item["total"]),
                _fmt_pct(None if item["train_share"] is None else item["train_share"] * 100),
                _fmt_pct(None if item["val_share"] is None else item["val_share"] * 100),
                _fmt_pct(None if item["test_share"] is None else item["test_share"] * 100),
                "—" if item["max_abs_deviation_pp"] is None else f"{item['max_abs_deviation_pp']:.2f}",
            ]
        )
    lines.extend(
        _md_table(["类别", "该子集合计实例", "train 占比", "val 占比", "test 占比", "最大绝对偏差（百分点）"], prop_rows)
    )
    deviations = [
        item["max_abs_deviation_pp"]
        for item in summary["class_split_proportions"]
        if item["max_abs_deviation_pp"] is not None
    ]
    lines.append("")
    if deviations:
        worst_item = max(
            (item for item in summary["class_split_proportions"] if item["max_abs_deviation_pp"] is not None),
            key=lambda item: item["max_abs_deviation_pp"],
        )
        lines.append(
            f"最大偏差出现在 **{worst_item['class_name']}**，为 **{worst_item['max_abs_deviation_pp']:.2f} 个百分点**。"
            "偏差应按类别实例数解读：稀有类的少量样本移动就可能造成较大的百分点变化。"
            "此处报告实际偏差供分层评估和补充采样使用，不把某个任意阈值当作统计显著性检验。"
        )
    else:
        lines.append("没有正实例类别可用于比例一致性分析。")

    lines.extend(
        [
            "",
            "## 数据质量明细",
            "",
            f"校验器共记录 {len(analysis.issues)} 条问题或提示；完整字段（级别、类别、子集、文件、行号、说明）"
            f"见 [validation_issues.csv]({figure_prefix}/validation_issues.csv)。",
        ]
    )
    if analysis.issues:
        lines.extend(["", "以下最多展示前 20 条，完整清单以 CSV 为准：", ""])
        for issue in analysis.issues[:20]:
            location = issue.file + (f":{issue.line}" if issue.line is not None else "")
            lines.append(f"- `{issue.level}` `{issue.category}` `{location}`：{issue.message}")
        if len(analysis.issues) > 20:
            lines.append(f"- 其余 {len(analysis.issues) - 20} 条见 CSV。")
    else:
        lines.extend(["", "未记录格式、边界、孤立文件、重复或可读性问题。"])

    lines.extend(
        [
            "",
            "## 结论边界与已知局限",
            "",
            "- 统计对象是公开数据集当前版本，不代表模型在真实道路上的表现；模型效果须由 A 在固定测试集上验证。",
            "- 长尾与尺寸比例来自标注框，不是人工实景抽样。脚本不推断天气、昼夜、遮挡等场景标签；若报告需要说明这些覆盖，应补充数据集官方说明或人工抽样表。",
            "- 尺寸以原始图片像素为单位。提高输入分辨率只会改变网络看到的尺度，不改变本报告中的原始框尺寸。",
            "- YOLO 坐标按归一化中心点与宽高解析。越界、非有限数值、非整数类别 id 和列数错误均不计入有效统计，避免脏标注污染图表。",
            "- 内容重复只检查文件 SHA-256；无法识别重新编码、裁剪、翻转、相邻视频帧等近似重复，也不能验证标注语义是否正确。",
            "",
            "## 生成文件",
            "",
            f"- `{figure_prefix}/class_distribution.png`：{len(names)} 类实例数的子集堆叠柱状图。",
            f"- `{figure_prefix}/bbox_size_distribution.png`：按原始像素面积绘制的标注框尺寸直方图。",
            f"- `{figure_prefix}/class_counts.csv`：各类别在三子集的实例数和含该类图片数。",
            f"- `{figure_prefix}/split_class_proportions.csv`：各类别的子集占比与偏差。",
            f"- `{figure_prefix}/bbox_size_summary.csv`：整体分档阈值与各类尺寸统计。",
            f"- `{figure_prefix}/validation_issues.csv`：逐条校验问题。",
            f"- `{figure_prefix}/analysis_summary.json`：完整机器可读汇总，含数据指纹与重复哈希分组。",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(analysis: Analysis, report_path: Path, output_dir: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    relative = os.path.relpath(output_dir.resolve(), report_path.parent.resolve())
    figure_prefix = Path(relative).as_posix()
    report_path.write_text(render_markdown_report(analysis, figure_prefix), encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="分析 YOLO 交通目标检测数据集，生成类别/尺寸图表、划分核验与 Markdown 报告。"
    )
    parser.add_argument("--dataset", default="dataset", help="数据集根目录（含 images/、labels/，默认 dataset）")
    parser.add_argument("--data-yaml", default=None, help="data.yaml 路径（默认 <dataset>/data.yaml）")
    parser.add_argument(
        "--output-dir",
        default="docs/figures/dataset",
        help="图表、CSV、JSON 输出目录（默认 docs/figures/dataset）",
    )
    parser.add_argument("--report", default="docs/data-report.md", help="自动生成的 Markdown 报告路径")
    parser.add_argument("--no-charts", action="store_true", help="只输出 CSV/JSON/报告，不生成 PNG（不需要 matplotlib）")
    parser.add_argument("--strict", action="store_true", help="存在 ERROR 级校验问题时返回退出码 2（文件仍会写出）")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    dataset_root = Path(args.dataset)
    data_yaml = Path(args.data_yaml) if args.data_yaml else dataset_root / "data.yaml"
    output_dir = Path(args.output_dir)
    report_path = Path(args.report)

    try:
        analysis = analyze_dataset(dataset_root, data_yaml)
    except DatasetError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    write_tables_and_json(analysis, output_dir)
    if not args.no_charts:
        try:
            plt = _configure_matplotlib()
        except ImportError as exc:
            print(f"错误：生成图表需要 matplotlib：{exc}", file=sys.stderr)
            return 2
        plot_class_distribution(analysis, output_dir / "class_distribution.png", plt)
        plot_bbox_size_distribution(analysis, output_dir / "bbox_size_distribution.png", plt)
    write_report(analysis, report_path, output_dir)

    summary = analysis.summary
    errors = sum(1 for issue in analysis.issues if issue.level == "ERROR")
    warnings = sum(1 for issue in analysis.issues if issue.level == "WARN")
    print(
        f"完成：{summary['total_images']} 张图片，{summary['total_instances']} 个有效实例，"
        f"{len(summary['class_names'])} 类；ERROR={errors}，WARN={warnings}。"
    )
    print(f"输出目录：{output_dir}")
    print(f"自动报告：{report_path}")
    if args.strict and errors:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
