from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from xunbit.config import Settings
from xunbit.eventlog import error as log_error
from xunbit.eventlog import info as log_info
from xunbit.eventlog import warning as log_warning
from xunbit.fnos.client import FnosClient, FnosError, FnosTwoFARequired, FnosTwoFASetupRequired
from xunbit.fnos.files import FnosFiles
from xunbit.mapping import (
    is_under,
    join_path,
    map_path,
    match_root,
    normalize_path,
    qbit_state,
    rewrite_prefix,
    to_fnos_path,
    to_xunlei_path,
    xunlei_progress,
)
from xunbit.store import Store, files_of, now_ts, renames_of, trackers_of
from xunbit.torrent import (
    TorrentMeta,
    hash_from_magnet,
    magnet_from_hash,
    parse_torrent,
)
from xunbit.xunlei.client import XunleiClient, XunleiError


class DownloadService:
    def __init__(self, settings: Settings, store: Store) -> None:
        self.settings = settings
        self.store = store
        self.fnos = self._make_fnos(settings)
        self.xunlei = XunleiClient(self.fnos)
        self.files = FnosFiles(self.fnos)
        self._fnos_download_root = ""
        self._xunlei_alias_root = "/应用文件/xunlei/downloads"
        self._xunlei_real_root = "/var/apps/xunlei/shares/downloads"
        self._root_records: list[dict[str, Any]] = []

    def _session_path(self, settings: Settings | None = None) -> Path:
        current = settings or self.settings
        return current.xunbit_data_dir / "fnos_session.json"

    def _make_fnos(self, settings: Settings) -> FnosClient:
        return FnosClient(
            settings.fnos_url,
            settings.fnos_user,
            settings.fnos_pass,
            session_path=self._session_path(settings),
            otp=settings.fnos_otp,
            totp_secret=settings.fnos_totp_secret if settings.fnos_twofa else "",
        )

    async def close(self) -> None:
        await self.fnos.close()
        await self.xunlei.aclose()

    def apply_settings(self, settings: Settings) -> None:
        same_account = (
            self.settings.fnos_url.rstrip("/") == settings.fnos_url.rstrip("/")
            and self.settings.fnos_user == settings.fnos_user
        )
        old = self.fnos
        old_did = old.did if same_account else ""
        old.reset_auth()
        self.settings = settings
        self.fnos = self._make_fnos(settings)
        if old_did:
            self.fnos.did = old_did
            self.fnos.reset_auth()
        try:
            asyncio.get_running_loop().create_task(old.close())
        except RuntimeError:
            pass
        self.xunlei.fnos = self.fnos
        self.files.fnos = self.fnos
        self.xunlei.pan_auth = ""
        self.xunlei.target = ""
        self.xunlei.cgi_base = ""
        self.xunlei.device_name = ""
        self.xunlei.download_roots = []
        self._fnos_download_root = ""
        self._root_records = []

    async def submit_twofa_code(self, code: str, trust_device: bool = True) -> str:
        token = await self.fnos.submit_twofa_code(code, trust_device=trust_device)
        self.xunlei.pan_auth = ""
        self.xunlei.target = ""
        self.xunlei.cgi_base = ""
        return token

    async def status(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "fnos_url": self.settings.fnos_url,
            "fnos_user": self.settings.fnos_user,
            "connected": False,
            "twofa_required": self.fnos.twofa_required,
            "twofa_setup_required": self.fnos.twofa_setup_required,
            "device_name": "",
            "target": "",
            "roots": [],
            "error": "",
            "traffic": {"limit": 0, "usage": 0, "remaining": 0, "source": ""},
            "traffic_blocked": False,
        }
        if self.fnos.twofa_setup_required:
            info["error"] = "请先在飞牛网页完成两步验证绑定后再连接。"
            return info
        if self.fnos.twofa_required:
            info["error"] = "这个账号开启了两步验证，请输入当前 6 位验证码。"
            return info
        try:
            await self.xunlei.ensure_ready()
            info["twofa_required"] = False
            info["twofa_setup_required"] = False
            roots = await self.xunlei.list_roots()
            traffic = await self.xunlei.get_traffic()
            blocked = await self._traffic_blocked(traffic)
            info.update(
                {
                    "connected": True,
                    "device_name": self.xunlei.device_name,
                    "target": self.xunlei.target,
                    "roots": [
                        {
                            "id": item.get("id"),
                            "name": item.get("name"),
                            "alias": (item.get("params") or {}).get("AliasPath"),
                            "real": (item.get("params") or {}).get("RealPath"),
                        }
                        for item in roots
                    ],
                    "traffic": traffic,
                    "traffic_blocked": blocked,
                }
            )
        except FnosTwoFASetupRequired as exc:
            info["twofa_setup_required"] = True
            info["error"] = str(exc)
        except FnosTwoFARequired as exc:
            info["twofa_required"] = True
            info["error"] = str(exc)
        except FnosError as exc:
            info["twofa_required"] = self.fnos.twofa_required
            info["twofa_setup_required"] = self.fnos.twofa_setup_required
            info["error"] = str(exc)
        except Exception as exc:
            info["error"] = str(exc)
        return info

    async def add_torrent_bytes(
        self,
        data: bytes,
        *,
        filename: str = "",
        save_path: str = "",
        category: str = "",
        tags: str = "",
        paused: bool = False,
        rename: str = "",
        extra: dict[str, Any] | None = None,
    ) -> str:
        await self.ensure_traffic_allowed()
        meta = parse_torrent(data)
        infohash = meta.infohash
        if filename:
            stem = filename.rsplit(".", 1)[0].lower()
            if len(stem) == 40 and all(c in "0123456789abcdef" for c in stem):
                infohash = stem
        torrent_path = self.settings.torrent_dir / f"{infohash}.torrent"
        torrent_path.write_bytes(data)
        files = [
            {"index": item.index, "name": item.name, "size": item.size, "priority": 1}
            for item in meta.files
        ]
        await self._upsert_local(
            infohash=infohash,
            name=rename or meta.name,
            magnet=meta.magnet,
            save_path=save_path,
            category=category,
            tags=tags,
            paused=paused,
            size=meta.size,
            files=files,
            extra={**(extra or {}), "trackers_json": json.dumps(meta.trackers, ensure_ascii=False)},
        )
        if not paused:
            await self.submit(infohash)
        return infohash

    async def add_url(
        self,
        url: str,
        *,
        save_path: str = "",
        category: str = "",
        tags: str = "",
        paused: bool = False,
        rename: str = "",
        preferred_hash: str = "",
        extra: dict[str, Any] | None = None,
    ) -> str:
        await self.ensure_traffic_allowed()
        url = url.strip()
        if url.startswith("http://") or url.startswith("https://"):
            data = await self._download_torrent(url)
            if data:
                return await self.add_torrent_bytes(
                    data,
                    filename=url.rsplit("/", 1)[-1],
                    save_path=save_path,
                    category=category,
                    tags=tags,
                    paused=paused,
                    rename=rename,
                    extra=extra,
                )
        infohash = preferred_hash or hash_from_magnet(url) or ""
        name = rename or infohash or url
        files: list[dict[str, Any]] = []
        size = 0
        magnet = url if url.startswith("magnet:") else url
        if url.startswith("magnet:"):
            try:
                parsed = await self.xunlei.parse_url(url)
                files = self.xunlei.flatten_files(parsed["resources"])
                top = parsed["resources"][0]
                name = rename or top.get("name") or name
                size = int(top.get("file_size") or sum(item["size"] for item in files))
                remote_hash = ((top.get("meta") or {}).get("bt_infohash") or "").lower()
                infohash = infohash or remote_hash
            except Exception:
                if not infohash:
                    raise
        elif not infohash:
            infohash = hash_from_magnet(magnet_from_hash(preferred_hash)) or ""
        if not infohash:
            # Fall back to a stable hash of the URL so qBit clients can still poll.
            import hashlib

            infohash = hashlib.sha1(url.encode()).hexdigest()
        await self._upsert_local(
            infohash=infohash,
            name=name,
            magnet=magnet,
            save_path=save_path,
            category=category,
            tags=tags,
            paused=paused,
            size=size,
            files=files,
            extra=extra,
        )
        if not paused:
            await self.submit(infohash)
        return infohash

    async def _download_torrent(self, url: str) -> bytes:
        try:
            response = await self.xunlei._http.get(url, timeout=30.0)
            data = response.content
            if data.startswith(b"d") or b"announce" in data[:64] or b"info" in data[:128]:
                parse_torrent(data)
                return data
        except Exception:
            return b""
        return b""

    async def submit(self, infohash: str) -> None:
        task = self.store.get_task(infohash)
        if not task:
            raise XunleiError("任务不存在")
        await self.ensure_traffic_allowed()
        if task.get("submitted") and task.get("xunlei_id"):
            await self.xunlei.operate_task(task["xunlei_id"], "PHASE_TYPE_RUNNING", task.get("xunlei_type") or "user#download-url")
            self.store.update_task(infohash, paused=0, state="downloading")
            return

        save_path = task.get("save_path") or self.settings.default_save_path
        work_path = await self._xunlei_work_path(task.get("download_path") or "", save_path)
        if work_path.rstrip("/") != (task.get("download_path") or "").rstrip("/") and work_path.rstrip("/") != save_path.rstrip("/"):
            self.store.update_task(infohash, download_path=work_path)
            task["download_path"] = work_path
        mapped = await self._to_xunlei_path(work_path)
        log_info("mapping", "提交任务前完成路径映射", original=work_path, xunlei=mapped, save_path=save_path)
        folder_id, folder_path = await self.xunlei.resolve_folder(mapped, create=True)
        files = files_of(task)
        selected = [int(item["index"]) for item in files if int(item.get("priority") or 1) > 0]
        if files and not selected:
            selected = [int(item["index"]) for item in files]
        magnet = task["magnet"]
        if not magnet.startswith("magnet:") and not magnet.startswith("http"):
            magnet = magnet_from_hash(infohash)
        try:
            remote = await self.xunlei.create_task(
                url=magnet,
                name=task["name"],
                file_name=task["name"],
                file_size=int(task.get("size") or 0),
                parent_folder_id=folder_id,
                parent_folder_path=folder_path,
                total_file_count=max(len(files), 1),
                selected_indexes=selected if files else None,
            )
        except Exception as exc:
            log_error("task", "提交迅雷任务失败", hash=infohash, name=task.get("name"), path=mapped, error=str(exc))
            self.store.update_task(infohash, error=str(exc), state="error")
            raise
        self.store.update_task(
            infohash,
            submitted=1,
            paused=0,
            xunlei_id=remote.get("id") or "",
            xunlei_type=remote.get("type") or "user#download-url",
            save_path=save_path,
            content_path=work_path,
            state="queuedDL",
            error="",
        )

    async def pause(self, hashes: list[str]) -> None:
        for infohash in hashes:
            task = self.store.get_task(infohash)
            if not task:
                continue
            if task.get("xunlei_id"):
                await self.xunlei.operate_task(task["xunlei_id"], "PHASE_TYPE_PAUSED", task.get("xunlei_type") or "user#download-url")
            done = float(task.get("progress") or 0) >= 1
            self.store.update_task(infohash, paused=1, state="stoppedUP" if done else "stoppedDL")

    async def start(self, hashes: list[str]) -> None:
        for infohash in hashes:
            await self.submit(infohash)

    async def delete(self, hashes: list[str], delete_files: bool) -> None:
        remote_ids: list[str] = []
        for infohash in hashes:
            task = self.store.get_task(infohash)
            if not task:
                continue
            if task.get("xunlei_id"):
                remote_ids.append(task["xunlei_id"])
            if delete_files:
                await self._delete_files_for(task)
            self.store.delete_task(infohash)
            torrent_path = self.settings.torrent_dir / f"{infohash}.torrent"
            if torrent_path.exists():
                torrent_path.unlink()
        if remote_ids:
            await self.xunlei.delete_tasks(remote_ids)

    async def set_file_priority(self, infohash: str, indexes: list[int], priority: int) -> None:
        task = self.store.get_task(infohash)
        if not task:
            raise XunleiError("任务不存在")
        files = files_of(task)
        for item in files:
            if int(item.get("index", -1)) in indexes:
                item["priority"] = priority
        self.store.update_task(infohash, files_json=json.dumps(files, ensure_ascii=False))

    async def rename_file(self, infohash: str, old_path: str, new_path: str) -> None:
        task = self.store.get_task(infohash)
        if not task:
            raise XunleiError("任务不存在")
        mapping = renames_of(task)
        mapping[old_path] = new_path
        files = files_of(task)
        for item in files:
            if item.get("name") == old_path:
                item["name"] = new_path
        self.store.update_task(
            infohash,
            rename_json=json.dumps(mapping, ensure_ascii=False),
            files_json=json.dumps(files, ensure_ascii=False),
        )
        if task.get("submitted"):
            await self._apply_renames(task | {"rename_json": json.dumps(mapping, ensure_ascii=False)})

    async def set_save_path(self, hashes: list[str], path: str) -> None:
        for infohash in hashes:
            task = self.store.get_task(infohash)
            if not task:
                continue
            current = task.get("download_path") or task.get("content_path") or task.get("save_path") or ""
            self.store.update_task(infohash, save_path=path)
            if float(task.get("progress") or 0) >= 1 and current and current.rstrip("/") != path.rstrip("/"):
                moved = await self._move_to_save_path({**task, "download_path": current, "save_path": path})
                if moved:
                    self.store.update_task(infohash, download_path="", content_path=path, error="")
                else:
                    self.store.update_task(infohash, save_path=path, error="移动到新的保存位置失败")
            elif not task.get("download_path"):
                self.store.update_task(infohash, content_path=path)

    async def sync(self) -> None:
        try:
            remote_tasks = await self.xunlei.list_tasks()
        except Exception as exc:
            log_warning("xunlei", "同步迅雷任务列表失败", error=str(exc))
            return
        if await self._traffic_blocked():
            await self._pause_for_traffic(remote_tasks)
        by_id = {item.get("id"): item for item in remote_tasks}
        by_hash = {
            str((item.get("params") or {}).get("info_hash") or "").lower(): item
            for item in remote_tasks
            if (item.get("params") or {}).get("info_hash")
        }
        for task in self.store.list_tasks():
            remote = None
            if task.get("xunlei_id"):
                remote = by_id.get(task["xunlei_id"])
            if not remote:
                remote = by_hash.get(task["hash"])
            if not remote:
                continue
            ratio, completed, size, speed = xunlei_progress(remote)
            state = qbit_state(task, remote)
            updates: dict[str, Any] = {
                "progress": ratio,
                "completed": completed,
                "dlspeed": speed,
                "state": state,
                "xunlei_id": remote.get("id") or task.get("xunlei_id") or "",
                "xunlei_type": remote.get("type") or task.get("xunlei_type") or "user#download-url",
                "submitted": 1,
            }
            if size:
                updates["size"] = size
            if remote.get("phase") == "PHASE_TYPE_COMPLETE":
                updates["completion_on"] = now_ts()
                updates["progress"] = 1
                await self._apply_renames(task)
                needs_move = self._needs_move(task)
                moved = await self._move_to_save_path(task)
                if moved:
                    updates["download_path"] = ""
                    updates["content_path"] = task.get("save_path") or self.settings.default_save_path
                    updates["error"] = ""
                    await self._apply_renames({**task, "download_path": "", "content_path": updates["content_path"]})
                elif needs_move:
                    updates["error"] = "下载完成，但移动到最终保存位置失败"
                    log_error(
                        "move",
                        "下载完成，但移动到最终保存位置失败",
                        hash=task.get("hash"),
                        name=task.get("name"),
                        download_path=task.get("download_path"),
                        save_path=task.get("save_path"),
                    )
            self.store.update_task(task["hash"], **updates)

    def torrent_info(self, task: dict[str, Any]) -> dict[str, Any]:
        tags = task.get("tags") or ""
        progress = float(task.get("progress") or 0)
        size = int(task.get("size") or 0)
        completed = int(task.get("completed") or 0)
        files = files_of(task)
        total_size = sum(int(item.get("size") or 0) for item in files) or size
        selected = [item for item in files if int(item.get("priority") or 1) > 0]
        selected_size = sum(int(item.get("size") or 0) for item in selected) or size
        save_path = task.get("save_path") or ""
        eta = 8640000
        speed = int(task.get("dlspeed") or 0)
        left = max(selected_size - completed, 0)
        if speed > 0 and left:
            eta = int(left / speed)
        trackers = trackers_of(task)
        return {
            "added_on": int(task.get("added_on") or 0),
            "amount_left": left,
            "auto_tmm": bool(task.get("auto_tmm")),
            "availability": progress,
            "category": task.get("category") or "",
            "completed": completed,
            "completion_on": int(task.get("completion_on") or 0),
            "content_path": task.get("content_path") or task.get("download_path") or save_path,
            "download_path": task.get("download_path") or "",
            "dl_limit": int(task.get("dl_limit") or 0) or -1,
            "dlspeed": speed,
            "downloaded": completed,
            "downloaded_session": completed,
            "eta": eta,
            "f_l_piece_prio": bool(task.get("f_l_piece_prio")),
            "force_start": bool(task.get("force_start")),
            "hash": task["hash"],
            "infohash_v1": task["hash"],
            "isPrivate": False,
            "last_activity": int(task.get("added_on") or 0),
            "magnet_uri": task.get("magnet") or "",
            "max_ratio": float(task.get("ratio_limit") or -1),
            "max_seeding_time": int(task.get("seeding_time_limit") or -1),
            "name": task.get("name") or task["hash"],
            "num_complete": 0,
            "num_incomplete": 0,
            "num_leechs": 0,
            "num_seeds": 0,
            "priority": int(task.get("priority") or 1),
            "progress": progress,
            "ratio": 0,
            "ratio_limit": float(task.get("ratio_limit") or -1),
            "reannounce": 0,
            "save_path": save_path,
            "savePath": save_path,
            "seeding_time": 0,
            "seeding_time_limit": int(task.get("seeding_time_limit") or -1),
            "seen_complete": int(task.get("completion_on") or 0),
            "seq_dl": bool(task.get("seq_dl")),
            "size": selected_size,
            "state": task.get("state") or "downloading",
            "super_seeding": bool(task.get("super_seeding")),
            "tags": tags,
            "time_active": 0,
            "total_size": total_size,
            "tracker": trackers[0] if trackers else "",
            "up_limit": int(task.get("up_limit") or 0) or -1,
            "uploaded": 0,
            "uploaded_session": 0,
            "upspeed": 0,
        }

    async def _upsert_local(
        self,
        *,
        infohash: str,
        name: str,
        magnet: str,
        save_path: str,
        category: str,
        tags: str,
        paused: bool,
        size: int,
        files: list[dict[str, Any]],
        extra: dict[str, Any] | None = None,
    ) -> None:
        infohash = infohash.lower()
        existing = self.store.get_task(infohash)
        if category:
            self.store.save_category(category, save_path)
        payload = {
            "hash": infohash,
            "name": name,
            "magnet": magnet,
            "save_path": save_path or self.settings.default_save_path,
            "category": category,
            "tags": tags,
            "paused": 1 if paused else 0,
            "submitted": existing.get("submitted", 0) if existing else 0,
            "xunlei_id": existing.get("xunlei_id", "") if existing else "",
            "xunlei_type": existing.get("xunlei_type", "user#download-url") if existing else "user#download-url",
            "size": size or (existing.get("size", 0) if existing else 0),
            "completed": existing.get("completed", 0) if existing else 0,
            "progress": existing.get("progress", 0) if existing else 0,
            "dlspeed": 0,
            "state": "stoppedDL" if paused else "metaDL",
            "files_json": json.dumps(files or (files_of(existing) if existing else []), ensure_ascii=False),
            "rename_json": existing.get("rename_json", "{}") if existing else "{}",
            "error": "",
            "added_on": existing.get("added_on", now_ts()) if existing else now_ts(),
            "completion_on": existing.get("completion_on", 0) if existing else 0,
            "content_path": save_path or self.settings.default_save_path,
            "download_path": existing.get("download_path", "") if existing else "",
            "auto_tmm": existing.get("auto_tmm", 0) if existing else 0,
            "dl_limit": existing.get("dl_limit", 0) if existing else 0,
            "up_limit": existing.get("up_limit", 0) if existing else 0,
            "ratio_limit": existing.get("ratio_limit", -1) if existing else -1,
            "seeding_time_limit": existing.get("seeding_time_limit", -1) if existing else -1,
            "inactive_seeding_time_limit": existing.get("inactive_seeding_time_limit", -1) if existing else -1,
            "seq_dl": existing.get("seq_dl", 0) if existing else 0,
            "f_l_piece_prio": existing.get("f_l_piece_prio", 0) if existing else 0,
            "force_start": existing.get("force_start", 0) if existing else 0,
            "super_seeding": existing.get("super_seeding", 0) if existing else 0,
            "priority": existing.get("priority", 1) if existing else 1,
            "trackers_json": existing.get("trackers_json", "[]") if existing else "[]",
        }
        if extra:
            payload.update({key: value for key, value in extra.items() if value is not None})
        self.store.upsert_task(payload)
        for tag in [item.strip() for item in (tags or "").split(",") if item.strip()]:
            current = self.store.list_tags()
            if tag not in current:
                self.store.save_tags(current + [tag])

    def _working_path(self, task: dict[str, Any]) -> str:
        return task.get("download_path") or task.get("content_path") or task.get("save_path") or self.settings.default_save_path

    def _needs_move(self, task: dict[str, Any]) -> bool:
        source = task.get("download_path") or ""
        dest = task.get("save_path") or self.settings.default_save_path
        return bool(source) and normalize_path(source) != normalize_path(dest)

    def _traffic_threshold_bytes(self) -> int:
        return max(int(float(self.settings.traffic_threshold_gb or 0) * 1024 * 1024 * 1024), 0)

    async def _traffic_blocked(self, traffic: dict[str, Any] | None = None) -> bool:
        if not self.settings.traffic_limit_enabled:
            return False
        try:
            current = traffic or await self.xunlei.get_traffic()
        except Exception as exc:
            log_warning("traffic", "读取迅雷剩余流量失败", error=str(exc))
            return False
        remaining = int(current.get("remaining") or 0)
        blocked = remaining < self._traffic_threshold_bytes()
        return blocked

    async def ensure_traffic_allowed(self) -> None:
        if not self.settings.traffic_limit_enabled:
            return
        traffic = await self.xunlei.get_traffic()
        remaining = int(traffic.get("remaining") or 0)
        threshold = self._traffic_threshold_bytes()
        if remaining < threshold:
            log_error(
                "traffic",
                "剩余流量低于阈值，已拒绝下载请求",
                remaining=remaining,
                threshold=threshold,
                limit=traffic.get("limit"),
                usage=traffic.get("usage"),
            )
            raise XunleiError("迅雷剩余流量低于阈值，已停止接收下载请求")

    async def _pause_for_traffic(self, remote_tasks: list[dict[str, Any]]) -> None:
        running = [
            item
            for item in remote_tasks
            if item.get("phase") in {"PHASE_TYPE_RUNNING", "PHASE_TYPE_PENDING"}
        ]
        if not running:
            return
        log_warning("traffic", "剩余流量低于阈值，正在暂停进行中的下载", count=len(running))
        for remote in running:
            task_id = remote.get("id")
            if not task_id:
                continue
            try:
                await self.xunlei.operate_task(task_id, "PHASE_TYPE_PAUSED", remote.get("type") or "user#download-url")
            except Exception as exc:
                log_error("traffic", "暂停下载失败", task_id=task_id, error=str(exc))

    def _dir_maps(self) -> list[dict[str, str]]:
        rules: list[dict[str, str]] = []
        for item in self.settings.dir_maps or []:
            original = str(item.get("original") or "").strip()
            xunlei = str(item.get("xunlei") or "").strip()
            if original and xunlei:
                rules.append({"original": original, "xunlei": xunlei})
        return rules

    async def sniff_dir_maps(self) -> list[dict[str, str]]:
        self._root_records = []
        self.xunlei.download_roots = []
        await self._ensure_path_roots()
        maps: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for root in self._root_records:
            alias = normalize_path(str(root.get("alias") or root.get("name") or ""))
            if not alias:
                continue
            originals: list[str] = []
            for candidate in (root.get("fnos"), root.get("real"), await self._guess_original_path(alias)):
                path = normalize_path(str(candidate or ""))
                if path and path != alias and path not in originals:
                    originals.append(path)
            for original in originals:
                key = (original, alias)
                if key in seen:
                    continue
                seen.add(key)
                maps.append({"original": original, "xunlei": alias})
        log_info("mapping", "已嗅探原始目录，尚未保存", dir_maps=maps)
        return maps

    async def _guess_original_path(self, alias: str) -> str:
        current = normalize_path(alias)
        if current.startswith("/存储空间"):
            parts = [part for part in current.strip("/").split("/") if part]
            if parts and parts[0].startswith("存储空间"):
                index = parts[0].replace("存储空间", "")
                if index.isdigit():
                    candidate = normalize_path("/vol" + index + "/" + "/".join(parts[1:]))
                    try:
                        if await self.files.exists(candidate):
                            return candidate
                    except Exception:
                        return ""
        return ""

    async def _ensure_path_roots(self) -> None:
        if self._root_records and self._fnos_download_root:
            return
        if not self._fnos_download_root:
            try:
                packets = await self.fnos.request_all("appcgi.filestor.getAppDirList")
                dirs: list[dict[str, Any]] = []
                for packet in packets:
                    dirs.extend(((packet.get("data") or {}).get("dirList")) or [])
                app = next((item for item in dirs if item.get("name") == "xunlei"), None)
                if app:
                    raw = str(app.get("path") or "")
                    if not raw and app.get("v") is not None:
                        raw = f"vol{app.get('v')}/@appshare/xunlei"
                    root = normalize_path(raw)
                    if root:
                        self._fnos_download_root = join_path(root, "downloads")
            except Exception:
                pass
            if not self._fnos_download_root:
                self._fnos_download_root = "/vol1/@appshare/xunlei/downloads"
        try:
            await self.xunlei.ensure_ready()
            roots = self.xunlei.download_roots or await self.xunlei.list_roots()
        except Exception as exc:
            log_warning("mapping", "读取迅雷下载根目录失败", error=str(exc))
            roots = self.xunlei.download_roots or []
        records: list[dict[str, Any]] = []
        for item in roots:
            params = item.get("params") or {}
            alias = normalize_path(params.get("AliasPath") or item.get("name") or "")
            real = normalize_path(params.get("RealPath") or "")
            fnos = real if real.startswith("/vol") else ""
            if not fnos and (
                is_under(alias, "/应用文件/xunlei/downloads")
                or is_under(real, "/var/apps/xunlei/shares/downloads")
            ):
                fnos = rewrite_prefix(alias or real, alias or "/应用文件/xunlei/downloads", self._fnos_download_root)
                if real and is_under(real, "/var/apps/xunlei/shares/downloads"):
                    fnos = rewrite_prefix(real, "/var/apps/xunlei/shares/downloads", self._fnos_download_root)
            records.append(
                {
                    "id": item.get("id"),
                    "name": item.get("name") or alias,
                    "alias": alias,
                    "real": real,
                    "fnos": fnos or real,
                }
            )
        if records:
            self._root_records = records
            self._xunlei_alias_root = records[0].get("alias") or self._xunlei_alias_root
            self._xunlei_real_root = records[0].get("real") or self._xunlei_real_root
            log_info("mapping", "已同步迅雷下载根目录", roots=records)

    async def _to_xunlei_path(self, path: str) -> str:
        await self._ensure_path_roots()
        mapped = map_path(path, self.settings.path_map_from, self.settings.path_map_to)
        xunlei = to_xunlei_path(mapped, self._dir_maps(), self._root_records)
        if mapped != xunlei or path != mapped:
            log_info("mapping", "路径已映射为迅雷目录", original=path, mapped=mapped, xunlei=xunlei)
        return xunlei

    async def _to_fnos_path(self, path: str) -> str:
        await self._ensure_path_roots()
        mapped = map_path(path, self.settings.path_map_from, self.settings.path_map_to)
        return to_fnos_path(
            mapped,
            self._xunlei_alias_root,
            self._xunlei_real_root,
            self._fnos_download_root,
            rules=self._dir_maps(),
            roots=self._root_records,
        )

    async def _is_xunlei_path(self, path: str) -> bool:
        await self._ensure_path_roots()
        xunlei = await self._to_xunlei_path(path)
        if match_root(xunlei, self._root_records):
            return True
        fnos_path = await self._to_fnos_path(path)
        return any(is_under(fnos_path, str(root.get("fnos") or "")) for root in self._root_records) or is_under(
            fnos_path, self._fnos_download_root
        )

    async def _xunlei_work_path(self, download_path: str, save_path: str) -> str:
        preferred = download_path or save_path or self.settings.default_save_path
        if await self._is_xunlei_path(preferred):
            return preferred
        fallback = self.settings.temp_path or self.settings.default_save_path
        if await self._is_xunlei_path(fallback):
            return fallback
        raise XunleiError("迅雷只能写入已映射的下载根目录，请先在设置里配置原始目录映射")

    def _candidate_names(self, task: dict[str, Any]) -> list[str]:
        names: list[str] = []
        for value in [task.get("name") or "", *[item.split("/")[-1] for item in renames_of(task).values()]]:
            text = str(value).strip().strip("/")
            if text and text not in names:
                names.append(text)
        return names

    async def _find_entry_name(self, directory: str, task: dict[str, Any]) -> str:
        try:
            existing = await self.files.names(directory)
        except Exception:
            return ""
        for name in self._candidate_names(task):
            if name in existing:
                return name
        return ""

    async def _delete_files_for(self, task: dict[str, Any]) -> None:
        seen: set[str] = set()
        for path in [
            task.get("download_path"),
            task.get("content_path"),
            task.get("save_path") or self.settings.default_save_path,
        ]:
            if not path:
                continue
            try:
                directory = await self._to_fnos_path(path)
            except Exception:
                directory = ""
            if directory:
                name = await self._find_entry_name(directory, task)
                target = join_path(directory, name) if name else ""
                if target and target not in seen:
                    seen.add(target)
                    try:
                        await self.files.remove(target)
                        continue
                    except Exception:
                        pass
            mapped = await self._to_xunlei_path(path)
            try:
                folder_id, _ = await self.xunlei.resolve_folder(mapped, create=False)
            except Exception:
                continue
            child = await self.xunlei.find_child(folder_id, task.get("name") or "")
            if child and child.get("id"):
                await self.xunlei.delete_file(child["id"])

    async def _apply_renames(self, task: dict[str, Any]) -> None:
        mapping = renames_of(task)
        if not mapping:
            return
        work_path = self._working_path(task)
        try:
            directory = await self._to_fnos_path(work_path)
            root_name = await self._find_entry_name(directory, task) or (task.get("name") or "")
            root = join_path(directory, root_name) if root_name else directory
            root_is_dir = await self.files.is_dir(root) if root_name else True
            for old_path, new_path in mapping.items():
                target_name = new_path.replace("\\", "/").split("/")[-1]
                relative = old_path.replace("\\", "/")
                candidates = []
                if root_is_dir:
                    candidates.append(join_path(root, relative))
                candidates.append(join_path(directory, relative))
                if relative.split("/")[-1] == root_name:
                    candidates.append(root)
                renamed = False
                for source in candidates:
                    if not await self.files.exists(source):
                        continue
                    try:
                        await self.files.rename(source, target_name)
                        renamed = True
                        break
                    except Exception:
                        continue
                if renamed:
                    continue
        except Exception:
            pass

        mapped = await self._to_xunlei_path(work_path)
        try:
            folder_id, _ = await self.xunlei.resolve_folder(mapped, create=False)
        except Exception:
            return
        root = await self.xunlei.find_child(folder_id, task.get("name") or "")
        parent_id = root["id"] if root and root.get("kind") == "drive#folder" else folder_id
        for old_path, new_path in mapping.items():
            current = old_path.split("/")[-1]
            target_name = new_path.split("/")[-1]
            node = await self._find_nested(parent_id, old_path)
            if not node:
                node = await self.xunlei.find_child(parent_id, current)
            if node and node.get("id") and target_name and node.get("name") != target_name:
                try:
                    await self.xunlei.rename_file(node["id"], target_name)
                except Exception:
                    continue

    async def _move_to_save_path(self, task: dict[str, Any]) -> bool:
        download_path = task.get("download_path") or ""
        save_path = task.get("save_path") or self.settings.default_save_path
        if not download_path:
            return False
        try:
            src_dir = await self._to_fnos_path(download_path)
            dst_dir = await self._to_fnos_path(save_path)
        except Exception as exc:
            log_error("move", "解析移动路径失败", download_path=download_path, save_path=save_path, error=str(exc))
            return False
        if not src_dir or not dst_dir:
            return False
        if src_dir == dst_dir:
            return True
        name = await self._find_entry_name(src_dir, task)
        if not name:
            if await self._find_entry_name(dst_dir, task):
                return True
            log_error("move", "临时目录中没有找到已完成文件", src=src_dir, name=task.get("name"))
            return False
        try:
            await self.files.ensure_dir(dst_dir)
            await self.files.move(join_path(src_dir, name), dst_dir)
            log_info("move", "已将完成文件移到最终保存位置", src=join_path(src_dir, name), dst=dst_dir)
            return True
        except Exception as exc:
            moved = bool(await self._find_entry_name(dst_dir, task)) and not await self._find_entry_name(src_dir, task)
            if not moved:
                log_error("move", "移动完成文件失败", src=join_path(src_dir, name), dst=dst_dir, error=str(exc))
            return moved

    async def _find_nested(self, parent_id: str, relative: str) -> dict[str, Any] | None:
        parts = [part for part in relative.replace("\\", "/").split("/") if part]
        current_id = parent_id
        node = None
        for part in parts:
            node = await self.xunlei.find_child(current_id, part)
            if not node:
                return None
            current_id = node["id"]
        return node
