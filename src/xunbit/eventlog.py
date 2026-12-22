from __future__ import annotations

import json
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SECRET_KEYS = {
    "authorization",
    "cookie",
    "fnos_pass",
    "fnos_totp_secret",
    "pan_auth",
    "pan-auth",
    "password",
    "qbit_api_key",
    "qbit_pass",
    "secret",
    "token",
    "ui_pass",
}

_lock = threading.Lock()
_buffer: deque[dict[str, Any]] = deque(maxlen=2000)
_log_path: Path | None = None


def configure(data_dir: Path) -> Path:
    global _log_path
    data_dir.mkdir(parents=True, exist_ok=True)
    _log_path = data_dir / "xunbit.log"
    return _log_path


def log_path() -> Path | None:
    return _log_path


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if str(key).lower() in SECRET_KEYS:
                cleaned[key] = "***"
            else:
                cleaned[key] = _redact(item)
        return cleaned
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str) and len(value) > 500:
        return value[:500] + "…"
    return value


def log(level: str, source: str, message: str, **fields: Any) -> dict[str, Any]:
    entry = {
        "time": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "level": level,
        "source": source,
        "message": message,
        "fields": _redact(fields) if fields else {},
    }
    line = json.dumps(entry, ensure_ascii=False)
    with _lock:
        _buffer.append(entry)
        if _log_path is not None:
            with _log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
            _trim_file(_log_path)
    return entry


def info(source: str, message: str, **fields: Any) -> dict[str, Any]:
    return log("info", source, message, **fields)


def warning(source: str, message: str, **fields: Any) -> dict[str, Any]:
    return log("warning", source, message, **fields)


def error(source: str, message: str, **fields: Any) -> dict[str, Any]:
    return log("error", source, message, **fields)


def list_logs(limit: int = 300, source: str = "", level: str = "") -> list[dict[str, Any]]:
    with _lock:
        items = list(_buffer)
        if _log_path is not None and _log_path.exists() and len(items) < limit:
            items = _read_file(_log_path, max(limit * 3, 300))
    if source:
        items = [item for item in items if item.get("source") == source]
    if level:
        items = [item for item in items if item.get("level") == level]
    return items[-limit:]


def clear_logs() -> None:
    with _lock:
        _buffer.clear()
        if _log_path is not None:
            _log_path.write_text("", encoding="utf-8")


def dump_text(limit: int = 2000) -> str:
    lines = []
    for item in list_logs(limit=limit):
        fields = item.get("fields") or {}
        extra = f" {json.dumps(fields, ensure_ascii=False)}" if fields else ""
        lines.append(f"{item.get('time')} [{item.get('level')}] {item.get('source')}: {item.get('message')}{extra}")
    return "\n".join(lines) + ("\n" if lines else "")


def _trim_file(path: Path, max_bytes: int = 2_000_000) -> None:
    try:
        if path.stat().st_size <= max_bytes:
            return
        text = path.read_text(encoding="utf-8", errors="replace")
        path.write_text(text[-max_bytes // 2 :], encoding="utf-8")
    except OSError:
        return


def _read_file(path: Path, limit: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return items
    for line in lines[-limit:]:
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            items.append(data)
    return items
