#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查项目运行环境、依赖实际导入能力与 PyTorch CUDA 状态（任务 D）。"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import platform
import sys
from typing import Any


REQUIRED_PACKAGES = (
    ("Flask", "flask"),
    ("ultralytics", "ultralytics"),
    ("opencv-python", "cv2"),
    ("numpy", "numpy"),
    ("Pillow", "PIL"),
    ("PyYAML", "yaml"),
    ("matplotlib", "matplotlib"),
    ("torch", "torch"),
    ("torchvision", "torchvision"),
)


def collect_environment() -> dict[str, Any]:
    result: dict[str, Any] = {
        "python": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
            "supported": sys.version_info[:2] == (3, 12),
        },
        "system": {
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "packages": [],
        "cuda": {"available": False},
    }

    imported: dict[str, Any] = {}
    for distribution, module_name in REQUIRED_PACKAGES:
        try:
            version = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            version = None
        entry: dict[str, Any] = {
            "distribution": distribution,
            "module": module_name,
            "version": version,
            "import_ok": False,
            "error": "",
        }
        try:
            imported[module_name] = importlib.import_module(module_name)
            entry["import_ok"] = True
        except Exception as exc:  # 导入失败原因可能来自缺包、缺系统库或驱动
            entry["error"] = f"{type(exc).__name__}: {exc}"
        result["packages"].append(entry)

    torch = imported.get("torch")
    if torch is not None:
        cuda = torch.cuda
        available = bool(cuda.is_available())
        cuda_info: dict[str, Any] = {
            "available": available,
            "torch_version": str(torch.__version__),
            "torch_cuda_build": torch.version.cuda,
            "device_count": int(cuda.device_count()) if available else 0,
            "devices": [],
        }
        if available:
            for index in range(cuda.device_count()):
                properties = cuda.get_device_properties(index)
                cuda_info["devices"].append(
                    {
                        "index": index,
                        "name": cuda.get_device_name(index),
                        "memory_gb": round(properties.total_memory / (1024**3), 2),
                    }
                )
        result["cuda"] = cuda_info
    return result


def is_ready(environment: dict[str, Any]) -> bool:
    return bool(
        environment["python"]["supported"]
        and all(item["version"] and item["import_ok"] for item in environment["packages"])
    )


def print_human(environment: dict[str, Any]) -> None:
    python = environment["python"]
    print("Python 环境")
    print(f"  解释器      : {python['executable']}")
    print(f"  版本        : {python['version']} ({python['implementation']})")
    print(f"  版本要求    : {'通过（3.12.x）' if python['supported'] else '不匹配（本项目锁定 Python 3.12）'}")
    print(f"  操作系统    : {environment['system']['platform']} / {environment['system']['machine']}")
    print()
    print("Python 包")
    for item in environment["packages"]:
        if item["version"] and item["import_ok"]:
            print(f"  [通过] {item['distribution']:<16} {item['version']:<14} import {item['module']} 成功")
        elif item["version"]:
            print(
                f"  [失败] {item['distribution']:<16} {item['version']:<14} "
                f"import {item['module']} 失败：{item['error']}"
            )
        else:
            print(f"  [缺失] {item['distribution']:<16} 未安装（需要 import {item['module']}）")
    print()
    cuda = environment["cuda"]
    print("PyTorch CUDA")
    if "torch_version" not in cuda:
        print("  未检测：torch 未能成功导入")
    elif not cuda["available"]:
        print(f"  不可用（torch={cuda['torch_version']}，CUDA build={cuda['torch_cuda_build'] or '无'}）")
        print("  CPU 可运行推理与数据分析；训练请修复 GPU 版 PyTorch 或改用 Colab。")
    else:
        print(f"  可用（torch={cuda['torch_version']}，CUDA={cuda['torch_cuda_build']}，设备数={cuda['device_count']}）")
        for device in cuda["devices"]:
            print(f"  cuda:{device['index']}  {device['name']}  {device['memory_gb']} GB")
    print()
    if not is_ready(environment):
        print("结论：尚未就绪，请按上面的缺失/失败项处理")
    elif environment["cuda"].get("available"):
        print("结论：环境就绪，PyTorch CUDA 训练可用")
    else:
        print("结论：CPU 环境就绪；CUDA 不可用，GPU 训练尚未就绪")


def main() -> int:
    parser = argparse.ArgumentParser(description="检查 Python、项目依赖导入与 CUDA 是否可用。")
    parser.add_argument("--json", action="store_true", help="只输出机器可读 JSON")
    args = parser.parse_args()
    environment = collect_environment()
    if args.json:
        print(json.dumps(environment, ensure_ascii=False, indent=2))
    else:
        print_human(environment)
    return 0 if is_ready(environment) else 1


if __name__ == "__main__":
    raise SystemExit(main())
