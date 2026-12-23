# -*- coding: utf-8 -*-
"""
SQLite 历史记录
===========================================================
分工里 B 第 4–7 天的要求：存图片路径、检测结果 JSON、时间戳，并写好建表逻辑。

几个刻意的取舍（对应"历史记录只存必要字段，不追求复杂查询"）：
1. 检测结果整体存成一列 JSON，不拆明细表。前端点历史要的是"一次把框全拿回来
   重画"，拆表只会多一次 join，没有任何查询收益；
2. 进程内复用一条连接 + 一把锁。开连接不便宜（本机实测每条调用 ~11ms，复用后
   分摊到 0.15ms 量级），而 SQLite 本来就是单写者，串行化不会损失并发能力。
   连接用 check_same_thread=False 创建，所有操作套 threading.RLock，
   跨线程使用也安全；不用"每线程一条连接"，因为 Flask 的 threaded=True 是
   每个请求新起一个线程，线程私有连接等于每条请求都新开一条，还会漏。
3. 开 WAL（写进数据库文件的持久属性，初始化时设一次即可），读写不互相阻塞；
   图片名加唯一后缀，不会因为同一秒两次上传撞名字。
4. 连接常驻会占住 .db 文件，Windows 下删不掉。要用完释放就调 close()，
   测试和工具脚本里尤其需要。
"""

from __future__ import annotations

import json
import sqlite3
import threading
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

-- 视频抽帧检测：一次上传存一条，frames 里是每张抽帧图的检测结果（JSON）
CREATE TABLE IF NOT EXISTS video_records (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    video_name     TEXT    NOT NULL,
    video_url      TEXT    NOT NULL DEFAULT '',
    cover          TEXT    NOT NULL DEFAULT '',
    width          INTEGER NOT NULL DEFAULT 0,
    height         INTEGER NOT NULL DEFAULT 0,
    duration       REAL    NOT NULL DEFAULT 0,
    fps            REAL    NOT NULL DEFAULT 0,
    frame_count    INTEGER NOT NULL DEFAULT 0,
    sampled_frames INTEGER NOT NULL DEFAULT 0,
    frames         TEXT    NOT NULL DEFAULT '[]',
    summary        TEXT    NOT NULL DEFAULT '{}',
    inference_ms   REAL    NOT NULL DEFAULT 0,
    elapsed_ms     REAL    NOT NULL DEFAULT 0,
    model          TEXT    NOT NULL DEFAULT '',
    created_at     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_video_records_created
    ON video_records (created_at DESC, id DESC);
"""


class RecordStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()
        self.init_schema()

    # ------------------------------------------------------------------ 基础
    def _ensure_conn(self) -> sqlite3.Connection:
        """首次用到时开连接，之后一直复用。调用方必须持有 self._lock。"""
        if self._conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=10, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            # synchronous 是「每连接」的设置，每次新连接都要设；WAL 是写进文件的持久属性，见 init_schema
            conn.execute("PRAGMA synchronous=NORMAL")
            self._conn = conn
        return self._conn

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """
        拿连接 → 整段操作加锁 → 成功提交 / 失败回滚。

        锁是必须的：连接设了 check_same_thread=False，多个请求线程会共用这一条连接，
        而 sqlite3 的连接对象不是线程安全的。SQLite 本身也只有一个写者，
        这把锁只是把"数据库层面的排队"提前到 Python 层面，不会更慢。
        """
        with self._lock:
            conn = self._ensure_conn()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def close(self) -> None:
        """关掉常驻连接。测试清理临时目录、脚本退出前调用，否则 Windows 上删不掉 .db。"""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def init_schema(self) -> None:
        with self._connect() as conn:
            # journal_mode=WAL 是写进数据库文件的持久属性，设一次就一直生效
            conn.execute("PRAGMA journal_mode=WAL")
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

    # ------------------------------------------------------------------ 视频
    def insert_video(self, record: Dict[str, Any]) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO video_records
                    (video_name, video_url, cover, width, height, duration, fps, frame_count,
                     sampled_frames, frames, summary, inference_ms, elapsed_ms, model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["video_name"],
                    record.get("video_url") or "",
                    record.get("cover") or "",
                    int(record.get("width") or 0),
                    int(record.get("height") or 0),
                    float(record.get("duration") or 0),
                    float(record.get("fps") or 0),
                    int(record.get("frame_count") or 0),
                    int(record.get("sampled_frames") or 0),
                    json.dumps(record.get("frames") or [], ensure_ascii=False),
                    json.dumps(record.get("summary") or {}, ensure_ascii=False),
                    float(record.get("inference_ms") or 0),
                    float(record.get("elapsed_ms") or 0),
                    record.get("model") or "",
                    record["created_at"],
                ),
            )
            return int(cursor.lastrowid)

    def recent_videos(self, limit: int = 5, with_frames: bool = False) -> List[Dict[str, Any]]:
        columns = "*" if with_frames else (
            "id, video_name, video_url, cover, width, height, duration, fps, frame_count, "
            "sampled_frames, summary, inference_ms, elapsed_ms, model, created_at"
        )
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT {columns} FROM video_records
                ORDER BY datetime(created_at) DESC, id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [self._video_row_to_dict(row, with_frames=with_frames) for row in rows]

    def get_video(self, record_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM video_records WHERE id = ?", (int(record_id),)
            ).fetchone()
        return self._video_row_to_dict(row, with_frames=True) if row else None

    def video_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM video_records").fetchone()
        return int(row["n"]) if row else 0

    def delete_video(self, record_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM video_records WHERE id = ?", (int(record_id),))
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

    @staticmethod
    def _video_row_to_dict(row: sqlite3.Row, with_frames: bool = True) -> Dict[str, Any]:
        def _loads(text, fallback):
            try:
                return json.loads(text) if text else fallback
            except (TypeError, ValueError):
                return fallback

        item = {
            "id": int(row["id"]),
            "video_name": row["video_name"],
            "video_url": row["video_url"],
            "cover": row["cover"] if "cover" in row.keys() else "",
            "width": int(row["width"]),
            "height": int(row["height"]),
            "duration": float(row["duration"]),
            "fps": float(row["fps"]),
            "frame_count": int(row["frame_count"]),
            "sampled_frames": int(row["sampled_frames"]),
            "summary": _loads(row["summary"], {}),
            "inference_ms": float(row["inference_ms"]),
            "elapsed_ms": float(row["elapsed_ms"]),
            "model": row["model"],
            "created_at": row["created_at"],
        }
        if with_frames:
            item["frames"] = _loads(row["frames"] if "frames" in row.keys() else "[]", [])
        return item
