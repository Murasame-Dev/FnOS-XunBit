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
    content_path TEXT NOT NULL DEFAULT '',
    download_path TEXT NOT NULL DEFAULT '',
    auto_tmm INTEGER NOT NULL DEFAULT 0,
    dl_limit INTEGER NOT NULL DEFAULT 0,
    up_limit INTEGER NOT NULL DEFAULT 0,
    ratio_limit REAL NOT NULL DEFAULT -1,
    seeding_time_limit INTEGER NOT NULL DEFAULT -1,
    inactive_seeding_time_limit INTEGER NOT NULL DEFAULT -1,
    seq_dl INTEGER NOT NULL DEFAULT 0,
    f_l_piece_prio INTEGER NOT NULL DEFAULT 0,
    force_start INTEGER NOT NULL DEFAULT 0,
    super_seeding INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 1,
    trackers_json TEXT NOT NULL DEFAULT '[]'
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
            self._ensure_columns(conn)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_columns(self, conn: sqlite3.Connection) -> None:
        existing = {row[1] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        extras = {
            "download_path": "TEXT NOT NULL DEFAULT ''",
            "auto_tmm": "INTEGER NOT NULL DEFAULT 0",
            "dl_limit": "INTEGER NOT NULL DEFAULT 0",
            "up_limit": "INTEGER NOT NULL DEFAULT 0",
            "ratio_limit": "REAL NOT NULL DEFAULT -1",
            "seeding_time_limit": "INTEGER NOT NULL DEFAULT -1",
            "inactive_seeding_time_limit": "INTEGER NOT NULL DEFAULT -1",
            "seq_dl": "INTEGER NOT NULL DEFAULT 0",
            "f_l_piece_prio": "INTEGER NOT NULL DEFAULT 0",
            "force_start": "INTEGER NOT NULL DEFAULT 0",
            "super_seeding": "INTEGER NOT NULL DEFAULT 0",
            "priority": "INTEGER NOT NULL DEFAULT 1",
            "trackers_json": "TEXT NOT NULL DEFAULT '[]'",
        }
        for name, decl in extras.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {decl}")
        conn.commit()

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
            "download_path",
            "auto_tmm",
            "dl_limit",
            "up_limit",
            "ratio_limit",
            "seeding_time_limit",
            "inactive_seeding_time_limit",
            "seq_dl",
            "f_l_piece_prio",
            "force_start",
            "super_seeding",
            "priority",
            "trackers_json",
        ]
        payload = {key: task.get(key) for key in fields}
        defaults = {
            "download_path": "",
            "auto_tmm": 0,
            "dl_limit": 0,
            "up_limit": 0,
            "ratio_limit": -1,
            "seeding_time_limit": -1,
            "inactive_seeding_time_limit": -1,
            "seq_dl": 0,
            "f_l_piece_prio": 0,
            "force_start": 0,
            "super_seeding": 0,
            "priority": 1,
            "trackers_json": "[]",
        }
        for key, value in defaults.items():
            if payload.get(key) is None:
                payload[key] = value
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

    def list_tags(self) -> list[str]:
        tags: set[str] = set()
        stored = self.get_kv("tags", "[]")
        try:
            data = json.loads(stored)
            if isinstance(data, list):
                tags.update(str(item) for item in data if str(item).strip())
        except json.JSONDecodeError:
            pass
        for task in self.list_tasks():
            for item in (task.get("tags") or "").split(","):
                name = item.strip()
                if name:
                    tags.add(name)
        return sorted(tags)

    def save_tags(self, tags: list[str]) -> None:
        unique = []
        for item in tags:
            name = item.strip()
            if name and name not in unique:
                unique.append(name)
        self.set_kv("tags", json.dumps(unique, ensure_ascii=False))

    def set_kv(self, key: str, value: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            conn.commit()


def trackers_of(task: dict[str, Any]) -> list[str]:
    try:
        data = json.loads(task.get("trackers_json") or "[]")
    except json.JSONDecodeError:
        return []
    return [str(item) for item in data] if isinstance(data, list) else []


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
