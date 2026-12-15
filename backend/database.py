# -*- coding: utf-8 -*-
"""
SQLite 历史记录
===========================================================
分工里 B 第 4–7 天的要求：存图片路径、检测结果 JSON、时间戳，并写好建表逻辑。

几个刻意的取舍（对应"历史记录只存必要字段，不追求复杂查询"）：
1. 检测结果整体存成一列 JSON，不拆明细表。前端点历史要的是"一次把框全拿回来
   重画"，拆表只会多一次 join，没有任何查询收益；
2. 每次操作新建连接、用完就关。Flask 是多线程的，sqlite3 连接不能跨线程复用，
   一个常驻连接 + check_same_thread=False 在并发下更容易出锁问题，单机小项目
   每次开连接的代价可以忽略；
3. 开 WAL，读写不互相阻塞；图片名加唯一后缀，不会因为同一秒两次上传撞名字。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS detect_records (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    image_name   TEXT    NOT NULL,
    image_url    TEXT    NOT NULL,
    width        INTEGER NOT NULL DEFAULT 0,
    height       INTEGER NOT NULL DEFAULT 0,
    total        INTEGER NOT NULL DEFAULT 0,
    detections   TEXT    NOT NULL DEFAULT '[]',
    summary      TEXT    NOT NULL DEFAULT '{}',
    inference_ms REAL    NOT NULL DEFAULT 0,
    model        TEXT    NOT NULL DEFAULT '',
    created_at   TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_detect_records_created
    ON detect_records (created_at DESC, id DESC);
"""


class RecordStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    # ------------------------------------------------------------------ 基础
    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """
        取一个连接，离开 with 块一定关掉。

        注意 sqlite3 自带的 `with conn:` 只提交/回滚事务，**不关连接**；
        在 Windows 上残留连接会让 .db 文件一直被占用，删不掉、也会拖住 WAL 合并。
        所以这里用 closing 语义自己管。
        """
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ 写入
    def insert(self, record: Dict[str, Any]) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO detect_records
                    (image_name, image_url, width, height, total,
                     detections, summary, inference_ms, model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["image_name"],
                    record["image_url"],
                    int(record.get("width") or 0),
                    int(record.get("height") or 0),
                    int(record.get("total") or 0),
                    json.dumps(record.get("detections") or [], ensure_ascii=False),
                    json.dumps(record.get("summary") or {}, ensure_ascii=False),
                    float(record.get("inference_ms") or 0),
                    record.get("model") or "",
                    record["created_at"],
                ),
            )
            return int(cursor.lastrowid)

    # ------------------------------------------------------------------ 读取
    def recent(self, limit: int = 10) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM detect_records
                ORDER BY datetime(created_at) DESC, id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def get(self, record_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM detect_records WHERE id = ?", (int(record_id),)
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM detect_records").fetchone()
        return int(row["n"]) if row else 0

    def delete(self, record_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM detect_records WHERE id = ?", (int(record_id),))
            return cursor.rowcount > 0

    # ------------------------------------------------------------------ 转换
    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        def _loads(text: str, fallback):
            try:
                return json.loads(text) if text else fallback
            except (TypeError, ValueError):
                return fallback

        return {
            "id": int(row["id"]),
            "image_name": row["image_name"],
            "image_url": row["image_url"],
            "width": int(row["width"]),
            "height": int(row["height"]),
            "total": int(row["total"]),
            "detections": _loads(row["detections"], []),
            "summary": _loads(row["summary"], {}),
            "inference_ms": float(row["inference_ms"]),
            "model": row["model"],
            "created_at": row["created_at"],
        }
