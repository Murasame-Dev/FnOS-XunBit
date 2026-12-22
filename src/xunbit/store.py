from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    hash TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    magnet TEXT NOT NULL DEFAULT '',
    save_path TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    paused INTEGER NOT NULL DEFAULT 0,
    submitted INTEGER NOT NULL DEFAULT 0,
    xunlei_id TEXT NOT NULL DEFAULT '',
    xunlei_type TEXT NOT NULL DEFAULT 'user#download-url',
    size INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    progress REAL NOT NULL DEFAULT 0,
    dlspeed INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'metaDL',
    files_json TEXT NOT NULL DEFAULT '[]',
    rename_json TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    added_on INTEGER NOT NULL,
    completion_on INTEGER NOT NULL DEFAULT 0,
    content_path TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS categories (
    name TEXT PRIMARY KEY,
    save_path TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def upsert_task(self, task: dict[str, Any]) -> None:
        fields = [
            "hash",
            "name",
            "magnet",
            "save_path",
            "category",
            "tags",
            "paused",
            "submitted",
            "xunlei_id",
            "xunlei_type",
            "size",
            "completed",
            "progress",
            "dlspeed",
            "state",
            "files_json",
            "rename_json",
            "error",
            "added_on",
            "completion_on",
            "content_path",
        ]
        payload = {key: task.get(key) for key in fields}
        placeholders = ", ".join(":" + key for key in fields)
        updates = ", ".join(f"{key}=excluded.{key}" for key in fields if key != "hash")
        sql = f"INSERT INTO tasks ({', '.join(fields)}) VALUES ({placeholders}) ON CONFLICT(hash) DO UPDATE SET {updates}"
        with self._lock, self._connect() as conn:
            conn.execute(sql, payload)
            conn.commit()

    def get_task(self, infohash: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE hash = ?", (infohash.lower(),)).fetchone()
        return dict(row) if row else None

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM tasks ORDER BY added_on DESC").fetchall()
        return [dict(row) for row in rows]

    def delete_task(self, infohash: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM tasks WHERE hash = ?", (infohash.lower(),))
            conn.commit()

    def update_task(self, infohash: str, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{key} = ?" for key in fields)
        values = list(fields.values()) + [infohash.lower()]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {assignments} WHERE hash = ?", values)
            conn.commit()

    def list_categories(self) -> dict[str, dict[str, str]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT name, save_path FROM categories").fetchall()
        return {row["name"]: {"name": row["name"], "savePath": row["save_path"]} for row in rows}

    def save_category(self, name: str, save_path: str = "") -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO categories(name, save_path) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET save_path=excluded.save_path",
                (name, save_path),
            )
            conn.commit()

    def delete_category(self, name: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM categories WHERE name = ?", (name,))
            conn.commit()

    def get_kv(self, key: str, default: str = "") -> str:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_kv(self, key: str, value: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            conn.commit()


def files_of(task: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        data = json.loads(task.get("files_json") or "[]")
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def renames_of(task: dict[str, Any]) -> dict[str, str]:
    try:
        data = json.loads(task.get("rename_json") or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def now_ts() -> int:
    return int(time.time())
