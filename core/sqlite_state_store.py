"""SQLite 版角色状态存储。

适合章节级状态快照、按章回溯、当前状态恢复。
保留 JSON 快照导出兼容现有调试习惯。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional


logger = logging.getLogger(__name__)


class SQLiteStateStore:
    """持久化章节状态快照。"""

    def __init__(self, db_path: str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _quarantine_corrupted_db(self) -> None:
        if not self.db_path.exists():
            return
        backup_path = self.db_path.with_suffix(self.db_path.suffix + ".corrupt")
        counter = 1
        while backup_path.exists():
            backup_path = self.db_path.with_suffix(self.db_path.suffix + f".corrupt.{counter}")
            counter += 1
        self.db_path.replace(backup_path)
        logger.warning("SQLite 状态库已隔离到: %s", backup_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        try:
            self._ensure_schema()
        except sqlite3.DatabaseError as exc:
            logger.warning("SQLite 状态库损坏，准备重建: %s", exc)
            self._quarantine_corrupted_db()
            self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chapter_states (
                    chapter_num INTEGER PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS current_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    state_json TEXT NOT NULL,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.commit()

    def _decode_state_json(self, raw_json: str, source: str) -> Optional[Dict[str, Any]]:
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            logger.warning("%s 中存在非法状态 JSON: %s", source, exc)
            return None
        if not isinstance(payload, dict):
            logger.warning("%s 中的状态根节点不是对象", source)
            return None
        return payload

    def save_chapter_state(self, chapter_num: int, state: Dict[str, Any]) -> None:
        state_json = json.dumps(state, ensure_ascii=False, indent=2)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chapter_states (chapter_num, state_json)
                VALUES (?, ?)
                ON CONFLICT(chapter_num) DO UPDATE SET
                    state_json = excluded.state_json,
                    created_at = CURRENT_TIMESTAMP
                """,
                (chapter_num, state_json),
            )
            conn.execute(
                """
                INSERT INTO current_state (id, state_json, updated_at)
                VALUES (1, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(id) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (state_json,),
            )
            conn.commit()

    def load_latest_state(self) -> Optional[Dict[str, Any]]:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT state_json FROM current_state WHERE id = 1").fetchone()
        except sqlite3.DatabaseError as exc:
            logger.warning("读取当前状态失败: %s", exc)
            return None
        if not row:
            return None
        return self._decode_state_json(row["state_json"], "current_state")

    def load_chapter_state(self, chapter_num: int) -> Optional[Dict[str, Any]]:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT state_json FROM chapter_states WHERE chapter_num = ?",
                    (chapter_num,),
                ).fetchone()
        except sqlite3.DatabaseError as exc:
            logger.warning("读取章节 %s 状态失败: %s", chapter_num, exc)
            return None
        if not row:
            return None
        return self._decode_state_json(row["state_json"], f"chapter_states:{chapter_num}")
