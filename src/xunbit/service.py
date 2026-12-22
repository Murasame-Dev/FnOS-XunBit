from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from xunbit.config import Settings
from xunbit.fnos.client import FnosClient, FnosError, FnosTwoFARequired, FnosTwoFASetupRequired
from xunbit.mapping import map_path, qbit_state, xunlei_progress
from xunbit.store import Store, files_of, now_ts, renames_of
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
        self.xunlei.pan_auth = ""
        self.xunlei.target = ""
        self.xunlei.cgi_base = ""
        self.xunlei.device_name = ""
        self.xunlei.download_roots = []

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
    ) -> str:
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
    ) -> str:
        url = url.strip()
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
        )
        if not paused:
            await self.submit(infohash)
        return infohash

    async def submit(self, infohash: str) -> None:
        task = self.store.get_task(infohash)
        if not task:
            raise XunleiError("任务不存在")
        if task.get("submitted") and task.get("xunlei_id"):
            await self.xunlei.operate_task(task["xunlei_id"], "PHASE_TYPE_RUNNING", task.get("xunlei_type") or "user#download-url")
            self.store.update_task(infohash, paused=0, state="downloading")
            return

        save_path = task.get("save_path") or self.settings.default_save_path
        mapped = map_path(save_path, self.settings.path_map_from, self.settings.path_map_to)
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
            self.store.update_task(infohash, error=str(exc), state="error")
            raise
        self.store.update_task(
            infohash,
            submitted=1,
            paused=0,
            xunlei_id=remote.get("id") or "",
            xunlei_type=remote.get("type") or "user#download-url",
            save_path=save_path,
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
            self.store.update_task(infohash, paused=1, state="stoppedDL")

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
            self.store.update_task(infohash, save_path=path)
            if not task.get("submitted"):
                continue
            # Already submitted: keep local path; Xunlei cannot freely relocate running tasks.

    async def sync(self) -> None:
        try:
            remote_tasks = await self.xunlei.list_tasks()
        except Exception:
            return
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
            self.store.update_task(task["hash"], **updates)

    def torrent_info(self, task: dict[str, Any]) -> dict[str, Any]:
        tags = task.get("tags") or ""
        progress = float(task.get("progress") or 0)
        size = int(task.get("size") or 0)
        completed = int(task.get("completed") or 0)
        return {
            "added_on": int(task.get("added_on") or 0),
            "amount_left": max(size - completed, 0),
            "category": task.get("category") or "",
            "completed": completed,
            "completion_on": int(task.get("completion_on") or 0),
            "content_path": task.get("content_path") or task.get("save_path") or "",
            "dl_limit": 0,
            "dlspeed": int(task.get("dlspeed") or 0),
            "eta": 8640000,
            "hash": task["hash"],
            "name": task.get("name") or task["hash"],
            "progress": progress,
            "save_path": task.get("save_path") or "",
            "savePath": task.get("save_path") or "",
            "size": size,
            "state": task.get("state") or "downloading",
            "tags": tags,
            "upspeed": 0,
            "uploaded": 0,
            "ratio": 0,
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
        }
        self.store.upsert_task(payload)

    async def _delete_files_for(self, task: dict[str, Any]) -> None:
        save_path = task.get("save_path") or self.settings.default_save_path
        mapped = map_path(save_path, self.settings.path_map_from, self.settings.path_map_to)
        try:
            folder_id, _ = await self.xunlei.resolve_folder(mapped, create=False)
        except Exception:
            return
        child = await self.xunlei.find_child(folder_id, task.get("name") or "")
        if child and child.get("id"):
            await self.xunlei.delete_file(child["id"])

    async def _apply_renames(self, task: dict[str, Any]) -> None:
        mapping = renames_of(task)
        if not mapping:
            return
        save_path = task.get("save_path") or self.settings.default_save_path
        mapped = map_path(save_path, self.settings.path_map_from, self.settings.path_map_to)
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
