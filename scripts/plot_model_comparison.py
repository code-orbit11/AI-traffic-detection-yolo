#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 A 的最终 model_comparison.csv 绘制 YOLOv8n/YOLOv8s 测试集指标对比图。"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path


CJK_FONTS = (
    "Microsoft YaHei",
    "Noto Sans SC",
    "Noto Sans CJK SC",
    "PingFang SC",
    "WenQuanYi Micro Hei",
    "SimHei",
)


def read_test_metrics(path: Path) -> dict[str, dict[str, float]]:
    rows: dict[str, dict[str, float]] = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["model"] in {"YOLOv8n", "YOLOv8s"} and row["split"] == "test":
                rows[row["model"]] = {
                    "Precision": float(row["precision"]),
                    "Recall": float(row["recall"]),
                    "mAP@0.5": float(row["mAP50"]),
                    "mAP@0.5:0.95": float(row["mAP50_95"]),
                }
    missing = {"YOLOv8n", "YOLOv8s"} - set(rows)
    if missing:
        raise ValueError(f"model_comparison.csv 缺少测试集模型：{sorted(missing)}")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", default="docs/figures/experiments/model_comparison.csv")
    parser.add_argument(
        "--output",
        default="docs/figures/experiments/yolov8n_vs_yolov8s_test_metrics.png",
    )
    args = parser.parse_args()
    rows = read_test_metrics(Path(args.csv))

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    import numpy as np

    available = {font.name for font in font_manager.fontManager.ttflist}
    chosen = next((font for font in CJK_FONTS if font in available), "DejaVu Sans")
    matplotlib.rcParams["font.sans-serif"] = [chosen, "DejaVu Sans"]
    matplotlib.rcParams["axes.unicode_minus"] = False

    metrics = ["Precision", "Recall", "mAP@0.5", "mAP@0.5:0.95"]
    x = np.arange(len(metrics))
    width = 0.34
    colors = {"YOLOv8n": "#2563EB", "YOLOv8s": "#F59E0B"}

    fig, ax = plt.subplots(figsize=(10.4, 5.8), dpi=200)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")
    for index, model in enumerate(("YOLOv8n", "YOLOv8s")):
        values = [rows[model][metric] * 100 for metric in metrics]
        bars = ax.bar(
            x + (index - 0.5) * width,
            values,
            width,
            color=colors[model],
            label=model,
            edgecolor="#FFFFFF",
            linewidth=0.8,
            zorder=3,
        )
        for bar, value in zip(bars, values):
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                value + 1.2,
                f"{value:.2f}%",
                ha="center",
                va="bottom",
                fontsize=8.6,
                fontweight="bold",
                color="#111827",
            )

    ax.set_xticks(x, metrics)
    ax.set_ylim(0, 100)
    ax.set_ylabel("测试集指标（%）", color="#374151", labelpad=10)
    ax.set_xlabel("评价指标", color="#374151", labelpad=10)
    ax.grid(axis="y", color="#E5E7EB", linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(colors="#374151", labelsize=10)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#D1D5DB")
    ax.spines["bottom"].set_color("#D1D5DB")
    ax.set_title(
        "YOLOv8n 与 YOLOv8s 测试集指标对比",
        loc="left",
        fontsize=18,
        fontweight="bold",
        color="#111827",
        pad=32,
    )
    ax.text(
        0,
        1.025,
        "同一测试集 1,922 张 · 最终冻结实验包实测指标 · 数值越高越好",
        transform=ax.transAxes,
        ha="left",
        va="bottom",
        fontsize=10,
        color="#6B7280",
    )
    ax.legend(loc="upper right", bbox_to_anchor=(1.0, 1.14), ncol=2, frameon=False, fontsize=9)
    fig.text(
        0.012,
        0.012,
        "数据源：A 最终 model_comparison.csv。YOLOv8n 训练 batch=16，YOLOv8s 训练 batch=8；本图只对比冻结测试指标。",
        fontsize=8.3,
        color="#6B7280",
    )
    fig.tight_layout(rect=(0.012, 0.05, 0.99, 0.98))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=200, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)
    print(output)


if __name__ == "__main__":
    main()
