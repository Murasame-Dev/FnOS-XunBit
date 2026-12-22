from __future__ import annotations

from typing import Any


PHASE_TO_STATE = {
    "PHASE_TYPE_PENDING": "queuedDL",
    "PHASE_TYPE_RUNNING": "downloading",
    "PHASE_TYPE_PAUSED": "stoppedDL",
    "PHASE_TYPE_ERROR": "error",
    "PHASE_TYPE_COMPLETE": "stoppedUP",
}


def map_path(path: str, source_prefix: str, target_prefix: str) -> str:
    if not path:
        return path
    normalized = path.replace("\\", "/")
    if source_prefix and target_prefix:
        src = source_prefix.replace("\\", "/").rstrip("/")
        dst = target_prefix.replace("\\", "/").rstrip("/")
        if normalized == src or normalized.startswith(src + "/"):
            return dst + normalized[len(src) :]
    return normalized


def xunlei_progress(task: dict[str, Any]) -> tuple[float, int, int, int]:
    progress_obj = task.get("progress")
    percent = 0.0
    speed = 0
    if isinstance(progress_obj, dict):
        percent = float(progress_obj.get("progress") or 0)
        speed = int(float(progress_obj.get("speed") or 0))
    elif progress_obj not in (None, ""):
        percent = float(progress_obj)
    params = task.get("params") or {}
    size = int(task.get("file_size") or params.get("checked_size") or 0)
    completed = int(params.get("checked_size") or 0)
    if percent > 1:
        ratio = percent / 100.0
    else:
        ratio = percent
    if size and not completed:
        completed = int(size * ratio)
    if size and ratio == 0 and completed:
        ratio = completed / size
    return max(0.0, min(ratio, 1.0)), completed, size, speed


def qbit_state(task_row: dict[str, Any], remote: dict[str, Any] | None) -> str:
    if task_row.get("error"):
        return "error"
    if not task_row.get("submitted"):
        return "stoppedDL" if task_row.get("paused") else "metaDL"
    if not remote:
        return task_row.get("state") or "queuedDL"
    phase = remote.get("phase") or ""
    state = PHASE_TO_STATE.get(phase, "downloading")
    if phase == "PHASE_TYPE_PAUSED" and float(task_row.get("progress") or 0) >= 1:
        return "stoppedUP"
    if phase == "PHASE_TYPE_COMPLETE":
        return "stoppedUP"
    return state
