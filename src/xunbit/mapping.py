from __future__ import annotations

from typing import Any


PHASE_TO_STATE = {
    "PHASE_TYPE_PENDING": "queuedDL",
    "PHASE_TYPE_RUNNING": "downloading",
    "PHASE_TYPE_PAUSED": "stoppedDL",
    "PHASE_TYPE_ERROR": "error",
    "PHASE_TYPE_COMPLETE": "stoppedUP",
}


def normalize_path(path: str) -> str:
    text = (path or "").replace("\\", "/").strip()
    if not text:
        return ""
    if not text.startswith("/"):
        text = "/" + text
    while "//" in text:
        text = text.replace("//", "/")
    if text != "/":
        text = text.rstrip("/")
    return text


def join_path(base: str, *parts: str) -> str:
    current = normalize_path(base)
    for part in parts:
        for segment in str(part or "").replace("\\", "/").split("/"):
            if not segment or segment == ".":
                continue
            if segment == "..":
                raise ValueError("路径不能包含 ..")
            current = f"{current}/{segment}" if current != "/" else f"/{segment}"
    return current


def rewrite_prefix(path: str, source_prefix: str, target_prefix: str) -> str:
    normalized = normalize_path(path)
    src = normalize_path(source_prefix)
    dst = normalize_path(target_prefix)
    if not normalized or not src or not dst:
        return normalized
    if normalized == src:
        return dst
    if normalized.startswith(src + "/"):
        return dst + normalized[len(src) :]
    return normalized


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


def apply_dir_maps(path: str, rules: list[dict[str, str]] | None) -> str:
    mapped = normalize_path(path)
    if not mapped or not rules:
        return mapped
    best_src = ""
    best_dst = ""
    for rule in rules:
        src = normalize_path(str(rule.get("original") or ""))
        dst = normalize_path(str(rule.get("xunlei") or ""))
        if not src or not dst:
            continue
        if mapped == src or mapped.startswith(src + "/"):
            if len(src) > len(best_src):
                best_src = src
                best_dst = dst
    if not best_src:
        return mapped
    return rewrite_prefix(mapped, best_src, best_dst)


def match_root(path: str, roots: list[dict[str, Any]]) -> dict[str, Any] | None:
    current = normalize_path(path)
    if not current:
        return None
    best: dict[str, Any] | None = None
    best_len = -1
    for root in roots:
        for key in ("alias", "real", "fnos", "name"):
            prefix = normalize_path(str(root.get(key) or ""))
            if not prefix:
                continue
            if current == prefix or current.startswith(prefix + "/"):
                if len(prefix) > best_len:
                    best = root
                    best_len = len(prefix)
    return best


def to_xunlei_path(path: str, rules: list[dict[str, str]] | None, roots: list[dict[str, Any]] | None = None) -> str:
    # Only saved original-directory maps rewrite the path sent to Xunlei.
    return apply_dir_maps(path, rules)


def to_fnos_path(
    path: str,
    alias_root: str,
    real_root: str,
    fnos_root: str,
    rules: list[dict[str, str]] | None = None,
    roots: list[dict[str, Any]] | None = None,
) -> str:
    mapped = apply_dir_maps(path, rules)
    if roots:
        xunlei = to_xunlei_path(mapped, None, roots)
        root = match_root(xunlei, roots) or match_root(mapped, roots)
        if root:
            fnos = normalize_path(str(root.get("fnos") or root.get("real") or ""))
            alias = normalize_path(str(root.get("alias") or root.get("name") or ""))
            real = normalize_path(str(root.get("real") or ""))
            if fnos:
                if alias and (xunlei == alias or xunlei.startswith(alias + "/")):
                    return rewrite_prefix(xunlei, alias, fnos)
                if real and (mapped == real or mapped.startswith(real + "/")):
                    return rewrite_prefix(mapped, real, fnos)
                if mapped.startswith("/vol"):
                    return mapped
    mapped = normalize_path(mapped)
    if not mapped:
        return mapped
    if mapped.startswith("/vol"):
        return mapped
    mapped = rewrite_prefix(mapped, alias_root, fnos_root)
    mapped = rewrite_prefix(mapped, real_root, fnos_root)
    mapped = rewrite_prefix(mapped, "/应用文件/xunlei/downloads", fnos_root)
    mapped = rewrite_prefix(mapped, "/var/apps/xunlei/shares/downloads", fnos_root)
    return mapped


def is_under(path: str, root: str) -> bool:
    current = normalize_path(path)
    base = normalize_path(root)
    return bool(current and base and (current == base or current.startswith(base + "/")))


def parse_traffic(limit: Any, usage: Any) -> dict[str, int]:
    total = max(int(float(limit or 0)), 0)
    used = max(int(float(usage or 0)), 0)
    remaining = max(total - used, 0) if total else 0
    return {"limit": total, "usage": used, "remaining": remaining}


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
